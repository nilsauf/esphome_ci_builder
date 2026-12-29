"""Per-file cache identities, rotation, native cleaning and GitHub deletion."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs

import build_cache
from bridge import app, compiler, cache_keys as keys, transfer as t


class YamlCache(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = tempfile.TemporaryDirectory()
        self.addCleanup(stack.cleanup)
        self.root = Path(stack.name)
        ident = patch.object(app, "IDENTITY", self.root / "identity.json")
        ident.start()
        self.addCleanup(ident.stop)
        self.b = app.Bridge({})
        self.b.remote.branch = AsyncMock(return_value="release/test")
        self.a, self.other = "peer/one/test.yaml", "peer/two/test.yaml"

    def test_isolation_and_persistence(self):
        b = self.b
        before = b.registry().select(self.a)
        self.assertNotEqual(before["cache_key"], app.cache_secret())
        self.assertNotIn("test.yaml", str(before))
        for name in (self.other, "different/one/test.yaml", "peer/one/test.yml",
                     "peer/one/Test.yaml"):
            another = b.registry().select(name)
            self.assertNotEqual(before["namespace"], another["namespace"])
            self.assertNotEqual(before["cache_key"], another["cache_key"])
        self.assertEqual(before, b.registry().select(self.a))
        original_other = b.registry().select(self.other)
        b.registry().rotate(self.a)
        restarted = app.Bridge({})
        after = restarted.registry().select(self.a)
        self.assertNotEqual(before["namespace"], after["namespace"])
        self.assertNotEqual(before["cache_key"], after["cache_key"])
        self.assertEqual(original_other, restarted.registry().select(self.other))
        self.assertEqual(restarted.registry().path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("test.yaml", restarted.registry().path.read_text())
        self.assertRegex(b.registry().rotate(None), "^"+keys.INSTALL+"$")
        self.assertNotEqual(after, b.registry().select(self.a))
        self.assertNotEqual(original_other, b.registry().select(self.other))

    async def test_purge_pages_both_groups_and_all_image_versions(self):
        b = self.b
        scope = b.registry().select(self.a)["namespace"]
        second = b.registry().select(self.other)["namespace"]
        prefix = b.registry().rotate(self.a)
        ref = "refs/heads/release/test"
        def item(cid, ns=scope):
            kind = "tools" if cid % 2 else "objects"
            key = f"{ns}-{cid:064x}-{kind}-{cid}-1-0123456789abcdef"
            return {"id":cid,"ref":ref,"key":key}
        rows = [item(i) for i in range(1,105)]
        rows += [item(800,second), dict(item(801),ref="refs/heads/unrelated"),
                 dict(item(802),key=prefix+"other"), dict(item(803),key="esp-v2-other"),
                 dict(item(804),id="../other"),dict(item(805),id=True)]
        pages, deleted = [], []
        async def service(method, url):
            if method == "GET":
                self.assertFalse(deleted)
                args = parse_qs(url.split("?")[1])
                self.assertEqual(args["ref"],[ref])
                self.assertEqual(args["key"],[prefix])
                page = int(args["page"][0])
                pages.append(page)
                return {"actions_caches":rows[(page-1)*100:page*100], "total_count":len(rows)}
            self.assertEqual(method,"DELETE")
            deleted.append(url)
        b.remote.github = service
        self.assertEqual(await b.remote.purge(prefix),104)
        self.assertEqual(pages,[1,2])
        self.assertEqual(deleted,[f"caches/{i}" for i in range(1,105)])

    def test_mirror_original_clean_exactly_once(self):
        with patch.object(compiler.subprocess,"run",return_value=MagicMock(returncode=0)) as run, \
             patch.object(compiler,"clean_remote",AsyncMock(return_value=0)) as clean:
            argv = ["esphome","--dashboard","clean",str(t.ROOT/self.a)]
            self.assertEqual(compiler.main(["--mirror-clean",*argv]),0)
            run.assert_called_once_with(argv,check=False)
            self.assertEqual(clean.await_args.args[0],t.ROOT/self.a)
            clean.reset_mock()
            self.assertEqual(compiler.main(["--mirror-clean","esphome","clean"]),1)
            clean.assert_not_awaited()
            self.assertEqual(compiler.main(["--mirror-clean","esphome","clean-all"]),0)
            self.assertIs(clean.await_args.args[0], compiler.CLEAN_ALL)

    async def test_no_mix_or_restore_on_disabled_cache(self):
        with patch.dict(os.environ, {"RUNNER_TEMP":str(self.root),"CACHE_SCOPE":"1"*64}), \
             patch.object(build_cache,"action") as transfer:
            manager = build_cache.Workspace(self.root,False)
            request = {"file":keys.file_id(self.a)}
            async with manager.for_build(request) as build:
                self.assertIsNone(build.hits)
                (build.cache_dir / "test").write_text("stale")
                build.commit()
            async with manager.for_build(request) as build:
                self.assertFalse((build.cache_dir / "test").exists())
            await manager.close()
            transfer.assert_not_called()
            manager = build_cache.Workspace(self.root,True)
            with self.assertRaises(ValueError):
                async with manager.for_build({**request, **self.b.registry().select(self.other)}):
                    self.fail("mismatched cache accepted")
            transfer.assert_not_called()

    def test_only_explicit_receiver_clean_all_can_reset_all(self):
        with patch.object(compiler.subprocess, "run", return_value=MagicMock(returncode=0)) as run, \
             patch.object(compiler, "clean_remote", AsyncMock(return_value=0)) as clean:
            for argv in (["python3", "helper.py", "clean-all"],
                         ["esphome", "logs", "--device", "clean-all"],
                         ["esphome", "clean-all", "--help"]):
                self.assertEqual(compiler.main(["--mirror-clean", *argv]), 1)
            run.assert_not_called()
            clean.assert_not_awaited()
            for verb in ("clean", "clean-all"):
                args = ["esphome", verb, str(t.ROOT/self.a), "/other/device.yaml"]
                self.assertEqual(compiler.main(["--mirror-clean", *args]), 1)
                clean.assert_not_awaited()
            args = ["python3", "-m", "esphome", "clean-all", str(t.ROOT/self.a)]
            self.assertEqual(compiler.main(["--mirror-clean", *args]), 0)
            self.assertEqual(clean.await_args.args[0], t.ROOT/self.a)
            args = ["esphome", "--dashboard", "clean-all", str(t.ROOT.parent.parent)]
            self.assertEqual(compiler.main(["--mirror-clean", *args]), 0)
            self.assertIs(clean.await_args.args[0], compiler.CLEAN_ALL)

    async def test_cancelled_and_uncommitted_work_is_never_reused(self):
        import asyncio
        with patch.dict(os.environ, {"RUNNER_TEMP":str(self.root),"CACHE_SCOPE":"1"*64}), \
             patch.object(build_cache, "action") as transfer:
            manager = build_cache.Workspace(self.root, True)
            request = {"file":keys.file_id(self.a), **self.b.registry().select(self.a)}
            async with manager.for_build(request) as build:
                (build.cache_dir / "idf").mkdir()
                (build.cache_dir / "idf/sdk").write_text("initial")
                build.commit()
            entered = asyncio.Event()

            async def interrupt():
                async with manager.for_build(request) as build:
                    self.assertIn("tools", build.hits)
                    (build.cache_dir / "idf/sdk").write_text("partial")
                    build.commit()
                    entered.set()
                    await asyncio.Event().wait()

            task = asyncio.create_task(interrupt())
            async with asyncio.timeout(3):
                await entered.wait()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            async with manager.for_build(request) as build:
                self.assertFalse((build.cache_dir / "idf/sdk").exists())
                (build.cache_dir / "uncommitted").write_text("partial")
            async with manager.for_build(request) as build:
                self.assertFalse((build.cache_dir / "uncommitted").exists())
            await manager.close()
            self.assertTrue(all(call.args[0] == "restore" for call in transfer.call_args_list))

    def test_shared_cache_key_contract(self):
        import json
        import re
        data = json.loads(Path(__file__).with_name("cache_keys.json").read_text())
        for valid, changes in data["cases"]:
            with self.subTest(changes=changes):
                parts = {**data["base"], **changes}
                fields = [parts[name] for name in data["order"]]
                entry = "-".join(fields)
                self.assertEqual(bool(re.fullmatch(keys.ENTRY, entry)), valid)
                if valid:
                    request = {"file": parts["yaml"], "cache_key": "a"*64,
                               "namespace": "-".join(fields[:4])}
                    identity = keys.CacheIdentity.from_request(request, True)
                    prefix = identity.prefix(parts["scope"], parts["group"])
                    self.assertEqual(entry, prefix + "-".join(fields[6:]))
