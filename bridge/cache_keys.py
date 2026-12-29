"""Private per-installation, per-project cache identities. No filenames on GitHub."""
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import tempfile

INSTALL = r"esp-v3-[0-9a-f]{24}-"
FILE = INSTALL + r"[0-9a-f]{64}-"
NAMESPACE = FILE + r"[0-9a-f]{32}"
GROUP_PREFIX = NAMESPACE + r"-[0-9a-f]{64}-(?:objects|tools)-"
ENTRY = GROUP_PREFIX + r"[0-9]+-[0-9]+-[0-9a-f]{16}"


def file_id(path):
    # The validated receiver-relative path includes the sending dashboard,
    # project and YAML path. Never bind a warm cache to the file contents.
    return hashlib.sha256(str(path).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CacheIdentity:
    file: str
    namespace: str
    key: bytes = field(repr=False)

    @classmethod
    def from_request(cls, msg, enabled):
        digest = msg["file"]
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Invalid YAML identifier")
        if not enabled:
            return cls(digest, digest, b"")
        namespace = msg["namespace"]
        if (not re.fullmatch(NAMESPACE, namespace)
                or namespace.split("-")[-2] != digest
                or not re.fullmatch("[0-9a-f]{64}", msg["cache_key"])):
            raise ValueError("Invalid cache identity")
        return cls(digest, namespace, bytes.fromhex(msg["cache_key"]))

    def prefix(self, scope, kind):
        prefix = f"{self.namespace}-{scope}-{kind}-"
        if not re.fullmatch(GROUP_PREFIX, prefix):
            raise ValueError("Invalid cache group")
        return prefix


class Registry:
    def __init__(self, path, secret):
        self.path = Path(path)
        self.master = bytes.fromhex(secret)
        self.prefix = "esp-v3-" + self.derive("installation")[:24] + "-"
        self.generations = json.loads(self.path.read_text()) if self.path.exists() else {}
        if not isinstance(self.generations, dict) or not all(
                (k == "*" or re.fullmatch("[0-9a-f]{64}", k))
                and isinstance(v, str) and re.fullmatch("[0-9a-f]{32}", v)
                for k, v in self.generations.items()):
            raise ValueError("Invalid cache registry")

    def derive(self, label):
        return hmac.digest(self.master, label.encode("ascii"), "sha256").hex()

    def select(self, path):
        digest = file_id(path)
        gen = self.generations.get(digest, self.generations.get("*", "0" * 32))
        scope = self.prefix + digest + "-" + gen
        return {"namespace": scope, "cache_key": self.derive("archive/" + scope)}

    def rotate(self, path):
        return self.rotate_digest(None if path is None else file_id(path))

    def rotate_digest(self, digest):
        # Commit before the first remote deletion. Even a failed deletion or a
        # late upload cannot restore an older generation after this point.
        if digest is None:
            self.generations = {"*": secrets.token_hex(16)}
            prefix = self.prefix
        else:
            if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
                raise ValueError("Invalid cache digest")
            self.generations[digest] = secrets.token_hex(16)
            prefix = self.prefix + digest + "-"
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as tmp:
            try:
                tmp.write(json.dumps(self.generations, sort_keys=True).encode())
                tmp.flush()
                os.fsync(tmp.fileno())
                tmp.close()
                os.replace(tmp.name, self.path)
                fd = os.open(self.path.parent, os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        return prefix
