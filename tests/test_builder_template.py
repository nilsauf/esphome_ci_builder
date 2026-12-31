"""Generate an independent repository and run its workflows against simulated GitHub."""
import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from aiohttp import web
import yaml

from builder_repo import ROOT, Publisher, commit, git, init_repo
from test_pinned import PinnedSession


class BuilderTemplate(PinnedSession):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.template = self.root / "template"
        # Rendering a selected revision must not pick up a newer, untested source.
        (self.source / "LICENSE").write_text("unreleased")
        commit(self.source, "Advance main")
        self.publisher = Publisher(self.source, self.template)
        self.publisher.release(self.addon, self.published)
        await self.publish(self.initial)
        shutil.copytree(self.template, self.private, ignore=shutil.ignore_patterns(".git"))
        init_repo(self.private)
        self.approved = commit(self.private, "Create from the template")

        self.pulls = []
        self.writes = []
        self.allow_proposals = True

    async def github(self, request):
        if request.path.startswith("/repos/test/esp/pulls"):
            self.assertEqual(request.headers["Authorization"], "Bearer workflow-token")
            return await self.pull_request(request)
        if request.path.startswith("/repos/nilsauf/"):
            self.assertNotIn("Authorization", request.headers)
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

    async def pull_request(self, request):
        if request.method == "GET":
            query = request.query
            return web.json_response([pr for pr in self.pulls if pr["state"] == query["state"]
                                      and pr["base"]["ref"] == query["base"]
                                      and "test:" + pr["head"]["ref"] == query["head"]])
        body = await request.json()
        self.writes.append(request.method)
        if request.method == "POST":
            if not self.allow_proposals:
                raise web.HTTPForbidden(text="sensitive API response")
            pr = dict(number=len(self.pulls) + 1, state="open", user={"login": self.user},
                      base={"ref": body.pop("base")},
                      head={"ref": body.pop("head"), "repo": {"full_name": "test/esp"}})
            self.pulls.append(pr)
        else:
            self.assertEqual(request.method, "PATCH")
            pr = self.pulls[int(request.path.split("/")[-1]) - 1]
        self.assertEqual(set(body), {"body", "title"})
        pr.update(body)
        return web.json_response(pr)

    async def publish(self, revision):
        self.publisher.tested(revision)
        result = await asyncio.to_thread(self.publisher.run)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads((self.template / "builder.lock").read_text())["revision"], revision)

    async def check(self, sha=None):
        sha = sha or git(self.private, "rev-parse", self.default_branch)
        workflow = git(self.private, "show", f"{sha}:.github/workflows/update-builder.yml")
        document = yaml.safe_load(workflow)
        triggers = document.get("on", document.get(True))
        self.assertEqual(set(triggers), {"schedule", "workflow_dispatch"})
        self.assertRegex(triggers["schedule"][0]["cron"], r"^\d+ \d+ \* \* \*$")
        self.assertEqual(document["jobs"]["update"]["permissions"],
                         {"contents": "write", "pull-requests": "write"})
        with TemporaryDirectory(dir=self.root) as tmp:
            return await self.run_steps(document["jobs"]["update"], sha, Path(tmp) / "workspace")

    async def test_build_and_review_updates_in_an_independent_copy(self):
        files = git(self.private, "ls-files").splitlines()
        self.assertCountEqual(files, [
            ".github/workflows/esphome-remote.yml", ".github/workflows/update-builder.yml",
            "builder.lock", "README.md", "LICENSE",
        ])
        for name in files:
            content = (self.private / name).read_text()
            for value in (self.publisher.env["GH_TOKEN"], self.publisher.env["TEMPLATE_TOKEN"],
                          self.bridge.remote.api.token, self.bridge.csrf, self.cfg.with_name("secret.yaml").read_text()):
                self.assertNotIn(value, content, name)
        self.assertEqual((self.private / "LICENSE").read_bytes(), (ROOT / "LICENSE").read_bytes())
        self.assertIn(f"/blob/{self.initial}/examples/probe.yaml", (self.private / "README.md").read_text())
        self.assertEqual(json.loads((self.private / "builder.lock").read_text()),
                         dict(revision=self.initial, addon=self.addon, esphome=self.esphome, workflow=1))
        await self.build_at(self.initial)

        self.assertIn("up to date", await self.check())
        self.assertFalse(self.pulls)
        self.assertEqual(git(self.private, "rev-parse", "main"), self.approved)

        updater = self.source / ".github/scripts/update_builder.py"
        original = updater.read_text()
        updater.write_text("raise SystemExit('Unapproved updater')")
        newer = commit(self.source, "Change the updater")
        await self.publish(newer)
        self.assertIn(newer, await self.check())
        self.assertEqual(git(self.private, "rev-parse", "main"), self.approved)
        proposal, = self.pulls
        branch = proposal["head"]["ref"]
        self.assertEqual(proposal["base"]["ref"], "main")
        self.assertEqual(git(self.private, "diff", "--name-only", f"main...{branch}"), "builder.lock")
        self.assertEqual(git(self.private, "show", f"{branch}:builder.lock"),
                         git(self.template, "show", "main:builder.lock"))
        for expected in [f"{self.initial[:12]} → {newer[:12]}", f"/compare/{self.initial}...{newer}",
                         self.addon, self.esphome,
                         f"/blob/{newer}/examples/probe.yaml", "self-test", "Manual download"]:
            self.assertIn(expected, proposal["body"])
        pending = git(self.private, "rev-parse", branch)
        await self.check()
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(git(self.private, "rev-parse", branch), pending)

        updater.write_text(original)
        latest = commit(self.source, "Restore updater")
        await self.publish(latest)
        await self.check()
        self.assertEqual(self.pulls, [proposal])
        self.assertIn(f"/compare/{self.initial}...{latest}", proposal["body"])
        self.assertIn(f"/blob/{latest}/examples/probe.yaml", proposal["body"])
        self.assertEqual(git(self.private, "rev-parse", "main"), self.approved)
        await self.build_at(self.initial)

        # A squash merge leaves the old proposal branch outside main's history.
        git(self.private, "merge", "--squash", branch)
        commit(self.private, "Approve the proposed builder")
        proposal["state"] = "closed"
        await self.build_at(latest)
        self.assertIn("up to date", await self.check())
        self.assertEqual(len(self.writes), 2)

        (self.private / "README.md").write_text("Owner's notes")
        base = commit(self.private, "Add local instructions")
        (self.source / "LICENSE").write_text("next")
        following = commit(self.source, "Next compatible builder")
        await self.publish(following)
        await self.check()
        self.assertEqual(len(self.pulls), 2)
        self.assertIn(f"/compare/{latest}...{following}", self.pulls[-1]["body"])
        self.assertEqual(git(self.private, "rev-parse", "main"), base)
        self.assertEqual(git(self.private, "diff", "--name-only", "main", branch), "builder.lock")

    async def test_update_does_not_replace_unrelated_work_or_write_to_a_default_branch(self):
        self.default_branch = "home/lab"
        git(self.private, "branch", "-m", self.default_branch)
        first = git(self.source, "rev-parse", "main")
        await self.publish(first)
        (self.private / "README.md").write_text("Owner's notes")
        base = commit(self.private, "The default branch advanced while the check was queued")
        with self.assertRaises(subprocess.CalledProcessError):
            await self.check(self.approved)
        self.assertFalse(self.writes)
        await self.check()
        proposal, = self.pulls
        self.assertEqual(proposal["base"]["ref"], self.default_branch)
        branch = proposal["head"]["ref"]
        git(self.private, "switch", "-q", branch)
        (self.private / "README.md").write_text("Unrelated edits")
        changed = commit(self.private, "Work in progress")
        git(self.private, "switch", "-q", self.default_branch)
        (self.source / "LICENSE").write_text("next")
        await self.publish(commit(self.source, "Next compatible builder"))
        with self.assertRaises(subprocess.CalledProcessError) as failed:
            await self.check()
        self.assertIn(b"unexpected", failed.exception.output)
        self.assertEqual(git(self.private, "rev-parse", self.default_branch), base)
        self.assertEqual(git(self.private, "rev-parse", branch), changed)
        self.assertEqual(len(self.writes), 1)

    async def test_review_includes_the_whole_proposal_and_excludes_later_default_branch_work(self):
        await self.publish(git(self.source, "rev-parse", "main"))
        await self.check()
        branch = self.pulls[0]["head"]["ref"]
        bot = git(self.private, "rev-parse", branch)
        (self.private / "README.md").write_text("New instructions on main")
        base = commit(self.private, "Advance main")
        await self.check()
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(git(self.private, "rev-parse", branch), bot)

        git(self.private, "switch", "-q", "-C", branch, self.approved)
        (self.private / "LICENSE").write_text("Independent work on the proposal branch")
        commit(self.private, "Owner change")
        git(self.private, "cherry-pick", bot)
        rebased = git(self.private, "rev-parse", branch)
        git(self.private, "switch", "-q", "main")
        self.pulls.clear()
        for update in (False, True):
            with self.subTest(update=update):
                if update:
                    (self.source / "LICENSE").write_text("Newer builder")
                    await self.publish(commit(self.source, "Publish another builder"))
                with self.assertRaises(subprocess.CalledProcessError) as failed:
                    await self.check()
                self.assertIn(b"unexpected", failed.exception.output)
                self.assertEqual(git(self.private, "rev-parse", branch), rebased)
                self.assertEqual(git(self.private, "rev-parse", "main"), base)
                self.assertEqual(len(self.writes), 1)

    async def test_default_branch_named_like_a_proposal_is_protected(self):
        await self.publish(git(self.source, "rev-parse", "main"))
        await self.check()
        self.default_branch = self.pulls[0]["head"]["ref"]
        git(self.private, "switch", "-q", self.default_branch)
        base = git(self.private, "rev-parse", "HEAD")
        (self.source / "LICENSE").write_text("next")
        await self.publish(commit(self.source, "Next compatible builder"))
        with self.assertRaises(subprocess.CalledProcessError) as failed:
            await self.check()
        self.assertIn(b"default branch", failed.exception.output)
        self.assertEqual(git(self.private, "rev-parse", self.default_branch), base)
        self.assertEqual(len(self.writes), 1)

    async def test_disabled_proposals_do_not_block_builds_or_the_manual_self_test(self):
        await self.publish(git(self.source, "rev-parse", "main"))
        self.allow_proposals = False
        with self.assertRaises(subprocess.CalledProcessError) as failed:
            await self.check()
        log = failed.exception.output.decode()
        self.assertIn("Settings → Actions → General → Workflow permissions", log)
        self.assertIn("Allow GitHub Actions to create and approve pull requests", log)
        self.assertNotIn("sensitive API response", log)
        self.assertNotIn("workflow-token", log)
        self.assertFalse(self.pulls)
        self.assertEqual(git(self.private, "rev-parse", "main"), self.approved)
        await self.build_at(self.initial)
        self.redirects = 0
        await self.run_self_test((self.private / ".github/workflows/esphome-remote.yml").read_text())

        self.allow_proposals = True
        await self.check()
        self.assertEqual(len(self.pulls), 1)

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
                self.assertFalse(self.writes)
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
        self.assertFalse(self.writes)

    async def test_stale_template_cannot_downgrade_the_approved_builder(self):
        path = self.private / "builder.lock"
        newer = git(self.source, "rev-parse", "main")
        path.write_text(path.read_text().replace(self.initial, newer))
        approved = commit(self.private, "Approve the newer builder")
        with self.assertRaises(subprocess.CalledProcessError) as failed:
            await self.check()
        self.assertIn(b"does not identify a newer builder", failed.exception.output)
        self.assertEqual(git(self.private, "rev-parse", "main"), approved)

    async def test_stale_template_cannot_downgrade_a_pending_proposal(self):
        older = git(self.source, "rev-parse", "main")
        (self.source / "LICENSE").write_text("newer")
        await self.publish(commit(self.source, "Newer compatible builder"))
        await self.check()
        branch = self.pulls[0]["head"]["ref"]
        pending = git(self.private, "rev-parse", branch)
        path = self.template / "builder.lock"
        path.write_text(json.dumps(dict(revision=older, addon=self.addon, esphome=self.esphome, workflow=1)))
        commit(self.template, "Publish a stale template")
        with self.assertRaises(subprocess.CalledProcessError):
            await self.check()
        self.assertEqual(git(self.private, "rev-parse", branch), pending)
        self.assertEqual(len(self.writes), 1)
