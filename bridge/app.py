"""HA Supervisor ingress UI, always-on ESPHome receiver and on-demand compiler."""
import asyncio
import json
import logging
import os
import re
import secrets
import shutil
import sys
import signal
import socket
from contextlib import suppress
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, web
if __package__:
    from . import common as c, transfer as t, cache_keys as keys
    from .common import Problem
    from .dashboard import Dashboard, ingress_port
    from .remote import Remote
    from .history import BuildHistory
    from .cache_overview import CacheOverview
    from .session import BuildSession, Conflict
    from .settings import Settings
else:
    import common as c
    import transfer as t
    import cache_keys as keys
    from common import Problem
    from dashboard import Dashboard, ingress_port
    from remote import Remote
    from history import BuildHistory
    from cache_overview import CacheOverview
    from session import BuildSession, Conflict
    from settings import Settings

RECEIVER = Path("/config/esp-bridge")
UID = 17055
DATA = Path("/data")
IDENTITY = DATA / "identity.json"
PIPE = asyncio.subprocess.PIPE
_LOGGER = logging.getLogger(__name__)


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


def cache_secret():
    path = IDENTITY.with_name("build-cache.key")
    if not path.exists():
        with open(path, "x", opener=lambda p, f: os.open(p, f, 0o600)) as dst:
            dst.write(secrets.token_hex(32))
    key = path.read_text().strip()
    if not re.fullmatch("[a-f0-9]{64}", key):
        raise Problem("The cache key is damaged. Disable or reset the cache.")
    return key


class Bridge:
    def __init__(self, options):
        self.settings = settings = Settings.parse(options)
        self.remote = Remote(settings, DATA)
        self.dashboard = Dashboard(settings.esphome_slug, settings.build_port)
        self.history = BuildHistory(IDENTITY.with_name("build-history.json"))
        self.overview = CacheOverview(self.remote, self.existing_registry, self.history)
        self.builds = BuildSession(self.remote, self.dashboard, self.registry, self.history, self.overview)
        self.csrf = secrets.token_urlsafe(24)
        self.banner = self.notice = ""
        self.listen_lan = settings.listen_lan
        self.receiver_state = "Starting receiver…"
        self.receiver_task = None

    def status(self):
        state = self.builds.status()
        if state["active"]:
            self.notice = ""
        elif self.notice:
            state["message"] = self.notice
        return dict(state, settings=self.settings.public(), paired=IDENTITY.exists(), receiver=self.receiver_state,
                    lan=self.listen_lan, repo=self.remote.repo, banner=self.banner, csrf=self.csrf)

    def registry(self):
        return keys.Registry(IDENTITY.with_name("cache-generations.json"), cache_secret())

    def existing_registry(self):
        # Viewing cache usage must not create or replace a local key.
        return self.registry() if IDENTITY.with_name("build-cache.key").exists() else None

    async def clear_cache(self, request, headers):
        try:
            body = await request.json()
        except ValueError:
            raise web.HTTPBadRequest() from None
        if (not isinstance(body, dict) or set(body) != {"scope", "delete_id"}
                or body["scope"] not in ("yaml", "all")
                or not isinstance(body["delete_id"], str) or not body["delete_id"]):
            raise web.HTTPBadRequest()
        try:
            count = await self.builds.clear_cache(body["scope"], body["delete_id"])
        except Conflict as exc:
            return web.json_response({"error": str(exc)}, status=409, headers=headers)
        except Problem as exc:
            return web.json_response({"error": str(exc)}, status=502, headers=headers)
        except (OSError, ValueError):
            return web.json_response({"error": "Check the local cache key and available storage."},
                                     status=500, headers=headers)
        return web.json_response({"deleted": count}, headers=headers)

    async def receiver(self):
        # The base image declares /config as a volume. Only touch our own tree.
        try:
            while True:
                paired = IDENTITY.exists()
                _LOGGER.info("Preparing the local ESPHome receiver (paired=%s).", paired)
                self.receiver_state = "Starting receiver…"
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
                    _LOGGER.info("The ESPHome pairing window closed.")
                    self.receiver_state = "The pairing window has closed. Restart the add-on."
                    return
                _LOGGER.warning("The ESPHome receiver disconnected; retrying.")
                self.receiver_state = "Receiver disconnected. Retrying…"
                await asyncio.sleep(5)
        except Exception as exc:
            _LOGGER.error("The ESPHome receiver failed (%s).", type(exc).__name__)
            self.receiver_state = f"Receiver error ({type(exc).__name__}). Check the ESPHome version and port."
        finally:
            self.banner = ""

    async def receive_jobs(self, paired):
        address = "0.0.0.0" if self.listen_lan else "127.0.0.1"
        # Device Builder can pick another port after a bind conflict.
        # Fail visibly instead of displaying the wrong endpoint in ingress.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as check:
            check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            check.bind((address, self.settings.build_port))
        env = {key: os.environ[key] for key in ("PATH", "VIRTUAL_ENV", "LANG", "TZ")
               if key in os.environ}
        env.update(HOME=str(RECEIVER), ESPHOME_DATA_DIR=str(RECEIVER / ".esphome"),
                   PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1")
        _LOGGER.info("Starting the ESPHome receiver on port %d.", self.settings.build_port)
        proc = await asyncio.create_subprocess_exec(
            sys.executable, str(Path(__file__).with_name("receiver.py").resolve()),
            "--remote-build-only", "--remote-build-host",
            address, "--remote-build-port", str(self.settings.build_port), str(RECEIVER),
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
                        asyncio.open_connection("127.0.0.1", self.settings.build_port), 1)
                except (OSError, TimeoutError):
                    self.receiver_state = "Waiting for the ESPHome port…"
                else:
                    writer.close()
                    await writer.wait_closed()
                    if paired:
                        _LOGGER.info("The ESPHome receiver is ready.")
                        self.receiver_state = "Ready for installation"
                        await proc.wait()
                        return
                    self.receiver_state = "Pair the receiver in ESPHome"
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
        assets = {"/": ("index.html", "text/html"), "/ui.css": ("ui.css", "text/css"),
                  "/ui.js": ("ui.js", "text/javascript")}
        if request.method == "GET" and request.path in assets:
            name, mime = assets[request.path]
            return web.Response(text=Path(__file__).with_name(name).read_text(),
                                content_type=mime, headers=headers)
        if request.method == "GET" and request.path == "/history":
            return web.json_response({"items": self.history.completed(), "revision": self.history.revision},
                                     headers=headers)
        if request.method == "GET" and request.path == "/cache":
            refresh = getattr(request, "query", {}).get("refresh") == "1"
            return web.json_response(await self.overview.read(refresh), headers=headers)
        if not self.settings.direct_build_enabled and request.path in ("/devices", "/build"):
            raise web.HTTPForbidden()
        if request.method == "GET" and request.path == "/devices":
            try:
                return web.json_response({"devices": await self.dashboard.devices()}, headers=headers)
            except Problem as ex:
                return web.json_response({"error": str(ex)}, headers=headers)
        if request.method == "POST":
            if request.headers.get("X-Bridge-CSRF") != self.csrf:
                raise web.HTTPForbidden()
            if request.path == "/cache/clear":
                return await self.clear_cache(request, headers)
            if request.path == "/check" and not self.builds.active:
                try:
                    self.notice = await self.remote.check()
                except Problem as ex:
                    self.notice = str(ex)
                except Exception:
                    self.notice = "GitHub is currently unreachable."
            elif request.path == "/build" and not self.builds.busy:
                payload = await request.json()
                if self.builds.busy:
                    raise web.HTTPConflict()
                if not isinstance(payload, dict) or not isinstance(payload.get("configuration"), str):
                    raise web.HTTPBadRequest()
                if not payload["configuration"] or not IDENTITY.exists():
                    raise web.HTTPBadRequest()
                self.builds.request(payload["configuration"])
            elif request.path == "/stop" and self.builds.active:
                self.builds.stop()
            elif request.path == "/reset" and not self.builds.busy:
                async with self.builds.maintenance():
                    if self.receiver_task:
                        self.receiver_task.cancel()
                        await asyncio.gather(self.receiver_task, return_exceptions=True)
                    IDENTITY.unlink(missing_ok=True)
                    self.overview.reset()
                    IDENTITY.with_name("build-cache.key").unlink(missing_ok=True)
                    IDENTITY.with_name("cache-generations.json").unlink(missing_ok=True)
                    self.receiver_task = asyncio.create_task(self.receiver())
                    self.notice = "Pairing removed. Remove the server in ESPHome as well."
            else:
                raise web.HTTPConflict()
        elif request.method != "GET" or request.path != "/status":
            raise web.HTTPNotFound()
        return web.json_response(self.status(), headers=headers)

    async def lifetime(self, app):
        try:
            Path(t.SOCK).unlink(missing_ok=True)
            async with await asyncio.start_unix_server(self.builds.submit, t.SOCK, limit=c.MAX_LINE):
                os.chmod(t.SOCK, 0o600)
                os.chown(t.SOCK, UID, UID)
                _LOGGER.info("ESPHome CI Builder build bridge is ready.")
                self.receiver_task = asyncio.create_task(self.receiver())
                yield
        finally:
            _LOGGER.info("Stopping the ESPHome CI Builder build bridge.")
            if self.receiver_task:
                self.receiver_task.cancel()
                await asyncio.gather(self.receiver_task, return_exceptions=True)
            Path(t.SOCK).unlink(missing_ok=True)
            await self.builds.shutdown()


async def dashboard_port(build_port):
    async with ClientSession(timeout=ClientTimeout(total=10)) as client:
        port = await ingress_port(client, "self")
    if port == build_port:
        raise Problem("The build port conflicts with Ingress. Change build_port and restart the app.")
    return port


if __name__ == "__main__":
    os.umask(0o077)
    os.chmod(DATA, 0o700)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
    try:
        bridge = Bridge(json.loads((DATA / "options.json").read_text()))
        port = asyncio.run(dashboard_port(bridge.settings.build_port))
    except Problem as exc:
        raise SystemExit(f"Cannot start ESPHome CI Builder. {exc}") from None
    app = web.Application(client_max_size=1024)
    app.router.add_route("*", "/{tail:.*}", bridge.handle)
    app.cleanup_ctx.append(bridge.lifetime)
    web.run_app(app, host="172.30.32.1", port=port, access_log=None)
