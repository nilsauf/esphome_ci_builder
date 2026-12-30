"""Private workflow dispatches against independent repositories and the loopback API."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
from unittest.mock import patch

import yaml

from bridge import app, exchange, remote
from builder_repo import ROOT, commit, copy_source, git, init_repo, render
from test_builder import BuilderSession

SOURCE = "https://github.com/nilsauf/esphome_ci_builder.git"


class PinnedSession(BuilderSession):
    """Run the private workflow from self.private against self.source."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.source = self.root / "source"
        self.private = self.root / "private"
        init_repo(self.source)
        # A published add-on can predate the candidate and its template.
        published = Path(remote.__file__).resolve().parents[1]
        for name in ("bridge/config.yaml", "bridge/exchange.py", "bridge/remote.py",
                     ".github/workflows/esphome-remote.yml"):
            (self.source / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(published / name, self.source / name)
        self.published = commit(self.source, "Published bridge")
        copy_source(self.source)
        self.initial = commit(self.source, "First builder")
        self.addon = yaml.safe_load(Path(remote.__file__).with_name("config.yaml").read_text())["version"]
        self.esphome = remote.IMAGE.rsplit(":", 1)[1]
        self.enterContext(patch.object(remote, "STATUS_INTERVAL", .05))

    def render(self, revision, destination):
        preview = dict(status="selected", revision=revision, addon=self.addon, esphome=self.esphome)
        render(self.source, preview, destination)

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

    async def run_steps(self, job, sha, workspace, run=None, args=None, *, branch=None):
        self.assertEqual(job["if"], "github.event.repository.private == true && "
                         "github.ref == format('refs/heads/{0}', github.event.repository.default_branch)")
        workspace.mkdir()
        branch = branch or self.default_branch
        log = []
        for step in job["steps"]:
            if step.get("uses", "").startswith("actions/checkout@"):
                checkout = step["with"]
                self.assertIs(checkout["persist-credentials"], False)
                dest = workspace / checkout["path"]
                git(workspace, "init", "-q", dest)
                git(self.private, "config", "uploadpack.allowFilter", "true")
                git(dest, "remote", "add", "origin", self.private.as_uri())
                ref = checkout["ref"].replace("${{ github.sha }}", sha)
                git(dest, "fetch", "-q", "--depth=1", "--filter=blob:none", "--no-tags", "origin", ref)
                git(dest, "sparse-checkout", "set", "--no-cone", *checkout["sparse-checkout"].splitlines())
                git(dest, "checkout", "-q", "--detach", ref)
            elif "run" in step:
                # The actual fetch must use the official URL. Block all network protocols.
                env = dict(PATH=os.environ["PATH"], GITHUB_API_URL=self.api_root.rstrip("/"),
                           GITHUB_REPOSITORY="test/esp", GITHUB_SHA=sha,
                           GITHUB_REF_NAME=branch, GITHUB_REF=f"refs/heads/{branch}",
                           GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_COUNT="1",
                           GIT_CONFIG_KEY_0=f"url.{self.source.as_uri()}.insteadOf", GIT_CONFIG_VALUE_0=SOURCE)
                for key, value in step.get("env", {}).items():
                    env[key] = {"${{ github.token }}": "workflow-token",
                                "${{ github.event.repository.default_branch }}": self.default_branch}[value]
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
        self.lock.write_text(json.dumps(dict(revision=revision, addon=self.addon, esphome=self.esphome, workflow=1)))
        commit(self.private, "Approve builder")

    async def test_case_mismatch_stops_private_jobs_before_checkout(self):
        workflows = ".github/workflows/"
        sha = git(self.private, "rev-parse", "HEAD")
        for label, path, job in [("legacy", ROOT / workflows / self.workflow_file, "builder"),
                                 ("pinned", self.private / workflows / self.workflow_file, "builder"),
                                 ("check", self.private / workflows / "update-builder.yml", "update")]:
            with self.subTest(path=path):
                workspace = self.root / label
                definition = yaml.safe_load(path.read_text())["jobs"][job]
                with self.assertRaises(subprocess.CalledProcessError) as failed:
                    await self.run_steps(definition, sha, workspace, branch="Main")
                self.assertIn(b"default branch", failed.exception.output)
                self.assertFalse(list(workspace.iterdir()))

    async def test_pinned_workflow_preserves_the_legacy_dispatch_and_job_settings(self):
        path = ".github/workflows/" + self.workflow_file
        legacy = yaml.safe_load((ROOT / path).read_text())
        pinned = yaml.safe_load((self.private / path).read_text())
        for workflow in (legacy, pinned):
            del workflow["jobs"]["builder"]["steps"]
        self.assertEqual(pinned, legacy)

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
            "invalid version": valid.replace(self.addon, "latest"),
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
