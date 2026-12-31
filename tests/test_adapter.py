from pathlib import Path
import os
import sys
from tempfile import TemporaryDirectory
import unittest
import io
import zipfile

from bridge import remote, app, receiver, transfer as t, compiler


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

    def test_compile_errors_report_safe_phase(self):
        from unittest.mock import patch
        from contextlib import redirect_stdout
        output = io.StringIO()
        config = t.ROOT / "peer/device/lamp.yaml"
        with patch.object(t, "project", side_effect=ValueError("private path")), \
             redirect_stdout(output):
            result = compiler.main(["--compile", str(config)])
        self.assertEqual(result, 1)
        self.assertIn("while validating the project path (ValueError)", output.getvalue())
        self.assertNotIn("private path", output.getvalue())

    def test_project_packaging_errors_report_safe_cause(self):
        from unittest.mock import AsyncMock, patch
        from contextlib import redirect_stdout
        config = t.ROOT / "peer/device/lamp.yaml"
        project = Path("peer/device/lamp.yaml"), Path("peer/device"), Path("peer/.esphome")
        cases = (
            ("Link in project", "symbolic link or has multiple hard links"),
            ("Unsafe path", "unsupported character or traversal component"),
            ("Invalid path", "empty, invalid, or exceeds the supported length"),
            ("private internal detail", "invalid or unsupported file entry"),
        )
        for error, detail in cases:
            with self.subTest(error=error):
                output = io.StringIO()
                with patch.object(t, "project", return_value=project), \
                     patch.object(compiler.c, "run_blocking",
                                  AsyncMock(side_effect=ValueError(error))), \
                     redirect_stdout(output):
                    result = compiler.main(["--compile", str(config)])
                self.assertEqual(result, 1)
                self.assertIn(detail, output.getvalue())
                self.assertNotIn(error, output.getvalue())

    def test_firmware_validation_errors_report_safe_phase(self):
        from unittest.mock import AsyncMock, MagicMock, patch
        from contextlib import redirect_stdout
        output = io.StringIO()
        config = t.ROOT / "peer/device/lamp.yaml"
        path, source, data = Path("peer/device/lamp.yaml"), Path("peer/device"), Path("peer/.esphome")
        reader, writer = MagicMock(), MagicMock()
        writer.drain = AsyncMock()
        writer.wait_closed = AsyncMock()

        async def run_blocking(fn, *args, **kwargs):
            if fn is t.pack:
                return b"project"
            return fn(*args, **kwargs)

        with patch.object(t, "project", return_value=(path, source, data)), \
             patch.object(compiler.c, "run_blocking", side_effect=run_blocking), \
             patch("asyncio.open_unix_connection", AsyncMock(return_value=(reader, writer))), \
             patch.object(compiler.c, "send", AsyncMock()), \
             patch.object(compiler.c, "receive", AsyncMock(side_effect=[
                 {"event": "send"}, {"event": "result", "rc": 0, "size": 8}])), \
             patch.object(t, "read_blob", AsyncMock(return_value=b"firmware")), \
             patch.object(t.FirmwareStore, "publish", side_effect=ValueError("private path")), \
             redirect_stdout(output):
            result = compiler.main(["--compile", str(config)])
        self.assertEqual(result, 1)
        self.assertIn("while validating and installing firmware (ValueError)", output.getvalue())
        self.assertNotIn("private path", output.getvalue())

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

    def test_pack_accepts_pre_1980_file_timestamps(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "config"
            source.mkdir()
            file = source / "device.yaml"
            file.write_text("esphome:\n  name: probe\n")
            os.utime(file, (0, 0))
            payload = t.pack(source)
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                self.assertEqual(archive.getinfo("device.yaml").date_time[0], 1980)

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
        self.assertEqual(Path("bridge/Dockerfile").read_text().splitlines()[0], "FROM " + remote.IMAGE)
        for guide in ("README.md", "bridge/DOCS.md"):
            self.assertIn(f"`{remote.IMAGE}`", Path(guide).read_text())
        self.assertFalse(app.Bridge({}).listen_lan)
        self.assertTrue(app.Bridge({"listen_lan":True}).listen_lan)
        self.assertEqual(t.ROOT,app.RECEIVER/".esphome/.remote_builds")


class CommandScope(unittest.TestCase):
    def test_unrelated_interpreters_commands_and_option_values(self):
        for argv in (["python3", "helper.py", "clean-all"],
                     ["python-helper", "-m", "esphome", "clean-all"],
                     ["python3", "-m", "other", "esphome", "clean-all"],
                     ["python3", "-c", "esphome", "compile", "lamp.yaml"],
                     ["other", "esphome", "clean-all"],
                     ["esphome", "logs", "--device", "clean-all"],
                     ["esphome", "--substitution", "action", "clean-all", "logs", "a.yaml"],
                     ["esphome", "--unknown", "compile", "lamp.yaml"],
                     ["esphome", "clean-all", "--help"],
                     ["esphome", "clean-all", "--unknown", "lamp.yaml"],
                     ["esphome", "clean-all", "otherdir"],
                     ["esphome", "clean-all", "lamp.yaml", "otherdir"],
                     ["esphome", "clean"]):
            with self.subTest(argv=argv):
                self.assertIs(receiver.redirect(argv), argv)

    def test_real_verb_after_options(self):
        args = ["/env/bin/python3.13", "-u", "-m", "esphome.__main__",
                "-s", "key", "clean-all", "--dashboard", "compile", "lamp.yaml"]
        self.assertEqual(receiver.redirect(args)[2:], ["--compile", "lamp.yaml"])
        args = ["esphome", "--dashboard", "compile", "lamp.yaml", "--skip-bootloader"]
        self.assertEqual(receiver.redirect(args)[2:],
                         ["--compile", "lamp.yaml", "--skip-bootloader"])
        for args in (["compile", "--only-generate", "a.yaml"],
                     ["compile", "a.yaml", "--unexpected"],
                     ["compile", "a.yaml", "b.yaml"], ["analyze-memory", "a.yaml"]):
            self.assertEqual(receiver.redirect(["esphome", *args])[2:], ["--unsupported"])


class FirmwarePublication(unittest.TestCase):
    def test_rollback_before_and_after_each_move(self):
        from unittest.mock import patch
        files = ("storage/node.json", "idedata/node.json", "storage/new.json",
                 "build/node/firmware.bin")
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data = root / "data"
            for area in (root / "incoming", data):
                for name in files:
                    if area == data and name == "storage/new.json":
                        continue
                    dest = area / name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_text(area.name)
            other = data / "build/other/firmware.bin"
            other.parent.mkdir()
            other.write_text("unchanged")
            payload = t.pack(root / "incoming", outputs=True)
            replace = t.os.replace
            store = t.FirmwareStore(data)

            def state():
                return {p.relative_to(data): p.read_bytes() for p in data.rglob("*") if p.is_file()}

            before = state()
            # Three previous entries, four new entries including new.json.
            for index in range(7):
                for after in (False, True):
                    with self.subTest(index=index, after=after):
                        moves = []
                        def fail(src, dst):
                            direct = lambda p: Path(p).relative_to(data).parts[0] in (
                                "storage", "idedata", "build")
                            if direct(src) or direct(dst):
                                moves.append((src, dst))
                                if len(moves) == index + 1:
                                    if after:
                                        replace(src, dst)
                                    raise OSError("injected move failure")
                            replace(src, dst)
                        with patch.object(t.os, "replace", fail), self.assertRaises(OSError):
                            store.publish(payload)
                        self.assertEqual(state(), before)
            store.publish(payload)
            self.assertEqual(other.read_text(), "unchanged")
            for name in files:
                self.assertEqual((data / name).read_text(), "incoming")

    def test_interrupted_publication_recovers_before_next_attempt(self):
        import subprocess
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data = root / "data"
            for area in (data, root / "incoming"):
                for name in ("build/node/firmware.bin", "idedata/node.json"):
                    dest = area / name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_text(area.name)
            script = """
import os, sys
from pathlib import Path
from bridge import transfer as t
root = Path(sys.argv[1])
replace = os.replace
def interrupt(src, dst):
    if Path(dst) == root / "data/build/node":
        os._exit(73)
    replace(src, dst)
os.replace = interrupt
t.FirmwareStore(root / "data").publish(t.pack(root / "incoming", outputs=True))
"""
            result = subprocess.run([sys.executable, "-B", "-c", script, str(root)])
            self.assertEqual(result.returncode, 73)
            self.assertFalse((data / "build/node").exists())
            self.assertEqual((data / "idedata/node.json").read_text(), "incoming")
            # Deliberately reject the next payload to inspect recovery in isolation.
            with self.assertRaises(ValueError):
                t.FirmwareStore(data).publish(b"")
            self.assertEqual((data / "build/node/firmware.bin").read_text(), "data")
            self.assertEqual((data / "idedata/node.json").read_text(), "data")
            self.assertFalse(list(data.glob(".esp-publish-*")))


class AdapterIntegration(unittest.TestCase):
    def test_intercepted_command_reaches_compiler_once(self):
        from unittest.mock import AsyncMock, patch
        from bridge import compiler
        path = t.ROOT / "peer/device/lamp.yaml"
        for entry in (["esphome"], [sys.executable, "-m", "esphome"],
                      ["/env/bin/python3", "/env/bin/esphome"]):
            with self.subTest(entry=entry), patch.object(
                    compiler, "compile_remote", AsyncMock(return_value=0)) as build:
                argv = receiver.redirect([*entry, "--dashboard", "compile", str(path)])
                self.assertEqual(compiler.main(argv[2:]), 0)
                build.assert_awaited_once()
                self.assertEqual(build.await_args.args[0], path)
        with patch.object(compiler, "compile_remote", AsyncMock(return_value=0)) as build:
            argv = receiver.redirect(["esphome", "--dashboard", "compile", str(path),
                                      "--skip-bootloader"])
            self.assertEqual(compiler.main(argv[2:]), 0)
            build.assert_awaited_once()
            self.assertTrue(build.await_args.kwargs["skip_bootloader"])
