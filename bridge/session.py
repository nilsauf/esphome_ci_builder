"""One on-demand runner, its accepted compiler jobs and its idle policy."""
import asyncio
from contextlib import suppress
import time

if __package__:
    from . import common as c, transfer as t
    from .common import Problem
else:
    import common as c
    import transfer as t
    from common import Problem


class BuildSession:
    def __init__(self, remote, dashboard, registry, *, auto=True, idle_seconds=60):
        self._remote = remote
        self._dashboard = dashboard
        self._registry = registry
        self._auto = auto
        self._idle_seconds = idle_seconds
        self._serial = asyncio.Lock()
        self._jobs = set()
        self._generation = 0
        self._stopping = asyncio.Event()
        self._task = self._runner = self._run_id = self._last_job = None
        self._monitor_task = None
        self._end = 0
        self._mode = self._result = ""
        self._message = "GitHub wartet auf einen Build"
        self._cache = "Aktiv" if remote.cache_enabled else "Aus"

    @property
    def active(self):
        return self._task is not None and not self._task.done()

    @property
    def busy(self):
        return self.active or bool(self._jobs) or self._serial.locked()

    def status(self):
        return dict(active=self.active, ready=self._runner is not None,
                    message=self._message, run=self._run_id,
                    countdown=max(0, int(self._end - time.monotonic())),
                    links=len(self._jobs), stopping=self.active and self._stopping.is_set(),
                    cache=self._cache, automation=self._mode, auto=self._auto,
                    result=self._result)

    def prewarm(self, requested=""):
        if self.active:
            raise Problem("Es läuft bereits eine Sitzung.")
        self._run_id = self._last_job = None
        self._result = ""
        self._cache = "Aktiv" if self._remote.cache_enabled else "Aus"
        self._stopping.clear()
        self._save = True
        self._message = "Starte …"
        self._task = asyncio.create_task(self._run(requested))

    def stop(self):
        """Close admission for all earlier jobs, including those waiting for the lock."""
        self._generation += 1
        self._stopping.set()
        if self._monitor_task:
            self._monitor_task.cancel()
        if self._jobs:
            self._save = False
            for job in self._jobs:
                job.cancel()

    async def wait(self):
        if self._task:
            await asyncio.shield(self._task)

    async def shutdown(self):
        self.stop()
        if self._task:
            with suppress(TimeoutError):
                await asyncio.wait_for(self._task, 8)
        await asyncio.gather(*self._jobs, return_exceptions=True)

    async def submit(self, reader, writer):
        """Serve a single request from the unprivileged receiver socket."""
        generation = self._generation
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
                await self._compile(path, reader, writer, generation)
            else:
                async with self._serial:
                    await self._clean(path, writer)
        except (Problem, OSError, ValueError, TimeoutError) as exc:
            with suppress(OSError):
                await c.send(writer, {"event": "log", "line": str(exc) if isinstance(exc, Problem)
                                      else "Verbindung zur Brücke fehlgeschlagen."})
                await c.send(writer, {"event": "result", "rc": 1})
        finally:
            writer.close()

    async def _compile(self, path, reader, writer, generation):
        task = asyncio.current_task()
        disconnected = asyncio.create_task(reader.read(1))
        self._jobs.add(task)
        try:
            async with self._serial:
                if self.active and self._stopping.is_set():
                    await self.wait()
                # A stop can race the initial socket read or an earlier shutdown.
                if generation != self._generation or disconnected.done() or reader.at_eof():
                    return
                if not self.active:
                    self.prewarm()
                if not await self._wait_ready(disconnected, writer):
                    return
                disconnected.cancel()
                await asyncio.gather(disconnected, return_exceptions=True)
                if self._stopping.is_set() or not self._runner or generation != self._generation:
                    raise Problem("Auftrag abgebrochen.")
                self._message = "Bereite YAML-Cache vor …"
                identity = {}
                if self._remote.cache_enabled:
                    self._cache = "Wird geprüft …"
                    identity = self._registry().select(path)
                await self._runner.compile(path, identity, reader, writer, self._prepared)
                self._message = "Übertragung beendet. Ergebnis in ESPHome prüfen."
        finally:
            self._jobs.discard(task)
            self._last_job = time.monotonic()
            disconnected.cancel()
            await asyncio.gather(disconnected, return_exceptions=True)

    async def _wait_ready(self, disconnected, writer):
        notice = 0
        while not self._runner and self.active:
            if self._stopping.is_set():
                raise Problem("Start abgebrochen.")
            if time.monotonic() >= notice:
                await c.send(writer, {"event": "log", "line": self._message})
                notice = time.monotonic() + 15
            done, _ = await asyncio.wait((self._task, disconnected), timeout=.25,
                                         return_when=asyncio.FIRST_COMPLETED)
            if disconnected in done:
                if len(self._jobs) == 1 and self._auto:
                    self._stopping.set()
                return False
        if not self._runner:
            raise Problem(self._message)
        return True

    def _prepared(self, hits):
        if self._remote.cache_enabled:
            self._cache = ("Nicht verfügbar" if hits is None else
                           ", ".join(label for key, label in (("tools", "Toolchains"),
                                                              ("objects", "Compiler"))
                                     if key in hits) or "Leer · neuer Build")
        self._message = "GitHub kompiliert …"
        return self._cache

    async def _clean(self, path, writer):
        # Rotate locally before doing network I/O. Clean never starts a runner.
        prefix = self._registry().rotate(path)
        self._cache = "Zurückgesetzt"
        if self.active and self._stopping.is_set():
            await self.wait()
        if self._runner:
            try:
                await self._runner.clear(prefix)
            except (OSError, TimeoutError, Problem):
                self._stopping.set()
                await self.wait()
        try:
            count = await self._remote.purge(prefix)
        except Exception as exc:
            self._result = ("Cache ungültig. Löschen bei GitHub fehlgeschlagen. "
                            "Actions-Schreibrecht prüfen und Clean wiederholen.")
            raise Problem(self._result) from exc
        self._result = f"Cache geleert. {count} GitHub-Cache-Einträge gelöscht."
        await c.send(writer, {"event": "log", "line": self._result})
        await c.send(writer, {"event": "result", "rc": 0})

    async def _monitor(self, waiting):
        started = time.monotonic()
        while not self._stopping.is_set():
            if waiting:
                try:
                    if time.monotonic() - started > 150:
                        raise Problem("Keine bestätigte ESPHome-Verbindung.")
                    if await self._dashboard.request_compile(waiting) is not None:
                        self._message = "Auftrag an ESPHome übergeben"
                        waiting = ""
                        started = time.monotonic()
                except Exception as exc:
                    self._result = str(exc) if isinstance(exc, Problem) else "Auftrag nicht bestätigt."
                    if not self._jobs:
                        self._stopping.set()
                    waiting = ""
            if self._jobs or self._serial.locked():
                self._mode = "Auftrag aktiv. Timer pausiert."
            elif waiting:
                self._mode = "Warte auf die Kopplung …"
            elif not self._auto:
                self._mode = "Automatischer Stopp aus"
            else:
                limit = min(5, self._idle_seconds) if self._last_job else self._idle_seconds
                remaining = limit - (time.monotonic() - (self._last_job or started))
                if remaining <= 0:
                    self._stopping.set()
                    return
                self._mode = f"Automatisches Ende in {int(remaining + .99)} s"
            await asyncio.sleep(.5)

    async def _watch(self, requested):
        async with self._remote.connect(self._run_id) as runner:
            self._runner = runner
            if self._remote.cache_enabled:
                self._cache = "Warte auf YAML"
            self._end = time.monotonic() + runner.seconds
            self._message = "GitHub-Compiler bereit"
            self._monitor_task = asyncio.create_task(self._monitor(requested))
            try:
                self._message = await runner.wait()
            finally:
                self._runner = None
                self._monitor_task.cancel()
                await asyncio.gather(self._monitor_task, return_exceptions=True)
                self._monitor_task = None

    async def _run(self, requested):
        try:
            if requested:
                await self._dashboard.check(requested)
            if self._stopping.is_set():
                self._message = "Start abgebrochen"
                return
            self._message = "Melde Brücke in Tailscale an …"
            ip = await self._remote.address()
            if self._stopping.is_set():
                self._message = "Start abgebrochen"
                return
            self._message = "Fordere GitHub-Runner an …"
            self._run_id = await self._remote.dispatch(ip)
            self._message = "Warte auf GitHub Actions und das ESPHome-Image …"
            await self._serve(requested)
        except Problem as ex:
            self._message = str(ex)
        except Exception as ex:
            self._message = f"Fehler ({type(ex).__name__}). Lauf und Verbindung prüfen."
        finally:
            self._end = 0
            self._mode = ""

    async def _serve(self, requested):
        worker = asyncio.create_task(self._watch(requested))
        stop = asyncio.create_task(self._stopping.wait())
        try:
            done, _ = await asyncio.wait([worker, stop], return_when=asyncio.FIRST_COMPLETED)
            if worker in done:
                return worker.result()
            self._message = "Sitzung wird beendet …"
            if self._runner:
                try:
                    await self._runner.stop(self._save)
                    if self._save and self._remote.cache_enabled:
                        self._message = "Sichere YAML-Cache …"
                    await asyncio.wait_for(asyncio.shield(worker), 1080 if self._save else 10)
                    return
                except (TimeoutError, OSError):
                    pass
            await self._remote.cancel(self._run_id)
            self._message = "Abbruch bei GitHub angefordert"
        finally:
            worker.cancel()
            stop.cancel()
            await asyncio.gather(worker, stop, return_exceptions=True)
