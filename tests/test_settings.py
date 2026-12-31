"""Public Home Assistant schema, local boundaries and encrypted runner settings."""
from contextlib import asynccontextmanager
from dataclasses import asdict
import json
from pathlib import Path
import re
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, call

import yaml

from bridge import app
from bridge.common import Problem
from bridge.github_api import APIError
from bridge.settings import BuildOptions, Settings
from test_automation import NAME, STATE


ROOT = Path(__file__).resolve().parents[1]
CONFIG = yaml.safe_load((ROOT / "bridge/config.yaml").read_text())


class Options(unittest.TestCase):
    def test_addon_identity(self):
        name, slug, version = CONFIG["name"], CONFIG["slug"], CONFIG["version"]
        self.assertEqual(slug, "esphome_ci_builder")
        self.assertEqual(name, "ESPHome CI Builder")
        home = (ROOT / "bridge/index.html").read_text()
        self.assertIn(f"<title>{name}</title>", home)
        self.assertIn(f"<footer>{name} · {version}", home)
        for path in ("README.md", "bridge/DOCS.md"):
            guide = (ROOT / path).read_text()
            self.assertEqual(guide.splitlines()[0], f"# {name} {version}")
            self.assertIn(f"`{slug}/`", guide)

    def test_form_defaults_and_old_installation(self):
        defaults = asdict(Settings.parse({}))
        defaults.update(defaults.pop("build"))
        self.assertEqual(defaults, CONFIG["options"])
        self.assertEqual(defaults.keys(), CONFIG["schema"].keys())
        self.assertEqual(CONFIG["ingress_port"], 0)
        self.assertEqual(Settings.parse(defaults), Settings())
        old = dict(repository="test/esp", github_token="old-token",
                   cache_enabled=False, esphome_slug="dev_builder", listen_lan=False)
        settings = Settings.parse(dict(old, obsolete_key="ignored"))
        self.assertEqual(settings, Settings(**old))
        self.assertEqual(settings.build.job_minutes, 45)
        self.assertEqual(settings.build.transfer_seconds, 1800)
        self.assertEqual(Settings.parse({"github_token":None, "repository":None}), Settings())

    def test_english_configuration_labels(self):
        translations = ROOT / "bridge/translations"
        self.assertEqual({p.name for p in translations.glob("*.yaml")}, {"en.yaml"})
        labels = yaml.safe_load((translations / "en.yaml").read_text())["configuration"]
        self.assertEqual(labels.keys(), CONFIG["schema"].keys())
        for entry in labels.values():
            self.assertTrue(entry["name"] and entry["description"])

    def test_numeric_limits(self):
        for key, schema in CONFIG["schema"].items():
            if schema.startswith("match("):
                self.assertRegex(CONFIG["options"][key], schema[6:-1])
            if not schema.startswith("int("):
                continue
            with self.subTest(key=key):
                lo, hi = map(int, re.findall(r"[0-9]+", schema))
                for n in (lo, hi):
                    Settings.parse({key:n})
                for n in (lo-1, hi+1, True, None, "12", 12.5):
                    with self.assertRaisesRegex(Problem, key):
                        Settings.parse({key:n})

    def test_bad_values_are_rejected_without_echoing_credentials(self):
        for field, values in {
            "workflow_file":["", "dir/job.yml", "../job.yml", ".github/workflows/test.yml",
                             "bad.yml?foo", "a%2fb.yml", "job.yml#token", "no", 42, None],
            "esphome_slug":["../slug", "a b", None],
            "cache_mode":["", "none", "../tools", 1],
            "listen_lan":["false"], "direct_build_enabled":[1], "cache_enabled":[None]
        }.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    with self.assertRaises(Problem) as failure:
                        app.Bridge({"github_token":"never-echo", field:value})
                    self.assertNotIn("never-echo", str(failure.exception))

    def test_runner_options_strict_allowlist(self):
        settings = Settings.parse({"github_token":"never-echo", "repository":"user/test",
                                   "compile_process_limit":3, "cache_mode":"objects"})
        data = settings.build.payload()
        self.assertEqual(set(data), {"ccache_size_mb", "cache_mode", "compile_process_limit",
                                     "log_interval_seconds", "build_timeout_minutes"})
        self.assertEqual(BuildOptions.from_payload(data), settings.build)
        for malformed in (None, {}, [], dict(data, github_token="x"), dict(data, cache_mode="bad"),
                          dict(data, ccache_size_mb=True), dict(data, log_interval_seconds=0)):
            with self.assertRaises(Problem):
                BuildOptions.from_payload(malformed)
        self.assertNotIn("never-echo", repr(settings) + json.dumps(settings.public()))
        self.assertNotIn("github_token", settings.public())

    def test_limits_match_workflow(self):
        path = ROOT / ".github/workflows" / Settings().workflow_file
        flow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        param = flow["on"]["workflow_dispatch"]["inputs"]["job_timeout_minutes"]
        self.assertEqual(param["type"], "number")
        self.assertEqual(int(param["default"]), BuildOptions().job_minutes)
        expression = flow["jobs"]["builder"]["timeout-minutes"]
        # GitHub can pass a numeric dispatch input as text. Convert the entire result.
        self.assertRegex(expression, r"^\$\{\{\s*fromJSON\(.+\)\s*\}\}$")
        self.assertIn("inputs.job_timeout_minutes", expression)
        for n in (5, 25, 60):
            opts = BuildOptions(build_timeout_minutes=n)
            self.assertEqual(opts.transfer_seconds, (n+5)*60)
            self.assertEqual(opts.job_minutes, n+20)
            self.assertIn(str(opts.job_minutes), expression)


class Integration(unittest.IsolatedAsyncioTestCase):
    async def test_custom_workflow_is_checked_and_dispatched(self):
        bridge = app.Bridge({"workflow_file":"team-build.yaml", "build_timeout_minutes":60})
        remote = bridge.remote
        remote.github = AsyncMock(side_effect=[{"private":True, "default_branch":"stable"},
                                                {"state":"active"},{"workflow_run_id":11}])
        remote.api.api = AsyncMock(return_value=[])
        await remote.check()
        draft = SimpleNamespace(number=8, name="esp-build-"+"1"*32)
        await remote.dispatch("stable", draft, "a"*64)
        self.assertEqual(remote.github.await_args_list[1], call("GET","workflows/team-build.yaml"))
        method, path, body = remote.github.await_args.args
        self.assertEqual((method, path), ("POST", "workflows/team-build.yaml/dispatches"))
        self.assertEqual(body["inputs"]["job_timeout_minutes"], "80")
        self.assertEqual(body["return_run_details"], True)
        self.assertEqual(body["ref"], "stable")

    async def test_incompatible_workflow_explains_upgrade(self):
        bridge = app.Bridge({})
        bridge.remote.github = AsyncMock(side_effect=APIError(422))
        draft = SimpleNamespace(number=8, name="esp-build-"+"1"*32)
        with self.assertRaisesRegex(Problem, "build repository together"):
            await bridge.remote.dispatch("main", draft, "a"*64)
        bridge.remote.github.assert_awaited_once()

    async def test_disabled_direct_mode_blocks_both_endpoints(self):
        b = app.Bridge({"direct_build_enabled":False})
        b.dashboard.devices = AsyncMock()
        b.dashboard.check = AsyncMock()
        for method,path in (("GET","/devices"),("POST","/build")):
            req = SimpleNamespace(remote="172.30.32.2", method=method, path=path,
                                  headers={"X-Bridge-CSRF": b.csrf})
            with self.assertRaises(app.web.HTTPForbidden):
                await b.handle(req)
        b.dashboard.devices.assert_not_awaited()
        b.dashboard.check.assert_not_awaited()
        self.assertFalse(b.builds.busy)

    async def test_new_port_required_during_check_and_submission(self):
        b = app.Bridge({"build_port":16123})
        ws = AsyncMock()
        state = dict(STATE, pairings=[dict(STATE["pairings"][0])])

        @asynccontextmanager
        async def snapshot():
            yield ws, state

        b.dashboard._snapshot = snapshot
        for action in (b.dashboard.check, b.dashboard.request_compile):
            with self.assertRaisesRegex(Problem, "16123"):
                await action(NAME)
        ws.send_json.assert_not_called()
        state["pairings"][0]["receiver_port"] = 16123
        ws.receive_json.return_value = {"message_id":"c","result":{"job_id":"77"}}
        await b.dashboard.check(NAME)
        self.assertEqual(await b.dashboard.request_compile(NAME), "77")
