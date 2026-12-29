"""Job-scoped encrypted files on an unpublished GitHub release."""
import json
import os

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

if __package__:
    from . import transfer
    from .common import Problem
else:
    import transfer
    from common import Problem

PROTOCOL = 5
POLL = 5
LOG_INTERVAL = 12
LOG_LIMIT = 1024 * 1024
FILE_LIMIT = transfer.LIMIT + 16384
PROJECT = "project.enc"
RESULT = "result.enc"


def encode(meta, blob=b""):
    header = json.dumps(meta, separators=(",", ":")).encode()
    if len(header) > 8192 or len(blob) > transfer.LIMIT:
        raise Problem("Ungültige Dateigröße.")
    return header + b"\n" + blob


def decode(data):
    header, sep, blob = data.partition(b"\n")
    if len(header) > 8192 or not sep or len(blob) > transfer.LIMIT:
        raise Problem("Ungültiges Build-Paket.")
    meta = json.loads(header)
    if not isinstance(meta, dict):
        raise Problem("Ungültige Build-Metadaten.")
    return meta, blob


class KeyPair:
    def __init__(self):
        self._private = X25519PrivateKey.generate()
        self.public = self._private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()

    def connect(self, peer, draft, run, image, cache):
        context = encode([PROTOCOL, draft.name, draft.number, run, image, cache])
        shared = self._private.exchange(X25519PublicKey.from_public_bytes(bytes.fromhex(peer)))
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=context).derive(shared)
        return Exchange(draft, AESGCM(key))


class Exchange:
    def __init__(self, draft, cipher):
        self.draft = draft
        self._cipher = cipher

    async def put(self, name, data):
        nonce = os.urandom(12)
        sealed = self._cipher.encrypt(nonce, data, name.encode())
        await self.draft.put(name, nonce + sealed)

    async def read(self, files, name):
        limit = LOG_LIMIT + 128 if name.startswith("log-") else FILE_LIMIT
        data = await self.draft.get(files[name], limit, from_runner=name != PROJECT)
        try:
            return self._cipher.decrypt(data[:12], data[12:], name.encode())
        except Exception as exc:
            raise Problem("Datei beschädigt oder falscher Build-Schlüssel.") from exc
