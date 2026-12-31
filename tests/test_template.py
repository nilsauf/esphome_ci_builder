"""Exercise GitHub setup through Ingress and from a source installation."""
from html import unescape
from pathlib import Path
import re
import shlex
import secrets
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import yaml
from bridge import app

URL = "/esphome-build-repo.zip"
ROOT = Path(__file__).resolve().parents[1]


def request(path, remote="172.30.32.2"):
    return SimpleNamespace(method="GET", path=path, remote=remote, headers={})


class Template(unittest.IsolatedAsyncioTestCase):
    async def test_fresh_addon_offers_github_setup_without_a_repository_download(self):
        bridge = app.Bridge({})

        async def ingress(req):
            return await bridge.handle(req.clone(remote="172.30.32.2"))

        server = web.Application()
        server.router.add_get("/{path:.*}", ingress)
        async with TestClient(TestServer(server)) as client:
            response = await client.get("/")
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            home = await response.text()
            self.assertIn("Create build repository", home)
            self.assertIn("Create GitHub token", home)
            for path in (URL, "/options.json"):
                self.assertEqual((await client.get(path)).status, 404)
        self.assertFalse(bridge.builds.active)
        self.assertIsNone(bridge.status()["run"])
        with self.assertRaises(web.HTTPForbidden):
            await bridge.handle(request("/", remote="127.0.0.1"))

    async def test_setup_guide_matches_ingress(self):
        token = secrets.token_urlsafe(24)
        configured = app.Bridge(dict(repository="team/private", github_token=token))
        home = (await app.Bridge({}).handle(request("/"))).text
        restarted = (await configured.handle(request("/"))).text
        self.assertNotIn(token, restarted)
        self.assertEqual(home, restarted)
        self.assertIn('<html lang="en">', home)
        self.assertNotIn(URL, home)
        links = {label: unescape(href) for href, label in re.findall(r'<a [^>]*href="([^"]+)"[^>]*>([^<]+)</a>', home)}
        version = yaml.safe_load((ROOT / "bridge/config.yaml").read_text())["version"]
        self.assertEqual(links["examples/probe.yaml"],
                         f"https://github.com/nilsauf/esphome_ci_builder/blob/v{version}/examples/probe.yaml")
        guides = ((ROOT / "bridge/DOCS.md").read_text(), (ROOT / "README.md").read_text())
        for guide in (home, *guides):
            after_check = guide.split("Check GitHub", 1)[1]
            self.assertRegex(after_check, "first remote build.*add-on token.*write access")
            for step in ("Open workflow", "Run workflow", "default branch", "release_id", "channel",
                         "bridge_public", "45-minute", "GITHUB_TOKEN", "runner minutes"):
                self.assertIn(step, after_check)
            for step in ("latest ESPHome CI Builder add-on", "Only select repositories",
                         "Actions → Read and write", "Contents → Read and write", "Install → Manual download"):
                self.assertIn(step, guide)
        for guide in guides:
            for label in ("Create build repository", "Create GitHub token", "examples/probe.yaml"):
                self.assertIn(f"[{label}]({links[label]})", guide)
            self.assertNotIn("GitHub Desktop", guide)
            self.assertNotIn(URL, guide)
        options = yaml.safe_load((ROOT / "bridge/translations/en.yaml").read_text())["configuration"]
        for key, action in (("repository", "Create build repository"), ("github_token", "Create GitHub token")):
            self.assertIn(options[key]["name"], home)
            self.assertIn(action, options[key]["description"])
        self.assertIn("latest ESPHome CI Builder add-on", options["repository"]["description"])

    def test_source_installation_serves_the_dashboard_without_an_archive(self):
        source = ROOT / "bridge"
        self.assertFalse(list(source.glob("*.zip")))
        with tempfile.TemporaryDirectory() as tmp:
            # Use only files installed by Docker, with the flat imports used by the entrypoint.
            image = Path(tmp)
            for line in (source / "Dockerfile").read_text().splitlines():
                if not line.startswith("COPY ") or "--from=" in line:
                    continue
                args = shlex.split(line)
                dest = image / args[-1]
                dest.mkdir(parents=True, exist_ok=True)
                for filename in args[1:-1]:
                    (dest / Path(filename).name).write_bytes((source / filename).read_bytes())
            self.assertFalse(list(image.rglob("*.zip")))
            check = """
import asyncio
from types import SimpleNamespace
import app, compiler, receiver, smoke

bridge = app.Bridge({})
for path in ("/", "/ui.js", "/ui.css"):
    request = SimpleNamespace(method="GET", path=path, remote="172.30.32.2")
    response = asyncio.run(bridge.handle(request))
    assert response.status == 200 and response.body
assert not bridge.status()["active"]
"""
            subprocess.run([sys.executable, "-B", "-c", check], cwd=image, check=True)
