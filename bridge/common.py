"""Small control messages sent inside Tailscale. Never parse ESPHome's peer link."""
import asyncio
import base64
import ipaddress
import json
import os
import re
import stat
from contextlib import suppress
from pathlib import Path

CONTROL, PEER, LOCAL = 6056, 6055, 16055
MAX_LINE = 128 * 1024
NAMES = (".device-builder-peer-link-key.bin", ".device-builder.json", ".receiver_peers.json")
TS_NET = ipaddress.ip_network("100.64.0.0/10")


class Problem(Exception):
    """Fixed messages for the app. Never include remote error bodies."""


async def run_blocking(fn, *args, **kwargs):
    """Do not release a job's directories while a cancelled thread still writes."""
    task = asyncio.create_task(asyncio.to_thread(fn, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task, return_exceptions=True)
        raise


def tail_ip(value):
    if ipaddress.IPv4Address(value) not in TS_NET:
        raise ValueError("Keine Tailscale-IPv4")
    return value


def node_ip(node):
    return next(tail_ip(addr) for addr in node["TailscaleIPs"] if ":" not in addr)


def find_runner(status, run_id):
    nodes = [p for p in (status.get("Peer") or {}).values()
             if p.get("HostName") == f"esp-{run_id}"
             and "tag:esp-ci" in (p.get("Tags") or [])]
    if len(nodes) > 1:
        raise ValueError("Mehrdeutige Zuordnung des Runners")
    return node_ip(nodes[0]) if nodes else None


def unpack(state):
    if not isinstance(state, dict) or set(state) != set(NAMES):
        raise ValueError("Unerwartete Dateien in der Kopplung")
    files = {k: base64.b64decode(v, validate=True) for k, v in state.items()}
    key, meta, peers = (files[name] for name in NAMES)
    if len(key) != 32 or sum(map(len, files.values())) > 64 * 1024:
        raise ValueError("Ungültige Identität")
    if not isinstance(json.loads(meta), dict) or b'"dashboard_id"' not in meta:
        raise ValueError("Dashboard-ID fehlt")
    if not json.loads(peers) or not re.search(rb'"pin_sha256"\s*:\s*"[A-Fa-f0-9]{64}"', peers):
        raise ValueError("Freigegebener Peer fehlt")
    return files


def snapshot(folder):
    state = {}
    for name in NAMES:
        with open(folder / name, "rb", opener=lambda p, f: os.open(
                p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as src:
            if not stat.S_ISREG(os.fstat(src.fileno()).st_mode):
                raise ValueError("Keine reguläre Datei")
            state[name] = base64.b64encode(src.read(65537)).decode()
    unpack(state)
    return state


def restore(state, folder):
    for name, contents in unpack(state).items():
        with open(folder / name, "xb", opener=lambda p, f: os.open(p, f, 0o600)) as dst:
            dst.write(contents)


def save_new(state, path: Path):
    """Atomic first save. A later runner must never replace a pinned identity."""
    unpack(state)
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    try:
        with open(tmp, "x", opener=lambda p, f: os.open(p, f, 0o600)) as out:
            json.dump(state, out)
            out.flush()
            os.fsync(out.fileno())
        os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


async def send(writer, obj):
    line = json.dumps(obj, separators=(",", ":")).encode() + b"\n"
    if len(line) > MAX_LINE:
        raise ValueError("Nachricht zu groß")
    writer.write(line)
    await asyncio.wait_for(writer.drain(), 10)


async def receive(reader, timeout=30):
    line = await asyncio.wait_for(reader.readline(), timeout)
    if not line:
        raise ConnectionError("Steuerkanal beendet")
    if len(line) > MAX_LINE:
        raise ValueError("Nachricht zu groß")
    obj = json.loads(line)
    if not isinstance(obj, dict):
        raise ValueError("Ungültige Nachricht")
    return obj


async def relay(r1, w1, r2, w2):
    """Forward compiler data, including backpressure and close."""
    async def pump(reader, writer):
        while chunk := await reader.read(65536):
            writer.write(chunk)
            await writer.drain()

    tasks = [asyncio.create_task(pump(r1, w2)), asyncio.create_task(pump(r2, w1))]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for writer in (w1, w2):
            writer.close()
            with suppress(OSError, asyncio.TimeoutError):
                await asyncio.wait_for(writer.wait_closed(), 2)
