"""Offline tests. No real accounts, secrets, hardware or containers needed."""
import asyncio
import base64
import json
import os
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import build_cache
import runner
from bridge import remote, app, common as c

HA = "100.72.7.11"
CI = "100.72.7.12"
RID = 13579
STATUS = {"BackendState": "Running", "Self": {"TailscaleIPs": [HA]},
          "Peer": {"a": {"Tags": ["tag:esp-ci"], "HostName": f"esp-{RID}",
                         "TailscaleIPs": [CI]}}}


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

    def test_only_intended_runner(self):
        self.assertEqual(c.find_runner(STATUS, RID), CI)
        self.assertIsNone(c.find_runner(STATUS, RID+1))
        bad = json.loads(json.dumps(STATUS))
        bad["Peer"]["a"]["Tags"] = ["tag:other"]
        self.assertIsNone(c.find_runner(bad, RID))
        bad["Peer"] = {"x": STATUS["Peer"]["a"], "y": STATUS["Peer"]["a"]}
        self.assertRaises(ValueError, c.find_runner, bad, RID)
        self.assertRaises(ValueError, c.tail_ip, "127.0.0.1")
        self.assertRaises(ValueError, c.tail_ip, "192.168.0.1")

    def test_only_tagged_ha(self):
        s = {"Self": {"TailscaleIPs": [CI]},
             "Peer": {"x": {"Tags": ["tag:esp-ha"], "TailscaleIPs": [HA]}}}
        self.assertEqual(runner.check_peer(s, HA), CI)
        self.assertRaises(ValueError, runner.check_peer, s, CI)
        s["Peer"]["x"]["Tags"] = []
        self.assertRaises(ValueError, runner.check_peer, s, HA)

    @patch.dict(os.environ, {"ESP_IMAGE": "test"})
    def test_container_isolation(self):
        build = build_cache.Build(Path("/tmp/example"), Path("/tmp/toolchain"), [])
        args = runner.compile_args("example", build, "peer/dev/dev.yaml")
        self.assertIn("type=bind,src=/tmp/toolchain,dst=/cache", args)
        self.assertNotIn("-p", args)
        self.assertEqual(args[-2],"compile")
        self.assertTrue(args[-1].endswith("/.remote_builds/peer/dev/dev.yaml"))
        self.assertIn("ESPHOME_DATA_DIR=/config/esp-bridge/.esphome/.remote_builds/peer/.esphome", args)
        self.assertNotIn("--privileged", args)
        self.assertNotIn("GITHUB_TOKEN", " ".join(args))
        self.assertNotIn("/var/run/docker.sock", " ".join(args))


class Protocol(unittest.IsolatedAsyncioTestCase):
    async def test_dispatch(self):
        b = app.Bridge({})
        b.remote.branch = AsyncMock(return_value="main")
        b.remote.github = AsyncMock(return_value={"workflow_run_id": RID})
        run_id = await b.remote.dispatch(HA)
        b.remote.github.assert_awaited_once_with("POST", "workflows/esphome-remote.yml/dispatches",
                                         {"ref":"main", "inputs":{"bridge_ip": HA, "use_cache": True}})
        self.assertEqual(run_id, RID)
        b.remote.github.return_value = {}
        with self.assertRaises(app.Problem):
            await b.remote.dispatch(HA)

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

    async def test_invalid_run_never_receives_state(self):
        r = asyncio.StreamReader()
        r.feed_data(b'{"run_id":6}\n')
        @asynccontextmanager
        async def fake(*_):
            yield r, None
        b = app.Bridge({})
        b.remote.github = AsyncMock(return_value={"status":"in_progress"})
        with patch.object(remote, "netcat", fake), patch.object(
                remote, "ts", AsyncMock(return_value=json.dumps(STATUS))):
            with self.assertRaises(app.Problem):
                async with b.remote.connect(RID):
                    self.fail("unexpected runner accepted")

    async def test_tcp_relay(self):
        async def echo(r, w):
            while data := await r.read(4096):
                w.write(data)
                await w.drain()
            w.close()

        async with await asyncio.start_server(echo, "127.0.0.1", 0) as target:
            async def proxy(r, w):
                r2, w2 = await asyncio.open_connection(*target.sockets[0].getsockname())
                await c.relay(r, w, r2, w2)
            async with await asyncio.start_server(proxy, "127.0.0.1", 0) as server:
                r, w = await asyncio.open_connection(*server.sockets[0].getsockname())
                data = os.urandom(256*1024)
                w.write(data)
                await w.drain()
                self.assertEqual(await asyncio.wait_for(r.readexactly(len(data)), 4), data)
                w.close()
                await w.wait_closed()
                await asyncio.sleep(.05)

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
            b = app.Bridge({"github_token":"never-forward", "listen_lan":True})
            b.remote.github = AsyncMock()
            async with await asyncio.start_server(lambda r,w:w.close(),"127.0.0.1",0) as listener:
                port = listener.sockets[0].getsockname()[1]
                with patch.object(app,"RECEIVER",receiver), patch.object(app,"IDENTITY",store), \
                     patch.object(c,"LOCAL",port),patch("os.chown"),patch("os.killpg"), \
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
