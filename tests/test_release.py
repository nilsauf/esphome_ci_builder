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
