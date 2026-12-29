"""Local history, cache management and dashboard routes."""
import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from bridge import app, cache_keys, history
from bridge.github_api import APIError

FILE = Path("peer/one/test.yaml")
REPO = "home/esp"


class Journal(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "build-history.json"

    def test_limit_order_privacy_and_duration(self):
        book = history.BuildHistory(self.path)
        with patch.object(book, "_save"):
            for i in range(1, history.KEEP + 1):
                with book.track(FILE, REPO, "Off"):
                    book.advance("return", i, "Off")
        with patch.object(history.time, "monotonic", side_effect=[100, 103, 113, 120]):
            with book.track(FILE, REPO, history.CHECKING):
                book.advance("compile", 101, "Toolchains")
                self.assertEqual(book.current()["duration"], 13)
                self.assertEqual(len(book.completed()), history.KEEP)
        items = history.BuildHistory(self.path).completed()
        self.assertEqual([r["run"] for r in items], list(range(101, 1, -1)))
        self.assertEqual(items[0]["duration"], 20)
        self.assertEqual(items[0]["short"], cache_keys.file_id(FILE)[:10])
        self.assertNotIn("digest", items[0])
        self.assertNotIn("peer/", self.path.read_text())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(book.names("home/another"), {})

    def test_legacy_cache_label_does_not_change_the_saved_record(self):
        book = history.BuildHistory(self.path)
        with book.track(FILE, REPO, "legacy label"):
            pass
        saved = self.path.read_bytes()
        row = history.BuildHistory(self.path).completed()[0]
        self.assertEqual(row["cache"], "Unknown")
        self.assertEqual(row["name"], FILE.name)
        self.assertIn(b"legacy label", saved)
        self.assertEqual(self.path.read_bytes(), saved)

    def test_restart_records_interruption_and_last_confirmed_time(self):
        book = history.BuildHistory(self.path)
        with book.track(FILE, REPO, history.CHECKING):
            with patch.object(book, "_elapsed", return_value=19):
                book.advance("prepare", 15, history.CHECKING)
            restarted = history.BuildHistory(self.path)
            self.assertIsNone(restarted.current())
            item = restarted.completed()[0]
            self.assertEqual(item["status"], "interrupted")
            self.assertEqual(item["duration"], 19)
            self.assertEqual(item["cache"], "Unknown")
            self.assertEqual(history.BuildHistory(self.path).completed(), [item])

    def test_invalid_or_unwritable_file_does_not_prevent_build(self):
        for text in ("{", "{}", '["bad"]', '[{"unknown":1}]'):
            self.path.write_text(text)
            self.assertTrue(history.BuildHistory(self.path).warning)
        book = history.BuildHistory(self.path.parent / "missing" / "data")
        with book.track(FILE, REPO, "Off"):
            book.advance("return", 1, "Off")
        self.assertTrue(book.warning)
        self.assertEqual(book.completed()[0]["status"], "success")


class Monitor(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(app, "IDENTITY", self.root / "identity.json"))
        self.b = app.Bridge(dict(repository=REPO, github_token="private-token"))
        self.remote = self.b.remote
        self.remote.branch = AsyncMock(return_value="stable")
        self.remote.github = AsyncMock(side_effect=APIError(403))

    def entry(self, num, file=FILE, group="tools"):
        ns = self.b.registry().select(file)["namespace"]
        return dict(id=num, ref="refs/heads/stable", size_in_bytes=10,
                    last_accessed_at="2026-03-10T10:00:00Z",
                    key=f"{ns}-{'1'*64}-{group}-{num}-1-0123456789abcdef")

    async def test_sizes_include_only_valid_installation_and_ref_across_pages(self):
        with self.b.history.track(FILE, REPO, "Off"):
            self.b.history.advance("return", 42, "Off")
        other = Path("peer/two/test.yaml")
        rows = [self.entry(i) for i in range(1, 101)]
        rows += [rows[0], self.entry(102, other), self.entry(103, group="objects"),
                 dict(self.entry(104), ref="refs/heads/another"), dict(self.entry(105), key=None),
                 dict(self.entry(106), key="unrelated"), dict(self.entry(107), id=False),
                 self.entry(108, group="unexpected"), None]
        rows[101]["last_accessed_at"] = "2026-04-10T10:00:00Z"
        rows.append(dict(rows[0], id=109, key=rows[0]["key"].replace(
            self.b.registry().prefix, "esp-v3-"+"0"*24+"-")))
        pages = []

        async def service(method, path):
            self.assertEqual(method, "GET")
            if path == "cache/usage":
                return {"active_caches_size_in_bytes": 2048}
            if path == "cache/storage-limit":
                return {"max_cache_size_gb": 10}
            self.assertTrue(path.startswith("caches?"))
            query = parse_qs(path.split("?")[1])
            self.assertEqual(query["key"], [self.b.registry().prefix])
            page = int(query["page"][0])
            pages.append(page)
            return {"actions_caches": rows[(page-1)*100:page*100], "total_count": len(rows)}

        self.remote.github = service
        data = await self.b.overview.read()
        self.assertFalse(data["error"])
        self.assertEqual(pages, [1, 2])
        self.assertEqual((data["tools"], data["objects"], data["total"]), (1010, 10, 1020))
        self.assertEqual((data["repo_bytes"], data["limit_gb"]), (2048, 10))
        unknown, known = data["files"]
        self.assertIsNone(unknown["name"])
        self.assertEqual((known["entries"], known["name"]), (101, FILE.name))
        self.assertNotEqual(unknown["short"], known["short"])
        self.assertNotIn(self.b.registry().prefix, json.dumps(data))
        self.assertNotIn(cache_keys.file_id(FILE), json.dumps(data))

    async def test_query_is_read_only_even_without_key_or_optional_permissions(self):
        snapshot = await self.b.overview.read()
        self.assertEqual(snapshot["files"], [])
        self.assertIsNone(snapshot["limit_gb"])
        self.assertIsNone(snapshot["repo_bytes"])
        self.assertFalse(snapshot["error"])
        self.assertFalse(list(self.root.iterdir()))

    async def test_refresh_throttling_and_last_good_values(self):
        self.remote.cache_entries = AsyncMock(return_value=[self.entry(3)])
        view = self.b.overview
        a, b = await asyncio.gather(view.read(), view.read(refresh=True))
        self.assertEqual(a, b)
        self.remote.cache_entries.assert_awaited_once()
        view._last -= 12
        await view.read()
        self.remote.cache_entries.assert_awaited_once()
        self.remote.cache_entries.return_value = [dict(self.entry(1), size_in_bytes=-2)]
        stale = await view.read(refresh=True)
        self.assertIn("size", stale["error"])
        self.assertEqual(stale["total"], 10)
        self.assertEqual(stale["checked"], a["checked"])
        self.remote.cache_entries.return_value = []
        view._last -= 65
        self.assertEqual((await view.read())["total"], 0)
        self.assertEqual(self.remote.cache_entries.await_count, 3)
        view.invalidate()
        await view.read()
        self.assertEqual(self.remote.cache_entries.await_count, 4)
        view.reset()
        self.remote.branch.side_effect = RuntimeError("private-token")
        unavailable = await view.read()
        self.assertNotIn("total", unavailable)
        self.assertNotIn("private-token", unavailable["error"])

    async def test_reset_while_fetching_cannot_repopulate_the_old_cache(self):
        view = self.b.overview
        old = self.entry(42)

        async def invalidate(*_):
            view.reset()
            (self.root / "build-cache.key").unlink()
            return [old]

        self.remote.cache_entries = invalidate
        self.assertEqual((await view.read())["files"], [])
        self.assertFalse((self.root / "build-cache.key").exists())

    async def cache_client(self):
        async def ingress(req):
            return await self.b.handle(req.clone(remote="172.30.32.2"))

        server = web.Application()
        server.router.add_route("*", "/{path:.*}", ingress)
        client = await self.enterAsyncContext(TestClient(TestServer(server)))
        client.session.headers["X-Bridge-CSRF"] = self.b.csrf
        return client

    async def test_delete_one_then_all_preserves_other_branches_and_installations(self):
        other = Path("peer/two/test.yaml")
        with self.b.history.track(FILE, REPO, "Off"):
            self.b.history.advance("return", 42, "Off")
        before = self.b.registry().select(FILE)
        unchanged = self.b.registry().select(other)
        saved = self.b.history.path.read_bytes()
        rows = [self.entry(1), self.entry(2, group="objects"), self.entry(3, other),
                dict(self.entry(4), ref="refs/heads/another"), dict(self.entry(5), key="unrelated"),
                dict(self.entry(6), key=self.entry(6)["key"].replace(
                    self.b.registry().prefix, "esp-v3-"+"0"*24+"-"))]
        deleted = []

        async def github(method, path):
            if method == "GET" and path.startswith("caches?"):
                # GitHub may return stale or imprecisely filtered results.
                return {"actions_caches": [r for r in rows if r["id"] not in deleted]}
            if method == "GET":
                raise APIError(403)
            self.assertEqual(method, "DELETE")
            self.assertNotEqual(before, self.b.registry().select(FILE))
            deleted.append(int(path.split("/")[1]))

        self.remote.github = github
        client = await self.cache_client()
        first = await (await client.get("/cache")).json()
        self.assertEqual(len(first["files"]), 2)
        named = next(f for f in first["files"] if f["name"])
        single = {"scope": "yaml", "delete_id": named["delete_id"]}
        response = await client.post("/cache/clear", json=single)
        self.assertEqual(response.status, 200)
        self.assertEqual(await response.json(), {"deleted": 2})
        self.assertEqual(deleted, [1, 2])
        self.assertEqual(unchanged, self.b.registry().select(other))
        self.assertEqual((await client.post("/cache/clear", json=single)).status, 409)
        second = await (await client.get("/cache")).json()
        self.assertIsNone(second["files"][0]["name"])
        self.assertEqual(second["total"], 10)
        response = await client.post("/cache/clear", json={"scope": "all", "delete_id": second["delete_all_id"]})
        self.assertEqual(await response.json(), {"deleted": 1})
        self.assertNotEqual(unchanged, self.b.registry().select(other))
        self.assertEqual(deleted, [1, 2, 3])
        self.assertEqual(self.b.history.path.read_bytes(), saved)
        self.assertFalse(self.b.builds.busy)
        empty = await (await client.get("/cache")).json()
        self.assertEqual(empty["files"], [])
        self.assertNotIn("delete_all_id", empty)

    async def test_clear_requires_ingress_csrf_explicit_scope_and_fresh_selection(self):
        self.remote.cache_entries = AsyncMock(return_value=[self.entry(11)])
        self.remote.purge = AsyncMock()
        client = await self.cache_client()
        path = "/cache/clear"
        before = self.b.registry().select(FILE)
        snapshot = await (await client.get("/cache")).json()
        f = snapshot["files"][0]
        self.assertIsNone(f["name"])
        target = dict(scope="yaml", delete_id=f["delete_id"])
        with self.assertRaises(web.HTTPForbidden):
            await self.b.handle(SimpleNamespace(remote="127.0.0.1", method="POST", path=path))
        self.assertEqual((await client.get(path)).status, 404)
        self.assertEqual((await client.post(path, headers={"X-Bridge-CSRF": "bad"}, json=target)).status, 403)
        self.assertEqual((await client.post(path, data="{")).status, 400)
        for bad in [{}, [], {"scope":"all"}, {"delete_id":f["delete_id"]},
                    dict(target, scope="*"), dict(target, prefix=self.b.registry().prefix),
                    dict(target, delete_id=None), dict(target, delete_id="")]:
            self.assertEqual((await client.post(path, json=bad)).status, 400)
        for bad in [dict(target, scope="all"), dict(target, delete_id=snapshot["delete_all_id"]),
                    dict(target, delete_id=f["short"]), dict(target, delete_id=cache_keys.file_id(FILE))]:
            self.assertEqual((await client.post(path, json=bad)).status, 409)
        self.b.overview._last -= 121
        self.assertEqual((await client.post(path, json=target)).status, 409)
        self.remote.cache_entries.side_effect = APIError(403)
        stale = await (await client.get("/cache")).json()
        self.assertTrue(stale["error"])
        self.assertEqual((await client.post(path, json=target)).status, 409)
        self.assertEqual(before, self.b.registry().select(FILE))
        self.remote.purge.assert_not_awaited()

    async def test_busy_or_changed_branch_rejects_clear_before_rotation(self):
        self.remote.cache_entries = AsyncMock(return_value=[self.entry(6)])
        self.remote.purge = AsyncMock()
        before = self.b.registry().select(FILE)
        client = await self.cache_client()
        snapshot = await self.b.overview.read()
        target = dict(scope="all", delete_id=snapshot["delete_all_id"])
        async with self.b.builds.maintenance():
            self.assertTrue(self.b.status()["busy"])
            async with asyncio.timeout(2):
                response = await client.post("/cache/clear", json=target)
            self.assertEqual(response.status, 409)
        self.remote.branch.return_value = "new-default"
        self.assertEqual((await client.post("/cache/clear", json=target)).status, 409)
        self.assertEqual(before, self.b.registry().select(FILE))
        self.remote.purge.assert_not_awaited()

    async def test_failed_delete_blocks_old_cache_and_allows_retry_for_unknown_file(self):
        self.remote.cache_entries = AsyncMock(return_value=[self.entry(17)])
        self.remote.purge = AsyncMock(side_effect=[RuntimeError("private-token"), 1])
        client = await self.cache_client()
        before = self.b.registry().select(FILE)
        for expected in [502, 200]:
            snapshot = await (await client.get("/cache")).json()
            target = dict(scope="yaml", delete_id=snapshot["files"][0]["delete_id"])
            response = await client.post("/cache/clear", json=target)
            self.assertEqual(response.status, expected)
            result = await response.json()
            if expected == 502:
                self.assertIn("invalidated", result["error"])
                self.assertNotIn("private-token", result["error"])
            self.assertNotEqual(before, self.b.registry().select(FILE))
            self.assertEqual(self.remote.purge.await_args.args[0],
                             self.b.registry().prefix + cache_keys.file_id(FILE) + "-")
            self.assertFalse(self.b.builds.busy)
        self.assertEqual(result["deleted"], 1)

    async def test_ingress_routes_and_no_credentials_in_monitor_data(self):
        with self.b.history.track(FILE, REPO, "Off"):
            self.b.history.advance("return", 123, "Off")

        async def ingress(req):
            return await self.b.handle(req.clone(remote="172.30.32.2"))

        server = web.Application()
        server.router.add_get("/{path:.*}", ingress)
        async with TestClient(TestServer(server)) as client:
            for path, mime in [("/", "text/html"), ("/ui.js", "text/javascript"),
                               ("/ui.css", "text/css"), ("/status", "application/json"),
                               ("/history", "application/json"), ("/cache?refresh=1", "application/json")]:
                with self.assertRaises(web.HTTPForbidden):
                    await self.b.handle(SimpleNamespace(remote="127.0.0.1", method="GET", path=path))
                response = await client.get(path)
                self.assertEqual(response.status, 200)
                self.assertEqual(response.content_type, mime)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                text = await response.text()
                self.assertNotIn("private-token", text)
                if path == "/history":
                    self.assertEqual(json.loads(text)["items"], self.b.status()["recent"])
                    self.assertNotIn(self.b.csrf, text)
            for path in ("/history.py", "/options.json", "/build-history.json", "/build-cache.key"):
                self.assertEqual((await client.get(path)).status, 404)
