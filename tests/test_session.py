"""Loopback transport with real archives. Stub GitHub, Tailscale and Docker."""
import asyncio
from contextlib import asynccontextmanager, ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch, AsyncMock

import runner
from bridge import remote, app, common as c, compiler, transfer as t, cache_keys as keys
from test_bridge import STATUS, CI, RID, fixture


class Sessions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = root = Path(stack.enter_context(TemporaryDirectory()))
        self.bridge = b = app.Bridge({"repository": "test/esp", "github_token": "test"})
        self.identity = root / "identity.json"
        c.save_new(fixture(), self.identity)
        self.builds = root / "receiver"
        self.cfg = self.builds / "abcd/device/device.yaml"
        self.cfg.parent.mkdir(parents=True)
        self.cfg.write_text("test config")
        (self.cfg.parent / "secret.yaml").write_text("only this job")
        (self.cfg.parent.parent / "other-device.yaml").write_text("unrelated device")
        # Use the same relative receiver layout without needing /config on the host.
        stack.enter_context(patch.object(app, "IDENTITY", self.identity))
        stack.enter_context(patch.object(t, "SOCK", str(root / "test.sock")))
        stack.enter_context(patch.dict(os.environ, {
            "GITHUB_RUN_ID": str(RID), "BASE_ESP_IMAGE": remote.IMAGE, "USE_CACHE": "true",
            "CACHE_SCOPE": "a"*64, "RUNNER_TEMP": str(root), "GITHUB_RUN_ATTEMPT":"1"}))
        self.warm = []
        self.saved = {}
        self.transfers = []
        def transfer(mode, prefix, archive):
            self.transfers.append((mode, prefix))
            if mode == "save":
                self.saved[prefix] = archive.read_bytes()
            elif prefix in self.saved:
                archive.write_bytes(self.saved[prefix])
        stack.enter_context(patch("build_cache.action", transfer))
        stack.enter_context(patch.object(remote, "ts", AsyncMock(return_value=json.dumps(STATUS))))
        stack.enter_context(patch.object(remote, "start_tailnet", AsyncMock()))
        b.remote.branch = AsyncMock(return_value="main")
        b.remote.github = AsyncMock(side_effect=lambda method,*_:
                             {"workflow_run_id": RID} if method == "POST"
                             else {"status": "in_progress"})
        self.peer = '127.0.0.1'
        self.finished = []
        self.calls = []
        self.busy = asyncio.Event()
        self.proceed = asyncio.Event()
        self.proceed.set()

        async def mock_compile(build, path, writer, subdir):
            incoming = build.directory / t.ROOT.relative_to("/config")
            self.assertEqual((incoming/path).read_text(), "test config")
            self.assertTrue((incoming/path).with_name("secret.yaml").exists())
            self.assertFalse((incoming/"abcd/other-device.yaml").exists())
            self.assertFalse(any(build.directory.rglob("identity.json")))
            self.calls.append(path)
            tool = build.cache_dir / "idf/sdk"
            self.warm.append(tool.exists())
            if tool.exists():
                self.assertEqual(tool.read_text(), path)
            tool.parent.mkdir(parents=True, exist_ok=True)
            tool.write_text(path)
            self.busy.set()
            await self.proceed.wait()
            await c.send(writer, {"event": "log", "line": "build output"})
            out = incoming / "abcd/.esphome/build/device"
            out.mkdir(parents=True)
            (out / "firmware.bin").write_bytes(os.urandom(320000))
            (out / "idedata.json").write_text("{}")
            (out / "ignore.cpp").write_text("ignored")
            return 0

        stack.enter_context(patch.object(runner,"docker_compile",mock_compile))
        async def control_session(r, w):
            try:
                await runner.session(self.peer, self.peer, r, w)
            except Exception as exc:
                self.finished.append(exc)
            else:
                self.finished.append(True)
            finally:
                w.close()

        ctl = await self.enterAsyncContext(await asyncio.start_server(control_session,self.peer,0))
        port = ctl.sockets[0].getsockname()[1]
        free = await asyncio.start_server(lambda r,w:w.close(),self.peer,0)
        data = free.sockets[0].getsockname()[1]
        free.close()
        await free.wait_closed()
        stack.enter_context(patch.object(runner,"PEER",data))

        @asynccontextmanager
        async def netcat(ip, dest):
            self.assertEqual(ip, CI)
            r, w = await asyncio.open_connection(self.peer, port if dest==c.CONTROL else data)
            try:
                yield r,w
            finally:
                w.close()
                await w.wait_closed()
        stack.enter_context(patch.object(remote, "netcat",netcat))
        try:
            sock = await asyncio.start_unix_server(b.builds.submit, t.SOCK)
        except PermissionError:
            # Some test sandboxes allow TCP loopback only. Production is Unix-only.
            sock = await asyncio.start_server(b.builds.submit, self.peer, 0)
            async def local(path, **kw):
                self.assertEqual(path,t.SOCK)
                return await asyncio.open_connection(self.peer, sock.sockets[0].getsockname()[1], **kw)
            stack.enter_context(patch.object(asyncio, "open_unix_connection", local))
        await self.enterAsyncContext(sock)

    async def request(self):
        # Compiler process normally runs in its own container namespace.
        wrapper = type("Local",(),dict(vars(t)))
        wrapper.ROOT = self.builds
        logs = []
        with patch.object(compiler, "t", wrapper):
            result = await compiler.compile_remote(self.cfg, logs.append)
        return result, logs

    async def test_autostart_reuse_cache(self):
        async with asyncio.timeout(18):
            b = self.bridge
            b.remote.github.assert_not_called()
            self.assertFalse(b.builds.active)
            self.proceed.clear()
            first = asyncio.create_task(self.request())
            await self.busy.wait()
            await asyncio.sleep(.6)
            self.assertFalse(b.status()["stopping"])
            self.assertEqual(b.status()["links"], 1)
            self.proceed.set()
            rc, logs = await first
            self.assertEqual(rc, 0, logs)
            self.assertIn("build output", logs)
            device = self.builds / "abcd/.esphome/build/device"
            self.assertEqual((device / "firmware.bin").stat().st_size,320000)
            self.assertTrue((device / "idedata.json").exists())
            self.assertFalse((device / "ignore.cpp").exists())
            self.assertEqual((await self.request())[0],0)
            self.assertEqual(len(self.calls),2)
            self.assertEqual(b.remote.branch.await_count,1)
            await b.builds.wait()
            self.assertFalse(b.builds.active)
            while not self.finished:
                await asyncio.sleep(.03)
            self.assertEqual(self.finished, [True])
            self.assertEqual(len(self.saved),1)
            self.assertEqual(self.warm,[False,True])
            self.assertEqual((await self.request())[0],0)
            self.assertEqual(b.status()["cache"], "Toolchains")
            self.assertEqual(self.warm,[False,True,True])
            self.assertEqual(b.remote.branch.await_count,2)
            b.builds.stop()
            await b.builds.wait()
            while len(self.finished)<2:
                await asyncio.sleep(.03)
            self.assertEqual(json.loads(self.identity.read_text()),fixture())

    async def test_dispatch_error(self):
        self.bridge.remote.branch.side_effect = app.Problem("No access")
        rc, logs = await self.request()
        self.assertEqual(rc,1)
        self.assertIn("No access",logs)
        self.assertFalse(self.calls)

    async def test_cancel_while_queued(self):
        b = self.bridge
        @asynccontextmanager
        async def wait(run_id):
            await asyncio.Event().wait()
            yield
        b.remote.connect = wait
        async with asyncio.timeout(4):
            reader, writer = await asyncio.open_unix_connection(t.SOCK)
            await c.send(writer,{"command":"compile","path":"abcd/device/device.yaml"})
            await c.receive(reader)
            while b.status()["run"] is None:
                await asyncio.sleep(.01)
            writer.close()
            await writer.wait_closed()
            await b.builds.wait()
            b.remote.github.assert_any_await("POST",f"runs/{RID}/cancel")
            self.assertFalse(self.calls)

    async def test_cancel_active_build(self):
        self.proceed.clear()
        async with asyncio.timeout(5):
            job = asyncio.create_task(self.request())
            await self.busy.wait()
            self.bridge.builds.stop()
            await self.bridge.builds.wait()
            with self.assertRaises((ConnectionError,asyncio.IncompleteReadError)):
                await job
            self.assertFalse(self.saved)
            self.assertFalse((self.builds/"abcd/.esphome").exists())

    async def clean(self, cfg):
        wrapper = type("Local",(),dict(vars(t)))
        wrapper.ROOT = self.builds
        logs = []
        with patch.object(compiler, "t", wrapper):
            result = await compiler.clean_remote(cfg, logs.append)
        return result, logs

    async def test_switch_yaml_and_clean_in_open_session(self):
        async with asyncio.timeout(15):
            b = self.bridge
            a = self.cfg
            other = a.with_name("second.yaml")
            other.write_text(a.read_text())
            for path in [a, other, a]:
                self.cfg = path
                rc, logs = await self.request()
                self.assertEqual(rc, 0, logs)
            self.assertEqual(self.warm,[False,False,True])
            self.assertEqual(b.remote.branch.await_count, 1)
            self.assertEqual(len(self.saved),2)
            initial = b.registry().select("abcd/device/device.yaml")
            second = b.registry().select("abcd/device/second.yaml")
            self.assertNotEqual(initial["namespace"],second["namespace"])
            self.assertNotEqual(initial["cache_key"],second["cache_key"])
            b.remote.purge = AsyncMock(return_value=2)
            self.assertEqual((await self.clean(a))[0],0)
            prefix = b.remote.purge.await_args.args[0]
            self.assertTrue(initial["namespace"].startswith(prefix))
            self.assertFalse(second["namespace"].startswith(prefix))
            self.assertNotEqual(initial,b.registry().select("abcd/device/device.yaml"))
            self.assertEqual(second,b.registry().select("abcd/device/second.yaml"))
            # Simulate a late write to the old generation by leaving it in storage.
            rc, logs = await self.request()
            self.assertEqual(rc,0,logs)
            self.assertFalse(self.warm[-1])
            self.cfg = other
            self.assertEqual((await self.request())[0],0)
            self.assertTrue(self.warm[-1])
            self.assertEqual((await self.clean(a))[0],0)
            self.assertEqual((await self.request())[0],0)
            self.assertTrue(self.warm[-1])
            self.assertEqual(b.remote.github.await_count,2)
            b.builds.stop()
            await b.builds.wait()

    async def test_prestarted_and_clean_without_runner(self):
        b = self.bridge
        b.remote.purge = AsyncMock(return_value=0)
        self.assertEqual((await self.clean(self.cfg))[0],0)
        self.assertFalse(b.builds.active)
        b.remote.github.assert_not_awaited()
        b.builds.prewarm()
        async with asyncio.timeout(6):
            while not b.status()["ready"]:
                await asyncio.sleep(.01)
            self.assertFalse(self.transfers)
            self.assertEqual((await self.request())[0],0)
            self.assertEqual(len(self.transfers),2)
            b.builds.stop()
            await b.builds.wait()

    async def test_clean_failure_still_invalidates(self):
        b = self.bridge
        before = b.registry().select("abcd/device/device.yaml")
        b.remote.purge = AsyncMock(side_effect=app.Problem("not available"))
        rc,logs = await self.clean(self.cfg)
        self.assertEqual(rc,1)
        self.assertIn("ungültig",logs[0])
        after = b.registry().select("abcd/device/device.yaml")
        self.assertNotEqual(before,after)
        self.assertFalse(b.builds.active)

    async def check_failed_followup(self, *, raises):
        async with asyncio.timeout(12):
            self.assertEqual((await self.request())[0], 0)
            written = asyncio.Event()

            async def fail(build, path, writer, subdir):
                self.assertTrue((build.cache_dir / "idf/sdk").is_file())
                (build.cache_dir / "idf/partial").write_text("only in failed build")
                written.set()
                if raises:
                    raise RuntimeError("interrupted compiler")
                return 1

            with patch.object(runner, "docker_compile", fail):
                self.assertEqual((await self.request())[0], 1)
            self.assertTrue(written.is_set())
            while self.bridge.status()["links"]:
                await asyncio.sleep(.01)
            self.bridge.builds.stop()
            await self.bridge.builds.wait()
            while not self.finished:
                await asyncio.sleep(.01)
            self.assertEqual(self.finished, [True])
            self.assertFalse(self.saved)
            self.assertNotIn("save", [mode for mode, _ in self.transfers])

    async def test_exception_after_success(self):
        await self.check_failed_followup(raises=True)

    async def test_error_code_after_success(self):
        await self.check_failed_followup(raises=False)

    async def test_manual_stop_also_cancels_waiting_jobs(self):
        bridge = self.bridge
        local = type("Local", (), dict(vars(t)))
        local.ROOT = self.builds
        self.proceed.clear()

        async def submit(config):
            try:
                return await compiler.compile_remote(config, lambda line: None)
            except (OSError, asyncio.IncompleteReadError):
                return "closed"

        def dispatches():
            return sum(call.args[0] == "POST" and call.args[1].endswith("/dispatches")
                       for call in bridge.remote.github.await_args_list)

        async with asyncio.timeout(12):
            with patch.object(compiler, "t", local):
                first = asyncio.create_task(submit(self.cfg))
                await self.busy.wait()
                other = self.cfg.with_name("second.yaml")
                other.write_text(self.cfg.read_text())
                second = asyncio.create_task(submit(other))
                while bridge.status()["links"] != 2:
                    await asyncio.sleep(.01)
                request = SimpleNamespace(remote="172.30.32.2", method="POST",
                                          path="/stop", headers={"X-Bridge-CSRF": bridge.csrf})
                response = await bridge.handle(request)
                self.assertTrue(json.loads(response.text)["stopping"])
                await bridge.builds.wait()
                self.proceed.set()
                results = await asyncio.gather(first, second)
                self.assertNotIn(0, results)
                self.assertEqual(dispatches(), 1)
                self.assertEqual(len(self.calls), 1)
                self.assertFalse(bridge.builds.busy)
                while not self.finished:
                    await asyncio.sleep(.01)
                self.assertFalse(self.saved)
                # A new request after stop is allowed to start another runner.
                self.assertEqual(await submit(other), 0)
                self.assertEqual(dispatches(), 2)
                self.assertEqual(self.calls[-1], "abcd/device/second.yaml")
                bridge.builds.stop()
                await bridge.builds.wait()

    async def test_disconnect_of_one_build_preserves_waiting_job(self):
        local = type("Local", (), dict(vars(t)))
        local.ROOT = self.builds
        self.proceed.clear()
        async with asyncio.timeout(10):
            with patch.object(compiler, "t", local):
                first = asyncio.create_task(compiler.compile_remote(self.cfg, lambda line: None))
                await self.busy.wait()
                second = asyncio.create_task(compiler.compile_remote(self.cfg, lambda line: None))
                while self.bridge.status()["links"] != 2:
                    await asyncio.sleep(.01)
                first.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await first
                while len(self.calls) < 2:
                    await asyncio.sleep(.01)
                self.proceed.set()
                self.assertEqual(await second, 0)
                self.assertEqual(self.warm, [False, False])
                self.assertEqual(self.bridge.remote.branch.await_count, 1)
                self.bridge.builds.stop()
                await self.bridge.builds.wait()

    async def test_direct_build_retries_only_before_submission(self):
        b = self.bridge
        b.dashboard.check = AsyncMock()
        b.dashboard.request_compile = AsyncMock(side_effect=[None, app.Problem("not confirmed")])
        async with asyncio.timeout(6):
            b.builds.prewarm("device.yaml")
            await b.builds.wait()
        self.assertEqual(b.status()["result"], "not confirmed")
        self.assertEqual(b.dashboard.request_compile.await_count, 2)
        b.dashboard.request_compile.assert_awaited_with("device.yaml")
        self.assertFalse(self.calls)

    async def test_stop_cancels_pending_dashboard_request(self):
        bridge = self.bridge
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def submit(name):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        bridge.dashboard.check = AsyncMock()
        bridge.dashboard.request_compile = submit
        async with asyncio.timeout(5):
            bridge.builds.prewarm("device.yaml")
            await started.wait()
            bridge.builds.stop()
            await bridge.builds.wait()
            self.assertTrue(cancelled.is_set())
            self.assertFalse(bridge.builds.busy)
            self.assertFalse(self.calls)

    async def test_prior_saved_cache_survives_failed_build(self):
        b = self.bridge
        async with asyncio.timeout(12):
            self.assertEqual((await self.request())[0], 0)
            while b.status()["links"]:
                await asyncio.sleep(.01)
            b.builds.stop()
            await b.builds.wait()
            while not self.finished:
                await asyncio.sleep(.01)
            snapshot = self.saved.copy()
            self.assertTrue(snapshot)
            changed = asyncio.Event()

            async def fail(build, *args):
                sdk = build.cache_dir / "idf/sdk"
                self.assertEqual(sdk.read_text(), "abcd/device/device.yaml")
                sdk.write_text("partial")
                changed.set()
                raise RuntimeError("interrupted")

            with patch.object(runner, "docker_compile", fail):
                self.assertEqual((await self.request())[0], 1)
            self.assertTrue(changed.is_set())
            self.assertEqual((await self.request())[0], 0)
            self.assertEqual(self.warm, [False, True])
            self.assertEqual(snapshot, self.saved)
            b.builds.stop()
            await b.builds.wait()

    async def test_stop_during_header_read_prevents_late_dispatch(self):
        from unittest.mock import MagicMock
        builds = self.bridge.builds
        async with asyncio.timeout(5):
            builds.prewarm()
            while not builds.status()["ready"]:
                await asyncio.sleep(.01)
            reader = asyncio.StreamReader()
            writer = MagicMock()
            writer.drain = AsyncMock()
            accepted = asyncio.create_task(builds.submit(reader, writer))
            await asyncio.sleep(0)
            builds.stop()
            await builds.wait()
            reader.feed_data(b'{"command":"compile","path":"abcd/device/device.yaml"}\n')
            await accepted
            writer.close.assert_called_once()
            self.assertEqual(self.bridge.remote.branch.await_count, 1)
            self.assertFalse(builds.busy)
            self.assertFalse(self.calls)
