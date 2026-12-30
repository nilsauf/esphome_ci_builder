"""Read-only preview of the builder compatible with the published add-on."""
import ast
from datetime import datetime
import json
import re
import subprocess

import yaml


WORKFLOW = ".github/workflows/esphome-remote.yml"
WORKFLOWS = {
    WORKFLOW: ".github/template/esphome-remote.yml",
    ".github/workflows/update-builder.yml": ".github/template/update-builder.yml",
}
PARSER = ".github/scripts/builder_lock.py"
BOOTSTRAP = ".github/template/bootstrap.yml"
README = ".github/template/README.md"
REQUIRED = {
    PARSER, BOOTSTRAP, README, "LICENSE", *WORKFLOWS.values(),
    ".github/scripts/update_builder.py", ".github/actions/build/action.yml",
    ".github/actions/remote/action.yml", ".github/actions/remote/main.cjs", ".github/actions/remote/cache.cjs",
    "runner.py", "build_cache.py", "examples/probe.yaml", "bridge/Dockerfile", "bridge/smoke.py",
    "bridge/cache_keys.py", "bridge/common.py", "bridge/exchange.py", "bridge/github_api.py",
    "bridge/remote.py", "bridge/settings.py", "bridge/transfer.py",
}


def github(path, *options):
    return json.loads(subprocess.check_output(
        ["gh", "api", *options, "repos/nilsauf/esphome_ci_builder/" + path], text=True))


def commit_id(value, kind):
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{40}", value):
        raise ValueError(f"Invalid {kind} commit ID.")
    return value


def source(revision, path):
    return subprocess.check_output(["git", "show", f"{revision}:{path}"], text=True)


def tested_revisions():
    tip = commit_id(github("commits/main")["sha"], "main")
    history = subprocess.check_output(["git", "rev-list", "--first-parent", tip], text=True)
    pages = github("actions/workflows/tests.yml/runs?per_page=100", "--paginate", "--slurp")
    passed = set()
    for page in pages:
        if not isinstance(page["workflow_runs"], list):
            raise ValueError("Invalid test run list.")
        for run in page["workflow_runs"]:
            if run["head_branch"] != "main" or run["event"] != "push":
                continue
            revision = commit_id(run["head_sha"], "test")
            status, conclusion = run["status"], run["conclusion"]
            if not isinstance(status, str) or (status == "completed" and not isinstance(conclusion, str)):
                raise ValueError("Invalid test run status or conclusion.")
            if status == "completed" and conclusion == "success":
                passed.add(revision)
    eligible = [revision for revision in history.splitlines() if revision in passed]
    if not eligible:
        raise ValueError("No test data confirms a successful push to main.")
    return eligible


def constant(revision, path, name):
    # Inspect literal pins without importing or executing code from another revision.
    for node in ast.parse(source(revision, path)).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise ValueError(f"Missing {name} in {revision}:{path}.")


def missing_assets(revision):
    tree = subprocess.check_output(["git", "ls-tree", "-r", revision], text=True)
    regular = {entry.split("\t", 1)[1] for entry in tree.splitlines() if entry.startswith("100")}
    return sorted(REQUIRED - regular)


def contract(revision, published=False):
    if published:
        image = constant(revision, "bridge/remote.py", "IMAGE")
    else:
        image = source(revision, "bridge/Dockerfile").splitlines()[0].removeprefix("FROM ")
    workflow = WORKFLOW if published else WORKFLOWS[WORKFLOW]
    document = yaml.safe_load(source(revision, workflow))
    # PyYAML parses an unquoted "on" as True. Help text does not affect dispatch.
    inputs = document.get("on", document.get(True))["workflow_dispatch"]["inputs"]
    for field in inputs.values():
        field.pop("description", None)
        field.setdefault("required", False)
    return {
        "ESPHome image": image,
        "build exchange protocol": constant(revision, "bridge/exchange.py", "PROTOCOL"),
        "workflow dispatch inputs": inputs,
    }


def preview():
    pages = github("releases?per_page=100", "--paginate", "--slurp")
    releases = []
    for page in pages:
        if not isinstance(page, list):
            raise ValueError("Invalid release list.")
        for release in page:
            if not isinstance(release["draft"], bool):
                raise ValueError("Invalid release draft flag.")
            if not release["draft"]:
                releases.append(release)
    latest = max(releases, key=lambda release: datetime.fromisoformat(release["published_at"]), default=None)
    if not latest:
        raise ValueError("No published add-on release found.")
    tag = latest["tag_name"]
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("Invalid release tag.")
    published = commit_id(github("commits/" + tag)["sha"], "release")
    addon = yaml.safe_load(source(published, "bridge/config.yaml"))["version"]
    if tag != "v" + addon:
        raise ValueError("The release tag does not match the add-on version.")
    target = contract(published, published=True)
    if type(target["build exchange protocol"]) is not int or target["build exchange protocol"] < 1:
        raise ValueError("Invalid published build exchange protocol.")
    image = re.fullmatch(r"ghcr\.io/esphome/esphome:([0-9]{4}\.[0-9]{1,2}\.[0-9]+)", target["ESPHome image"])
    if not image:
        raise ValueError("Invalid published ESPHome image.")
    result = dict(status="hold", addon=addon, addon_revision=published, published_at=latest["published_at"],
                  esphome=image[1], protocol=target["build exchange protocol"], revision=None, held=[])
    for revision in tested_revisions():
        missing = missing_assets(revision)
        if missing:
            mismatches = ["Missing builder files: " + ", ".join(missing)]
        else:
            candidate = contract(revision)
            mismatches = [key for key in target if target[key] != candidate[key]]
        if not mismatches:
            result.update(status="selected", revision=revision)
            break
        result["held"].append(dict(revision=revision, mismatches=mismatches))
    return result


if __name__ == "__main__":
    try:
        print(json.dumps(preview(), indent=2))
    except (OSError, subprocess.CalledProcessError, ValueError, SyntaxError, LookupError,
            TypeError, AttributeError, yaml.YAMLError) as exc:
        raise SystemExit(f"Builder preview failed. {exc}") from None
