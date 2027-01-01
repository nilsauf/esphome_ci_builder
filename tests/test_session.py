"""Loopback HTTP emulates GitHub. Real bridge, runner, archives and Unix protocol."""
import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import urlsplit

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer

import runner
from bridge import app, common as c, compiler, exchange as x, github_api as gh, healthcheck, remote, transfer as t
from test_bridge import fixture


class SimulatedGitHub(unittest.IsolatedAsyncioTestCase):
    default_branch = "main"
    workflow_file = "esphome-remote.yml"

    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = root = Path(stack.enter_context(TemporaryDirectory())).resolve()
        self.builds = root / "receiver"
        self.cfg = self.builds / "abcd/device/device.yaml"
        self.cfg.parent.mkdir(parents=True)
        self.cfg.write_text("test config")
        (self.cfg.parent / "secret.yaml").write_text("only this job")
        (self.cfg.parent.parent / "other-device.yaml").write_text("unrelated device")
        self.identity = root / "identity.json"
        c.save_new(fixture(), self.identity)
        stack.enter_context(patch.object(app, "DATA", root))
        stack.enter_context(patch.object(app, "IDENTITY", self.identity))
        stack.enter_context(patch.object(t, "SOCK", str(root / "test.sock")))
        stack.enter_context(patch.object(x, "POLL", .025))
        self.intervals, self.container_args = [], []
        pump = runner.Logs.pump

        async def quick_pump(logs):
            self.intervals.append(logs.interval)
            logs.interval = .06
            await pump(logs)

        stack.enter_context(patch.object(runner.Logs, "pump", quick_pump))
        stack.enter_context(patch.dict(os.environ, {"GITHUB_RUN_ID":"42", "CACHE_SCOPE":"a"*64,
                                                  "RUNNER_TEMP":str(root), "GITHUB_RUN_ATTEMPT":"1"}))
        wrapper = type("Local", (), dict(vars(t)))
        wrapper.ROOT = self.builds
        stack.enter_context(patch.object(compiler, "t", wrapper))
        self.bridge = app.Bridge({"repository":"test/esp", "github_token":"local-pat"})
        self.bridge.remote.poll_interval = .025
        self.github_requests, self.github_responses = [], {}
        self.saved, self.releases, self.files, self.workers = {}, {}, {}, {}
        self.calls, self.warm, self.transfers, self.cancelled, self.inputs = [], [], [], [], []
        self.skip_bootloader = []
        self.proceed, self.busy, self.sent = asyncio.Event(), asyncio.Event(), asyncio.Event()
        self.proceed.set()
        self.fail_delete = self.fail_dispatch = self.no_runner = False
        self.tamper = self.fail_upload = None
        self.hello_override = {}
        self.upload_failed = asyncio.Event()
        self.returncode = 0
        self.redirects = 0
        self.image = remote.IMAGE
        self.user = "github-actions[bot]"

        def transfer(mode, prefix, archive):
            self.transfers.append((mode, prefix))
            if mode == "save":
                self.saved[prefix] = archive.read_bytes()
            elif prefix in self.saved:
                archive.write_bytes(self.saved[prefix])

        stack.enter_context(patch("build_cache.action", transfer))
        stack.enter_context(patch.object(runner, "docker_compile", self.fake_compile))
        service = web.Application(client_max_size=70*1024*1024)
        service.router.add_route("*", "/{path:.*}", self.github)
        server = await self.enterAsyncContext(TestServer(service))
        self.api_root = str(server.make_url("/"))
        request = ClientSession._request

        async def route(client, method, url, **kwargs):
            parts = urlsplit(str(url))
            self.assertEqual(parts.scheme, "https")
            self.assertFalse(kwargs["allow_redirects"])
            self.assertIn(parts.hostname, ("api.github.com", "uploads.github.com",
                                           "release-assets.githubusercontent.com"))
            dest = server.make_url("/" + parts.hostname + parts.path)
            return await request(client, method, dest.with_query(parts.query), **kwargs)

        stack.enter_context(patch.object(ClientSession, "_request", route))

        async def submit(reader, writer):
            await self.bridge.builds.submit(reader, writer)

        try:
            sock = await asyncio.start_unix_server(submit, t.SOCK)
        except PermissionError:
            sock = await asyncio.start_server(submit, "127.0.0.1", 0)

            async def local(path, **kw):
                self.assertEqual(path, t.SOCK)
                return await asyncio.open_connection("127.0.0.1", sock.sockets[0].getsockname()[1], **kw)
            stack.enter_context(patch.object(asyncio, "open_unix_connection", local))
        await self.enterAsyncContext(sock)
        self.addAsyncCleanup(self.cleanup)

    async def cleanup(self):
        await self.bridge.builds.shutdown()
        for worker in self.workers.values():
            if not worker.done():
                worker.cancel()
        await asyncio.gather(*self.workers.values(), return_exceptions=True)

    async def github(self, request):
        host, path = request.match_info["path"].split("/", 1)
        auth = request.headers.get("Authorization")
        if host == "release-assets.githubusercontent.com":
            self.assertIsNone(auth)
            self.redirects += 1
            return web.Response(body=self.files[int(path)][1])
        self.assertIn(auth, ("Bearer local-pat", "Bearer workflow"))
        base = "repos/test/esp"
        self.assertTrue(path.startswith(base))
        route = path[len(base):].strip("/")
        method = request.method
        self.github_requests.append((method, request.path_qs))
        if route in self.github_responses:
            return self.github_responses[route]
        if not route:
            return web.json_response({"private": True, "default_branch": self.default_branch})
        if route == f"actions/workflows/{self.workflow_file}/dispatches":
            self.assertEqual(auth, "Bearer local-pat")
            body = await request.json()
            self.assertEqual(body["ref"], self.default_branch)
            args = body["inputs"]
            self.inputs.append(args)
            if self.fail_dispatch:
                raise web.HTTPForbidden()
            run = 40 + len(self.inputs)
            if not self.no_runner:
                self.workers[run] = asyncio.create_task(self.run_job(run, args))
            self.sent.set()
            return web.json_response({"workflow_run_id": run})
        if route.startswith("actions/runs/"):
            run = int(route.split("/")[2])
            worker = self.workers.get(run)
            if route.endswith("/cancel"):
                self.cancelled.append(run)
                if worker:
                    worker.cancel()
                return web.Response(status=202)
            return web.json_response({"status":"completed" if worker and worker.done() else "in_progress"})
        if route == "releases" and method == "POST":
            self.assertEqual(auth, "Bearer " + getattr(self, "owner_token", "local-pat"))
            body = await request.json()
            self.assertIs(body["draft"], True)
            number = len(self.inputs) + 100
            url = f"https://uploads.github.com/{base}/releases/{number}/assets" + "{?name,label}"
            self.releases[number] = dict(body, id=number, upload_url=url)
            return web.json_response(self.releases[number], status=201)
        if route.startswith("releases/assets/"):
            self.assertEqual(request.headers["Accept"], "application/octet-stream")
            fid = int(route.split("/")[-1])
            if self.files[fid][0]["name"] == x.RESULT:
                raise web.HTTPFound(location=f"https://release-assets.githubusercontent.com/{fid}?sig=ok")
            return web.Response(body=self.files[fid][1])
        number = int(route.split("/")[1])
        if number not in self.releases:
            raise web.HTTPNotFound()
        if route.endswith("/assets"):
            if method == "POST":
                self.assertEqual(host, "uploads.github.com")
                name = request.query["name"]
                raw = await request.read()
                if self.hello_override and name.startswith("hello-"):
                    raw = json.dumps(json.loads(raw) | self.hello_override).encode()
                fid = len(self.files)+1
                user = self.user if auth == "Bearer workflow" else "owner"
                row = dict(id=fid, name=name, state="uploaded", size=len(raw),
                           uploader=dict(login=user))
                if self.fail_upload == name:
                    self.upload_failed.set()
                    raise web.HTTPBadGateway()
                if self.tamper == name:
                    raw = raw[:-1]+bytes([raw[-1] ^ 1])
                self.files[fid] = (row, raw, number)
                return web.json_response(row, status=201)
            return web.json_response([row for row, _, rel in self.files.values() if rel == number])
        if method == "DELETE":
            self.assertEqual(auth, "Bearer " + getattr(self, "owner_token", "local-pat"))
            if self.fail_delete:
                raise web.HTTPForbidden()
            del self.releases[number]
            return web.Response(status=204)
        return web.json_response(self.releases[number])

    async def run_job(self, run, args):
        return await runner.run_build(
            gh.GitHub("test/esp", "workflow"), int(args["release_id"]), args["channel"],
            args["bridge_public"], run, self.image, args["use_cache"] == "true")

    async def fake_compile(self, build, path, logs, subdir, *, skip_bootloader=False):
        incoming = build.directory / t.ROOT.relative_to("/config")
        self.assertEqual((incoming/path).read_text(), "test config")
        self.assertEqual((incoming/path).with_name("secret.yaml").read_text(), "only this job")
        self.assertFalse((incoming/"abcd/other-device.yaml").exists())
        self.assertFalse(any(build.directory.rglob("identity.json")))
        self.calls.append(path)
        self.skip_bootloader.append(skip_bootloader)
        self.container_args.append(build.mounts())
        tool = build.cache_dir / "idf/sdk"
        self.warm.append(tool.exists())
        if tool.exists():
            self.assertEqual(tool.read_text(), path)
        tool.parent.mkdir(parents=True, exist_ok=True)
        tool.write_text(path)
        self.busy.set()
        logs.write(b"private build output\n")
        await self.proceed.wait()
        if self.returncode:
            tool.write_text("partial")
            if self.returncode < 0:
                raise RuntimeError("private error details")
            return self.returncode
        logs.write(b"last line\n")
        out = incoming / subdir / "build/device"
        out.mkdir(parents=True)
        (out / "firmware.bin").write_bytes(b"firmware payload" + os.urandom(320000))
        (out / "idedata.json").write_text("{}")
        (out / "ignore.cpp").write_text("ignored")
        return 0

    async def request(self, cfg=None, logs=None, *, skip_bootloader=False):
        output = [] if logs is None else logs
        async with asyncio.timeout(10):
            return await compiler.compile_remote(cfg or self.cfg, output.append,
                                                 skip_bootloader=skip_bootloader)

    async def wait_runner(self):
        async with asyncio.timeout(5):
            return await self.workers[max(self.workers)]


class Sessions(SimulatedGitHub):
    async def test_transient_404s_after_dispatch_keep_one_draft_and_run(self):
        # Delay the runner until the bridge can see the new run.
        self.no_runner = True
        api = self.bridge.remote.api
        original = api.api
        pending = {"releases/100/assets?per_page=100&page=1", "actions/runs/41"}

        async def read(method, path="", *args, **kwargs):
            if method == "GET" and path in pending:
                pending.remove(path)
                raise gh.APIError(404)
            if method == "GET" and path == "actions/runs/41" and not self.workers:
                self.workers[41] = asyncio.create_task(self.run_job(41, self.inputs[0]))
            return await original(method, path, *args, **kwargs)

        with patch.object(api, "api", read), patch.object(remote, "STARTUP_RETRY_DELAYS", (0,)):
            with self.assertLogs("bridge.remote", level="WARNING") as captured:
                self.assertEqual(await self.request(), 0)
                self.assertEqual(await self.wait_runner(), 0)
        self.assertFalse(pending)
        self.assertEqual(len(self.inputs), 1)
        self.assertFalse(self.cancelled)
        self.assertFalse(self.releases)
        self.assertIn("404 while listing draft assets", captured.output[0])
        self.assertIn("404 while reading workflow status", captured.output[1])

    async def test_startup_retries_are_bounded_and_only_for_404(self):
        for status, startup, count in [(404, True, 3), (404, False, 1),
                                       (401, True, 1), (403, True, 1), (429, True, 1)]:
            with self.subTest(status=status, startup=startup):
                read = AsyncMock(side_effect=gh.APIError(status))
                with patch.object(remote, "STARTUP_RETRY_DELAYS", (0, 0)):
                    with self.assertLogs("bridge.remote", level="ERROR") as captured:
                        with self.assertRaises(gh.APIError) as raised:
                            await remote._poll_read("reading workflow status", read, startup=startup)
                self.assertEqual(raised.exception.status, status)
                self.assertEqual(read.await_count, count)
                self.assertIn(f"HTTP {status} while reading workflow status", captured.output[0])

    async def test_health_check_bypasses_the_build_queue(self):
        async with self.bridge.builds.maintenance():
            before = self.bridge.status()
            self.assertTrue(await asyncio.wait_for(healthcheck.healthy(), 2))
            self.assertEqual(self.bridge.status(), before)
        self.assertFalse(self.inputs)

    async def test_check_github_after_restart_is_read_only(self):
        req = SimpleNamespace(remote="172.30.32.2", method="GET", path="/status", headers={})
        blank = json.loads((await app.Bridge({}).handle(req)).text)
        self.assertFalse(blank["repo"])
        self.bridge = app.Bridge(dict(repository="https://github.com/test/esp",
                                      github_token="local-pat", workflow_file="team-build.yaml"))
        status = json.loads((await self.bridge.handle(req)).text)
        self.assertEqual(status["repo"], "test/esp")
        self.assertEqual(status["settings"]["workflow_file"], "team-build.yaml")
        self.assertNotIn("local-pat", json.dumps(status))
        req.method, req.path = "POST", "/check"
        req.headers["X-Bridge-CSRF"] = blank["csrf"]
        with self.assertRaises(web.HTTPForbidden):
            await self.bridge.handle(req)
        self.assertFalse(self.github_requests)

        self.github_responses = {
            "": web.json_response({"private": True, "default_branch": "stable"}),
            "actions/workflows/team-build.yaml": web.json_response({"state": "active"}),
            "releases": web.json_response([]),
        }
        req.headers["X-Bridge-CSRF"] = status["csrf"]
        result = await self.bridge.handle(req)
        self.assertNotIn("local-pat", result.text)
        message = json.loads(result.text)["message"]
        self.assertIn("stable", message)
        self.assertIn("write access", message)
        self.assertCountEqual(self.github_requests, [
            ("GET", "/api.github.com/repos/test/esp"),
            ("GET", "/api.github.com/repos/test/esp/actions/workflows/team-build.yaml"),
            ("GET", "/api.github.com/repos/test/esp/releases?per_page=1"),
        ])

    async def test_check_github_explains_access_problems(self):
        req = SimpleNamespace(remote="172.30.32.2", method="POST", path="/check",
                              headers={"X-Bridge-CSRF": self.bridge.csrf})
        workflow = "actions/workflows/esphome-remote.yml"
        denied = {"message": "local-pat"}
        for route, status, body, guidance in [
            ("", 401, denied, ("repository URL", "token")),
            ("", 200, {"private": False, "default_branch": "stable"}, ("private",)),
            ("", 200, {"private": True}, ("default branch",)),
            ("", 200, {"private": True, "default_branch": "  "}, ("default branch",)),
            (workflow, 404, denied, (".github/workflows/esphome-remote.yml", "stable", "Actions")),
            (workflow, 200, {"state": "disabled_manually"}, ("Enable", "esphome-remote.yml")),
            ("releases", 403, denied, ("releases", "Contents")),
            ("releases", 200, denied, ("releases",)),
        ]:
            with self.subTest(route=route, status=status, guidance=guidance):
                self.github_responses = {
                    "": web.json_response({"private": True, "default_branch": "stable"}),
                    workflow: web.json_response({"state": "active"}),
                    "releases": web.json_response([]),
                    route: web.json_response(body, status=status),
                }
                result = await self.bridge.handle(req)
                self.assertNotIn("local-pat", result.text)
                message = json.loads(result.text)["message"]
                for hint in guidance:
                    self.assertIn(hint, message)
                self.assertNotIn("Read access confirmed", message)
        self.assertTrue(all(method == "GET" for method, _ in self.github_requests))

    async def test_live_logs_and_new_runner_per_build(self):
        self.proceed.clear()
        logs = []
        history = self.bridge.history
        advance = MagicMock(wraps=history.advance)
        history.advance = advance
        with self.assertLogs("bridge.session", level="INFO") as addon_logs:
            first = asyncio.create_task(self.request(logs=logs))
            async with asyncio.timeout(5):
                while "private build output" not in logs:
                    await asyncio.sleep(.02)
            self.assertFalse(first.done())
            state = self.bridge.status()
            self.assertEqual(state["links"], 1)
            self.assertEqual(state["current"]["phase"], "compile")
            self.assertEqual(state["current"]["name"], "device.yaml")
            self.assertEqual(state["current"]["run"], 41)
            self.assertEqual(state["current"]["cache"], "Miss")
            self.assertEqual(state["recent"], [])
            self.assertNotIn("private build output", json.dumps(state))
            self.proceed.set()
            self.assertEqual(await first, 0)
            self.assertEqual(await self.wait_runner(), 0)
        addon_output = "\n".join(addon_logs.output)
        self.assertIn("Received a project bundle", addon_output)
        self.assertIn("Build progress: Waiting for GitHub Actions", addon_output)
        self.assertIn("The ESPHome receiver confirmed firmware delivery.", addon_output)
        self.assertNotIn("private build output", addon_output)
        self.assertEqual([call.args[0] for call in advance.call_args_list],
                         ["runner", "project", "prepare", "compile", "return"])
        self.assertIsNone(self.bridge.status()["current"])
        self.assertEqual(self.bridge.status()["recent"][0]["status"], "success")
        self.assertEqual(app.Bridge({}).history.completed(), history.completed())
        self.assertTrue(logs[0].startswith("ESPHome CI Builder · "))
        self.assertEqual(logs.count("private build output"), 1)
        self.assertIn("last line", logs)
        self.assertEqual(self.redirects, 1)
        out = self.builds / "abcd/.esphome/build/device"
        self.assertTrue((out / "firmware.bin").read_bytes().startswith(b"firmware payload"))
        self.assertTrue((out / "idedata.json").is_file())
        self.assertFalse((out / "ignore.cpp").exists())
        self.assertFalse(self.releases)
        self.assertEqual(len(self.saved), 1)
        self.assertEqual(await self.request(), 0)
        self.assertEqual(await self.wait_runner(), 0)
        self.assertEqual(self.warm, [False, True])
        self.assertEqual(self.bridge.status()["cache"], "Toolchains")
        self.assertEqual([item["run"] for item in history.completed()], [42, 41])
        self.assertEqual(history.completed()[0]["cache"], "Toolchains")
        self.assertEqual(len(self.inputs), 2)
        self.assertNotEqual(self.inputs[0]["bridge_public"], self.inputs[1]["bridge_public"])
        self.assertNotEqual(self.inputs[0]["channel"], self.inputs[1]["channel"])
        self.assertFalse(self.bridge.builds.busy)
        self.assertFalse(self.releases)
        self.assertFalse(list(self.root.glob("*.pending")))
        uploaded = json.dumps(self.inputs).encode()+b"".join(data for _,data,_ in self.files.values())
        for private in [b"private build output", b"firmware payload", b"only this job",
                        b"device.yaml", b"local-pat", app.cache_secret().encode()]:
            self.assertNotIn(private, uploaded)

    async def test_dispatch_error_removes_draft(self):
        self.fail_dispatch = True
        logs = []
        self.assertEqual(await self.request(logs=logs), 1)
        self.assertIn("403", str(logs))
        self.assertFalse(self.calls)
        self.assertFalse(self.releases)
        self.assertEqual(len(self.inputs), 1)

    async def test_failure_does_not_replace_cache(self):
        self.assertEqual(await self.request(), 0)
        await self.wait_runner()
        snapshot = self.saved.copy()
        self.returncode = 1
        self.assertEqual(await self.request(), 1)
        self.assertEqual(await self.wait_runner(), 1)
        self.assertEqual(self.saved, snapshot)
        self.returncode = 0
        self.assertEqual(await self.request(), 0)
        await self.wait_runner()
        self.assertEqual(self.warm, [False, True, True])

    async def test_corrupt_firmware_never_installed(self):
        self.tamper = x.RESULT
        self.assertEqual(await self.request(), 1)
        self.assertEqual(self.bridge.status()["recent"][0]["status"], "failed")
        self.assertFalse((self.builds/"abcd/.esphome").exists())
        self.assertFalse(self.releases)

    async def test_local_firmware_publication_failure_overrides_runner_success(self):
        with patch.object(compiler.t.FirmwareStore, "publish", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                await self.request()
        self.assertEqual(await self.wait_runner(), 0)
        await self.bridge.builds.wait()
        row = self.bridge.status()["recent"][0]
        self.assertEqual((row["status"],row["phase"]), ("failed","return"))
        self.assertNotIn("disk full", self.bridge.history.path.read_text())

    async def test_corrupt_log_is_skipped_without_losing_firmware(self):
        self.tamper = "log-0000.enc"
        logs = []
        self.assertEqual(await self.request(logs=logs), 0)
        self.assertEqual(await self.wait_runner(), 0)
        self.assertNotIn("private build output", logs)
        self.assertIn("compiler output is missing", str(logs))
        self.assertFalse(self.releases)

    async def test_missing_log_does_not_block_subsequent_output(self):
        self.fail_upload = "log-0000.enc"
        self.proceed.clear()
        logs = []
        job = asyncio.create_task(self.request(logs=logs))
        await asyncio.wait_for(self.upload_failed.wait(), 5)
        self.proceed.set()
        self.assertEqual(await job, 0)
        self.assertEqual(await self.wait_runner(), 0)
        self.assertNotIn("private build output", logs)
        self.assertIn("last line", logs)
        self.assertIn("compiler output is missing", str(logs))
        self.assertFalse(self.releases)

    async def test_cleanup_retries_on_next_build(self):
        self.fail_delete = True
        self.assertEqual(await self.request(), 0)
        await self.wait_runner()
        self.assertTrue(self.releases)
        self.assertTrue(self.bridge.status()["warning"])
        self.fail_delete = False
        self.assertEqual(await self.request(), 0)
        await self.wait_runner()
        self.assertFalse(self.releases)
        self.assertFalse(self.bridge.status()["warning"])

    async def test_wrong_image(self):
        self.image = "mismatch"
        self.assertEqual(await self.request(), 1)
        self.assertFalse(self.calls)
        self.assertFalse(self.releases)
        self.assertNotIn(x.PROJECT, [row["name"] for row, _, _ in self.files.values()])

    async def test_cancel_while_queued(self):
        self.no_runner = True
        async with asyncio.timeout(5):
            first = asyncio.create_task(self.request())
            await self.sent.wait()
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
            await self.bridge.builds.wait()
        self.assertEqual(self.cancelled, [41])
        item = self.bridge.history.completed()[0]
        self.assertEqual((item["status"], item["phase"], item["cache"]),
                         ("cancelled", "runner", "Unknown"))
        self.assertFalse(self.calls)
        self.assertFalse(self.releases)

    async def test_manual_stop_also_cancels_waiting_jobs(self):
        self.proceed.clear()
        async with asyncio.timeout(10):
            first = asyncio.create_task(self.request())
            await self.busy.wait()
            second = asyncio.create_task(self.request())
            while self.bridge.status()["links"] != 2:
                await asyncio.sleep(.01)
            await self.bridge.handle(SimpleNamespace(remote="172.30.32.2", method="POST",
                path="/stop", headers={"X-Bridge-CSRF":self.bridge.csrf}))
            results = await asyncio.gather(first, second, return_exceptions=True)
            await self.bridge.builds.wait()
            self.assertNotIn(0, results)
            self.assertFalse(self.saved)
            self.assertEqual(self.cancelled, [41])
            self.assertFalse(self.releases)
            self.assertEqual(len(self.inputs), 1)
            self.assertFalse(self.bridge.builds.busy)
            self.proceed.set()
            self.assertEqual(await self.request(), 0)
            self.assertEqual(len(self.inputs), 2)
            await self.wait_runner()

    async def test_disconnect_of_one_build_preserves_waiting_job(self):
        self.proceed.clear()
        async with asyncio.timeout(10):
            first = asyncio.create_task(self.request())
            await self.busy.wait()
            second = asyncio.create_task(self.request())
            while self.bridge.status()["links"] != 2:
                await asyncio.sleep(.01)
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
            while len(self.calls) < 2:
                await asyncio.sleep(.01)
            self.proceed.set()
            self.assertEqual(await second, 0)
            self.assertEqual(self.cancelled, [41])
            self.assertEqual(self.warm, [False, False])
            await self.wait_runner()

    async def test_disconnect_during_progress_finishes_remote_cleanup(self):
        self.no_runner = True
        reader = asyncio.StreamReader()
        reader.feed_data(b'{"command":"compile","path":"abcd/device/device.yaml"}\n'
                         b'{"path":"abcd/device/device.yaml","data":"abcd/.esphome","size":1}\nx')

        def write(frame):
            if json.loads(frame)["event"] == "log":
                # The failed write starts cleanup before the session handles EOF.
                reader.feed_eof()
                raise ConnectionResetError

        writer = MagicMock()
        writer.write.side_effect = write
        writer.drain = AsyncMock()
        async with asyncio.timeout(5):
            with self.assertRaises(asyncio.CancelledError):
                await self.bridge.builds.submit(reader, writer)
        self.assertEqual(self.cancelled, [41])
        self.assertFalse(self.releases)
        self.assertFalse(list(self.root.glob("*.pending")))

    async def test_clean_rotates_only_one_yaml_and_never_starts_runner(self):
        other = self.cfg.with_name("second.yaml")
        other.write_text(self.cfg.read_text())
        self.bridge.remote.purge = AsyncMock(return_value=2)
        logs = []
        self.assertEqual(await compiler.clean_remote(self.cfg, logs.append), 0)
        self.assertFalse(self.inputs)
        for cfg in [self.cfg, other, self.cfg]:
            self.assertEqual(await self.request(cfg), 0)
            await self.wait_runner()
        self.assertEqual(self.warm, [False, False, True])
        before = self.bridge.registry().select("abcd/device/device.yaml")
        second = self.bridge.registry().select("abcd/device/second.yaml")
        self.assertEqual(await compiler.clean_remote(self.cfg, logs.append), 0)
        prefix = self.bridge.remote.purge.await_args.args[0]
        self.assertTrue(before["namespace"].startswith(prefix))
        self.assertFalse(second["namespace"].startswith(prefix))
        self.assertEqual(len(self.inputs), 3)
        # Old archives remain available, as in a late upload after a Clean.
        for cfg in [self.cfg, other]:
            self.assertEqual(await self.request(cfg), 0)
            await self.wait_runner()
        self.assertEqual(self.warm[-2:], [False, True])
        self.assertEqual(await compiler.clean_remote(compiler.CLEAN_ALL, logs.append), 0)
        self.assertNotEqual(second, self.bridge.registry().select("abcd/device/second.yaml"))

    async def test_clean_failure_still_invalidates(self):
        before = self.bridge.registry().select("abcd/device/device.yaml")
        self.bridge.remote.purge = AsyncMock(side_effect=app.Problem("not available"))
        logs = []
        self.assertEqual(await compiler.clean_remote(self.cfg, logs.append), 1)
        self.assertIn("invalidated", logs[0])
        self.assertNotEqual(before, self.bridge.registry().select("abcd/device/device.yaml"))
        self.assertFalse(self.inputs)

    async def test_stop_during_header_read_prevents_late_dispatch(self):
        reader = asyncio.StreamReader()
        writer = MagicMock()
        writer.drain = AsyncMock()
        task = asyncio.create_task(self.bridge.builds.submit(reader, writer))
        await asyncio.sleep(0)
        self.bridge.builds.stop()
        reader.feed_data(b'{"command":"compile","path":"abcd/device/device.yaml"}\n')
        await task
        writer.close.assert_called_once()
        self.assertFalse(self.inputs)

    async def test_custom_build_options_reach_runner_and_queue(self):
        self.bridge = app.Bridge({"repository":"test/esp", "github_token":"local-pat",
                                  "runner_start_timeout_minutes":3, "build_timeout_minutes":50,
                                  "cache_mode":"tools", "ccache_size_mb":128,
                                  "log_interval_seconds":16, "poll_interval_seconds":4,
                                  "direct_build_enabled":False, "compile_process_limit":1})
        self.assertEqual(self.bridge.remote.poll_interval, 4)
        self.assertEqual(self.bridge.remote.start_timeout, 180)
        self.bridge.remote.poll_interval = .025
        self.proceed.clear()
        job = asyncio.create_task(self.request())
        await asyncio.wait_for(self.busy.wait(), 5)
        status = self.bridge.status()
        self.assertTrue(3290 <= status["countdown"] <= 3300)
        self.proceed.set()
        self.assertEqual(await job, 0)
        self.assertEqual(await self.wait_runner(), 0)
        self.assertEqual(self.inputs[0]["job_timeout_minutes"], "70")
        self.assertNotIn("options", self.inputs[0])
        self.assertEqual(self.intervals, [16])
        self.assertIn("CCACHE_MAXSIZE=128M", self.container_args[0])
        self.assertIn("ESPHOME_DEFAULT_COMPILE_PROCESS_LIMIT=1", self.container_args[0])
        self.assertEqual([mode for mode, _ in self.transfers], ["restore","save"])
        self.assertTrue(all(name.endswith("tools-") for _, name in self.transfers))
        self.assertFalse(self.releases)

    async def test_no_cache(self):
        self.bridge.remote.cache_enabled = False
        self.assertEqual(await self.request(), 0)
        await self.wait_runner()
        self.assertFalse(self.transfers)
        self.assertEqual(self.bridge.status()["cache"], "Off")

    async def test_skip_bootloader_reaches_the_runner(self):
        self.assertEqual(await self.request(skip_bootloader=True), 0)
        self.assertEqual(await self.wait_runner(), 0)
        self.assertEqual(self.skip_bootloader, [True])

    async def test_runner_exception_after_success(self):
        self.assertEqual(await self.request(), 0)
        await self.wait_runner()
        snapshot = self.saved.copy()
        self.returncode = -1
        logs = []
        with patch.object(remote, "STATUS_INTERVAL", .01):
            self.assertEqual(await self.request(logs=logs), 1)
        self.assertNotIn("private error details", str(logs))
        self.assertEqual(snapshot, self.saved)
        self.assertFalse(self.releases)

    async def test_timeout_cancels_and_cleans_up(self):
        self.no_runner = True
        logs = []
        with patch.object(self.bridge.remote, "start_timeout", .09):
            self.assertEqual(await self.request(logs=logs), 1)
        self.assertIn("runner_start_timeout_minutes", str(logs))
        self.assertFalse(self.releases)
        self.assertEqual(self.cancelled, [41])

    async def test_direct_build_retries_only_before_submission(self):
        b = self.bridge
        b.dashboard.check = AsyncMock()
        b.dashboard.request_compile = AsyncMock(side_effect=[None, app.Problem("not confirmed")])
        async with asyncio.timeout(6):
            b.builds.request("device.yaml")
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
            bridge.builds.request("device.yaml")
            await started.wait()
            bridge.builds.stop()
            await bridge.builds.wait()
            self.assertTrue(cancelled.is_set())
            self.assertFalse(bridge.builds.busy)
            self.assertFalse(self.calls)

    async def test_api_selftest_needs_no_bridge(self):
        self.owner_token = "workflow"
        await runner.api_test(gh.GitHub("test/esp", "workflow"), "main", 92)
        self.assertFalse(self.inputs)
        self.assertFalse(self.releases)
        self.assertEqual(self.redirects, 1)
        self.assertFalse(self.calls)

    async def test_recover_never_deletes_published_release(self):
        self.fail_delete = True
        self.assertEqual(await self.request(), 0)
        await self.wait_runner()
        self.fail_delete = False
        item = self.releases[100]
        item["draft"] = False
        await self.bridge.remote.cleanup()
        self.assertTrue(self.bridge.remote.warning)
        self.assertIn(100, self.releases)
        item["draft"] = True
        item["name"] = "unrelated-release"
        await self.bridge.remote.cleanup()
        self.assertIn(100, self.releases)
