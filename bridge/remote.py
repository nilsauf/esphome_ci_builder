"""One private GitHub Actions run and one temporary draft per compiler call."""
import asyncio
import json
import logging
from pathlib import Path
import re
from urllib.parse import urlencode

if __package__:
    from . import cache_keys as keys, exchange as x
    from .common import LOG_PREFIX, Problem
    from .github_api import APIError, Draft, GitHub, positive
else:
    import cache_keys as keys
    import exchange as x
    from common import LOG_PREFIX, Problem
    from github_api import APIError, Draft, GitHub, positive

IMAGE = "ghcr.io/esphome/esphome:2026.12.3"
STATUS_INTERVAL = 20
STARTUP_RETRY_DELAYS = (1, 2, 4, 8)
_LOGGER = logging.getLogger(__name__)


async def _poll_read(operation, read, *, startup):
    """A just-created release or run may not be visible on its first GET."""
    delays = iter(STARTUP_RETRY_DELAYS if startup else ())
    while True:
        try:
            return await read()
        except APIError as exc:
            delay = next(delays, None)
            if exc.status != 404 or delay is None:
                _LOGGER.error("GitHub HTTP %d while %s.", exc.status, operation)
                raise
            _LOGGER.warning("GitHub HTTP 404 while %s. Retrying in %s s.", operation, delay)
            await asyncio.sleep(delay)


async def finish_on_cancel(operation):
    """Wait for the GitHub operation to finish before propagating cancellation."""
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
            raise Problem("Use a private GitHub repository.")
        branch = meta.get("default_branch")
        if not isinstance(branch, str) or not branch.strip():
            raise Problem("GitHub did not report a default branch. Push the workflow files and set a default branch.")
        return branch

    async def check(self):
        try:
            branch = await self.branch()
        except APIError as exc:
            raise Problem(f"GitHub HTTP {exc.status}. Check the repository URL and make sure the "
                          "add-on token is valid for this repository.") from exc
        try:
            workflow = await self.github("GET", self.workflow)
        except APIError as exc:
            raise Problem(f"GitHub HTTP {exc.status}. Check .github/{self.workflow} on {branch}, "
                          "the workflow_file setting, and the add-on token’s Actions permission.") from exc
        if workflow.get("state") != "active":
            raise Problem(f"Enable .github/{self.workflow} in GitHub Actions and check again.")
        try:
            releases = await self.api.api("GET", "releases?per_page=1")
        except APIError as exc:
            raise Problem(f"GitHub HTTP {exc.status}. Cannot read releases. Check the add-on token’s "
                          "Contents permission for this repository.") from exc
        if not isinstance(releases, list):
            raise Problem("GitHub did not return a list of releases. Check GitHub access and try again.")
        return ("Read access confirmed for the private repository, active workflow, and releases. "
                f"The default branch is {branch}. The first remote build tests the add-on token’s write access.")

    async def dispatch(self, branch, draft, public):
        inputs = {"release_id": str(draft.number), "channel": draft.name,
                  "bridge_public": public, "use_cache": str(self.cache_enabled).lower(),
                  "job_timeout_minutes": str(self.build.job_minutes)}
        try:
            response = await self.github("POST", self.workflow + "/dispatches",
                                         {"ref": branch, "inputs": inputs,
                                          "return_run_details": True})
        except APIError as exc:
            if exc.status == 422:
                raise Problem("GitHub HTTP 422. Check the workflow file and version. "
                              "Update the add-on and build repository together.") from exc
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
                raise Problem("Missing GitHub cache list.")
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
                raise Problem("GitHub returned an invalid cache entry count.")
            if page * 100 >= total:
                break
            page += 1
        return list(entries.values())

    async def purge(self, prefix, *, branch=None):
        if not re.fullmatch(keys.INSTALL, prefix) and not re.fullmatch(keys.FILE, prefix):
            raise Problem("Invalid cache selection.")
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
            self.warning = "The encrypted draft release remains. Check GitHub Releases."

    async def cleanup(self):
        """Retry only known, still unpublished drafts in the same private repository."""
        self.warning = ""
        for record in self._data.glob("esp-build-*.pending"):
            try:
                meta = json.loads(record.read_text())
                if meta["repo"] == self.repo:
                    await self._remove(Draft(self.api, meta["id"], record.stem))
            except Exception:
                self.warning = "Check GitHub Releases for leftover build drafts."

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

        async def cleanup_build():
            if run and not received:
                try:
                    await self.github("POST", f"runs/{run}/cancel")
                except Exception:
                    self.warning = "Cancellation not confirmed. Check the GitHub run."
            if draft:
                await self._remove(draft)

        try:
            await finish_on_cancel(create())
            await finish_on_cancel(start())
            await progress("Waiting for GitHub Actions…", phase="runner", run=run)
            async with asyncio.timeout(self.start_timeout):
                link = await self._connect(draft, run, pair)
                connected = True
            await progress("Uploading encrypted project…", phase="project", ready=True)
            async with asyncio.timeout(self.build.transfer_seconds):
                await link.put(x.PROJECT, x.encode(dict(meta, options=self.build.payload()), blob))
                await progress("The runner is preparing the build…", phase="prepare")
                result = await self._receive(link, run, progress, log)
                received = True
                return result
        except TimeoutError as exc:
            if run and not connected:
                raise Problem("Runner startup timed out. Check the GitHub queue and "
                              "runner_start_timeout_minutes.") from exc
            raise Problem("Build and transfer timed out. "
                          "Check the GitHub run and build_timeout_minutes.") from exc
        finally:
            # A failed progress write can start cleanup just before the session detects EOF.
            await finish_on_cancel(cleanup_build())

    async def _poll(self, draft, run, *, startup=False):
        """List only this job's assets. Allow one last poll after completion."""
        finished = False
        next_check = 0
        while True:
            yield await _poll_read("listing draft assets", draft.assets, startup=startup)
            if finished:
                raise Problem("The GitHub run ended without a complete result. Check the workflow.")
            now = asyncio.get_running_loop().time()
            if now >= next_check:
                status = await _poll_read("reading workflow status",
                                          lambda: self.github("GET", f"runs/{run}"),
                                          startup=startup)
                startup = False
                if status.get("run_attempt", 1) != 1:
                    raise Problem("The workflow was rerun. Start a new build in ESPHome.")
                finished = status.get("status") == "completed"
                next_check = now + STATUS_INTERVAL
            await asyncio.sleep(self.poll_interval)

    async def _connect(self, draft, run, pair):
        name = f"hello-{run}.json"
        async for files in self._poll(draft, run, startup=True):
            if name in files:
                info = json.loads(await draft.get(files[name], 2048, from_runner=True))
                if (info.get("run") != run or info.get("protocol") != x.PROTOCOL
                        or info.get("image") != IMAGE or info.get("cache") is not self.cache_enabled):
                    raise Problem("Run ID, protocol, cache setting or ESPHome image mismatch.")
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
                    await progress("Compiling on GitHub…", phase="compile", hits=header.get("hits"))
                    started = True
                for line in raw.decode("utf-8", "replace").splitlines():
                    for offset in range(0, max(1, len(line)), 12000):
                        await log(line[offset:offset+12000])
            if x.RESULT in files:
                await progress("Receiving build result…", phase="return")
                header, firmware = x.decode(await link.read(files, x.RESULT))
                if missing or header.get("logs") != index or header.get("truncated"):
                    await log(LOG_PREFIX + "Some compiler output is missing.")
                if header.get("rc") != 0:
                    return None
                if not firmware:
                    raise Problem("GitHub returned no firmware.")
                return firmware
