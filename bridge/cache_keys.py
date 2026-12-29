"""Private per-installation, per-project cache identities. No filenames on GitHub."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import tempfile

PROTOCOL = 4
INSTALL = r"esp-v3-[0-9a-f]{24}-"
FILE = INSTALL + r"[0-9a-f]{64}-"
NAMESPACE = FILE + r"[0-9a-f]{32}"
ENTRY = NAMESPACE + r"-[0-9a-f]{64}-(?:objects|tools)-[0-9]+-[0-9]+-[0-9a-f]{16}"


def file_id(path):
    # The validated receiver-relative path includes the sending dashboard,
    # project and YAML path. Never bind a warm cache to the file contents.
    return hashlib.sha256(str(path).encode("utf-8")).hexdigest()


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
        # Commit before the first network call. Even a failed deletion or a
        # late upload cannot restore an older generation after this point.
        if path is None:
            self.generations = {"*": secrets.token_hex(16)}
            prefix = self.prefix
        else:
            digest = file_id(path)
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
