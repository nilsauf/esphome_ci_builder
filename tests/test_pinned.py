"""Private workflow dispatches against independent repositories and the loopback API."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch

import yaml

from bridge import app, exchange, remote
from test_builder import BuilderSession

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "https://github.com/nilsauf/esphome_ci_builder.git"


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def init_repo(repo, branch="main"):
    repo.mkdir(parents=True, exist_ok=True)
    git(repo, "init", "-q", "-b", branch)
    git(repo, "config", "user.name", "Tests")
    git(repo, "config", "user.email", "tests@example.com")


def commit(repo, message):
    git(repo, "add", ".")
    git(repo, "commit", "-qm", message)
    return git(repo, "rev-parse", "HEAD")


class PinnedSession(BuilderSession):
    """Run the private workflow from self.private against self.source."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.source = self.root / "source"
        self.private = self.root / "private"
        init_repo(self.source)
        for folder in (".github", "bridge"):
            shutil.copytree(ROOT / folder, self.source / folder, ignore=shutil.ignore_patterns("__pycache__"))
        (self.source / "examples").mkdir()
        for filename in ("runner.py", "build_cache.py", "examples/probe.yaml", "LICENSE"):
            shutil.copyfile(ROOT / filename, self.source / filename)
        self.initial = commit(self.source, "First builder")
        self.enterContext(patch.object(remote, "STATUS_INTERVAL", .05))

    def render(self, revision, destination):
        preview = dict(status="selected", revision=revision, addon="0.11.1",
                       addon_revision=self.initial, esphome="2026.12.3", held=[])
        subprocess.run([sys.executable, "-B", ROOT / ".github/scripts/render_template.py", destination],
                       input=json.dumps(preview), cwd=self.source, text=True, check=True)

    def run_job(self, run, args):
        # GitHub freezes the workflow and github.sha at dispatch, before queueing.
        sha = git(self.private, "rev-parse", f"refs/heads/{self.default_branch}")
        return self.job_at(sha, run, args)

    async def job_at(self, sha, run, args):
        await self.proceed.wait()
        workflow = git(self.private, "show", f"{sha}:.github/workflows/{self.workflow_file}")
        job = yaml.safe_load(workflow)["jobs"]["builder"]
        workspace = self.root / f"workspace-{run}"
        return await self.run_steps(job, sha, workspace, run, args)

    async def run_steps(self, job, sha, workspace, run=None, args=None):
        self.assertEqual(job["if"], "github.event.repository.private == true && "
                         "github.ref == format('refs/heads/{0}', github.event.repository.default_branch)")
        workspace.mkdir()
        log = []
        for step in job["steps"]:
            if step.get("uses", "").startswith("actions/checkout@"):
                checkout = step["with"]
                self.assertIs(checkout["persist-credentials"], False)
                dest = workspace / checkout["path"]
                git(workspace, "clone", "-qn", self.private, dest)
                git(dest, "sparse-checkout", "set", "--no-cone", *checkout["sparse-checkout"].splitlines())
                git(dest, "checkout", "-q", "--detach", checkout["ref"].replace("${{ github.sha }}", sha))
            elif "run" in step:
                # The actual fetch must use the official URL. Block all network protocols.
                env = dict(PATH=os.environ["PATH"], GITHUB_API_URL=self.api_root.rstrip("/"),
                           GITHUB_REPOSITORY="test/esp", GITHUB_REF_NAME=self.default_branch, GITHUB_SHA=sha,
                           GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_COUNT="1",
                           GIT_CONFIG_KEY_0=f"url.{self.source.as_uri()}.insteadOf", GIT_CONFIG_VALUE_0=SOURCE)
                for key, value in step.get("env", {}).items():
                    env[key] = {"${{ github.token }}": "workflow-token"}[value]
                proc = await asyncio.create_subprocess_exec(
                    step["shell"], "-eo", "pipefail", "-c", step["run"], cwd=workspace, env=env,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
                output, _ = await proc.communicate()
                log.append(output.decode())
                if proc.returncode:
                    raise subprocess.CalledProcessError(proc.returncode, step["name"], output=output)
            else:
                return await self.run_builder(workspace, run, args, step["uses"])
        self.assertIsNone(run, "The private workflow did not run a builder.")
        return "".join(log)

    async def build_at(self, revision):
        logs = []
        code = await self.request(logs=logs)
        self.assertTrue(self.workers, logs)
        await self.wait_runner()
        self.assertEqual(code, 0, logs)
        self.assertIn("private compiler output", logs)
        result = self.builds / "abcd/.esphome/build/device/firmware.bin"
        self.assertEqual(result.read_text(), "fixture firmware\n")
        workspace = self.root / f"workspace-{max(self.workers)}"
        self.assertEqual(git(workspace / "builder", "rev-parse", "HEAD"), revision)
        self.assertFalse(self.releases)


class Approved(PinnedSession):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.render(self.initial, self.private)
        init_repo(self.private)
        self.lock = self.private / "builder.lock"
        commit(self.private, "Approve builder")

    def pin(self, revision):
        self.lock.write_text(json.dumps(dict(revision=revision, addon="0.11.1", esphome="2026.12.3", workflow=1)))
        commit(self.private, "Approve builder")

    async def test_dispatch_survives_both_default_branches_moving(self):
        self.proceed.clear()
        queued = asyncio.create_task(self.build_at(self.initial))
        await asyncio.wait_for(self.sent.wait(), 3)
        (self.source / "runner.py").write_text("raise SystemExit(1)")
        self.pin(commit(self.source, "Change the builder while queued"))
        self.proceed.set()
        await queued

    async def test_invalid_or_unavailable_pins_cannot_start_the_exchange(self):
        valid = self.lock.read_text()
        other = self.root / "other.lock"
        other.write_text(valid)
        git(self.source, "tag", "-am", "An object other than a commit", "annotated")
        tag = git(self.source, "rev-parse", "annotated")
        cases = {
            "missing": None,
            "symlink": other,
            "invalid JSON": "{",
            "multiple documents": valid + "\n" + valid,
            "duplicate key": '{"revision": "main", ' + valid[1:],
            "repository override": '{"repository": "other/repo", ' + valid[1:],
            "unsupported workflow": valid.replace('"workflow": 1', '"workflow": 2'),
            "invalid version": valid.replace("0.11.1", "latest"),
            "empty": valid.replace(self.initial, ""),
            "branch": valid.replace(self.initial, "main"),
            "short": valid.replace(self.initial, self.initial[:10]),
            "unavailable": valid.replace(self.initial, "a" * 40),
            "tag object": valid.replace(self.initial, tag),
        }
        for kind, content in cases.items():
            with self.subTest(kind=kind):
                self.lock.unlink(missing_ok=True)
                if isinstance(content, Path):
                    self.lock.symlink_to(content)
                elif content is not None:
                    self.lock.write_text(content)
                commit(self.private, kind)
                self.assertEqual(await self.request(), 1)
                with self.assertRaises(subprocess.CalledProcessError):
                    await self.wait_runner()
                self.assertEqual(len(self.files), 0)
                self.assertFalse(self.releases)

    async def test_custom_workflow_on_another_default_branch_without_cache(self):
        self.default_branch = "home/lab"
        git(self.private, "branch", "-m", self.default_branch)
        folder = self.private / ".github/workflows"
        (folder / self.workflow_file).rename(folder / "custom.yml")
        self.workflow_file = "custom.yml"
        commit(self.private, "Use a custom workflow")
        self.bridge = app.Bridge(dict(repository="test/esp", github_token="local-pat",
                                      workflow_file=self.workflow_file, cache_enabled=False))
        self.bridge.remote.poll_interval = .025
        await self.build_at(self.initial)
        self.assertEqual(self.bridge.history.completed()[0]["cache"], "Off")
        self.assertFalse((self.root / "workspace-41/.actions-cache").exists())

    async def test_mismatched_runner_cannot_receive_a_project(self):
        for key, value in (("run", 9), ("protocol", 0), ("image", "unexpected"), ("cache", False)):
            with self.subTest(key=key):
                self.hello_override = {key: value}
                logs = []
                self.assertEqual(await self.request(logs=logs), 1)
                self.assertIn("mismatch", str(logs))
                self.assertNotIn(exchange.PROJECT, [row["name"] for row, _, _ in self.files.values()])
                self.assertEqual(self.cancelled[-1], max(self.workers))
                self.assertFalse(self.releases)

    async def test_self_test_uses_the_same_approved_source(self):
        (self.source / "runner.py").write_text("raise SystemExit(1)")
        commit(self.source, "Advance the public branch before the self-test")
        workflow = self.private / ".github/workflows" / self.workflow_file
        await self.run_self_test(workflow.read_text())
        self.assertEqual(git(self.root / "workspace-92/builder", "rev-parse", "HEAD"), self.initial)
