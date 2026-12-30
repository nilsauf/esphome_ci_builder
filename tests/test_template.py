"""Verify what a user actually receives from the add-on, without GitHub."""
import asyncio
from io import BytesIO
from pathlib import Path
import runpy
import shlex
import secrets
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from zipfile import ZipFile

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import yaml
from bridge import app, repo_template as template

URL = "/esphome-build-repo.zip"
ROOT = Path(__file__).resolve().parents[1]


def request(path=URL, remote="172.30.32.2"):
    return SimpleNamespace(method="GET", path=path, remote=remote, headers={})


class Template(unittest.IsolatedAsyncioTestCase):
    async def test_fresh_addon_download(self):
        bridge = app.Bridge({})
        response = await bridge.handle(request())
        self.assertEqual(response.status, 200)
        self.assertEqual(response.content_type, "application/zip")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn('filename="esphome-build-repo.zip"',response.headers["Content-Disposition"])
        self.assertFalse(bridge.builds.active)
        self.assertIsNone(bridge.status()["run"])
        with self.assertRaises(web.HTTPForbidden):
            await bridge.handle(request(remote="127.0.0.1"))
        with self.assertRaises(web.HTTPNotFound):
            await bridge.handle(request("/options.json"))

    async def test_download_over_http(self):
        bridge = app.Bridge({})
        async def ingress(req):
            return await bridge.handle(req.clone(remote="172.30.32.2"))
        server = web.Application()
        server.router.add_get("/{path:.*}", ingress)
        async with TestClient(TestServer(server)) as client:
            response = await client.get(URL)
            self.assertEqual(response.status, 200)
            self.assertEqual(response.content_disposition.filename, URL[1:])
            self.assertEqual(await response.read(), template.download())

    async def test_no_settings_in_download(self):
        bridge = app.Bridge(dict(repository="private/" + secrets.token_hex(16),
                                 github_token=secrets.token_urlsafe(24)))
        other = app.Bridge({})
        response = await bridge.handle(request())
        self.assertEqual(response.body, (await other.handle(request())).body)
        self.assertEqual(response.body, template.download())
        with ZipFile(BytesIO(response.body)) as archive:
            self.assertIsNone(archive.testzip())
            expected = list(template.PROJECT) + ["bridge/" + n for n in template.ADDON]
            self.assertEqual(archive.namelist(),expected)
            for name in expected:
                self.assertFalse(Path(name).is_absolute())
                self.assertNotIn("..",Path(name).parts)
                self.assertNotIn(Path(name).name, {"options.json","secrets.yaml","identity.json",
                                                 "build-cache.key","cache-generations.json","build-history.json"})
                self.assertNotIn(bridge.remote.repo.encode(), archive.read(name))
                self.assertNotIn(bridge.remote.api.token.encode(), archive.read(name))
                self.assertNotIn(bridge.csrf.encode(), archive.read(name))
                if name == "bridge/config.yaml":
                    local = yaml.safe_load((ROOT / name).read_bytes())
                    local.pop("image", None)
                    self.assertEqual(yaml.safe_load(archive.read(name)), local)
                    continue
                self.assertEqual(archive.read(name),(ROOT/name).read_bytes(),
                                 f"Refresh template with python3 bridge/repo_template.py ({name})")

    async def test_guide_and_real_repo_layout(self):
        home = (await app.Bridge({}).handle(request("/"))).text
        docs = (ROOT / "bridge/DOCS.md").read_text()
        for guide in (home, docs, (ROOT / "README.md").read_text()):
            after_check = guide.split("Check GitHub", 1)[1]
            self.assertRegex(after_check, "first remote build.*add-on token.*write access")
            for step in ("Open workflow", "Run workflow", "default branch", "release_id", "channel",
                         "bridge_public", "45-minute", "GITHUB_TOKEN", "runner minutes"):
                self.assertIn(step, after_check)
        self.assertIn('href=".'+URL+'"',home)
        self.assertIn('<html lang="en">', home)
        for word in ["AGENTS.md", "LICENSE", ".github/workflows/esphome-remote.yml", ".github/workflows/tests.yml",
                     ".github/workflows/update-esphome.yml", ".github/scripts/update_esphome.py",
                     ".github/dependabot.yml", ".github/actions/build/", ".github/actions/remote/",
                     "runner.py","build_cache.py","bridge/","examples/", "repo-assets.zip",
                     "Contents → Read and write","release_id",
                     "Actions → Read and write","Keep this code private","Check GitHub"]:
            self.assertIn(word, home)
            self.assertIn(word, docs)
        payload = template.download()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            with ZipFile(BytesIO(payload)) as archive:
                archive.extractall(repo)
            self.assertEqual((repo / "LICENSE").read_bytes(), (ROOT / "LICENSE").read_bytes())
            self.assertIn("GPL-3.0-only", (repo / "README.md").read_text())
            for name in [".github/workflows/esphome-remote.yml", ".github/workflows/tests.yml",
                         ".github/workflows/update-esphome.yml", ".github/scripts/update_esphome.py",
                         ".github/dependabot.yml", ".github/actions/build/action.yml",
                         ".github/actions/remote/action.yml",
                         ".github/actions/remote/main.cjs",".github/actions/remote/cache.cjs",
                         "AGENTS.md", "examples/probe.yaml","bridge/exchange.py","bridge/config.yaml"]:
                self.assertTrue((repo/name).is_file())
            # Recreate the Docker COPY context *only* from the delivered repo.
            image = repo / "_image"
            for line in (repo/"bridge/Dockerfile").read_text().splitlines():
                if not line.startswith("COPY ") or "--from=" in line:
                    continue
                args = shlex.split(line)
                dest = image / args[-1]
                dest.mkdir(parents=True,exist_ok=True)
                for filename in args[1:-1]:
                    (dest/Path(filename).name).write_bytes((repo/"bridge"/filename).read_bytes())
            code = runpy.run_path(str(image / "repo_template.py"))
            self.assertEqual(code["download"](),payload)
            # Exercise the flat import layout used by the actual image entrypoint.
            await asyncio.to_thread(
                subprocess.run, [sys.executable, "-B", "-c",
                                 "import app, compiler, receiver, repo_template, smoke; "
                                 "assert not app.Bridge({}).status()['active']; repo_template.download()"],
                cwd=image, check=True)
            # Check exactly the offline Git commands shown in the UI.
            commands = home.split('<pre id="gitCommands">')[1].split('</pre>')[0]
            publish = home.split('<pre id="publishCommands">')[1].split('</pre>')[0]
            for guide in (docs, (ROOT / "README.md").read_text()):
                self.assertIn(commands, guide)
                self.assertIn(publish, guide)
            self.assertEqual(commands.splitlines()[0],"git init -b main")
            self.assertEqual(commands.splitlines()[2],"git status --short")
            subprocess.run(["git","init","-q","-b","main"],cwd=repo,check=True)
            files = shlex.split(commands.splitlines()[1])
            self.assertEqual(files[:2],["git","add"])
            subprocess.run(files,cwd=repo,check=True)
            staged = subprocess.check_output(["git","ls-files"],cwd=repo,text=True)
            with ZipFile(BytesIO(payload)) as archive:
                self.assertEqual(sorted(staged.splitlines()),sorted(archive.namelist()))
