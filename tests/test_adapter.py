from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
import io
import zipfile

from bridge import app, receiver, transfer as t


class Adapter(unittest.TestCase):
    def test_commands(self):
        for command in [["esphome"], [sys.executable, "-m", "esphome"],
                        ["/bin/python3", "/env/bin/esphome"]]:
            args = receiver.redirect([*command, "--dashboard", "compile", "lamp.yaml"])
            self.assertEqual(args[:2], [sys.executable,receiver.ADAPTER])
            self.assertIs(receiver.redirect(args),args)
            for verb in ("clean", "clean-all"):
                original = [*command, "--dashboard", verb, "lamp.yaml"]
                forwarded = receiver.redirect(original)
                self.assertEqual(forwarded, [sys.executable, receiver.ADAPTER, "--mirror-clean", *original])
                self.assertIs(receiver.redirect(forwarded), forwarded)
            for verb in ["config", "upload", "version", "logs", "bundle"]:
                original = [*command, verb, "lamp.yaml"]
                self.assertIs(receiver.redirect(original),original)
        args = receiver.redirect(["/config/.remote_builds/venvs/other/bin/esphome",
                                  "compile", "test.yaml"])
        self.assertEqual(args[-1], "--version-mismatch")

    def test_project_scope(self):
        for name in ("/data/options.yaml","../leak/test.yaml","peer/../device.yaml",
                     "a//b/test.yaml","venvs/peer/dev.yaml","illegal.txt","x/y/../../d.yaml"):
            self.assertRaises(ValueError, t.project,name)
        for invalid in ("other/.esphome","../","/data","peer/wrong"):
            self.assertRaises(ValueError, t.project,"peer/dev/device.yaml",invalid)

    def test_paths_and_symlinks(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "config"
            src.mkdir()
            (src / "dev.yaml").write_text("example")
            (src / "secret").symlink_to(root / "elsewhere")
            self.assertRaises(ValueError,t.pack,src)
            for name in ["../bad", "/tmp/oops", "ok/../../../bad", "raw\\bad", ".esphome/bad"]:
                data = io.BytesIO()
                with zipfile.ZipFile(data, "w") as archive:
                    archive.writestr(name, "invalid")
                self.assertRaises(ValueError,t.extract,data.getvalue(),root/"out")

    def test_result_replaces_only_current_build(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            new = root/"new/build/dev"
            new.mkdir(parents=True)
            (new/"firmware.bin").write_bytes(b"test")
            (new/"idedata.json").write_text("{}")
            old = root/"old/build/dev"
            old.mkdir(parents=True)
            (old/"stale.bin").write_bytes(b"stale")
            sibling = root/"old/build/other"
            sibling.mkdir()
            t.extract(t.pack(root/"new",outputs=True),root/"old",outputs=True)
            self.assertTrue(sibling.exists())
            self.assertFalse((old/"stale.bin").exists())
            self.assertEqual((old/"firmware.bin").read_bytes(),b"test")
            (new/"idedata.json").unlink()
            self.assertRaises(ValueError,t.extract,t.pack(root/"new",outputs=True),root/"old",outputs=True)
            self.assertEqual((old/"firmware.bin").read_bytes(),b"test")

    def test_image_consistent(self):
        self.assertIn("FROM " + app.IMAGE,Path("bridge/Dockerfile").read_text())
        self.assertIn("ESP_IMAGE: " + app.IMAGE,Path(".github/workflows/esphome-remote.yml").read_text())
        self.assertTrue(app.Bridge({}).listen_lan)
        self.assertFalse(app.Bridge({"listen_lan":False}).listen_lan)
        self.assertEqual(t.ROOT,app.RECEIVER/".esphome/.remote_builds")
