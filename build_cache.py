"""Private, authenticated cache archives. Only the dedicated /cache mount is eligible."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import hashlib
import re
import os
import secrets
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

from bridge import cache_keys as keys
from bridge.common import run_blocking
from bridge.settings import BuildOptions

TOOLS = ("idf", "arduino8266", "sdk-nrf", "host", "pio-packages", "pio-platforms")
OBJECTS = ("ccache", "platformio-ccache", "idf/ccache", "arduino8266/ccache",
           "sdk-nrf/ccache", "host/ccache")
GROUPS = {"tools": TOOLS, "objects": OBJECTS}
ENV = {
    "ESPHOME_ESP_IDF_PREFIX": "/cache/idf",
    "ESPHOME_ARDUINO8266_PREFIX": "/cache/arduino8266",
    "ESPHOME_SDK_NRF_PREFIX": "/cache/sdk-nrf",
    "ESPHOME_HOST_PREFIX": "/cache/host",
    "PLATFORMIO_PACKAGES_DIR": "/cache/pio-packages",
    "PLATFORMIO_PLATFORMS_DIR": "/cache/pio-platforms",
    "ESPHOME_PLATFORMIO_CCACHE_DIR": "/cache/platformio-ccache",
    "ESPHOME_CCACHE_ENABLE": "1",
    "CCACHE_DIR": "/cache/ccache",
}


def mount(root, options):
    args = ["--mount", f"type=bind,src={root},dst=/cache"]
    env = dict(ENV, CCACHE_MAXSIZE=f"{options.ccache_size_mb}M")
    if options.compile_process_limit:
        env["ESPHOME_DEFAULT_COMPILE_PROCESS_LIMIT"] = str(options.compile_process_limit)
    for name, value in env.items():
        args.extend(("-e", f"{name}={value}"))
    return args


def members(root, kind):
    for name in GROUPS[kind]:
        path = root / name
        if path.is_dir() and path.resolve() == path:
            yield name


def fingerprint(root, kind):
    """Skip saves for metadata-only ccache hits. Don't read multi-GB tool binaries."""
    listing = hashlib.sha256()
    count = 0
    for name in members(root, kind):
        for parent, dirs, files in os.walk(root / name):
            rel = Path(parent).relative_to(root)
            dirs[:] = sorted(d for d in dirs if str(rel / d) not in OBJECTS
                             and d != "__pycache__")
            for file in sorted(files):
                if file in ("stats", "CACHEDIR.TAG") or file.endswith((".lock", ".log")):
                    continue
                path = Path(parent) / file
                info = path.lstat()
                if stat.S_ISREG(info.st_mode):
                    timestamp = int(info.st_mtime) if kind == "tools" else 0
                    listing.update(os.fsencode(str(rel / file)) + b"\0")
                    listing.update(f"{info.st_size}-{timestamp}\n".encode())
                    count += 1
    return listing.digest() if count else None


def seal(root, kind, key, context, dest):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    nonce = secrets.token_bytes(12)
    enc = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    enc.authenticate_additional_data(context)
    args = ["tar", "--use-compress-program=zstd -1 -T2", "-cf", "-", "-C", str(root),
            "--exclude=__pycache__"]
    if kind == "tools":
        args += ["--anchored"] + ["--exclude=" + name for name in OBJECTS]
    args.extend(members(root, kind))
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(nonce)
            out.write(bytes(16))
            with subprocess.Popen(args, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as proc:
                try:
                    while data := proc.stdout.read(1024 * 1024):
                        out.write(enc.update(data))
                finally:
                    proc.stdout.close()
                if proc.wait():
                    raise ValueError("Incomplete cache archive")
            out.write(enc.finalize())
            out.seek(12)
            out.write(enc.tag)
            out.flush()
            tmp.replace(dest)
        finally:
            tmp.unlink(missing_ok=True)


def unseal(src, root, key, context):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    if not stat.S_ISREG(src.lstat().st_mode):
        raise ValueError("Unexpected archive type")
    with src.open("rb") as stream, tempfile.TemporaryFile(dir=root.parent) as tmp:
        dec = Cipher(algorithms.AES(key), modes.GCM(stream.read(12), stream.read(16))).decryptor()
        dec.authenticate_additional_data(context)
        while chunk := stream.read(1024 * 1024):
            tmp.write(dec.update(chunk))
        # Never pass unauthenticated bytes to an archiver.
        tmp.write(dec.finalize())
        tmp.seek(0)
        subprocess.run(["tar", "--zstd", "--no-same-owner", "-xf", "-", "-C", str(root)],
                       stdin=tmp, stderr=subprocess.DEVNULL, check=True)


class Cache:
    def __init__(self, root, archives, key, scope, groups=tuple(GROUPS)):
        self.groups = groups
        self.root = root.resolve()
        self.archives = archives
        self.key = key
        self.scope = scope
        self.before = {}

    def context(self, kind):
        return f"esp-v3/{self.scope}/{kind}".encode()

    def load(self):
        self.root.mkdir(mode=0o700)
        hits = []
        for kind in self.groups:
            source = self.archives / (kind + ".enc")
            if source.exists():
                try:
                    unseal(source, self.root, self.key, self.context(kind))
                    hits.append(kind)
                except Exception:
                    # No contents from a failed extraction are allowed into a build.
                    shutil.rmtree(self.root)
                    self.root.mkdir(mode=0o700)
                    hits.clear()
                    print("Cannot read the cache. Starting with an empty cache.", flush=True)
                    break
        for kind in self.groups:
            self.before[kind] = fingerprint(self.root, kind)
        print("Restored: " + (", ".join(hits) or "no cache"), flush=True)
        return hits

    def save(self):
        self.archives.mkdir(mode=0o700, exist_ok=True)
        updated = []
        for kind in self.groups:
            try:
                now = fingerprint(self.root, kind)
                if now and now != self.before.get(kind):
                    dest = self.archives / (kind + ".enc")
                    seal(self.root, kind, self.key, self.context(kind), dest)
                    updated.append(kind)
                    print(f"{kind}: {dest.stat().st_size // 1048576} MiB encrypted.", flush=True)
            except Exception:
                print(f"{kind}: Skipped cache save.", flush=True)
        return updated


def action(mode, prefix, archive):
    """Invoke the pinned restore/save entrypoint within the JS action."""
    node = os.environ["ESP_ACTION_NODE"]
    run = int(os.environ["GITHUB_RUN_ID"])
    attempt = int(os.environ["GITHUB_RUN_ATTEMPT"])
    # GitHub keys are immutable. Give each saved archive a fresh suffix.
    key = f"{prefix}{run}-{attempt}-{secrets.token_hex(8)}"
    script = Path(__file__).resolve().parent / ".github/actions/remote/cache.cjs"
    proc = subprocess.run([node, script, mode, str(archive), key, prefix],
                          timeout=480, check=False)
    if proc.returncode:
        raise RuntimeError("Cache action failed")


@dataclass
class Build:
    directory: Path
    cache_dir: Path
    hits: list[str] | None
    options: BuildOptions = BuildOptions()
    _committed: bool = field(default=False, init=False)

    def mounts(self):
        return ["--mount", f"type=bind,src={self.directory},dst=/config",
                *mount(self.cache_dir, self.options)]

    def commit(self):
        """Only effective if the entire context also exits normally."""
        self._committed = True


class Workspace:
    """Exclusive writable cache. Only successful builds survive the context."""

    def __init__(self, base, enabled, options=BuildOptions()):
        self._options = options
        self.groups = tuple(GROUPS) if options.cache_mode == "all" else (options.cache_mode,)
        self._base = base
        self._root = base / "cache"
        self._archives = Path(os.environ["RUNNER_TEMP"]) / "esp-encrypted"
        self._scope = os.environ["CACHE_SCOPE"]
        self._enabled = enabled
        self._lock = asyncio.Lock()
        self._active = self._archive = None

    @asynccontextmanager
    async def for_build(self, request):
        identity = keys.CacheIdentity.from_request(request, self._enabled)
        async with self._lock:
            success = False
            try:
                hits = await run_blocking(self._select, identity)
                with tempfile.TemporaryDirectory(dir=self._base) as tmp:
                    build = Build(Path(tmp), self._root, hits, self._options)
                    yield build
                success = build._committed
            finally:
                # The writable tree may include changes to previously warm
                # files. On any failure restore from GitHub on the next use.
                if not success or not self._enabled:
                    await run_blocking(self._close, False)

    async def clear(self, prefix):
        if not (re.fullmatch(keys.INSTALL, prefix) or re.fullmatch(keys.FILE, prefix)):
            raise ValueError("Invalid cache prefix")
        async with self._lock:
            if self._active and self._active.namespace.startswith(prefix):
                await run_blocking(self._close, False)

    async def close(self, save=True):
        async with self._lock:
            await run_blocking(self._close, save)

    def _transfer(self, mode, kind):
        prefix = self._active.prefix(self._scope, kind)
        archive = self._archives / (kind + ".enc")
        try:
            action(mode, prefix, archive)
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            if mode == "restore":
                archive.unlink(missing_ok=True)
            print(f"{kind}: Skipped GitHub cache {mode}.", flush=True)

    def _close(self, save):
        try:
            if save and self._archive:
                for kind in self._archive.save():
                    self._transfer("save", kind)
        finally:
            self._active = self._archive = None
            for folder in (self._root, self._archives):
                if folder.exists():
                    shutil.rmtree(folder)

    def _select(self, identity):
        if not self._enabled:
            self._root.mkdir(mode=0o700)
            return None
        if self._active == identity:
            return [kind for kind in self.groups if any(members(self._root, kind))]
        self._close(True)
        self._active = identity
        self._archives.mkdir(mode=0o700)
        for kind in self.groups:
            self._transfer("restore", kind)
        self._archive = Cache(self._root, self._archives, identity.key,
                              identity.namespace + "/" + self._scope, self.groups)
        return self._archive.load()
