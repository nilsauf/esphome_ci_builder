"""Exercise the public release workflow without registry or GitHub access."""
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from zipfile import ZipFile

import yaml

from bridge import repo_template
from builder_repo import Publisher, commit, copy_source, git, init_repo

ROOT = Path(__file__).resolve().parents[1]
CONFIG = yaml.safe_load((ROOT / "bridge/config.yaml").read_text())
FLOW = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())


class Release(unittest.TestCase):
    def test_release_scope(self):
        jobs = FLOW["jobs"]
        self.assertIn("github.repository == 'nilsauf/esphome_ci_builder'", jobs["validate"]["if"])
        self.assertIn("github.event.repository.private == false", jobs["validate"]["if"])
        self.assertIn("github.event.repository.default_branch", jobs["validate"]["if"])
        self.assertEqual(CONFIG["image"], "ghcr.io/nilsauf/esphome_ci_builder")
        matrix = jobs["build"]["strategy"]["matrix"]["include"]
        self.assertEqual({row["arch"].replace("arm64", "aarch64") for row in matrix}, set(CONFIG["arch"]))
        self.assertIn("build", jobs["publish"]["needs"])
        with ZipFile(BytesIO(repo_template.download())) as archive:
            for path in (".github/workflows/release.yml", ".github/scripts/publish_app.sh", "repository.yaml"):
                self.assertNotIn(path, archive.namelist())
            self.assertNotIn("image", yaml.safe_load(archive.read("bridge/config.yaml")))

    def test_only_trusted_main_publications_use_the_template_credential(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/publish-template.yml").read_text())
        tests = yaml.safe_load((ROOT / ".github/workflows/tests.yml").read_text())
        self.assertIn("workflow_dispatch", workflow["on"])
        trigger = workflow["on"]["workflow_run"]
        self.assertCountEqual(trigger["workflows"], [tests["name"], FLOW["name"]])
        self.assertEqual(trigger["types"], ["completed"])
        self.assertEqual(trigger["branches"], ["main"])
        job, = workflow["jobs"].values()
        self.assertEqual(job.get("permissions", workflow.get("permissions")), {"contents": "read", "actions": "read"})
        self.assertEqual(job["environment"], "template-publication")
        self.assertFalse(job["concurrency"]["cancel-in-progress"])
        self.assertNotIn("$", job["concurrency"]["group"])
        for guard in ("github.repository == 'nilsauf/esphome_ci_builder'", "github.event.repository.private == false",
                      "github.ref == 'refs/heads/main'", "github.event_name == 'workflow_dispatch'",
                      "github.event.workflow_run.head_repository.full_name == github.repository",
                      "github.event.workflow_run.event == 'push'", "github.event.workflow_run.conclusion == 'success'"):
            self.assertIn(guard, job["if"])
        steps = job["steps"]
        checkout, = (step["with"] for step in steps if step.get("uses", "").startswith("actions/checkout@"))
        self.assertEqual(checkout["ref"], "refs/heads/main")
        self.assertEqual(checkout["fetch-depth"], 0)
        self.assertFalse(checkout["persist-credentials"])
        publisher, = (step for step in steps if "secrets.TEMPLATE_TOKEN" in str(step))
        self.assertEqual(publisher["env"]["GH_TOKEN"], "${{ github.token }}")
        self.assertIn(".github/scripts/publish_template.py", publisher["run"])

    def publish(self, scenario, stage="experimental"):
        # Simulate the registry and GitHub CLI. Run the actual manifest and release checks.
        with tempfile.TemporaryDirectory() as tmp:
            labels = {"org.opencontainers.image.revision": "old" if scenario == "wrong" else "new"}
            index = {f"linux/{arch}": {"os": "linux", "architecture": arch, "config": {"Labels": labels}}
                     for arch in ["amd64", "arm64"]}
            if scenario == "missing":
                index.pop("linux/arm64")
            script = r"""
docker() {
    case "$1 $2 $3" in
        "login ghcr.io -u") read -r token ;;
        "buildx imagetools inspect")
            if [[ "$SCENARIO" == "offline" ]]; then echo "timeout" >&2; return 1; fi
            if [[ "$SCENARIO" == "new" && ! -f "$TMPDIR/created" ]]; then
                echo "manifest unknown" >&2
                return 1
            fi
            echo "$INDEX" ;;
        "buildx imagetools create") touch "$TMPDIR/created"; echo "$*" ;;
        *) exit 2 ;;
    esac
}
gh() {
    if [[ "$2" == view ]]; then return 1; fi
    echo "$*"
    cat "$7"
}
source .github/scripts/publish_app.sh
"""
            return subprocess.run(["bash", "-c", script], cwd=ROOT, text=True, capture_output=True,
                                  env=dict(os.environ, IMAGE=CONFIG["image"], VERSION=CONFIG["version"],
                                           STAGE=stage, TMPDIR=tmp, SCENARIO=scenario, INDEX=json.dumps(index),
                                           GH_TOKEN="test-only", GITHUB_ACTOR="test", GITHUB_SHA="new"))

    def test_publish_and_resume(self):
        first = self.publish("new")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("imagetools create --tag " + CONFIG["image"] + ":" + CONFIG["version"], first.stdout)
        self.assertIn("release create v" + CONFIG["version"], first.stdout)
        self.assertIn("--prerelease", first.stdout)
        notes = (ROOT / "bridge/CHANGELOG.md").read_text().split("\n## ")[1]
        self.assertIn(notes.split("\n- ")[1].splitlines()[0], first.stdout)
        resume = self.publish("resume", "stable")
        self.assertEqual(resume.returncode, 0, resume.stderr)
        self.assertNotIn("imagetools create", resume.stdout)
        self.assertNotIn("--prerelease", resume.stdout)

    def test_never_replace_a_version_or_publish_an_incomplete_image(self):
        for scenario in ("offline", "wrong", "missing"):
            with self.subTest(scenario=scenario):
                result = self.publish(scenario)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("imagetools create", result.stdout)
                self.assertNotIn("release create", result.stdout)


class TemplatePublication(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "source"
        self.template = Path(tmp.name) / "template"
        init_repo(self.source)
        copy_source(self.source)
        self.original = commit(self.source, "First builder")
        self.publisher = Publisher(self.source, self.template)
        self.publisher.release(CONFIG["version"], self.original)
        self.publisher.tested(self.original)

    def publish(self, failure=False):
        result = self.publisher.run()
        self.assertNotIn("publisher-token", result.stdout + result.stderr)
        self.assertEqual(result.returncode == 0, not failure, result.stderr)
        return result.stdout + result.stderr

    def head(self):
        return git(self.template, "rev-parse", "main")

    def lock(self):
        return json.loads(git(self.template, "show", "main:builder.lock"))

    def add_tested_change(self, content="new builder"):
        (self.source / "LICENSE").write_text(content)
        revision = commit(self.source, "Compatible change")
        self.publisher.tested(revision)
        return revision

    def test_failed_main_tip_cannot_supply_the_publisher_or_renderer(self):
        for name in ("publish_template.py", "render_template.py", "builder_lock.py", "json.py"):
            (self.source / ".github/scripts" / name).write_text("raise SystemExit('Untested code ran')")
        failed = commit(self.source, "Break publication")
        self.publisher.tested(failed)
        self.publisher.runs[-1]["conclusion"] = "failure"
        self.publisher.tested(failed)
        self.publisher.runs[-1]["event"] = "workflow_dispatch"
        self.publish()
        self.assertEqual(self.lock()["revision"], self.original)

    def test_no_tested_publisher_leaves_the_template_empty(self):
        publisher = self.source / ".github/scripts/publish_template.py"
        script = publisher.read_text()
        publisher.unlink()
        self.publisher.runs.clear()
        self.publisher.tested(commit(self.source, "Builder without publication tools"))
        publisher.write_text(script)
        commit(self.source, "Add the publisher")
        self.assertIn("No tested publisher", self.publish(failure=True))
        self.assertFalse(git(self.template, "for-each-ref"))

    def test_failed_tests_delayed_runs_and_identical_retries_do_not_write(self):
        self.publish()
        first = self.head()
        newer = self.add_tested_change()
        self.publisher.runs[-1]["conclusion"] = "failure"
        self.assertIn("unchanged", self.publish())
        self.assertEqual(self.head(), first)

        self.publisher.runs[-1]["conclusion"] = "success"
        self.publish()
        self.assertEqual(self.lock()["revision"], newer)
        updated = self.head()
        self.publisher.tested(self.original)
        self.assertIn("unchanged", self.publish())
        self.assertEqual(self.head(), updated)

    def test_release_reconsiders_the_held_builder_even_after_main_advances(self):
        self.publish()
        original = self.head()
        (self.source / "bridge/exchange.py").write_text("PROTOCOL = 77\n")
        (self.source / "bridge/config.yaml").write_text("version: 9.0.0\n")
        release = commit(self.source, "Change the protocol")
        self.publisher.tested(release)
        fix = self.add_tested_change()
        (self.source / "bridge/exchange.py").write_text("PROTOCOL = 78\n")
        main = commit(self.source, "A future protocol")
        self.publisher.tested(main)
        self.publisher.release("9.0.0", release, prerelease=True, draft=True)
        self.assertIn("Compatibility hold", self.publish())
        self.assertEqual(self.head(), original)

        self.publisher.runs.pop(0)
        self.assertIn("Compatibility hold", self.publish())
        self.assertEqual(self.head(), original)
        self.publisher.releases[-1]["draft"] = False
        self.publish()
        self.assertEqual(self.lock()["revision"], fix)
        self.assertEqual(self.lock()["addon"], "9.0.0")

    def test_new_release_can_require_a_builder_older_than_the_previous_pin(self):
        protocol = self.source / "bridge/exchange.py"
        original = protocol.read_text()
        protocol.write_text("PROTOCOL = 77\n")
        (self.source / "bridge/config.yaml").write_text("version: 9.0.0\n")
        release = commit(self.source, "Change the protocol")
        self.publisher.tested(release)
        protocol.write_text(original)
        restored = commit(self.source, "Restore the original protocol")
        self.publisher.tested(restored)
        self.publish()
        self.assertEqual(self.lock()["revision"], restored)

        self.publisher.release("9.0.0", release, prerelease=True)
        # A retry cannot assume the old pin is incompatible if its test data disappears.
        self.publisher.changes["actions/workflows/tests.yml/runs"] = {"workflow_runs": self.publisher.runs[:-1]}
        self.assertIn("changed", self.publish(failure=True))
        self.assertEqual(self.lock()["revision"], restored)
        self.publisher.changes.clear()
        self.publish()
        self.assertEqual(self.lock()["revision"], release)
        self.assertEqual(self.lock()["addon"], "9.0.0")
        self.assertIn("unchanged", self.publish())

    def test_independent_edits_to_the_template_stop_publication(self):
        self.publish()
        self.add_tested_change()
        (self.template / "README.md").write_text("independent edits")
        git(self.template, "commit", "-qa", "--amend", "--no-edit")
        edited = self.head()
        self.assertIn("unexpected", self.publish(failure=True))
        self.assertEqual(self.head(), edited)
        self.assertEqual(git(self.template, "show", "main:README.md"), "independent edits")

    def test_rewinding_main_to_a_previous_publication_stops_writes(self):
        self.publish()
        original = self.head()
        self.add_tested_change()
        self.publish()
        newest = self.head()
        git(self.template, "switch", "-q", "-C", "main", original)
        self.assertIn("unexpected", self.publish(failure=True))
        self.assertEqual(self.head(), original)
        self.assertEqual(git(self.template, "rev-parse", "refs/tags/last-published"), newest)

    def test_stale_test_results_cannot_roll_back_a_newer_builder(self):
        self.add_tested_change()
        self.publish()
        newer = self.head()
        self.publisher.runs.pop()
        self.assertIn("stale", self.publish(failure=True))
        self.assertEqual(self.head(), newer)

    def test_stale_release_data_cannot_roll_back_the_addon_with_the_same_builder(self):
        (self.source / "bridge/config.yaml").write_text("version: 9.0.0\n")
        release = commit(self.source, "Compatible release")
        self.publisher.release("9.0.0", release, prerelease=True)
        self.publish()
        self.assertEqual(self.lock()["revision"], self.original)
        newer = self.head()
        self.publisher.releases.pop()
        self.assertIn("stale", self.publish(failure=True))
        self.assertEqual(self.head(), newer)

    def test_only_the_enabled_public_template_with_default_branch_main_can_receive_writes(self):
        for field, value in [("private", True), ("full_name", "nilsauf/another"),
                             ("default_branch", "Main"), ("is_template", False)]:
            with self.subTest(field=field):
                original = self.publisher.destination[field]
                self.publisher.destination[field] = value
                self.assertIn("public template", self.publish(failure=True))
                self.assertFalse(git(self.template, "branch", "--list"))
                self.publisher.destination[field] = original

    def test_a_newer_test_result_while_preparing_the_commit_invalidates_the_selection(self):
        (self.source / "LICENSE").write_text("new builder")
        newer = commit(self.source, "Compatible change")
        self.publisher.changes["actions/workflows/tests.yml/runs"] = {
            "workflow_runs": [*self.publisher.runs, self.publisher.runs[0] | {"head_sha": newer}]}
        self.assertIn("changed", self.publish(failure=True))
        self.assertFalse(git(self.template, "branch", "--list"))

    def test_a_destination_change_while_preparing_the_commit_stops_the_write(self):
        self.publisher.changes["destination"] = self.publisher.destination | {"is_template": False}
        self.assertIn("public template", self.publish(failure=True))
        self.assertFalse(git(self.template, "branch", "--list"))

    def test_denied_write_leaves_the_previous_template_intact_and_retry_uses_the_same_release(self):
        self.publish()
        original = self.head()
        newer = self.add_tested_change()
        reject = self.template / ".git/hooks/pre-receive"
        reject.write_text("#!/bin/sh\necho 'sensitive Git response' >&2\nexit 1\n")
        reject.chmod(0o755)
        log = self.publish(failure=True)
        self.assertNotIn("sensitive Git response", log)
        self.assertIn("publication failed", log)
        self.assertEqual(self.head(), original)

        reject.unlink()
        self.publish()
        self.assertEqual(self.lock()["revision"], newer)
        self.assertEqual(git(self.template, "rev-parse", "main^"), original)

    def test_denied_checkpoint_update_cannot_advance_main(self):
        self.publish()
        original = self.head()
        self.add_tested_change()
        reject = self.template / ".git/hooks/update"
        reject.write_text('#!/bin/sh\ntest "$1" != refs/tags/last-published\n')
        reject.chmod(0o755)
        self.assertIn("publication failed", self.publish(failure=True))
        self.assertEqual(self.head(), original)
        self.assertEqual(git(self.template, "rev-parse", "refs/tags/last-published"), original)

    def test_a_missing_environment_secret_does_not_fall_back_to_the_source_token(self):
        self.publisher.env["TEMPLATE_TOKEN"] = ""
        self.assertIn("TEMPLATE_TOKEN", self.publish(failure=True))
        self.assertFalse(git(self.template, "branch", "--list"))

    def test_initial_publication_requires_an_empty_repository(self):
        git(self.template, "switch", "-q", "-c", "docs")
        (self.template / "README.md").write_text("independent content")
        independent = commit(self.template, "Existing work")
        self.assertIn("unexpected", self.publish(failure=True))
        self.assertEqual(git(self.template, "show-ref"), f"{independent} refs/heads/docs")

    def test_even_a_fast_forward_is_rejected_if_main_moves_during_the_push(self):
        self.publish()
        original = self.head()
        self.add_tested_change("second")
        self.publish()
        self.add_tested_change("third")

        # Simulate another writer moving main back between inspection and negotiation.
        # A plain fast-forward push would appear safe and silently undo their change.
        git(self.template, "config", "receive.denyCurrentBranch", "ignore")
        receiver = self.source.parent / "moving-main"
        receiver.write_text("""#!/bin/sh
set -eu
unset GIT_DIR
git -C "$DEST" update-ref refs/heads/main "$OLD_HEAD"
exec git receive-pack "$DEST"
""")
        receiver.chmod(0o755)
        self.publisher.env.update(GIT_ALLOW_PROTOCOL="file:ext", GIT_CONFIG_COUNT="2",
                                  GIT_CONFIG_KEY_1="url.ext::moving-main.pushInsteadOf",
                                  GIT_CONFIG_VALUE_1=self.publisher.url, OLD_HEAD=original, DEST=str(self.template))
        self.assertIn("publication failed", self.publish(failure=True))
        self.assertEqual(self.head(), original)
