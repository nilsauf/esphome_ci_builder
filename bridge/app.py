"""HA Supervisor ingress UI, always-on ESPHome receiver and on-demand compiler."""
import asyncio
import json
import os
import re
import secrets
import shutil
import sys
import signal
import socket
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, web
if __package__:
    from . import common as c, transfer as t, cache_keys as keys, repo_template
    from .dashboard import Dashboard, Problem
else:
    import common as c
    import transfer as t
    import cache_keys as keys
    import repo_template
    from dashboard import Dashboard, Problem

RECEIVER = Path("/config/esp-bridge")
UID = 17055
IMAGE = "ghcr.io/esphome/esphome:2026.12.2"
DATA = Path("/data")
IDENTITY = DATA / "identity.json"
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


def cache_secret():
    path = IDENTITY.with_name("build-cache.key")
    if not path.exists():
        with open(path, "x", opener=lambda p, f: os.open(p, f, 0o600)) as dst:
            dst.write(secrets.token_hex(32))
    key = path.read_text().strip()
    if not re.fullmatch("[a-f0-9]{64}", key):
        raise Problem("Cache-Schlüssel beschädigt. Cache deaktivieren oder zurücksetzen.")
    return key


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


class Bridge:
    def __init__(self, options):
        self.repo = parse_repository(options.get("repository") or "")
        self.cache_enabled = options.get("cache_enabled", True)
        self.auto = options.get("auto_stop", True)
        self.idle_seconds = int(options.get("idle_seconds", 60))
        self.dashboard = Dashboard(options.get("esphome_slug", "5c53de3b_esphome"))
        self.mode = ""
        self.requested = ""
        self.result = ""
        self.cache = "Aktiv" if self.cache_enabled else "Aus"
        self.token = (options.get("github_token") or "").strip()
        self.key = options.get("tailscale_authkey") or ""
        self.csrf = secrets.token_urlsafe(24)
        self.task = None
        self.run_id = None
        self.banner = ""
        self.message = "GitHub wartet auf einen Build"
        self.listen_lan = options.get("listen_lan", True)
        self.receiver_state = "Empfänger startet …"
        self.receiver_task = None
        self.serial = asyncio.Lock()
        self.ip = None
        self.last_job = None
        self.ready = False
        self.end = 0
        self.links = set()
        self.stop = asyncio.Event()
        self.online = False
        self.control_writer = None

    def active(self):
        return self.task is not None and not self.task.done()

    def status(self):
        return dict(active=self.active(), ready=self.ready, paired=IDENTITY.exists(),
                    receiver=self.receiver_state, lan=self.listen_lan,
                    message=self.message, repo=self.repo, run=self.run_id,
                    countdown=max(0, int(self.end-time.monotonic())), banner=self.banner,
                    links=len(self.links), stopping=self.stop.is_set() and self.active(),
                    cache=self.cache, automation=self.mode, auto=self.auto,
                    result=self.result, csrf=self.csrf)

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
        self.run_id = rid

    def start(self, requested=""):
        if self.active():
            raise Problem("Es läuft bereits eine Sitzung.")
        self.requested = requested
        self.run_id = self.last_job = None
        self.result = ""
        self.cache = "Aktiv" if self.cache_enabled else "Aus"
        self.stop.clear()
        self.message = "Starte …"
        self.task = asyncio.create_task(self.run())

    def registry(self):
        return keys.Registry(IDENTITY.with_name("cache-generations.json"), cache_secret())

    async def purge(self, prefix):
        from urllib.parse import urlencode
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

    async def clean(self, path, writer):
        # Serialized with builds. No workflow is started by a clean request.
        prefix = self.registry().rotate(path)
        self.cache = "Zurückgesetzt"
        if self.active() and self.stop.is_set():
            await asyncio.shield(self.task)
        if self.ready and self.ip:
            try:
                async with netcat(self.ip, c.PEER) as (r, w):
                    await c.send(w, {"command": "clean", "prefix": prefix})
                    if await c.receive(r, 1200) != {"event": "cleaned"}:
                        raise Problem("Cache-Löschung auf dem Runner nicht bestätigt.")
            except (OSError, TimeoutError, Problem):
                # End the session and finish any upload before removing old keys.
                self.stop.set()
                await asyncio.shield(self.task)
        try:
            count = await self.purge(prefix)
        except Exception as exc:
            self.result = ("Cache ungültig. Löschen bei GitHub fehlgeschlagen. "
                           "Actions-Schreibrecht prüfen und Clean wiederholen.")
            raise Problem(self.result) from exc
        self.result = f"Cache geleert. {count} GitHub-Cache-Einträge gelöscht."
        await c.send(writer, {"event": "log", "line": self.result})
        await c.send(writer, {"event": "result", "rc": 0})

    async def prepare(self, path, r, w, writer):
        data = {"command": "prepare", "file": keys.file_id(path)}
        if self.cache_enabled:
            data.update(self.registry().select(path))
            self.cache = "Wird geprüft …"
        await c.send(w, data)
        await c.send(writer, {"event": "log", "line": "GitHub Actions · Bereite Build für diese YAML vor …"})
        response = await c.receive(r, 1500)
        if response.get("event") != "prepared":
            raise Problem("Runner konnte den YAML-Cache nicht vorbereiten.")
        hits = response.get("cache")
        if self.cache_enabled:
            self.cache = ("Nicht verfügbar" if hits is None else
                          ", ".join(label for key, label in (("tools", "Toolchains"),
                                                             ("objects", "Compiler"))
                                    if key in hits) or "Leer · neuer Build")
        await c.send(writer, {"event": "log", "line": "GitHub Actions · Cache " + self.cache})

    async def submit(self, reader, writer):
        # Only the unprivileged receiver has access to this Unix socket.
        task = asyncio.current_task()
        disconnected = None
        try:
            request = await c.receive(reader, 5)
            command = request.get("command")
            if command in ("clean", "compile"):
                path, _, _ = t.project(request.get("path"))
            elif request == {"command": "clean-all"}:
                path = None
            else:
                raise Problem("Unbekannter Auftrag.")
            if command != "compile":
                async with self.serial:
                    await self.clean(path, writer)
                return
            disconnected = asyncio.create_task(reader.read(1))
            self.links.add(task)
            async with self.serial:
                if disconnected.done() or reader.at_eof():
                    return
                if self.active() and self.stop.is_set():
                    await asyncio.shield(self.task)
                if not self.active():
                    self.start()
                session = self.task
                notice = 0
                while not self.ready and not session.done():
                    if self.stop.is_set():
                        raise Problem("Start abgebrochen.")
                    if time.monotonic() >= notice:
                        await c.send(writer, {"event": "log", "line": self.message})
                        notice = time.monotonic() + 15
                    done, _ = await asyncio.wait((session, disconnected), timeout=.25,
                                                  return_when=asyncio.FIRST_COMPLETED)
                    if disconnected in done:
                        if len(self.links) == 1 and self.auto:
                            self.stop.set()
                        return
                if session.done() or self.stop.is_set() or not self.ip:
                    raise Problem(self.message)
                disconnected.cancel()
                await asyncio.gather(disconnected, return_exceptions=True)
                self.message = "Bereite YAML-Cache vor …"
                async with netcat(self.ip, c.PEER) as (r, w):
                    await self.prepare(path, r, w, writer)
                    self.message = "GitHub kompiliert …"
                    await c.relay(reader, writer, r, w)
                self.message = "Übertragung beendet. Ergebnis in ESPHome prüfen."
        except (Problem, OSError, ValueError, TimeoutError) as exc:
            with suppress(OSError):
                await c.send(writer, {"event": "log", "line": str(exc) if isinstance(exc, Problem)
                                      else "Verbindung zur Brücke fehlgeschlagen."})
                await c.send(writer, {"event": "result", "rc": 1})
        finally:
            writer.close()
            if disconnected:
                disconnected.cancel()
                await asyncio.gather(disconnected, return_exceptions=True)
            if task in self.links:
                self.links.discard(task)
                self.last_job = time.monotonic()

    async def monitor(self):
        started = time.monotonic()
        waiting = self.requested
        while not self.stop.is_set():
            if waiting:
                try:
                    if time.monotonic() - started > 150:
                        raise Problem("Keine bestätigte ESPHome-Verbindung.")
                    async with self.dashboard.snapshot() as (ws, state):
                        if await self.dashboard.compile(ws, state, waiting):
                            self.message = "Auftrag an ESPHome übergeben"
                            waiting = ""
                            started = time.monotonic()
                except Exception as exc:
                    self.result = str(exc) if isinstance(exc, Problem) else "Auftrag nicht bestätigt."
                    if not self.links:
                        self.stop.set()
                    waiting = ""
            if self.links or self.serial.locked():
                self.mode = "Auftrag aktiv. Timer pausiert."
            elif waiting:
                self.mode = "Warte auf die Kopplung …"
            elif not self.auto:
                self.mode = "Automatischer Stopp aus"
            else:
                limit = min(5, self.idle_seconds) if self.last_job else self.idle_seconds
                remaining = limit - (time.monotonic() - (self.last_job or started))
                if remaining <= 0:
                    self.stop.set()
                    return
                self.mode = f"Automatisches Ende in {int(remaining + .99)} s"
            await asyncio.sleep(.5)

    async def watch(self, reader, writer, ip):
        await c.send(writer, {"protocol": keys.PROTOCOL, "cache": self.cache_enabled})
        response = await c.receive(reader, 60)
        if response.get("event") != "ready":
            raise Problem("Compiler meldet sich nicht bereit.")
        if self.cache_enabled:
            self.cache = "Warte auf YAML"
        self.end = time.monotonic() + min(1500, int(response["seconds"]))
        self.control_writer = writer
        self.ip = ip
        self.ready = True
        self.message = "GitHub-Compiler bereit"
        monitor = asyncio.create_task(self.monitor())
        try:
            msg = await c.receive(reader, 2650)
            if msg.get("event") != "end":
                raise Problem("Unerwartete Antwort des Runners.")
            self.message = "Zeitlimit erreicht" if msg.get("timeout") else "Sitzung beendet"
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)

    async def connect(self):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 480
        next_check = 0
        while loop.time() < deadline:
            if loop.time() >= next_check:
                run = await self.github("GET", f"runs/{self.run_id}")
                if run.get("status") == "completed":
                    raise Problem("Workflow beendet. Details im verlinkten GitHub-Lauf prüfen.")
                next_check = loop.time() + 12
            ip = c.find_runner(json.loads(await ts("status", "--json")), self.run_id)
            if ip:
                self.message = "Verbinde über Tailscale …"
                async with netcat(ip, c.CONTROL) as (r, w):
                    try:
                        hello = await c.receive(r, 7)
                    except (TimeoutError, OSError):
                        pass
                    else:
                        if hello != {"run_id": self.run_id, "protocol": keys.PROTOCOL, "image": IMAGE}:
                            raise Problem("Lauf-ID, Protokoll oder ESPHome-Image passt nicht.")
                        self.message = "Starte ESPHome …"
                        return await self.watch(r, w, ip)
            await asyncio.sleep(3)
        raise Problem("Kein erreichbarer Runner. Warteschlange, Tailscale-Tags und Grants prüfen.")

    async def session(self):
        if not self.repo or not self.token:
            raise Problem("GitHub-URL und API-Token in der Konfiguration eintragen.")
        if self.requested:
            if not IDENTITY.exists():
                raise Problem("Bitte zuerst in ESPHome koppeln.")
            await self.dashboard.check(self.requested)
        if not self.online:
            self.message = "Melde Brücke in Tailscale an …"
            await start_tailnet(self.key.strip())
            self.online = True
        status = json.loads(await ts("status", "--json"))
        if status["BackendState"] != "Running":
            self.online = False
            raise Problem("Tailscale noch nicht verbunden. Anmeldung prüfen.")
        if self.stop.is_set():
            self.message = "Start abgebrochen"
            return
        self.message = "Fordere GitHub-Runner an …"
        await self.dispatch(c.node_ip(status["Self"]))
        self.message = "Warte auf GitHub Actions und das ESPHome-Image …"
        worker = asyncio.create_task(self.connect())
        stop = asyncio.create_task(self.stop.wait())
        try:
            done, _ = await asyncio.wait([worker, stop], return_when=asyncio.FIRST_COMPLETED)
            if worker in done:
                return worker.result()
            self.message = "Sitzung wird beendet …"
            if self.control_writer is not None:
                # A normal stop should produce a successful session in Actions.
                try:
                    save = not self.links
                    await c.send(self.control_writer, {"command": "stop", "save": save})
                    if save and self.cache_enabled:
                        self.message = "Sichere YAML-Cache …"
                    await asyncio.wait_for(asyncio.shield(worker), 1080 if save else 10)
                    return
                except (TimeoutError, OSError):
                    pass
            # A queued or unresponsive runner cannot receive a stop message.
            await self.github("POST", f"runs/{self.run_id}/cancel")
            self.message = "Abbruch bei GitHub angefordert"
        finally:
            worker.cancel()
            stop.cancel()
            await asyncio.gather(worker, stop, return_exceptions=True)

    async def run(self):
        try:
            await self.session()
        except Problem as ex:
            self.message = str(ex)
        except Exception as ex:
            self.message = f"Fehler ({type(ex).__name__}). Lauf und Verbindung prüfen."
        finally:
            self.control_writer = None
            self.ip = None
            self.ready = False
            self.end = 0
            self.mode = ""

    async def receiver(self):
        # The base image declares /config as a volume. Only touch our own tree.
        try:
            while True:
                paired = IDENTITY.exists()
                self.receiver_state = "Empfänger startet …"
                self.banner = ""
                if RECEIVER.exists():
                    shutil.rmtree(RECEIVER)
                RECEIVER.mkdir(mode=0o700, parents=True)
                if paired:
                    c.restore(json.loads(IDENTITY.read_text()), RECEIVER)
                    for name in c.NAMES:
                        os.chown(RECEIVER / name, UID, UID)
                os.chown(RECEIVER, UID, UID)
                await self.receive_jobs(paired)
                self.banner = ""
                if not IDENTITY.exists():
                    self.receiver_state = "Kopplungsfenster geschlossen. App neu starten."
                    return
                self.receiver_state = "Empfänger getrennt. Neuer Versuch …"
                await asyncio.sleep(5)
        except Exception as exc:
            self.receiver_state = f"Empfängerfehler ({type(exc).__name__}). Version und Port prüfen."
        finally:
            self.banner = ""

    async def receive_jobs(self, paired):
        address = "0.0.0.0" if self.listen_lan else "127.0.0.1"
        # Device Builder can pick another port after a bind conflict.
        # Fail visibly instead of displaying the wrong endpoint in ingress.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as check:
            check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            check.bind((address, c.LOCAL))
        env = {key: os.environ[key] for key in ("PATH", "VIRTUAL_ENV", "LANG", "TZ")
               if key in os.environ}
        env.update(HOME=str(RECEIVER), ESPHOME_DATA_DIR=str(RECEIVER / ".esphome"),
                   PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1")
        proc = await asyncio.create_subprocess_exec(
            sys.executable, str(Path(__file__).with_name("receiver.py").resolve()),
            "--remote-build-only", "--remote-build-host",
            address, "--remote-build-port", str(c.LOCAL), str(RECEIVER),
            cwd=RECEIVER, env=env, user=UID, group=UID, extra_groups=[],
            start_new_session=True, stdout=PIPE, stderr=asyncio.subprocess.STDOUT)

        async def drain():
            startup = bytearray()
            while chunk := await proc.stdout.read(4096):
                if not paired and len(startup) < 16384:
                    startup.extend(chunk[:16384-len(startup)])
                    if re.search(rb"\b[A-Z0-9]{4}(?:[- ][A-Z0-9]{4}){3}\b", startup, re.I):
                        self.banner = re.sub(r"\x1b\[[0-9;]*m", "",
                                             startup.decode("utf-8", "replace"))

        drain_task = asyncio.create_task(drain())
        try:
            while proc.returncode is None:
                if not paired and (RECEIVER / c.NAMES[2]).exists():
                    try:
                        state = c.snapshot(RECEIVER)
                    except (FileNotFoundError, ValueError):
                        pass
                    else:
                        c.save_new(state, IDENTITY)
                        paired = True
                        self.banner = ""
                try:
                    _, writer = await asyncio.wait_for(
                        asyncio.open_connection("127.0.0.1", c.LOCAL), 1)
                except (OSError, TimeoutError):
                    self.receiver_state = "Warte auf ESPHome-Port …"
                else:
                    writer.close()
                    await writer.wait_closed()
                    self.receiver_state = ("Bereit für Installieren" if paired
                                           else "Bitte in ESPHome koppeln")
                if paired and self.receiver_state == "Bereit für Installieren":
                    await proc.wait()
                    return
                await asyncio.sleep(.5)
        finally:
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
            await terminate(proc)
            drain_task.cancel()
            await asyncio.gather(drain_task, return_exceptions=True)

    async def handle(self, request):
        if request.remote != "172.30.32.2":
            raise web.HTTPForbidden()
        headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        if request.method == "GET" and request.path == "/":
            return web.Response(text=Path(__file__).with_name("index.html").read_text(),
                                content_type="text/html", headers=headers)
        if request.method == "GET" and request.path == "/esphome-build-repo.zip":
            try:
                contents = await asyncio.to_thread(repo_template.download)
            except (OSError, ValueError):
                raise web.HTTPServiceUnavailable(text="Vorlage fehlt. Add-on vollständig neu bauen.")
            headers["Content-Disposition"] = 'attachment; filename="esphome-build-repo.zip"'
            return web.Response(body=contents, content_type="application/zip", headers=headers)
        if request.method == "GET" and request.path == "/devices":
            try:
                return web.json_response({"devices": await self.dashboard.devices()}, headers=headers)
            except Problem as ex:
                return web.json_response({"error": str(ex)}, headers=headers)
        if request.method == "POST":
            if request.headers.get("X-Bridge-CSRF") != self.csrf:
                raise web.HTTPForbidden()
            if request.path == "/check" and not self.active():
                try:
                    await self.branch()
                    workflow = await self.github("GET", "workflows/esphome-remote.yml")
                    self.message = ("Privates Repo und aktiver Workflow gefunden" if workflow.get("state") == "active"
                                    else "Workflow deaktiviert")
                except Problem as ex:
                    self.message = str(ex)
                except Exception:
                    self.message = "GitHub derzeit nicht erreichbar"
            elif request.path in ("/start", "/build") and not self.active():
                self.requested = ""
                if request.path == "/build":
                    payload = await request.json()
                    if self.active():
                        raise web.HTTPConflict()
                    if not isinstance(payload, dict) or not isinstance(payload.get("configuration"), str):
                        raise web.HTTPBadRequest()
                    if not payload["configuration"] or not IDENTITY.exists():
                        raise web.HTTPBadRequest()
                    self.requested = payload["configuration"]
                self.start(self.requested)
            elif request.path == "/stop" and self.active():
                self.stop.set()
            elif (request.path == "/reset" and not self.active() and not self.links
                  and not self.serial.locked()):
                if self.receiver_task:
                    self.receiver_task.cancel()
                    await asyncio.gather(self.receiver_task, return_exceptions=True)
                IDENTITY.unlink(missing_ok=True)
                IDENTITY.with_name("build-cache.key").unlink(missing_ok=True)
                IDENTITY.with_name("cache-generations.json").unlink(missing_ok=True)
                self.receiver_task = asyncio.create_task(self.receiver())
                self.message = "Kopplung gelöscht. Auch in ESPHome entfernen."
            else:
                raise web.HTTPConflict()
        elif request.method != "GET" or request.path != "/status":
            raise web.HTTPNotFound()
        return web.json_response(self.status(), headers=headers)

    async def lifetime(self, app):
        daemon = await asyncio.create_subprocess_exec(
            "tailscaled", "--tun=userspace-networking", "--port=0",
            "--state=/data/tailscaled.state", "--socket=" + SOCKET,
            stdout=QUIET, stderr=QUIET)
        try:
            Path(t.SOCK).unlink(missing_ok=True)
            async with await asyncio.start_unix_server(self.submit, t.SOCK, limit=c.MAX_LINE):
                os.chmod(t.SOCK, 0o600)
                os.chown(t.SOCK, UID, UID)
                self.receiver_task = asyncio.create_task(self.receiver())
                yield
        finally:
            if self.receiver_task:
                self.receiver_task.cancel()
                await asyncio.gather(self.receiver_task, return_exceptions=True)
            Path(t.SOCK).unlink(missing_ok=True)
            if self.active():
                self.stop.set()
                with suppress(TimeoutError):
                    await asyncio.wait_for(self.task, 8)
            await terminate(daemon)


if __name__ == "__main__":
    os.umask(0o077)
    os.chmod(DATA, 0o700)
    bridge = Bridge(json.loads((DATA / "options.json").read_text()))
    app = web.Application(client_max_size=1024)
    app.router.add_route("*", "/{tail:.*}", bridge.handle)
    app.cleanup_ctx.append(bridge.lifetime)
    web.run_app(app, host="172.30.32.1", port=18099, access_log=None)
