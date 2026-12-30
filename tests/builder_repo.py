"""Local Git repositories for the public builder and private template tests."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

from bridge.repo_template import ADDON

ROOT = Path(__file__).resolve().parents[1]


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


def copy_source(repo):
    # Never include local settings or build data in a test commit.
    for name in (
        "runner.py", "build_cache.py", "examples/probe.yaml", "LICENSE",
        ".github/actions/build/action.yml", ".github/actions/remote/action.yml",
        ".github/actions/remote/cache.cjs", ".github/actions/remote/main.cjs",
        ".github/workflows/esphome-remote.yml", ".github/scripts/builder_lock.py",
        ".github/scripts/update_builder.py", ".github/template/bootstrap.yml",
        ".github/template/README.md", ".github/template/esphome-remote.yml",
        ".github/template/update-builder.yml", *("bridge/" + path for path in ADDON),
    ):
        source = ROOT / name
        if source.resolve() != source or not source.is_file():
            raise ValueError(f"Missing or redirected builder file: {name}")
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, repo / name)


def render(repo, preview, destination):
    subprocess.run([sys.executable, "-B", ROOT / ".github/scripts/render_template.py", destination],
                   input=json.dumps(preview), cwd=repo, text=True, check=True)
