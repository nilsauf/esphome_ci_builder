"""GitHub workflow and authenticated Tailscale connection to its runner."""
import asyncio
from contextlib import asynccontextmanager, suppress
import json
from pathlib import Path
import re
from urllib.parse import urlencode

from aiohttp import ClientSession, ClientTimeout

if __package__:
    from . import common as c, cache_keys as keys
    from .common import Problem
else:
    import common as c
    import cache_keys as keys
    from common import Problem

IMAGE = "ghcr.io/esphome/esphome:2026.12.2"
SOCKET = "/run/esp-tailscaled.sock"
TS = ("tailscale", "--socket=" + SOCKET)
PIPE, QUIET = asyncio.subprocess.PIPE, asyncio.subprocess.DEVNULL


def parse_repository(value):
    """Never use the input as the token destination. Keep the GitHub API host fixed."""
    match = re.fullmatch(r"(?:(?i:https://github[.]com)/)?"
                         r"([a-zA-Z0-9-]+)/([a-zA-Z0-9_.-]+)/?", value.strip())
    if not match:
        return ""
    owner, repo = match.groups()
    repo = repo.removesuffix(".git")
    return f"{owner}/{repo}" if repo not in ("", ".", "..") else ""


async def terminate(proc):
    if proc.returncode is None:
        with suppress(ProcessLookupError):
            proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 3)
        except TimeoutError:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()


async def ts(*args, timeout=12):
    proc = await asyncio.create_subprocess_exec(*TS, *args, stdout=PIPE, stderr=QUIET)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        if proc.returncode:
            raise Problem("Tailscale fehlgeschlagen. Schlüssel, Tag und Gerätefreigabe prüfen.")
        return out
    finally:
        await terminate(proc)


@asynccontextmanager
async def netcat(ip, port):
    proc = await asyncio.create_subprocess_exec(
        *TS, "nc", c.tail_ip(ip), str(port), stdin=PIPE, stdout=PIPE, stderr=QUIET,
        limit=c.MAX_LINE)
    try:
        yield proc.stdout, proc.stdin
    finally:
        proc.stdin.close()
        await terminate(proc)


async def start_tailnet(authkey):
    for _ in range(50):
        if Path(SOCKET).is_socket():
            break
        await asyncio.sleep(.2)
    keyfile = Path("/run/esp-auth")
    extra = []
    try:
        if authkey:
            keyfile.write_text(authkey)
            extra.append("--auth-key=file:" + str(keyfile))
        await ts("up", "--hostname=esp-ha-bridge", "--accept-dns=false",
                 "--accept-routes=false", "--shields-up", "--timeout=35s",
                 *extra, timeout=40)
    finally:
        keyfile.unlink(missing_ok=True)


class Remote:
    def __init__(self, options):
        self.repo = parse_repository(options.get("repository") or "")
        self.cache_enabled = options.get("cache_enabled", True)
        self.token = (options.get("github_token") or "").strip()
        self.key = options.get("tailscale_authkey") or ""
        self.online = False

    async def github(self, method, path, body=None):
        if not self.repo or not self.token:
            raise Problem("GitHub-URL und API-Token in der Konfiguration eintragen.")
        headers = {"Authorization": "Bearer " + self.token,
                   "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2026-03-10"}
        async with ClientSession(headers=headers, timeout=ClientTimeout(total=18)) as http:
            url = f"https://api.github.com/repos/{self.repo}"
            if path:
                url += f"/actions/{path}"
            async with http.request(method, url, json=body, allow_redirects=False) as resp:
                if resp.status not in (200, 202, 204):
                    raise Problem(f"GitHub HTTP {resp.status}. Repo, Standardbranch, Workflow und Token prüfen.")
                return await resp.json() if resp.status == 200 else {}

    async def branch(self):
        meta = await self.github("GET", "")
        if meta.get("private") is not True:
            raise Problem("Bitte ein privates GitHub-Repository verwenden.")
        if not meta.get("default_branch"):
            raise Problem("GitHub meldet keinen Standardbranch.")
        return meta["default_branch"]

    async def dispatch(self, ip):
        branch = await self.branch()
        inputs = {"bridge_ip": c.tail_ip(ip), "use_cache": self.cache_enabled}
        data = await self.github("POST", "workflows/esphome-remote.yml/dispatches",
                                 {"ref": branch, "inputs": inputs})
        rid = data.get("workflow_run_id")
        if type(rid) is not int or rid <= 0:
            raise Problem("GitHub hat keine Lauf-ID geliefert. Vor neuem Start Actions prüfen.")
        return rid

    async def purge(self, prefix):
        branch = await self.branch()
        ref = "refs/heads/" + branch
        page = 1
        ids = set()
        # Freeze the list before deleting. Removing page 1 first would skip
        # entries that slide back from page 2. Never rely on the API filter alone.
        while True:
            query = urlencode({"key": prefix, "ref": ref, "page": page, "per_page": 100})
            response = await self.github("GET", "caches?" + query)
            rows = response.get("actions_caches")
            if not isinstance(rows, list):
                raise Problem("GitHub-Cacheliste fehlt.")
            for row in rows:
                key = row.get("key", "")
                cid = row.get("id")
                if (row.get("ref") == ref and key.startswith(prefix)
                        and re.fullmatch(keys.ENTRY, key) and type(cid) is int and cid > 0):
                    ids.add(cid)
            if len(rows) < 100 or page * 100 >= response.get("total_count", float("inf")):
                break
            page += 1
        for cid in sorted(ids):
            await self.github("DELETE", f"caches/{cid}")
        return len(ids)

    async def address(self):
        if not self.repo or not self.token:
            raise Problem("GitHub-URL und API-Token in der Konfiguration eintragen.")
        if not self.online:
            await start_tailnet(self.key.strip())
            self.online = True
        status = json.loads(await ts("status", "--json"))
        if status["BackendState"] != "Running":
            self.online = False
            raise Problem("Tailscale noch nicht verbunden. Anmeldung prüfen.")
        return c.node_ip(status["Self"])

    async def cancel(self, run_id):
        await self.github("POST", f"runs/{run_id}/cancel")

    async def check(self):
        await self.branch()
        workflow = await self.github("GET", "workflows/esphome-remote.yml")
        return ("Privates Repo und aktiver Workflow gefunden"
                if workflow.get("state") == "active" else "Workflow deaktiviert")

    @asynccontextmanager
    async def connect(self, run_id):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 480
        next_check = 0
        while loop.time() < deadline:
            if loop.time() >= next_check:
                run = await self.github("GET", f"runs/{run_id}")
                if run.get("status") == "completed":
                    raise Problem("Workflow beendet. Details im verlinkten GitHub-Lauf prüfen.")
                next_check = loop.time() + 12
            ip = c.find_runner(json.loads(await ts("status", "--json")), run_id)
            if ip:
                async with netcat(ip, c.CONTROL) as (r, w):
                    try:
                        hello = await c.receive(r, 7)
                    except (TimeoutError, OSError):
                        pass
                    else:
                        if hello != {"run_id": run_id, "protocol": keys.PROTOCOL, "image": IMAGE}:
                            raise Problem("Lauf-ID, Protokoll oder ESPHome-Image passt nicht.")
                        await c.send(w, {"protocol": keys.PROTOCOL, "cache": self.cache_enabled})
                        response = await c.receive(r, 60)
                        if response.get("event") != "ready":
                            raise Problem("Compiler meldet sich nicht bereit.")
                        yield Runner(ip, r, w, min(1500, int(response["seconds"])))
                        return
            await asyncio.sleep(3)
        raise Problem("Kein erreichbarer Runner. Warteschlange, Tailscale-Tags und Grants prüfen.")


class Runner:
    """A verified control channel and its per-job data channels."""

    def __init__(self, ip, reader, writer, seconds):
        self._ip = ip
        self._reader = reader
        self._writer = writer
        self.seconds = seconds

    async def wait(self):
        msg = await c.receive(self._reader, 2650)
        if msg.get("event") != "end":
            raise Problem("Unerwartete Antwort des Runners.")
        return "Zeitlimit erreicht" if msg.get("timeout") else "Sitzung beendet"

    async def stop(self, save):
        await c.send(self._writer, {"command": "stop", "save": save})

    async def clear(self, prefix):
        async with netcat(self._ip, c.PEER) as (r, w):
            await c.send(w, {"command": "clean", "prefix": prefix})
            if await c.receive(r, 1200) != {"event": "cleaned"}:
                raise Problem("Cache-Löschung auf dem Runner nicht bestätigt.")

    async def compile(self, path, identity, reader, writer, prepared):
        async with netcat(self._ip, c.PEER) as (r, w):
            await c.send(w, {"command": "prepare", "file": keys.file_id(path), **identity})
            await c.send(writer, {"event": "log", "line": "GitHub Actions · Bereite Build für diese YAML vor …"})
            response = await c.receive(r, 1500)
            if response.get("event") != "prepared":
                raise Problem("Runner konnte den YAML-Cache nicht vorbereiten.")
            cache = prepared(response.get("cache"))
            await c.send(writer, {"event": "log", "line": "GitHub Actions · Cache " + cache})
            await c.relay(reader, writer, r, w)
