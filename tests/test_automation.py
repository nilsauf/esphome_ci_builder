import asyncio
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock
from aiohttp import web
from aiohttp.test_utils import TestServer
from bridge import app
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
            self.assertEqual(app.parse_repository(raw), "user/repo")
        b = app.Bridge({"repository": "https://github.com/user/repo.git",
                        "github_token":"secret-test"})
        self.assertEqual(b.status()["repo"],"user/repo")
        self.assertNotIn("secret-test", json.dumps(b.status()))

    def test_forbidden_urls(self):
        for invalid in ("http://github.com/x/y", "https://github.com.evil.example/a/b",
                        "https://token@github.com/u/r", "https://github.com/u/r?token=test",
                        "https://github.com/u/..", "u/.git", "a/b/c", "x/y#test"):
            self.assertEqual(app.parse_repository(invalid), "")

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
            async with dashboard.snapshot() as (ws, state):
                self.assertEqual(await dashboard.compile(ws, state, NAME), "42")
            self.assertEqual(calls, ["subscribe_events"]*3+["firmware/compile"])

    async def test_wait_for_peer(self):
        ws = AsyncMock()
        self.assertIsNone(await Dashboard("test").compile(ws, dict(STATE,peer_queue_status=[]),NAME))
        ws.send_json.assert_not_called()

    async def test_missing_device_no_dispatch(self):
        b = app.Bridge(dict(repository="user/repo",github_token="fake"))
        b.requested = "not-a-device.yaml"
        b.dashboard.check = AsyncMock(side_effect=Problem("missing device"))
        b.github = AsyncMock()
        with patch.object(app, "IDENTITY", Path(__file__)):
            await b.run()
        b.github.assert_not_awaited()

    async def test_disabled_cache(self):
        b = app.Bridge({"cache_enabled":False})
        b.github = AsyncMock(side_effect=[{"private":True,"default_branch":"master"},
                                         {"workflow_run_id":100}])
        await b.dispatch("100.64.0.1")
        self.assertFalse(b.github.await_args.args[2]["inputs"]["use_cache"])
        self.assertEqual(b.github.await_args.args[2]["ref"],"master")

    async def test_no_public_dispatch(self):
        b = app.Bridge({})
        b.github = AsyncMock(return_value={"private": False})
        with self.assertRaises(Problem):
            await b.dispatch("100.64.0.1")
        b.github.assert_awaited_once_with("GET", "")
