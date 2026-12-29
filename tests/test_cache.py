import os
import tempfile
import unittest
from pathlib import Path
from build_cache import Cache


class CacheTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.archives = self.base / "encrypted"
        self.key = os.urandom(32)
        self.first = self.create("first")
        self.assertEqual(self.first.load(), [])
        for name in ("idf/frameworks/sdk", "pio-packages/gcc", "arduino8266/env",
                     "idf/ccache/a/b/object", "platformio-ccache/r/o"):
            f = self.first.root / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"fixture" * 1000)
        for name in ("secrets.yaml", "identity.json", ".esphome/build/firmware.bin"):
            f = self.first.root / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"excluded")
        self.assertEqual(self.first.save(), ["tools", "objects"])

    def create(self, name, key=None, scope="linux-test"):
        return Cache(self.base / name, self.archives, key or self.key, scope)

    def test_roundtrip(self):
        for f in self.archives.iterdir():
            self.assertEqual(f.suffix, ".enc")
            self.assertNotIn(b"fixture", f.read_bytes())
        again = self.create("second")
        self.assertEqual(again.load(), ["tools", "objects"])
        self.assertEqual((again.root / "idf/ccache/a/b/object").read_bytes(), b"fixture"*1000)
        self.assertTrue((again.root / "pio-packages/gcc").exists())
        self.assertFalse((again.root / "identity.json").exists())
        self.assertFalse((again.root / "secrets.yaml").exists())
        self.assertFalse((again.root / ".esphome").exists())
        self.assertEqual(again.save(), [])
        (again.root / "idf/ccache/a/b/object2").write_bytes(b"other")
        self.assertEqual(again.save(), ["objects"])

    def test_selected_group_alone_is_restored_and_saved(self):
        for kind, selected, skipped in (("tools", "idf/frameworks/sdk", "idf/ccache/a/b/object"),
                                        ("objects", "idf/ccache/a/b/object", "idf/frameworks/sdk")):
            with self.subTest(kind=kind):
                cache = Cache(self.base / kind, self.archives, self.key, "linux-test", (kind,))
                self.assertEqual(cache.load(), [kind])
                self.assertTrue((cache.root / selected).is_file())
                self.assertFalse((cache.root / skipped).exists())
                for rel in (selected, skipped):
                    (cache.root / rel).parent.mkdir(parents=True, exist_ok=True)
                    (cache.root / rel).write_bytes(b"changed")
                self.assertEqual(cache.save(), [kind])

    def test_separate(self):
        (self.archives/"objects.enc").unlink()
        again = self.create("second")
        self.assertEqual(again.load(), ["tools"])
        self.assertFalse((again.root/"idf/ccache").exists())

    def test_wrong_key_or_image(self):
        for other in (self.create("wrong", os.urandom(32)), self.create("new",scope="changed")):
            self.assertEqual(other.load(), [])
            self.assertEqual(list(other.root.iterdir()), [])

    def test_invalid_archive_cold_fallback(self):
        f = self.archives / "objects.enc"
        f.write_bytes(f.read_bytes()[:-1])
        again = self.create("damaged")
        self.assertEqual(again.load(), [])
        self.assertEqual(list(again.root.iterdir()), [])
