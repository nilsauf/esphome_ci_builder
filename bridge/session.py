"""Serialize local compiler calls. Every build owns its own GitHub run."""
import asyncio
from contextlib import asynccontextmanager, suppress
import time

if __package__:
    from . import common as c, transfer as t, cache_keys as keys
    from .common import Problem
    from .history import CHECKING
else:
    import common as c
    import transfer as t
    import cache_keys as keys
    from common import Problem
    from history import CHECKING


class Conflict(Problem):
    """The dashboard must refresh before the user can retry."""


class BuildSession:
    def __init__(self, remote, dashboard, registry, history, overview):
        self.history, self.overview = history, overview
        self._remote = remote
        self._dashboard = dashboard
        self._registry = registry
        self._serial = asyncio.Lock()
        self._jobs = set()
        self._generation = 0
        self._direct = self._run_id = None
        self._end = 0
        self._message = "GitHub wartet auf einen Build"
        self._result = ""
        self._cache = "Aktiv" if remote.cache_enabled else "Aus"

    @property
    def active(self):
        return bool(self._jobs) or (self._direct is not None and not self._direct.done())

    @property
    def busy(self):
        return self.active or self._serial.locked()

    @asynccontextmanager
    async def maintenance(self):
        # A dashboard action must never wait behind an active build and then
        # silently delete the cache that build just created.
        if self.busy:
            raise Conflict("Ein Auftrag läuft. Bitte nach Abschluss erneut versuchen.")
        async with self._serial:
            yield

    def status(self):
        return dict(current=self.history.current(), recent=self.history.completed(4),
                    revision=self.history.revision, history_warning=self.history.warning,
                    busy=self.busy, cache_revision=self.overview.revision,
                    active=self.active, ready=bool(self._end), message=self._message,
                    run=self._run_id, countdown=max(0, int(self._end - time.monotonic())),
                    links=len(self._jobs), cache=self._cache, result=self._result,
                    warning=self._remote.warning)

    def request(self, name):
        if self.busy:
            raise Problem("Auftrag aktiv.")
        self._result = ""
        self._run_id = None
        self._message = "Warte auf den Device Builder …"
        self._direct = asyncio.create_task(self._request(name))

    async def _request(self, name):
        try:
            async with asyncio.timeout(150):
                await self._dashboard.check(name)
                while await self._dashboard.request_compile(name) is None:
                    await asyncio.sleep(2)
                if not self._jobs:
                    self._message = "Auftrag an ESPHome übergeben"
        except Exception as exc:
            self._result = str(exc) if isinstance(exc, Problem) else "ESPHome-Auftrag nicht bestätigt."
            if not self._jobs:
                self._message = "Direktbuild nicht bestätigt"

    def stop(self):
        self._generation += 1
        self._message = "Build abgebrochen"
        if self._direct and not self._direct.done():
            self._direct.cancel()
        for job in self._jobs:
            if not job.cancelling():
                job.cancel()

    async def wait(self):
        tasks = list(self._jobs)
        if self._direct:
            tasks.append(self._direct)
        await asyncio.gather(*tasks, return_exceptions=True)

    async def shutdown(self):
        self.stop()
        await self.wait()

    async def submit(self, reader, writer):
        generation = self._generation
        task = asyncio.current_task()
        try:
            request = await c.receive(reader, 5)
            command = request.get("command")
            if command in ("clean", "compile"):
                path, _, _ = t.project(request.get("path"))
            elif request == {"command": "clean-all"}:
                path = None
            else:
                raise Problem("Unbekannter Auftrag.")
            if command == "compile":
                self._jobs.add(task)
            async with self._serial:
                if command != "compile":
                    await self._clean(path, writer)
                elif generation == self._generation and not reader.at_eof():
                    self._cache = CHECKING if self._remote.cache_enabled else "Aus"
                    with self.history.track(path, self._remote.repo, self._cache):
                        await self._compile(path, reader, writer)
                    self.overview.invalidate()
        except Exception as exc:
            msg = str(exc) if isinstance(exc, Problem) else "Build-Übertragung fehlgeschlagen."
            self._message = self._result = msg
            with suppress(OSError, TimeoutError):
                await c.send(writer, {"event": "log", "line": msg})
                await c.send(writer, {"event": "result", "rc": 1})
        finally:
            self._jobs.discard(task)
            writer.close()

    async def _compile(self, path, reader, writer):
        self._run_id = None
        self._result = ""
        self._message = "Empfange Projekt …"
        await c.send(writer, {"event": "send"})
        request = await c.receive(reader)
        config, _, data = t.project(request["path"], request["data"])
        if config != path:
            raise Problem("Projekt passt nicht zum Build-Auftrag.")
        blob = await t.read_blob(reader, request["size"])
        meta = {"file": keys.file_id(path), "path": str(path), "data": str(data)}
        if self._remote.cache_enabled:
            meta.update(self._registry().select(path))

        async def log(line):
            await c.send(writer, {"event": "log", "line": line})

        async def progress(message, **state):
            self._message = message
            if "run" in state:
                self._run_id = state["run"]
            if state.get("ready"):
                self._end = time.monotonic() + self._remote.build.transfer_seconds
            if "hits" in state:
                hits = state["hits"]
                self._cache = ("Aus" if hits is None else
                               ", ".join(label for key, label in (("tools", "Toolchains"),
                                                                  ("objects", "Compiler"))
                                         if key in hits) or "Leer · neuer Build")
                await log("GitHub Actions · Cache " + self._cache)
            self.history.advance(state.get("phase"), self._run_id, self._cache)
            await log("GitHub Actions · " + message)

        work = asyncio.create_task(self._remote.compile(meta, blob, progress, log))
        disconnected = asyncio.create_task(reader.read(1))
        try:
            done, _ = await asyncio.wait((work, disconnected), return_when=asyncio.FIRST_COMPLETED)
            if disconnected in done:
                self._message = "Build in ESPHome abgebrochen"
                raise asyncio.CancelledError
            # The next frame is the local publisher's acknowledgement.
            disconnected.cancel()
            await asyncio.gather(disconnected, return_exceptions=True)
            result = work.result()
            if result is None:
                raise Problem("Kompilierung fehlgeschlagen. Ausgabe in ESPHome prüfen.")
            await c.send(writer, {"event": "result", "rc": 0, "size": len(result)})
            writer.write(result)
            await asyncio.wait_for(writer.drain(), 180)
            try:
                if await c.receive(reader, 180) != {"event": "published"}:
                    raise Problem("Firmware-Übernahme nicht bestätigt.")
            except (ConnectionError, TimeoutError) as exc:
                raise Problem("Firmware-Übernahme nicht bestätigt.") from exc
            self._message = "Firmware an ESPHome übergeben"
        finally:
            self._end = 0
            disconnected.cancel()
            if not work.done():
                work.cancel()
            await asyncio.gather(work, disconnected, return_exceptions=True)

    async def clear_cache(self, scope, delete_id):
        async with self.maintenance():
            selection = self.overview.selection(scope, delete_id)
            if selection is None:
                raise Conflict("Cache-Auswahl veraltet. Bitte aktualisieren und erneut auswählen.")
            registry, digest, branch = selection
            if await self._remote.branch() != branch:
                self.overview.invalidate()
                raise Conflict("Standardbranch geändert. Bitte die Cache-Übersicht aktualisieren.")
            return await self._purge(registry, digest, branch)

    async def _purge(self, registry, digest, branch=None):
        prefix = registry.rotate_digest(digest)
        self._cache = "Zurückgesetzt"
        try:
            return await self._remote.purge(prefix, branch=branch)
        except Exception as exc:
            raise Problem("Alter Cache ungültig. Löschen bei GitHub nicht vollständig bestätigt. "
                          "Actions-Schreibrecht prüfen und Löschung wiederholen.") from exc
        finally:
            # A failed purge can still have deleted a subset of the entries.
            self.overview.invalidate()

    async def _clean(self, path, writer):
        count = await self._purge(self._registry(), None if path is None else keys.file_id(path))
        self._result = f"Cache geleert. {count} GitHub-Cache-Einträge gelöscht."
        await c.send(writer, {"event": "log", "line": self._result})
        await c.send(writer, {"event": "result", "rc": 0})
