"""Generate an independent repository and run its workflows against simulated GitHub."""
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from aiohttp import web
import yaml

from test_pinned import ROOT, PinnedSession, commit, git, init_repo


class BuilderTemplate(PinnedSession):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.template = self.root / "template"
        # Rendering a selected revision must not pick up a newer, untested source.
        (self.source / "LICENSE").write_text("unreleased")
        commit(self.source, "Advance main")
        self.render(self.initial, self.template)
        shutil.copytree(self.template, self.private)
        init_repo(self.private)
        self.approved = commit(self.private, "Create from the template")

        init_repo(self.template)
        commit(self.template, "Publish the selected template")

    async def github(self, request):
        if request.path == "/repos/nilsauf/esphome_ci_builder_template/contents/builder.lock":
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.query["ref"], "main")
            self.assertEqual(request.headers["Accept"], "application/vnd.github.raw+json")
            return web.Response(text=git(self.template, "show", "main:builder.lock"))
        compare = "/repos/nilsauf/esphome_ci_builder/compare/"
        if request.path.startswith(compare):
            self.assertEqual(request.method, "GET")
            base, head = request.path.removeprefix(compare).split("...")
            try:
                head = git(self.source, "rev-parse", "--verify", "-q", f"{head}^{{commit}}")
            except subprocess.CalledProcessError:
                raise web.HTTPNotFound() from None
            history = git(self.source, "rev-list", "main").splitlines()
            if base not in history or head not in history:
                raise web.HTTPNotFound()
            status = "ahead" if history.index(head) < history.index(base) else "behind"
            return web.json_response({"status": status, "commits": [{"sha": head}]})
        return await super().github(request)

    def publish(self, revision):
        destination = self.root / revision
        self.render(revision, destination)
        shutil.copytree(destination, self.template, dirs_exist_ok=True)
        commit(self.template, "Refresh the official template")

    async def check(self):
        sha = git(self.private, "rev-parse", self.default_branch)
        workflow = git(self.private, "show", f"{sha}:.github/workflows/update-builder.yml")
        document = yaml.safe_load(workflow)
        triggers = document.get("on", document.get(True))
        self.assertEqual(set(triggers), {"schedule", "workflow_dispatch"})
        self.assertRegex(triggers["schedule"][0]["cron"], r"^\d+ \d+ \* \* \*$")
        with TemporaryDirectory(dir=self.root) as tmp:
            return await self.run_steps(document["jobs"]["update"], sha, Path(tmp) / "workspace")

    async def test_first_build_in_an_independent_copy(self):
        self.assertCountEqual(git(self.private, "ls-files").splitlines(), [
            ".github/workflows/esphome-remote.yml", ".github/workflows/update-builder.yml",
            "builder.lock", "README.md", "LICENSE",
        ])
        self.assertEqual((self.private / "LICENSE").read_bytes(), (ROOT / "LICENSE").read_bytes())
        self.assertIn(f"/blob/{self.initial}/examples/probe.yaml", (self.private / "README.md").read_text())
        self.assertEqual(json.loads((self.private / "builder.lock").read_text()),
                         dict(revision=self.initial, addon="0.11.1", esphome="2026.12.3", workflow=1))
        await self.build_at(self.initial)

        self.assertIn("up to date", await self.check())
        self.assertEqual(git(self.private, "rev-parse", "main"), self.approved)

        (self.source / ".github/scripts/update_builder.py").write_text("raise SystemExit('Unapproved updater')")
        newer = commit(self.source, "Change the updater")
        self.publish(newer)
        self.assertIn(newer, await self.check())
        self.assertEqual(git(self.private, "rev-parse", "main"), self.approved)

    async def test_invalid_or_unavailable_candidate_leaves_the_approved_builder_usable(self):
        path = self.template / "builder.lock"
        original = path.read_text()
        git(self.source, "tag", "-am", "An object other than a commit", "annotated")
        tag = git(self.source, "rev-parse", "annotated")
        for text, reason in [
            (original.replace(self.initial, tag), "newer builder commit"),
            ('{"revision":"main",' + original[1:], "Invalid builder.lock"),
            (original.replace(self.initial, "a" * 40), "unavailable"),
        ]:
            with self.subTest(reason=reason):
                path.write_text(text)
                commit(self.template, "Publish a broken candidate")
                with self.assertRaises(subprocess.CalledProcessError) as failed:
                    await self.check()
                self.assertIn(reason, failed.exception.output.decode())
                self.assertEqual(git(self.private, "rev-parse", "main"), self.approved)
        await self.build_at(self.initial)

    async def test_manual_workflow_upgrade_has_instructions_instead_of_an_update(self):
        path = self.template / "builder.lock"
        candidate = json.loads(path.read_text())
        candidate.update(revision=git(self.source, "rev-parse", "main"), workflow=2)
        path.write_text(json.dumps(candidate))
        commit(self.template, "Require workflow version 2")
        log = await self.check()
        self.assertIn("workflow version 2", log)
        self.assertIn("esphome-remote.yml", log)
        self.assertIn("update-builder.yml", log)
        self.assertIn("https://github.com/nilsauf/esphome_ci_builder_template#manual-workflow-changes", log)
        self.assertEqual(git(self.private, "rev-parse", "main"), self.approved)

    async def test_stale_template_cannot_downgrade_the_approved_builder(self):
        path = self.private / "builder.lock"
        newer = git(self.source, "rev-parse", "main")
        path.write_text(path.read_text().replace(self.initial, newer))
        approved = commit(self.private, "Approve the newer builder")
        with self.assertRaises(subprocess.CalledProcessError) as failed:
            await self.check()
        self.assertIn(b"does not identify a newer builder", failed.exception.output)
        self.assertEqual(git(self.private, "rev-parse", "main"), approved)
