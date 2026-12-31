"""Local Git repositories for the public builder and private template tests."""
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import yaml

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


def source_file(name):
    source = ROOT / name
    if source.resolve() != source or not source.is_file():
        raise ValueError(f"Missing or redirected builder file: {name}")
    return source


def copy_bridge_runtime(destination):
    """Follow the Dockerfile's flat COPY list without including settings or build data."""
    for line in source_file("bridge/Dockerfile").read_text().splitlines():
        if not re.match(r"\s*COPY\s+", line, re.IGNORECASE):
            continue
        args = shlex.split(line)
        if len(args) > 1 and args[1].startswith("--from="):
            continue
        if len(args) < 3 or args[-1] not in (".", "./"):
            raise ValueError(f"Unsupported bridge COPY: {line}")
        for name in args[1:-1]:
            if not re.fullmatch(r"\w[\w.-]*\.(py|html|css|js)", name):
                raise ValueError(f"Unexpected bridge runtime file: {name}")
            shutil.copyfile(source_file(f"bridge/{name}"), destination / name)


def copy_source(repo):
    # Never include local settings or build data in a test commit.
    for name in (
        "runner.py", "build_cache.py", "examples/probe.yaml", "LICENSE", "README.md",
        "bridge/config.yaml", "bridge/DOCS.md", "bridge/Dockerfile",
        ".github/workflows/update-esphome.yml", ".github/scripts/update_esphome.py",
        ".github/actions/build/action.yml", ".github/actions/remote/action.yml",
        ".github/actions/remote/cache.cjs", ".github/actions/remote/main.cjs",
        ".github/workflows/esphome-remote.yml", ".github/scripts/builder_lock.py",
        ".github/scripts/select_builder.py", ".github/scripts/render_template.py",
        ".github/scripts/publish_template.py",
        ".github/scripts/update_builder.py", ".github/template/bootstrap.yml",
        ".github/template/README.md", ".github/template/esphome-remote.yml",
        ".github/template/update-builder.yml",
    ):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_file(name), repo / name)
    copy_bridge_runtime(repo / "bridge")


def render(repo, preview, destination):
    subprocess.run([sys.executable, "-B", ROOT / ".github/scripts/render_template.py", destination],
                   input=json.dumps(preview), cwd=repo, text=True, check=True)


class Publisher:
    """Run the publisher against GitHub metadata and a local Git receive-pack."""

    def __init__(self, source, template):
        self.source = source
        init_repo(template)
        git(template, "config", "receive.denyCurrentBranch", "updateInstead")
        self.runs = []
        self.releases = []
        self.api = {"releases": self.releases, "actions/workflows/tests.yml/runs": {"workflow_runs": self.runs}}
        self.destination = dict(full_name="nilsauf/esphome_ci_builder_template", private=False,
                                is_template=True, default_branch="main")
        self.api["destination"] = self.destination
        self.changes = {}
        self.url = "https://github.com/nilsauf/esphome_ci_builder_template.git"
        gh = source.parent / "gh"
        gh.write_text("""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
assert sys.argv[1] == "api"
assert "TEMPLATE_TOKEN" not in os.environ
path = sys.argv[-1].split("?")[0]
if path == "repos/nilsauf/esphome_ci_builder_template":
    assert os.environ["GH_TOKEN"] == "publisher-token"
    key = "destination"
else:
    assert os.environ["GH_TOKEN"] == "source-token"
    assert path.startswith("repos/nilsauf/esphome_ci_builder/")
    key = path.split("/", 3)[-1]
fixture = Path(os.environ["GITHUB_FIXTURE"])
state = json.loads(fixture.read_text())
data = state["api"][key]
if key == "destination" and state["changes"]:
    state["api"].update(state["changes"])
    state["changes"].clear()
    fixture.write_text(json.dumps(state))
print(json.dumps([data] if "--slurp" in sys.argv else data))
""")
        gh.chmod(0o755)
        self.env = dict(PATH=f"{source.parent}:{os.environ['PATH']}", GH_TOKEN="source-token",
                        TEMPLATE_TOKEN="publisher-token", GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_COUNT="1",
                        GIT_CONFIG_KEY_0=f"url.{template.as_uri()}.insteadOf", GIT_CONFIG_VALUE_0=self.url)

    def release(self, version, revision, *, prerelease=False, draft=False):
        tag = "v" + version
        date = f"2026-01-{len(self.releases) + 1:02d}T00:00:00Z"
        self.releases.append(dict(tag_name=tag, draft=draft, prerelease=prerelease, published_at=date))
        self.api["commits/" + tag] = {"sha": revision}

    def tested(self, revision):
        self.runs.append(dict(head_sha=revision, head_branch="main", event="push",
                              status="completed", conclusion="success"))

    def run(self):
        self.api["commits/main"] = {"sha": git(self.source, "rev-parse", "main")}
        fixture = self.source.parent / "github.json"
        fixture.write_text(json.dumps(dict(api=self.api, changes=self.changes)))
        workflow = yaml.safe_load((ROOT / ".github/workflows/publish-template.yml").read_text())
        with TemporaryDirectory(dir=self.source.parent) as tmp:
            checkout = Path(tmp) / "checkout"
            git(self.source, "clone", "-q", "--branch", "main", ".", checkout)
            for step in workflow["jobs"]["publish"]["steps"]:
                if "GH_TOKEN" not in step.get("env", {}):
                    continue
                env = self.env | {"GITHUB_FIXTURE": str(fixture), "RUNNER_TEMP": tmp}
                if "TEMPLATE_TOKEN" not in step["env"]:
                    env.pop("TEMPLATE_TOKEN")
                result = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], cwd=checkout,
                                        text=True, capture_output=True, env=env)
                if result.returncode:
                    return result
            return result
