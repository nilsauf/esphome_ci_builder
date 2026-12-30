"""Preview builder selection against local source history and simulated GitHub reads."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from builder_repo import ROOT, commit, copy_source, git, init_repo, render

SCRIPT = ROOT / ".github/scripts/select_builder.py"
TEMPLATE = ".github/template/esphome-remote.yml"


class Selection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "source"
        init_repo(self.repo)
        copy_source(self.repo)
        self.releases = []
        self.runs = []
        self.api = {"releases": self.releases, "actions/workflows/tests.yml/runs": {"workflow_runs": self.runs}}
        gh = self.repo.parent / "gh"
        gh.write_text("""#!/usr/bin/env python3
import json, os, sys
assert sys.argv[1] == "api"
path = sys.argv[-1].split("?")[0]
assert path.startswith("repos/nilsauf/esphome_ci_builder/")
data = json.loads(os.environ["GITHUB_FIXTURE"])[path.split("/", 3)[-1]]
print(json.dumps([data] if "--slurp" in sys.argv else data))
""")
        gh.chmod(0o755)
        self.write("bridge/Dockerfile", "FROM ghcr.io/esphome/esphome:2026.1.0\n")
        self.write("bridge/remote.py", 'IMAGE = "ghcr.io/esphome/esphome:2026.1.0"\n')
        self.write("bridge/exchange.py", "PROTOCOL = 6\n")

    def write(self, name, content):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def commit(self, version):
        self.write("bridge/config.yaml", f'version: "{version}"\n')
        revision = commit(self.repo, version)
        self.api["commits/main"] = {"sha": revision}
        return revision

    def publish(self, version, revision, day, prerelease=False):
        tag = "v" + version
        self.releases.append(dict(tag_name=tag, target_commitish="main", draft=False,
                                  prerelease=prerelease, published_at=f"2026-01-{day:02d}T00:00:00Z"))
        self.api["commits/" + tag] = {"sha": revision}

    def run_tests(self, revision, conclusion="success", branch="main", event="push"):
        self.runs.append(dict(head_sha=revision, head_branch=branch, event=event,
                              status="completed" if conclusion else "queued", conclusion=conclusion))

    def preview(self, error=None):
        result = subprocess.run([sys.executable, "-B", SCRIPT], cwd=self.repo, text=True, capture_output=True,
                                env=dict(os.environ, PATH=f"{self.repo.parent}:{os.environ['PATH']}",
                                         GITHUB_FIXTURE=json.dumps(self.api)))
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertIn(error, result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_latest_publication_includes_prereleases_but_ignores_drafts_and_main_version(self):
        stable = self.commit("1.0.0")
        experimental = self.commit("1.0.1")
        candidate = self.commit("1.0.2")
        self.publish("1.0.1", experimental, 2, prerelease=True)
        self.publish("1.0.0", stable, 1)
        self.releases.append(dict(tag_name="v1.0.2", draft=True, published_at=None))
        self.run_tests(candidate)
        preview = self.preview()
        self.assertEqual(preview["status"], "selected")
        self.assertEqual(preview["addon"], "1.0.1")
        self.assertEqual(preview["addon_revision"], experimental)
        self.assertEqual(preview["esphome"], "2026.1.0")
        self.assertEqual(preview["revision"], candidate)

    def test_selects_latest_successful_push_on_main_in_commit_order(self):
        published = self.commit("1.0.0")
        self.publish("1.0.0", published, 1)
        eligible = self.commit("1.0.1")
        self.run_tests(eligible)
        self.run_tests(self.commit("1.0.2"), "failure")
        self.run_tests(self.commit("1.0.3"), None)
        self.run_tests(self.commit("1.0.4"), branch="topic")
        self.run_tests(self.commit("1.0.5"), event="workflow_dispatch")
        self.commit("1.0.6")
        self.run_tests(published)  # Delayed run for an older revision.
        self.assertEqual(self.preview()["revision"], eligible)

    def test_published_bridge_can_predate_the_first_renderable_builder(self):
        templates = self.repo / ".github/template"
        saved = templates.rename(self.repo.parent / "template")
        published = self.commit("1.0.0")
        self.publish("1.0.0", published, 1)
        self.run_tests(published)
        preview = self.preview()
        self.assertEqual(preview["status"], "hold")
        self.assertIn("template", str(preview["held"]))

        saved.rename(templates)
        eligible = self.commit("1.0.1")
        self.run_tests(eligible)
        (self.repo / ".github/actions/build/action.yml").unlink()
        broken = self.commit("1.0.2")
        self.run_tests(broken)
        preview = self.preview()
        self.assertEqual(preview["revision"], eligible)
        self.assertEqual(preview["held"][0]["revision"], broken)
        self.assertIn("action.yml", str(preview["held"]))
        destination = self.repo.parent / "private"
        render(self.repo, preview, destination)
        self.assertEqual(json.loads((destination / "builder.lock").read_text())["revision"], eligible)
        self.assertEqual(len([path for path in destination.rglob("*") if path.is_file()]), 5)

    def test_holds_each_incompatible_candidate_even_when_tests_pass(self):
        published = self.commit("1.0.0")
        self.publish("1.0.0", published, 1)
        workflow = (ROOT / TEMPLATE).read_text()
        changes = [
            ("bridge/Dockerfile", "FROM ghcr.io/esphome/esphome:2026.1.1\n", "ESPHome image"),
            ("bridge/exchange.py", "PROTOCOL = 7\n", "build exchange protocol"),
            (TEMPLATE, workflow.replace("release_id:", "draft_id:"), "workflow dispatch inputs"),
            (TEMPLATE, workflow.replace("default: 45", "default: 65"), "workflow dispatch inputs"),
        ]
        for path, content, mismatch in changes:
            with self.subTest(path=path):
                git(self.repo, "switch", "-q", "--detach", published)
                self.write(path, content)
                candidate = self.commit("1.0.1")
                self.run_tests(candidate)
                preview = self.preview()
                self.assertEqual(preview["status"], "hold")
                self.assertIsNone(preview["revision"])
                self.assertEqual(preview["held"], [dict(revision=candidate, mismatches=[mismatch])])

    def test_missing_or_unreadable_data_fails_instead_of_reporting_a_hold(self):
        published = self.commit("1.0.0")
        self.preview(error="No published add-on")
        self.publish("1.0.0", published, 1)
        self.preview(error="No test")
        self.run_tests(published)
        self.run_tests("not-a-commit")
        self.preview(error="Invalid test")
        self.runs.pop()
        self.api["commits/v1.0.0"] = {"sha": "main"}
        self.preview(error="Invalid release")
        self.api.pop("commits/v1.0.0")
        self.preview(error="commits/v1.0.0")

    def test_malformed_github_data_cannot_silently_select_an_older_revision(self):
        published = self.commit("1.0.0")
        self.publish("1.0.0", published, 1)
        self.run_tests(published)
        newer = self.commit("1.0.1")
        self.publish("1.0.1", newer, 2)
        self.releases[-1]["draft"] = "false"
        self.preview(error="Invalid release")
        self.releases[-1]["draft"] = False
        self.run_tests(newer)
        self.runs[-1]["conclusion"] = None
        self.preview(error="Invalid test")

    def test_publication_reconsiders_held_revisions_without_advancing_to_incompatible_tip(self):
        original = self.commit("1.0.0")
        self.publish("1.0.0", original, 1)
        self.run_tests(original)
        self.write("bridge/exchange.py", "PROTOCOL = 7\n")
        release = self.commit("1.1.0")
        self.run_tests(release)
        fix = self.commit("1.1.1")
        self.run_tests(fix)
        self.write("bridge/exchange.py", "PROTOCOL = 8\n")
        tip = self.commit("1.2.0")
        self.run_tests(tip)
        before = self.preview()
        self.assertEqual(before["revision"], original)
        self.assertEqual([item["revision"] for item in before["held"]], [tip, fix, release])

        self.publish("1.1.0", release, 2, prerelease=True)
        after = self.preview()
        self.assertEqual(after["revision"], fix)
        self.assertEqual(after["addon"], "1.1.0")
        self.assertEqual(after["protocol"], 7)
        self.assertEqual(after["held"], [dict(revision=tip, mismatches=["build exchange protocol"])])

    def test_invalid_published_image_fails_instead_of_keeping_an_older_release(self):
        original = self.commit("1.0.0")
        self.publish("1.0.0", original, 1)
        self.run_tests(original)
        self.write("bridge/remote.py", 'IMAGE = "ghcr.io/esphome/esphome:latest"\n')
        broken = self.commit("1.1.0")
        self.publish("1.1.0", broken, 2)
        self.preview(error="published ESPHome image")
