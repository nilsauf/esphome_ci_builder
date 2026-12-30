"""Publish the compatible builder from a full source checkout."""
from base64 import b64encode
from datetime import datetime
import json
import os
import subprocess
from tempfile import TemporaryDirectory

import yaml

from builder_lock import parse_lock
from render_template import render
from select_builder import preview

TEMPLATE = "nilsauf/esphome_ci_builder_template"
URL = f"https://github.com/{TEMPLATE}.git"
REF = "refs/heads/main"


def git(directory, *args, content=None, token=None):
    command = ["git", "-c", "user.name=ESPHome CI Builder", "-c", "user.email=noreply@github.com"]
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    env.pop("GH_TOKEN", None)
    if token:
        credentials = b64encode(f"x-access-token:{token}".encode()).decode()
        env["AUTH"] = "Authorization: Basic " + credentials
        command.extend(["-c", "http.followRedirects=false", f"--config-env=http.{URL}.extraHeader=AUTH"])
    return subprocess.check_output([*command, *args], input=content, text=True, cwd=directory,
                                   env=env, stderr=subprocess.PIPE).strip()


def destination(repo, token):
    info = json.loads(subprocess.check_output(
        ["gh", "api", f"repos/{TEMPLATE}"], env=dict(os.environ, GH_TOKEN=token), stderr=subprocess.PIPE))
    if (info["full_name"] != TEMPLATE or info["private"] is not False
            or info["is_template"] is not True or info["default_branch"] != "main"):
        raise SystemExit(f"Expected {TEMPLATE} to be a public template with main as its default branch.")
    refs = git(repo, "ls-remote", "--refs", URL).splitlines()
    if not refs:
        return ""
    for line in refs:
        sha, name = line.split("\t")
        if name == REF:
            return sha
    raise SystemExit("Review the unexpected template history. The main branch is missing.")


def write_tree(repo, files):
    for path, content in files.items():
        blob = git(repo, "hash-object", "-w", "--stdin", content=content)
        git(repo, "update-index", "--add", "--cacheinfo", "100644", blob, path)
    return git(repo, "write-tree")


def message(lock, tree):
    return (f"Publish builder {lock['revision']} for add-on {lock['addon']}\n\n"
            f"Template tree: {tree}\nRelease date: {lock['published_at']}")


def previous(repo, head):
    try:
        lock = parse_lock(git(repo, "show", f"{head}:builder.lock"))
        tree = git(repo, "rev-parse", f"{head}^{{tree}}")
        subject = git(repo, "show", "-s", "--format=%B", head)
        lock["published_at"] = subject.rpartition("Release date: ")[2]
        if subject == message(lock, tree):
            return lock
    except (ValueError, subprocess.CalledProcessError):
        pass
    raise SystemExit("Review unexpected changes to the official template before retrying.")


def publish():
    # Only the destination metadata request and push receive this credential.
    token = os.environ.pop("TEMPLATE_TOKEN", "")
    selection = preview()
    if selection["held"]:
        newest = selection["held"][0]
        print(f"::notice::Compatibility hold for {newest['revision']} with add-on "
              f"{selection['addon']}. Check {', '.join(newest['mismatches'])}.")
    if selection["status"] == "hold":
        return
    if not token:
        raise SystemExit("Set the TEMPLATE_TOKEN secret in the template-publication environment.")
    with TemporaryDirectory() as repo:
        git(repo, "init", "--bare", "-q")
        head = destination(repo, token)
        if head:
            git(repo, "fetch", "--no-tags", URL, head)
            old = previous(repo, head)
            if (git(None, "merge-base", old["revision"], selection["revision"]) != old["revision"]
                    or datetime.fromisoformat(old["published_at"]) > datetime.fromisoformat(selection["published_at"])):
                raise SystemExit("Refusing to publish a stale builder or add-on revision.")
        tree = write_tree(repo, render(selection))
        if head and git(repo, "rev-parse", f"{head}^{{tree}}") == tree:
            print("The official template is unchanged.")
            return
        parents = ["-p", head] if head else []
        commit = git(repo, "commit-tree", tree, *parents, "-m", message(selection, tree))
        current = preview()
        if any(selection[key] != current[key] for key in ("revision", "addon_revision", "published_at")):
            raise SystemExit("Builder selection changed during publication. Retry from main.")
        if destination(repo, token) != head:
            raise SystemExit("The official template changed during publication. Review it before retrying.")
        # A Git push supports an empty repository. Even a fast-forward must match
        # the inspected parent. An empty lease requires the branch to be absent.
        try:
            git(repo, "push", f"--force-with-lease={REF}:{head}", URL, f"{commit}:{REF}", token=token)
        except subprocess.CalledProcessError:
            raise SystemExit("Template publication failed. Check for changes to main, branch rules, "
                             "and token permissions before retrying.") from None
        print(f"Published {selection['revision']} for add-on {selection['addon']}.")


if __name__ == "__main__":
    try:
        publish()
    except (OSError, subprocess.CalledProcessError, ValueError, SyntaxError, LookupError,
            TypeError, AttributeError, yaml.YAMLError):
        raise SystemExit("Template publication failed. Check the builder preview, template setup, "
                         "and GitHub access before retrying.") from None
