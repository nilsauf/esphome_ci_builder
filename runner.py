"""GitHub-hosted end. All external listeners bind exclusively to the tailnet IP."""
import asyncio
import json
import os
import secrets
import sys
import tempfile
import subprocess
import time
import build_cache
from bridge import transfer as t, cache_keys as keys
from contextlib import suppress
from pathlib import Path

from bridge.common import CONTROL, MAX_LINE, PEER, node_ip, receive, send, tail_ip

LIMIT = 25 * 60


class StartupError(Exception):
    """Fixed diagnostic with no data from ESPHome's private console."""


def check_peer(status, bridge_ip):
    remote = tail_ip(bridge_ip)
    if not any(remote in (p.get("TailscaleIPs") or [])
               and "tag:esp-ha" in (p.get("Tags") or [])
               for p in (status.get("Peer") or {}).values()):
        raise ValueError("HA-Knoten mit tag:esp-ha fehlt im Tailnet")
    return node_ip(status["Self"])


async def addresses():
    for _ in range(12):
        proc = await asyncio.create_subprocess_exec(
            "tailscale", "status", "--json", stdout=asyncio.subprocess.PIPE)
        out, _ = await proc.communicate()
        if not proc.returncode:
            with suppress(ValueError, KeyError, StopIteration):
                return check_peer(json.loads(out), os.environ["BRIDGE_IP"])
        await asyncio.sleep(2)
    raise StartupError("HA-Knoten oder Tailscale-IPv4 fehlt. Tags und Grants prüfen.")


def compile_args(name, folder, path, subdir=None):
    config, _, data = t.project(path, subdir)
    # Match the absolute paths referenced by the receiver and idedata.json.
    return ["docker", "run", "--rm", "--name", name,
            "--no-healthcheck", "--log-driver", "none",
            "--security-opt", "no-new-privileges", "--cap-drop", "ALL",
            "--user", f"{os.getuid()}:{os.getgid()}",
            "-e", "HOME=/config", "-e", "PYTHONUNBUFFERED=1",
            "-e", "PLATFORMIO_CORE_DIR=/config/.platformio",
            "-e", f"ESPHOME_DATA_DIR={t.ROOT / data}",
            "--mount", f"type=bind,src={folder},dst=/config",
            *build_cache.mount(Path(folder).parent / "cache"),
            "--entrypoint", "esphome", os.environ["ESP_IMAGE"],
            "compile", str(t.ROOT / config)]


async def docker_compile(folder, path, writer, subdir):
    name = "esphome-" + secrets.token_hex(6)
    proc = await asyncio.create_subprocess_exec(
        *compile_args(name, folder, path, subdir), stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT, limit=1024*1024)
    try:
        # Send compiler output only to the requesting Device Builder.
        while line := await proc.stdout.readline():
            for i in range(0, len(line), 15000):
                await send(writer, {"event": "log",
                                    "line": line[i:i+15000].decode("utf-8", "replace").rstrip()})
        return await proc.wait()
    finally:
        if proc.returncode is None:
            rm = await asyncio.create_subprocess_exec(
                "docker", "rm", "-f", name, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL)
            await rm.wait()
            if proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.kill()
            await proc.wait()


async def compile_job(reader, writer, root, expected):
    await send(writer, {"event": "send"})
    msg = await receive(reader)
    config, source, data = t.project(msg["path"], msg["data"])
    if keys.file_id(config) != expected:
        raise ValueError("Mismatched YAML")
    blob = await t.read_blob(reader, msg["size"])
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp)
        builds = folder / t.ROOT.relative_to("/config")
        await asyncio.to_thread(t.extract, blob, builds / source)
        if not (builds / config).is_file():
            raise ValueError("No config")
        compile_task = asyncio.create_task(docker_compile(folder, str(config), writer, str(data)))
        disconnect = asyncio.create_task(reader.read(1))
        try:
            done, _ = await asyncio.wait([compile_task, disconnect],
                                         return_when=asyncio.FIRST_COMPLETED)
            if disconnect in done:
                return False
            if compile_task.result() != 0:
                await send(writer, {"event": "result", "rc": 1})
                return False
            result = await asyncio.to_thread(t.pack, builds / data, outputs=True)
            await send(writer, {"event": "result", "rc": 0, "size": len(result)})
            writer.write(result)
            await asyncio.wait_for(writer.drain(), 180)
            return True
        finally:
            for task in (compile_task, disconnect):
                task.cancel()
            await asyncio.gather(compile_task, disconnect, return_exceptions=True)


async def session(local, remote, reader, writer):
    await send(writer, {"run_id": int(os.environ["GITHUB_RUN_ID"]), "protocol": keys.PROTOCOL,
                        "image": os.environ["BASE_ESP_IMAGE"]})
    enabled = os.getenv("USE_CACHE") == "true"
    if await receive(reader) != {"protocol": keys.PROTOCOL, "cache": enabled}:
        raise ValueError("Incompatible bridge")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cache = build_cache.Workspace(root, enabled)
        current = set()
        lock = asyncio.Lock()
        closing = False

        async def submit(r, w):
            if closing or w.get_extra_info("peername")[0] != remote:
                w.close()
                return
            task = asyncio.current_task()
            current.add(task)
            try:
                cmd = await receive(r)
                async with lock:
                    if cmd.get("command") == "clean":
                        await asyncio.to_thread(cache.clear, cmd["prefix"])
                        await send(w, {"event": "cleaned"})
                        return
                    if cmd.get("command") != "prepare":
                        raise ValueError("Unknown request")
                    hits = await asyncio.to_thread(cache.select, cmd)
                    await send(w, {"event": "prepared", "cache": hits})
                    cache.dirty = await compile_job(r, w, root, cmd["file"])
            except Exception:
                with suppress(OSError):
                    await send(w, {"event": "result", "rc": 1})
            finally:
                current.discard(task)
                w.close()
                with suppress(OSError):
                    await w.wait_closed()

        async with await asyncio.start_server(submit, local, PEER, limit=MAX_LINE):
            print("Compiler bereit. Ausgabe nur im Device Builder.", flush=True)
            await send(writer, {"event": "ready", "seconds": LIMIT})
            try:
                cmd = await receive(reader, LIMIT)
                if cmd.get("command") != "stop":
                    raise ValueError("Unexpected command")
                closing = True
                save = cmd.get("save") is True and not current
                if save:
                    await asyncio.to_thread(cache.close, True)
                await send(writer, {"event": "end"})
            except TimeoutError:
                await send(writer, {"event": "end", "timeout": True})
            finally:
                closing = True
                for task in current:
                    task.cancel()
                await asyncio.gather(*current, return_exceptions=True)


def benchmark():
    """Exercise the same encrypted archives across two clean, independent builds."""
    import shutil
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        key = secrets.token_bytes(32)
        for stage in ("cold", "warm"):
            root = base / stage
            folder = root / "config"
            folder.mkdir(parents=True)
            path = "testpeer/gha-probe/probe.yaml"
            builds = folder / t.ROOT.relative_to("/config")
            (builds / path).parent.mkdir(parents=True)
            shutil.copyfile("examples/probe.yaml", builds / path)
            cache = build_cache.Cache(root / "cache", base / "archives", key, "probe")
            start = time.monotonic()
            hits = cache.load()
            if stage == "warm" and set(hits) != {"tools", "objects"}:
                raise StartupError("Toolchain- oder Compiler-Cache blieb leer. Pfade prüfen.")
            prepared = time.monotonic()
            subprocess.run(compile_args("probe-" + stage, folder, path), check=True)
            result = t.pack(builds / "testpeer/.esphome", outputs=True)
            restored = base / ("receiver-" + stage)
            t.extract(result, restored, outputs=True)
            if not any(restored.rglob("*.bin")):
                raise StartupError("Keine ESP32-Firmware zurückerhalten.")
            if not any("idedata" in str(file) for file in restored.rglob("*.json")):
                raise StartupError("ESPHome idedata fehlen.")
            end = time.monotonic()
            if stage == "cold":
                cache.save()
            print(f"{stage}: Restore {prepared-start:.1f} s, Compile {end-prepared:.1f} s, "
                  f"Sichern {time.monotonic()-end:.1f} s", flush=True)
            shutil.rmtree(root)


async def main():
    os.umask(0o077)
    if sys.argv[1:] == ["--benchmark"]:
        return benchmark()
    local = await addresses()
    remote = tail_ip(os.environ["BRIDGE_IP"])
    connected = asyncio.get_running_loop().create_future()

    def accept(reader, writer):
        if connected.done() or writer.get_extra_info("peername")[0] != remote:
            writer.close()
            return
        connected.set_result((reader, writer))

    async with await asyncio.start_server(accept, local, CONTROL, limit=MAX_LINE):
        print("Warte auf HA-Brücke.", flush=True)
        reader, writer = await asyncio.wait_for(connected, 180)
    try:
        await session(local, remote, reader, writer)
    finally:
        writer.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except StartupError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        # Never echo exception payloads, the raw builder banner or device data.
        print(f"Fehler ({type(exc).__name__}). Image, Version, Tailnet und Brücke prüfen.",
              file=sys.stderr)
        sys.exit(1)
