"""Offline tests. No real accounts, secrets, hardware or containers needed."""
import asyncio
import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import build_cache
import runner
from bridge import app, common as c, github_api as gh, exchange as x

RID = 13579


def fixture():
    files = (b"a"*32, b'{"_remote_build":{"dashboard_id":"example"}}',
             json.dumps({"peers": [{"pin_sha256": "a"*64}]}).encode())
    return {k: base64.b64encode(v).decode() for k, v in zip(c.NAMES, files)}


class State(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            c.restore(fixture(), root)
            self.assertEqual(c.snapshot(root), fixture())
            for f in root.iterdir():
                self.assertEqual(f.stat().st_mode & 0o777, 0o600)
            f = root / "identity.json"
            c.save_new(fixture(), f)
            self.assertEqual(json.loads(f.read_text()), fixture())
            self.assertRaises(FileExistsError, c.save_new, fixture(), f)
            self.assertEqual(f.stat().st_mode & 0o777, 0o600)

    def test_invalid_states(self):
        for state in [{}, dict(fixture(), **{"../other": "x"}),
                      {**fixture(), c.NAMES[0]: "YQ=="},
                      {**fixture(), c.NAMES[1]: "e30="},
                      {**fixture(), c.NAMES[2]: "e30="}]:
            self.assertRaises(ValueError, c.unpack, state)

    def test_cannot_read_other_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            c.restore(fixture(), p)
            (p / "secret").write_text("do not transmit")
            self.assertEqual(c.snapshot(p), fixture())
            (p / c.NAMES[1]).unlink()
            (p / c.NAMES[1]).symlink_to(p / "secret")
            self.assertRaises(OSError, c.snapshot, p)

    def test_download_redirect_is_restricted(self):
        for url in ("http://release-assets.githubusercontent.com/file",
                    "https://githubusercontent.com.other.org/file",
                    "https://evil@release-assets.githubusercontent.com/file",
                    "https://api.github.com/repos/a/b", "file:///tmp/cache"):
            self.assertRaises(c.Problem, gh.signed_url, url)
        url = "https://release-assets.githubusercontent.com/files/a?signature=example"
        self.assertEqual(gh.signed_url(url), url)

    def test_draft_must_match_private_job(self):
        api = gh.GitHub("test/esp", "token")
        name = "esp-build-" + "0"*32
        draft = gh.Draft(api, 42, name)
        row = dict(id=42, name=name, draft=True,
                   upload_url="https://uploads.github.com/repos/test/esp/releases/42/assets{?name,label}")
        self.assertIs(draft.verify(row), draft)
        for override in (dict(id=41), dict(name="foreign"), dict(draft=False),
                         dict(upload_url="https://uploads.github.com.evil.example/repos/test/esp")):
            self.assertRaises(c.Problem, draft.verify, {**row, **override})

    @patch.dict(os.environ, {"ESP_IMAGE": "test"})
    def test_container_isolation(self):
        build = build_cache.Build(Path("/tmp/example"), Path("/tmp/toolchain"), [])
        args = runner.compile_args("example", build, "peer/dev/dev.yaml")
        self.assertIn("type=bind,src=/tmp/toolchain,dst=/cache", args)
        self.assertNotIn("-p", args)
        self.assertIn("CCACHE_MAXSIZE=512M", args)
        self.assertNotIn("ESPHOME_DEFAULT_COMPILE_PROCESS_LIMIT", " ".join(args))
        self.assertEqual(args[-2],"compile")
        self.assertTrue(args[-1].endswith("/.remote_builds/peer/dev/dev.yaml"))
        self.assertNotIn("--skip-bootloader", args)
        args = runner.compile_args("example", build, "peer/dev/dev.yaml",
                                   skip_bootloader=True)
        self.assertEqual(args[-3], "compile")
        self.assertTrue(args[-2].endswith("/.remote_builds/peer/dev/dev.yaml"))
        self.assertEqual(args[-1], "--skip-bootloader")
        self.assertIn("ESPHOME_DATA_DIR=/config/esp-bridge/.esphome/.remote_builds/peer/.esphome", args)
        self.assertNotIn("--privileged", args)
        self.assertNotIn("GITHUB_TOKEN", " ".join(args))
        self.assertNotIn("/var/run/docker.sock", " ".join(args))


class Protocol(unittest.IsolatedAsyncioTestCase):
    async def test_dispatch(self):
        b = app.Bridge({})
        b.remote.github = AsyncMock(return_value={"workflow_run_id": RID})
        name = "esp-build-" + "a"*32
        draft = gh.Draft(b.remote.api, 123, name)
        public = x.KeyPair().public
        self.assertEqual(await b.remote.dispatch("main", draft, public), RID)
        b.remote.github.assert_awaited_once_with("POST", "workflows/esphome-remote.yml/dispatches",
            {"ref":"main", "inputs":{"channel":name, "release_id":"123",
                                     "bridge_public":public, "use_cache":"true", "job_timeout_minutes":"45"},
             "return_run_details":True})
        b.remote.github.return_value = {}
        with self.assertRaises(c.Problem):
            await b.remote.dispatch("main", draft, public)

    async def test_ingress(self):
        b = app.Bridge({"github_token": "do-not-show"})
        req = SimpleNamespace(remote="127.0.0.1", method="GET", path="/status", headers={})
        with self.assertRaises(app.web.HTTPForbidden):
            await b.handle(req)
        req.remote = "172.30.32.2"
        result = await b.handle(req)
        self.assertNotIn("do-not-show", result.text)
        self.assertEqual(result.headers["Cache-Control"], "no-store")
        req.method, req.path = "POST", "/start"
        with self.assertRaises(app.web.HTTPForbidden):
            await b.handle(req)

    async def test_foreign_uploader_never_receives_project(self):
        api = gh.GitHub("test/esp", "token")
        api.api = AsyncMock()
        draft = gh.Draft(api, 42, "esp-build-" + "1"*32)
        with self.assertRaises(c.Problem):
            await draft.get({"uploader":{"login":"other"},"id":2,"size":12}, 128, from_runner=True)
        api.api.assert_not_awaited()

    async def test_job_and_filename_bound_encryption(self):
        draft = gh.Draft(gh.GitHub("test/esp", "token"), 42, "esp-build-" + "1"*32)
        draft.put = AsyncMock()
        a, b = x.KeyPair(), x.KeyPair()
        tx = a.connect(b.public, draft, RID, "image", True)
        rx = b.connect(a.public, draft, RID, "image", True)
        await tx.put(x.PROJECT, b"private input")
        raw = draft.put.await_args.args[1]
        self.assertNotIn(b"private input", raw)
        draft.get = AsyncMock(return_value=raw)
        files = {x.PROJECT:{}, x.RESULT:{}}
        self.assertEqual(await rx.read(files, x.PROJECT), b"private input")
        with self.assertRaises(c.Problem):
            await rx.read(files, x.RESULT)
        with self.assertRaises(c.Problem):
            await b.connect(a.public, draft, RID+1, "image", True).read(files, x.PROJECT)
        draft.get.return_value = raw[:-1]
        with self.assertRaises(c.Problem):
            await rx.read(files, x.PROJECT)

    async def test_native_receiver_without_github(self):
        # Capture the actual command line, then simulate the documented first
        # pairing console and storage files. A port check is not a build.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = root / "identity.json"
            receiver = root / "local"
            class Process:
                pid = 12345678
                stdout = asyncio.StreamReader()
                returncode = None
                closed = asyncio.Event()
                async def wait(self):
                    await self.closed.wait()
                    return self.returncode
                def terminate(self):
                    self.returncode = 0
                    self.stdout.feed_eof()
                    self.closed.set()
            proc = Process()
            spawn = AsyncMock(return_value=proc)
            async with await asyncio.start_server(lambda r,w:w.close(),"127.0.0.1",0) as listener:
                port = listener.sockets[0].getsockname()[1]
                b = app.Bridge({"github_token":"never-forward", "listen_lan":True, "build_port":port})
                b.remote.github = AsyncMock()
                with patch.object(app,"RECEIVER",receiver), patch.object(app,"IDENTITY",store), \
                     patch("os.chown"),patch("os.killpg"), \
                     patch("socket.socket.bind"),patch("asyncio.create_subprocess_exec",spawn), \
                     patch.dict(os.environ, {"SUPERVISOR_TOKEN":"never-forward"}):
                    task = asyncio.create_task(b.receiver())
                    try:
                        async with asyncio.timeout(4):
                            proc.stdout.feed_data(b"Fingerprint\nABCD-TEST-KEY2-DEFG\n")
                            while not b.banner:
                                await asyncio.sleep(.01)
                                self.assertFalse(task.done(),b.receiver_state)
                            self.assertIn("ABCD-TEST-KEY2-DEFG", b.status()["banner"])
                            self.assertIn("--remote-build-only", spawn.await_args.args)
                            self.assertIn("0.0.0.0",spawn.await_args.args)
                            args = spawn.await_args.args
                            self.assertEqual(args[args.index("--remote-build-port")+1],str(port))
                            self.assertEqual(b.status()["settings"]["build_port"],port)
                            self.assertNotIn("never-forward",str(spawn.await_args))
                            self.assertNotEqual(spawn.await_args.kwargs["user"],0)
                            c.restore(fixture(),receiver)
                            while not store.exists():
                                await asyncio.sleep(.02)
                            self.assertEqual(json.loads(store.read_text()),fixture())
                            self.assertEqual(b.status()["banner"],"")
                            self.assertTrue(b.status()["paired"])
                            self.assertFalse(b.builds.active)
                            b.remote.github.assert_not_awaited()
                    finally:
                        task.cancel()
                        await asyncio.gather(task,return_exceptions=True)
