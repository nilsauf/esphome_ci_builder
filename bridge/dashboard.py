"""HA-local Device Builder API. Never proxy dashboard credentials to the runner."""
import asyncio
import os
import re
from contextlib import asynccontextmanager

from aiohttp import ClientSession, ClientTimeout

if __package__:
    from .common import LOCAL, Problem
else:
    from common import LOCAL, Problem


def configurations(state):
    names = set()
    for item in state.get("devices") or []:
        name = item.get("configuration") if isinstance(item, dict) else None
        if (isinstance(name, str) and re.fullmatch(r"[^./\\\x00-\x1f][^/\\\x00-\x1f]*\.ya?ml", name)
                and not name.lower().startswith("secrets.") and not item.get("load_error")):
            names.add(name)
    return sorted(names)


def target(state, port=LOCAL):
    rows = [p for p in state.get("pairings", []) if p.get("enabled", True)
            and str(p.get("status", "approved")).lower() == "approved"]
    if len(rows) != 1:
        raise Problem("Für den Direktbuild nur die gekoppelte Brücke als Buildserver aktivieren.")
    peer = rows[0]
    if (peer.get("receiver_hostname", peer.get("hostname")) != "127.0.0.1"
            or peer.get("receiver_port", peer.get("port")) != port):
        raise Problem(f"Die aktive Kopplung muss auf 127.0.0.1 und Port {port} zeigen.")
    if (state.get("remote_builds_enabled") is not True
            or state.get("version_match_policy") != "exact_required"
            or state.get("include_local_in_pool", False)):
        raise Problem("Für Direktbuilds Auto-Route und exact_required aktivieren, lokalen Pool deaktivieren.")
    return peer


def queue(state, peer):
    pin = peer.get("pin_sha256")
    return next((row for row in state.get("peer_queue_status") or []
                 if pin and row.get("pin_sha256") == pin), None)


def job_id(job):
    return job.get("job_id", job.get("id"))


FINAL = {"completed", "failed", "cancelled", "canceled", "success", "succeeded"}


class Dashboard:
    def __init__(self, slug, build_port=LOCAL):
        self.slug = slug
        self.build_port = build_port
        self.port = None

    async def resolve(self, client):
        if not re.fullmatch(r"[a-z0-9_]+", self.slug):
            raise Problem("ESPHome-App-Kennung prüfen.")
        token = os.environ.get("SUPERVISOR_TOKEN")
        if not token:
            raise Problem("Supervisor-API nicht verfügbar.")
        async with client.get(f"http://supervisor/addons/{self.slug}/info",
                              headers={"Authorization": "Bearer " + token},
                              allow_redirects=False) as response:
            if response.status != 200:
                raise Problem("ESPHome-App nicht gefunden. Kennung und Supervisor-Zugriff prüfen.")
            data = (await response.json())["data"]
            port = data.get("ingress_port")
            if type(port) is not int or not 1 <= port <= 65535:
                raise Problem("ESPHome-Ingress-Port fehlt. Läuft der Device Builder?")
            return port

    @asynccontextmanager
    async def _snapshot(self):
        try:
            async with ClientSession(timeout=ClientTimeout(total=10)) as client:
                if self.port is None:
                    self.port = await self.resolve(client)
                async with client.ws_connect(f"http://127.0.0.1:{self.port}/ws",
                                             max_msg_size=16*1024*1024) as ws:
                    info = await asyncio.wait_for(ws.receive_json(), 7)
                    if info.get("requires_auth") is not False or info.get("ha_addon") is not True:
                        raise Problem("Lokaler ESPHome-App-Endpunkt nicht bestätigt.")
                    await ws.send_json({"command":"subscribe_events", "message_id":"s", "args":{}})
                    async with asyncio.timeout(8):
                        while True:
                            msg = await ws.receive_json()
                            if msg.get("error_code"):
                                raise Problem("ESPHome-Status nicht verfügbar.")
                            if msg.get("event") == "initial_state":
                                break
                    yield ws, msg["data"]
        except Problem:
            self.port = None
            raise
        except Exception as exc:
            self.port = None
            raise Problem("Lokale ESPHome-API nicht erreichbar. App und Version prüfen.") from exc

    async def devices(self):
        async with self._snapshot() as (_, state):
            return configurations(state)

    async def check(self, name):
        async with self._snapshot() as (_, state):
            target(state, self.build_port)
            if name not in configurations(state):
                raise Problem("Bitte eine gültige YAML-Datei aus der Geräteliste auswählen.")

    async def request_compile(self, name):
        """Return None only before sending. Any ambiguous submission is final."""
        async with self._snapshot() as (ws, state):
            return await self._submit(ws, state, name)

    async def _submit(self, ws, state, name):
        peer = target(state, self.build_port)
        if name not in configurations(state):
            raise Problem("Gerät nicht mehr verfügbar.")
        if not queue(state, peer) and not peer.get("connected"):
            return None
        if any(str(job.get("status")).lower() not in FINAL
               for job in state.get("firmware_jobs", []) if job.get("configuration") == name):
            raise Problem("Dieses Gerät hat bereits einen aktiven Auftrag.")
        # Send once only. Never retry a submission with ambiguous outcome.
        try:
            await ws.send_json({"command":"firmware/compile", "message_id":"c",
                                "args":{"configuration": name}})
            async with asyncio.timeout(15):
                while True:
                    answer = await ws.receive_json()
                    if answer.get("message_id") != "c":
                        continue
                    job = answer.get("result") or {}
                    if answer.get("error_code") or not job_id(job):
                        raise Problem("Build nicht bestätigt. Auftrag im Device Builder prüfen.")
                    return job_id(job)
        except Problem:
            raise
        except Exception as exc:
            raise Problem("Build nicht bestätigt. Auftrag im Device Builder prüfen.") from exc
