"""Exercise the ESPHome update and image selection steps in a source checkout."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

from bridge import remote
from builder_repo import copy_source, git, init_repo


class ESPHomeUpdate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = Path(tmp.name)
        self.repo = self.workspace / "builder"
        init_repo(self.repo)
        copy_source(self.repo)
        self.files = ["bridge/Dockerfile", "bridge/remote.py", "README.md", "bridge/DOCS.md"]
        for name in self.files:
            path = self.repo / name
            path.write_text(path.read_text().replace(remote.IMAGE, "ghcr.io/esphome/esphome:2026.9.9"))
        git(self.repo, "add", ".")
        workflow = yaml.safe_load((self.repo / ".github/workflows/update-esphome.yml").read_text())
        self.steps = {step["id"]: step for step in workflow["jobs"]["update"]["steps"] if "id" in step}
        self.output = self.workspace / "output"

    def run_update(self, tag, check=True):
        # Substitute only the GitHub release lookup. Run the actual workflow commands.
        script = 'gh() { echo "$TAG"; }\n' + self.steps["release"]["run"]
        return subprocess.run(["bash", "-e", "-c", script], cwd=self.repo, check=check,
                              env=dict(os.environ, TAG=tag, GITHUB_OUTPUT=str(self.output)),
                              capture_output=True, text=True)

    def changed(self):
        return git(self.repo, "ls-files", "--modified", "--others").splitlines()

    def test_update_changes_only_the_image_pins_and_guides(self):
        self.run_update("2026.10.0")
        image = "ghcr.io/esphome/esphome:2026.10.0"
        self.assertEqual(self.output.read_text(), "version=2026.10.0\n")
        self.assertCountEqual(self.changed(), self.files)
        self.assertCountEqual(self.changed(), self.steps["pr"]["with"]["add-paths"].splitlines())
        for name in self.files:
            self.assertIn(image, (self.repo / name).read_text())

        workflow = yaml.safe_load((self.repo / ".github/workflows/esphome-remote.yml").read_text())
        steps = workflow["jobs"]["builder"]["steps"]
        checkout = next(step["with"] for step in steps if step.get("uses", "").startswith("actions/checkout@"))
        self.assertIs(checkout["persist-credentials"], False)
        self.assertEqual(self.workspace / checkout["path"], self.repo)
        action = next(step["uses"] for step in steps if step.get("uses", "").startswith("./"))
        manifest = yaml.safe_load((self.workspace / action / "action.yml").read_text())
        select = next(step for step in manifest["runs"]["steps"] if step.get("id") == "image")
        env_file = self.workspace / "env"
        cwd = self.workspace / select.get("working-directory", ".")
        subprocess.run(["bash", "-e", "-c", select["run"]], cwd=cwd, check=True,
                       env=dict(os.environ, GITHUB_ENV=str(env_file)))
        self.assertEqual(env_file.read_text(), f"ESP_IMAGE={image}\n")

    def test_same_or_older_version_does_nothing(self):
        for tag in ("2026.9.9", "2026.8.12", "2025.12.10"):
            self.run_update(tag)
            self.assertFalse(self.output.exists())
            self.assertEqual(self.changed(), [])

    def test_rejects_unstable_or_invalid_tags(self):
        for tag in ("2026.10.0b1", "latest", "2026.13.1", "2026.10.1\nextra=value"):
            self.assertNotEqual(self.run_update(tag, check=False).returncode, 0)
            self.assertFalse(self.output.exists())
            self.assertEqual(self.changed(), [])

    def test_inconsistent_pin_stops_before_writing(self):
        (self.repo / "bridge/remote.py").write_text('IMAGE = "ghcr.io/esphome/esphome:2026.9.90"\n')
        result = self.run_update("2026.9.10", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bridge/remote.py", result.stderr)
        self.assertEqual(self.changed(), ["bridge/remote.py"])
        self.assertFalse(self.output.exists())
