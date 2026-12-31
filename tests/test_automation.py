import asyncio
from contextlib import asynccontextmanager
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock, MagicMock
from aiohttp import web
from aiohttp.test_utils import TestServer
from bridge import github_api, app
from bridge.dashboard import Dashboard, Problem, configurations, target

NAME = "living-room.yaml"
STATE = dict(devices=[{"configuration": NAME}], firmware_jobs=[], remote_jobs=[],
             remote_builds_enabled=True, include_local_in_pool=False,
             version_match_policy="exact_required",
             pairings=[dict(receiver_hostname="127.0.0.1", receiver_port=16055,
                            enabled=True, status="approved", pin_sha256="a"*64)],
             peer_queue_status=[dict(pin_sha256="a"*64, idle=True, queue_depth=0)])


class Options(unittest.TestCase):
    def test_allowed_urls(self):
        for raw in ["user/repo", "https://github.com/user/repo",
                    "https://github.com/user/repo.git", " https://github.com/user/repo/ "]:
            self.assertEqual(github_api.parse_repository(raw), "user/repo")
        b = app.Bridge({"repository": "https://github.com/user/repo.git",
                        "github_token":"secret-test"})
        self.assertEqual(b.status()["repo"],"user/repo")
        self.assertNotIn("secret-test", json.dumps(b.status()))

    def test_forbidden_urls(self):
        for invalid in ("http://github.com/x/y", "https://github.com.evil.example/a/b",
                        "https://token@github.com/u/r", "https://github.com/u/r?token=test",
                        "https://github.com/u/..", "u/.git", "a/b/c", "x/y#test"):
            self.assertEqual(github_api.parse_repository(invalid), "")

    def test_cache_secret_persistence(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "IDENTITY", Path(tmp)/"id"):
            key = app.cache_secret()
            self.assertEqual(key, app.cache_secret())
            self.assertEqual((Path(tmp)/"build-cache.key").stat().st_mode & 0o777, 0o600)
            self.assertNotIn(key, json.dumps(app.Bridge({}).status()))

    def test_selection(self):
        state = copy.deepcopy(STATE)
        state["devices"].extend({"configuration": v} for v in
                                ["devices/local.yaml", "secrets.yaml", ".foo.yaml", "../x.yaml"])
        self.assertEqual(configurations(state), [NAME])
        target(state)
        for override in (dict(version_match_policy="any"), dict(remote_builds_enabled=False),
                         dict(include_local_in_pool=True), dict(pairings=[]),
                         dict(pairings=state["pairings"]*2)):
            with self.assertRaises(Problem):
                target({**state, **override})

class Api(unittest.IsolatedAsyncioTestCase):
    async def test_supervisor_assigns_separate_ports(self):
        with patch.dict(os.environ, SUPERVISOR_TOKEN="supervisor-only"), patch.object(app, "ClientSession") as session:
            client = session.return_value.__aenter__.return_value = MagicMock()
            response = client.get.return_value.__aenter__.return_value
            response.status = 200
            response.json = AsyncMock(return_value={"data": {"ingress_port": 62481}})
            self.assertEqual(await app.dashboard_port(16055), 62481)
            client.get.assert_called_once_with("http://supervisor/addons/self/info",
                                               headers={"Authorization": "Bearer supervisor-only"},
                                               allow_redirects=False)
            with self.assertRaisesRegex(Problem, "conflicts"):
                await app.dashboard_port(62481)
            response.json.return_value = {"data": {"ingress_port": 62502}}
            self.assertEqual(await app.ingress_port(client, "5c53de3b_esphome"), 62502)
            self.assertEqual(client.get.call_args.args[0], "http://supervisor/addons/5c53de3b_esphome/info")

    async def test_invalid_supervisor_response_never_opens_a_fallback_port(self):
        client = MagicMock()
        response = client.get.return_value.__aenter__.return_value
        response.status = 200
        response.json = AsyncMock()
        with patch.dict(os.environ, SUPERVISOR_TOKEN="supervisor-only"):
            for port in (0, -1, 65536, False, True, None, "62481"):
                with self.subTest(port=port), self.assertRaises(Problem):
                    response.json.return_value = {"data": {"ingress_port": port}}
                    await app.ingress_port(client, "self")
            response.json.side_effect = ValueError("private response")
            with self.assertRaises(Problem) as failure:
                await app.ingress_port(client, "self")
            self.assertNotIn("private response", str(failure.exception))
            self.assertNotIn("supervisor-only", str(failure.exception))
            response.status = 302
            response.json.reset_mock()
            with self.assertRaises(Problem):
                await app.ingress_port(client, "self")
            response.json.assert_not_called()
        client.get.reset_mock()
        with patch.dict(os.environ, SUPERVISOR_TOKEN=""), self.assertRaises(Problem):
            await app.ingress_port(client, "self")
        client.get.assert_not_called()

    async def test_real_ws_messages(self):
        calls = []
        async def handler(request):
            self.assertNotIn("Authorization", request.headers)
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.send_json(dict(ha_addon=True,requires_auth=False))
            async for msg in ws:
                data = msg.json()
                calls.append(data["command"])
                if data["command"] == "subscribe_events":
                    await ws.send_json(dict(event="initial_state",message_id="s",data=STATE))
                else:
                    self.assertEqual(data["args"],{"configuration":NAME})
                    await ws.send_json(dict(message_id="c", result={"job_id":"42"}))
            return ws

        service = web.Application()
        service.router.add_get("/ws", handler)
        async with TestServer(service) as server:
            dashboard = Dashboard("test")
            dashboard.port = server.port
            self.assertEqual(await dashboard.devices(), [NAME])
            await dashboard.check(NAME)
            self.assertEqual(await dashboard.request_compile(NAME), "42")
            self.assertEqual(calls, ["subscribe_events"]*3+["firmware/compile"])

    async def test_wait_for_peer(self):
        ws = AsyncMock()
        dashboard = Dashboard("test")
        state = dict(STATE, peer_queue_status=[])

        @asynccontextmanager
        async def snapshot():
            yield ws, state

        with patch.object(dashboard, "_snapshot", snapshot):
            self.assertIsNone(await dashboard.request_compile(NAME))
            ws.send_json.assert_not_called()
            state.update(STATE)
            state["firmware_jobs"] = [dict(configuration=NAME, status="running")]
            with self.assertRaises(Problem):
                await dashboard.request_compile(NAME)
            ws.send_json.assert_not_called()
            state["firmware_jobs"] = []
            ws.receive_json.side_effect = TimeoutError()
            with self.assertRaisesRegex(Problem, "not confirmed"):
                await dashboard.request_compile(NAME)
            ws.send_json.assert_awaited_once()

    async def test_missing_device_no_dispatch(self):
        b = app.Bridge(dict(repository="user/repo",github_token="fake"))
        b.dashboard.check = AsyncMock(side_effect=Problem("missing device"))
        b.remote.github = AsyncMock()
        with patch.object(app, "IDENTITY", Path(__file__)):
            b.builds.request("not-a-device.yaml")
            await b.builds.wait()
            self.assertEqual(b.status()["result"], "missing device")
        b.remote.github.assert_not_awaited()

    async def test_disabled_cache(self):
        b = app.Bridge({"cache_enabled":False})
        b.remote.github = AsyncMock(return_value={"workflow_run_id":100})
        draft = github_api.Draft(b.remote.api, 42, "esp-build-" + "0"*32)
        await b.remote.dispatch("master", draft, "a"*64)
        self.assertEqual(b.remote.github.await_args.args[2]["inputs"]["use_cache"], "false")
        self.assertEqual(b.remote.github.await_args.args[2]["ref"],"master")

    async def test_no_public_dispatch(self):
        b = app.Bridge({})
        b.remote.github = AsyncMock(return_value={"private": False})
        with self.assertRaises(Problem):
            await b.remote.compile({}, b"payload", AsyncMock(), AsyncMock())
        b.remote.github.assert_awaited_once_with("GET", "")
