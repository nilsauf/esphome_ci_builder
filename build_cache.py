"""Private, authenticated cache archives. Only the dedicated /cache mount is eligible."""
import hashlib
import re
from bridge import cache_keys as keys
import os
import secrets
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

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
    "CCACHE_MAXSIZE": "512M",
}


def mount(root):
    args = ["--mount", f"type=bind,src={root},dst=/cache"]
    for name, value in ENV.items():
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
                    raise ValueError("Cache-Archiv unvollständig")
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
        raise ValueError("Unerwarteter Archivtyp")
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
    def __init__(self, root, archives, key, scope):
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
        for kind in GROUPS:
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
                    print("Cache nicht lesbar. Starte mit leerem Cache.", flush=True)
                    break
        for kind in GROUPS:
            self.before[kind] = fingerprint(self.root, kind)
        print("Wiederhergestellt: " + (", ".join(hits) or "kein Cache"), flush=True)
        return hits

    def save(self):
        self.archives.mkdir(mode=0o700, exist_ok=True)
        updated = []
        for kind in GROUPS:
            try:
                now = fingerprint(self.root, kind)
                if now and now != self.before.get(kind):
                    dest = self.archives / (kind + ".enc")
                    seal(self.root, kind, self.key, self.context(kind), dest)
                    updated.append(kind)
                    print(f"{kind}: {dest.stat().st_size // 1048576} MiB verschlüsselt.", flush=True)
            except Exception:
                print(f"{kind}: Cache-Sicherung übersprungen.", flush=True)
        return updated


def action(mode, prefix, archive):
    """Invoke the pinned restore/save entrypoint within the JS action."""
    node = os.environ["ESP_ACTION_NODE"]
    run = int(os.environ["GITHUB_RUN_ID"])
    attempt = int(os.environ["GITHUB_RUN_ATTEMPT"])
    # GitHub keys are immutable. A -> B -> A in one run needs two A keys.
    key = f"{prefix}{run}-{attempt}-{secrets.token_hex(8)}"
    proc = subprocess.run([node, ".github/actions/remote/cache.cjs", mode, str(archive),
                           key, prefix], timeout=480, check=False)
    if proc.returncode:
        raise RuntimeError("Cache action failed")


class Workspace:
    """One mounted cache at a time. Never reuse build files across YAMLs."""
    def __init__(self, base, enabled):
        self.root = base / "cache"
        self.archives = Path(os.environ["RUNNER_TEMP"]) / "esp-encrypted"
        self.enabled = enabled
        self.active = None
        self.archive = None
        self.dirty = False
        self.scope = os.environ["CACHE_SCOPE"]
        self.hits = []

    def transfer(self, mode, kind):
        prefix = f"{self.active}-{self.scope}-{kind}-"
        try:
            action(mode, prefix, self.archives / (kind + ".enc"))
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            if mode == "restore":
                (self.archives / (kind + ".enc")).unlink(missing_ok=True)
            print(f"{kind}: GitHub-Cache {mode} übersprungen.", flush=True)

    def close(self, save=True):
        if save and self.dirty and self.archive:
            for kind in self.archive.save():
                self.transfer("save", kind)
        for folder in (self.root, self.archives):
            if folder.exists():
                shutil.rmtree(folder)
        self.active = self.archive = None
        self.dirty = False
        self.hits = []

    def clear(self, prefix):
        if not (re.fullmatch(keys.INSTALL, prefix) or re.fullmatch(keys.FILE, prefix)):
            raise ValueError("Invalid cache prefix")
        if self.active and (self.active.startswith(prefix) or not self.enabled):
            self.close(save=False)

    def select(self, msg):
        digest = msg["file"]
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Invalid YAML identifier")
        if self.enabled:
            namespace = msg["namespace"]
            if (not re.fullmatch(keys.NAMESPACE, namespace)
                    or namespace.split("-")[-2] != digest
                    or not re.fullmatch("[0-9a-f]{64}", msg["cache_key"])):
                raise ValueError("Invalid cache identity")
            if self.active == namespace:
                return self.hits
        else:
            namespace = digest
        self.close(save=True)
        if self.enabled:
            self.active = namespace
            self.archives.mkdir(mode=0o700)
            try:
                for kind in GROUPS:
                    self.transfer("restore", kind)
                self.archive = Cache(self.root, self.archives, bytes.fromhex(msg["cache_key"]),
                                     namespace + "/" + self.scope)
                self.hits = self.archive.load()
            except Exception:
                self.close(save=False)
                raise
            return self.hits
        self.root.mkdir(mode=0o700)
        self.active = namespace
        return None
