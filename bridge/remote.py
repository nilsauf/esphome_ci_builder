"""One private GitHub Actions run and one temporary draft per compiler call."""
import asyncio
import json
from pathlib import Path
import re
from urllib.parse import urlencode

if __package__:
    from . import cache_keys as keys, exchange as x
    from .common import Problem
    from .github_api import APIError, Draft, GitHub, positive
else:
    import cache_keys as keys
    import exchange as x
    from common import Problem
    from github_api import APIError, Draft, GitHub, positive

IMAGE = "ghcr.io/esphome/esphome:2026.12.2"
STATUS_INTERVAL = 20


async def recorded(operation):
    """Let an in-flight POST record its ID before cancellation can clean up."""
    task = asyncio.create_task(operation)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task, return_exceptions=True)
        raise


class Remote:
    def __init__(self, settings, data=Path("/data")):
        self.api = GitHub(settings.repository, settings.github_token)
        self.repo = self.api.repo
        self.workflow = "workflows/" + settings.workflow_file
        self.cache_enabled = settings.cache_enabled
        self.build = settings.build
        self.start_timeout = settings.runner_start_timeout_minutes * 60
        self.poll_interval = settings.poll_interval_seconds
        self._data = data
        self.warning = ""

    async def github(self, method, path, body=None):
        return await self.api.api(method, "actions/" + path if path else "", body)

    async def branch(self):
        meta = await self.github("GET", "")
        if meta.get("private") is not True:
            raise Problem("Bitte ein privates GitHub-Repository verwenden.")
        if not meta.get("default_branch"):
            raise Problem("GitHub meldet keinen Standardbranch.")
        return meta["default_branch"]

    async def check(self):
        await self.branch()
        workflow = await self.github("GET", self.workflow)
        if workflow.get("state") != "active":
            return "Workflow deaktiviert"
        await self.api.api("GET", "releases?per_page=1")
        return "Privates Repo und aktiver Workflow gefunden. Schreibrechte beim Build prüfen."

    async def dispatch(self, branch, draft, public):
        inputs = {"release_id": str(draft.number), "channel": draft.name,
                  "bridge_public": public, "use_cache": self.cache_enabled,
                  "job_timeout_minutes": self.build.job_minutes}
        try:
            response = await self.github("POST", self.workflow + "/dispatches",
                                         {"ref": branch, "inputs": inputs})
        except APIError as exc:
            if exc.status == 422:
                raise Problem("GitHub HTTP 422. Workflow-Datei und Version prüfen. "
                              "Add-on und Build-Repo gemeinsam aktualisieren.") from exc
            raise
        return positive(response.get("workflow_run_id"))

    async def cache_entries(self, prefix, branch):
        ref = "refs/heads/" + branch
        page = 1
        entries = {}
        # Freeze the list before deleting. Removing page 1 first would skip
        # entries that slide back from page 2. Never rely on the API filter alone.
        while True:
            query = urlencode({"key": prefix, "ref": ref, "page": page, "per_page": 100})
            response = await self.github("GET", "caches?" + query)
            rows = response.get("actions_caches")
            if not isinstance(rows, list):
                raise Problem("GitHub-Cacheliste fehlt.")
            for row in rows:
                if not isinstance(row, dict):
                    continue
                key = row.get("key", "")
                cid = row.get("id")
                if (row.get("ref") == ref and isinstance(key, str) and key.startswith(prefix)
                        and re.fullmatch(keys.ENTRY, key) and type(cid) is int and cid > 0):
                    entries[cid] = row
            if len(rows) < 100:
                break
            total = response.get("total_count")
            if type(total) is not int or total < 0:
                raise Problem("GitHub meldet keine gültige Anzahl an Cache-Einträgen.")
            if page * 100 >= total:
                break
            page += 1
        return list(entries.values())

    async def purge(self, prefix, *, branch=None):
        if not re.fullmatch(keys.INSTALL, prefix) and not re.fullmatch(keys.FILE, prefix):
            raise Problem("Ungültige Cache-Auswahl.")
        if branch is None:
            branch = await self.branch()
        ids = [row["id"] for row in await self.cache_entries(prefix, branch)]
        for cid in sorted(ids):
            await self.github("DELETE", f"caches/{cid}")
        return len(ids)

    def _record(self, draft):
        return self._data / (draft.name + ".pending")

    async def _remove(self, draft):
        try:
            await draft.remove()
            self._record(draft).unlink(missing_ok=True)
        except Exception:
            self.warning = "Verschlüsselter Release-Entwurf blieb bestehen. GitHub-Releases prüfen."

    async def cleanup(self):
        """Retry only known, still unpublished drafts in the same private repository."""
        self.warning = ""
        for record in self._data.glob("esp-build-*.pending"):
            try:
                meta = json.loads(record.read_text())
                if meta["repo"] == self.repo:
                    await self._remove(Draft(self.api, meta["id"], record.stem))
            except Exception:
                self.warning = "Verbliebene Build-Entwürfe in GitHub prüfen."

    async def compile(self, meta, blob, progress, log):
        branch = await self.branch()
        await self.cleanup()
        pair = x.KeyPair()
        draft = run = None
        received = connected = False

        async def create():
            nonlocal draft
            draft = await Draft.create(self.api, branch)
            self._record(draft).write_text(json.dumps({"repo": self.repo, "id": draft.number}))

        async def start():
            nonlocal run
            run = await self.dispatch(branch, draft, pair.public)

        try:
            await recorded(create())
            await recorded(start())
            await progress("Warte auf GitHub Actions …", phase="runner", run=run)
            async with asyncio.timeout(self.start_timeout):
                link = await self._connect(draft, run, pair)
                connected = True
            await progress("Übertrage verschlüsseltes Projekt …", phase="project", ready=True)
            async with asyncio.timeout(self.build.transfer_seconds):
                await link.put(x.PROJECT, x.encode(dict(meta, options=self.build.payload()), blob))
                await progress("Runner bereitet den Build vor …", phase="prepare")
                result = await self._receive(link, run, progress, log)
                received = True
                return result
        except TimeoutError as exc:
            if run and not connected:
                raise Problem("Wartezeit auf den Runner abgelaufen. GitHub-Warteschlange und "
                              "runner_start_timeout_minutes prüfen.") from exc
            raise Problem("Zeitlimit für Build und Übertragung erreicht. "
                          "GitHub-Lauf und build_timeout_minutes prüfen.") from exc
        finally:
            if run and not received:
                try:
                    await self.github("POST", f"runs/{run}/cancel")
                except Exception:
                    self.warning = "Abbruch nicht bestätigt. GitHub-Lauf prüfen."
            if draft:
                await self._remove(draft)

    async def _poll(self, draft, run):
        """List only this job's assets. Allow one last poll after completion."""
        finished = False
        next_check = 0
        while True:
            yield await draft.assets()
            if finished:
                raise Problem("GitHub-Lauf ohne vollständiges Ergebnis beendet. Workflow prüfen.")
            now = asyncio.get_running_loop().time()
            if now >= next_check:
                status = await self.github("GET", f"runs/{run}")
                if status.get("run_attempt", 1) != 1:
                    raise Problem("Erneut gestarteter Workflow. Build in ESPHome neu anfordern.")
                finished = status.get("status") == "completed"
                next_check = now + STATUS_INTERVAL
            await asyncio.sleep(self.poll_interval)

    async def _connect(self, draft, run, pair):
        name = f"hello-{run}.json"
        async for files in self._poll(draft, run):
            if name in files:
                info = json.loads(await draft.get(files[name], 2048, from_runner=True))
                if (info.get("run") != run or info.get("protocol") != x.PROTOCOL
                        or info.get("image") != IMAGE or info.get("cache") is not self.cache_enabled):
                    raise Problem("Lauf-ID, Protokoll, Cache oder ESPHome-Image passt nicht.")
                return pair.connect(info["public"], draft, run, IMAGE, self.cache_enabled)

    async def _receive(self, link, run, progress, log):
        index = 0
        missing = started = False
        async for files in self._poll(link.draft, run):
            # The runner uploads in order, but a failed upload leaves a gap.
            for name in sorted(files):
                match = re.fullmatch(r"log-([0-9]{4})[.]enc", name)
                if not match or int(match[1]) < index:
                    continue
                number = int(match[1])
                missing |= number != index
                index = number + 1
                try:
                    header, raw = x.decode(await link.read(files, name))
                except (Problem, ValueError):
                    missing = True
                    continue
                if not started:
                    await progress("GitHub kompiliert …", phase="compile", hits=header.get("hits"))
                    started = True
                for line in raw.decode("utf-8", "replace").splitlines():
                    for offset in range(0, max(1, len(line)), 12000):
                        await log(line[offset:offset+12000])
            if x.RESULT in files:
                await progress("Empfange Build-Ergebnis …", phase="return")
                header, firmware = x.decode(await link.read(files, x.RESULT))
                if missing or header.get("logs") != index or header.get("truncated"):
                    await log("GitHub Actions · Ein Teil der Compiler-Ausgabe fehlt.")
                if header.get("rc") != 0:
                    return None
                if not firmware:
                    raise Problem("GitHub lieferte keine Firmware.")
                return firmware
