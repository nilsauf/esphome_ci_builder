"""One isolated compile per GitHub Actions runner. No listening sockets."""
import asyncio
from contextlib import suppress
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

import build_cache
from bridge import cache_keys as keys, exchange as x, transfer as t
from bridge.common import Problem, run_blocking
from bridge.github_api import Draft, GitHub, positive
from bridge.settings import BuildOptions


class StartupError(Exception):
    """Fixed diagnostic with no data from ESPHome's private console."""


def compile_args(name, build, path, subdir=None, *, skip_bootloader=False):
    if type(skip_bootloader) is not bool:
        raise Problem("Invalid compile option.")
    config, _, data = t.project(path, subdir)
    # Match the absolute paths referenced by the receiver and idedata.json.
    return ["docker", "run", "--rm", "--name", name,
            "--no-healthcheck", "--log-driver", "none",
            "--security-opt", "no-new-privileges", "--cap-drop", "ALL",
            "--user", f"{os.getuid()}:{os.getgid()}",
            "-e", "HOME=/config", "-e", "PYTHONUNBUFFERED=1",
            "-e", "PLATFORMIO_CORE_DIR=/config/.platformio",
            "-e", f"ESPHOME_DATA_DIR={t.ROOT / data}",
            *build.mounts(),
            "--entrypoint", "esphome", os.environ["ESP_IMAGE"],
            "compile", str(t.ROOT / config),
            *(["--skip-bootloader"] if skip_bootloader else [])]


class Logs:
    """Bounded compiler output. Only encrypted batches leave the runner."""
    def __init__(self, link, hits, interval):
        self.interval = interval
        self.link = link
        self.hits = hits
        self.buffer = bytearray()
        self.count = 0
        self.truncated = False
        self.done = asyncio.Event()

    def write(self, line):
        if len(self.buffer) + len(line) > x.LOG_LIMIT:
            self.truncated = True
        else:
            self.buffer.extend(line)

    async def flush(self):
        if self.buffer or not self.count:
            data = bytes(self.buffer)
            self.buffer.clear()
            name = f"log-{self.count:04d}.enc"
            # A POST may have succeeded despite a lost reply. Never reuse its name.
            self.count += 1
            try:
                await self.link.put(name, x.encode({"hits": self.hits}, data))
            except Problem:
                self.truncated = True

    async def pump(self):
        # Signal compile start and cache hits without waiting a full log interval.
        await self.flush()
        while not self.done.is_set():
            try:
                await asyncio.wait_for(self.done.wait(), self.interval)
            except TimeoutError:
                pass
            await self.flush()
        await self.flush()

    async def compile(self, build, path, data, *, skip_bootloader=False):
        self.write(b"ESPHome compile\n")
        pump = asyncio.create_task(self.pump())
        try:
            return await docker_compile(build, path, self, data,
                                        skip_bootloader=skip_bootloader)
        finally:
            self.done.set()
            await pump


async def docker_compile(build, path, logs, subdir, *, skip_bootloader=False):
    name = "esphome-" + secrets.token_hex(6)
    proc = await asyncio.create_subprocess_exec(
        *compile_args(name, build, path, subdir, skip_bootloader=skip_bootloader),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT, limit=1024*1024)
    try:
        while line := await proc.stdout.readline():
            logs.write(line)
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


async def compile_job(link, cache, meta, blob):
    config, source, data = t.project(meta["path"], meta["data"])
    if keys.file_id(config) != meta["file"]:
        raise Problem("YAML identifier mismatch.")
    skip_bootloader = meta.get("skip_bootloader", False)
    if type(skip_bootloader) is not bool:
        raise Problem("Invalid compile option.")
    async with cache.for_build(meta) as build:
        builds = build.directory / t.ROOT.relative_to("/config")
        await run_blocking(t.extract, blob, builds / source)
        if not (builds / config).is_file():
            raise Problem("Missing configuration.")
        logs = Logs(link, build.hits, build.options.log_interval_seconds)
        rc = await logs.compile(build, str(config), str(data),
                                skip_bootloader=skip_bootloader)
        result = b"" if rc else await run_blocking(t.pack, builds / data, outputs=True)
        header = {"rc": rc, "logs": logs.count, "truncated": logs.truncated}
        await link.put(x.RESULT, x.encode(header, result))
        if rc == 0:
            build.commit()
        return rc


async def run_build(api, release_id, name, bridge_public, run, image, enabled):
    draft = await Draft(api, release_id, name).open()
    pair = x.KeyPair()
    link = pair.connect(bridge_public, draft, run, image, enabled)
    hello = {"run": run, "protocol": x.PROTOCOL, "image": image,
             "cache": enabled, "public": pair.public}
    await draft.put(f"hello-{run}.json", json.dumps(hello).encode())
    async with asyncio.timeout(300):
        while x.PROJECT not in (files := await draft.assets()):
            await asyncio.sleep(x.POLL)
        meta, blob = x.decode(await link.read(files, x.PROJECT))

    options = BuildOptions.from_payload(meta.get("options"))
    with tempfile.TemporaryDirectory() as tmp:
        cache = build_cache.Workspace(Path(tmp), enabled, options)
        success = False
        try:
            async with asyncio.timeout(options.build_timeout_minutes * 60):
                rc = await compile_job(link, cache, meta, blob)
                success = rc == 0
                return rc
        finally:
            # Firmware is already available while the cache is being saved.
            await cache.close(save=success)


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
            path = "testpeer/ci-probe/probe.yaml"
            builds = folder / t.ROOT.relative_to("/config")
            (builds / path).parent.mkdir(parents=True)
            shutil.copyfile("examples/probe.yaml", builds / path)
            cache = build_cache.Cache(root / "cache", base / "archives", key, "probe")
            start = time.monotonic()
            hits = cache.load()
            if stage == "warm" and set(hits) != {"tools", "objects"}:
                raise StartupError("Toolchain or compiler cache is empty. Check the paths.")
            prepared = time.monotonic()
            build = build_cache.Build(folder, cache.root, hits)
            subprocess.run(compile_args("probe-" + stage, build, path), check=True)
            result = t.pack(builds / "testpeer/.esphome", outputs=True)
            restored = base / ("receiver-" + stage)
            t.extract(result, restored, outputs=True)
            if not any(restored.rglob("*.bin")):
                raise StartupError("No ESP32 firmware returned.")
            if not any("idedata" in str(file) for file in restored.rglob("*.json")):
                raise StartupError("Missing ESPHome idedata.")
            end = time.monotonic()
            if stage == "cold":
                cache.save()
            print(f"{stage}: Restore {prepared-start:.1f} s, Compile {end-prepared:.1f} s, "
                  f"Save {time.monotonic()-end:.1f} s", flush=True)
            shutil.rmtree(root)


async def api_test(api, branch, run):
    """Test release permissions and the actual bot identity without a device project."""
    draft = await Draft.create(api, branch)
    try:
        sender, receiver = x.KeyPair(), x.KeyPair()
        tx = sender.connect(receiver.public, draft, run, "probe", False)
        rx = receiver.connect(sender.public, draft, run, "probe", False)
        probe = os.urandom(65536)
        await tx.put(x.RESULT, probe)
        async with asyncio.timeout(90):
            while x.RESULT not in (files := await draft.assets()):
                await asyncio.sleep(x.POLL)
            if await rx.read(files, x.RESULT) != probe:
                raise StartupError("GitHub transfer failed.")
    finally:
        await draft.remove()
    print("Verified draft release creation, encrypted transfer and deletion.")


async def main():
    os.umask(0o077)
    if sys.argv[1:] == ["--benchmark"]:
        return benchmark()
    api = GitHub(os.environ["GITHUB_REPOSITORY"], os.environ.pop("ESP_API_TOKEN"))
    if sys.argv[1:] == ["--api-test"]:
        return await api_test(api, os.environ["GITHUB_REF_NAME"], int(os.environ["GITHUB_RUN_ID"]))
    if os.environ["GITHUB_RUN_ATTEMPT"] != "1":
        raise StartupError("Start a new build in ESPHome.")
    return await run_build(api, positive(int(os.environ["RELEASE_ID"])),
                           os.environ["BUILD_CHANNEL"], os.environ["BRIDGE_PUBLIC"],
                           positive(int(os.environ["GITHUB_RUN_ID"])),
                           os.environ["BASE_ESP_IMAGE"], os.environ["USE_CACHE"] == "true")


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except StartupError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        # Never echo HTTP bodies, signed URLs, project files or compiler output.
        print(f"Error ({type(exc).__name__}). Check the workflow, permissions and bridge.", file=sys.stderr)
        sys.exit(1)
