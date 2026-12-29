"""Local receiver identity and Unix socket messages."""
import asyncio
import base64
import json
import os
import re
import stat
from pathlib import Path

LOCAL = 16055
LOG_PREFIX = "ESPHome CI Builder · "
MAX_LINE = 128 * 1024
NAMES = (".device-builder-peer-link-key.bin", ".device-builder.json", ".receiver_peers.json")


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


def unpack(state):
    if not isinstance(state, dict) or set(state) != set(NAMES):
        raise ValueError("Unexpected files in pairing data")
    files = {k: base64.b64decode(v, validate=True) for k, v in state.items()}
    key, meta, peers = (files[name] for name in NAMES)
    if len(key) != 32 or sum(map(len, files.values())) > 64 * 1024:
        raise ValueError("Invalid identity")
    if not isinstance(json.loads(meta), dict) or b'"dashboard_id"' not in meta:
        raise ValueError("Missing dashboard ID")
    if not json.loads(peers) or not re.search(rb'"pin_sha256"\s*:\s*"[A-Fa-f0-9]{64}"', peers):
        raise ValueError("Missing approved peer")
    return files


def snapshot(folder):
    state = {}
    for name in NAMES:
        with open(folder / name, "rb", opener=lambda p, f: os.open(
                p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as src:
            if not stat.S_ISREG(os.fstat(src.fileno()).st_mode):
                raise ValueError("Expected a regular file")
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
        raise ValueError("Message too large")
    writer.write(line)
    await asyncio.wait_for(writer.drain(), 10)


async def receive(reader, timeout=30):
    line = await asyncio.wait_for(reader.readline(), timeout)
    if not line:
        raise ConnectionError("Control channel closed")
    if len(line) > MAX_LINE:
        raise ValueError("Message too large")
    obj = json.loads(line)
    if not isinstance(obj, dict):
        raise ValueError("Invalid message")
    return obj
