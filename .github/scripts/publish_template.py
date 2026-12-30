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
CHECKPOINT = "refs/tags/last-published"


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
    lines = git(repo, "ls-remote", "--refs", URL).splitlines()
    refs = {name: sha for sha, name in (line.split("\t") for line in lines)}
    if not refs:
        return ""
    if REF not in refs or refs[REF] != refs.get(CHECKPOINT):
        raise SystemExit("Review unexpected template changes. The main branch and last-published tag "
                         "must point to the same commit.")
    return refs[REF]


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
        commit_message = git(repo, "show", "-s", "--format=%B", head)
        lock["published_at"] = commit_message.rpartition("Release date: ")[2]
        if commit_message == message(lock, tree):
            return lock, tree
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
        previous_tree = None
        if head:
            git(repo, "fetch", "--no-tags", URL, head)
            old, previous_tree = previous(repo, head)
            previous_release = datetime.fromisoformat(old["published_at"])
            release = datetime.fromisoformat(selection["published_at"])
            # Missing test results alone cannot justify moving to an earlier builder.
            replaces_held = release > previous_release and any(
                item["revision"] == old["revision"] for item in selection["held"])
            ancestor = git(None, "merge-base", old["revision"], selection["revision"])
            if release < previous_release or (ancestor != old["revision"] and not replaces_held):
                raise SystemExit("Refusing to publish a stale builder or add-on revision.")
        tree = write_tree(repo, render(selection))
        if previous_tree == tree:
            print("The official template is unchanged.")
            return
        parents = ["-p", head] if head else []
        commit = git(repo, "commit-tree", tree, *parents, "-m", message(selection, tree))
        if selection != preview():
            raise SystemExit("Builder selection changed during publication. Retry from main.")
        if destination(repo, token) != head:
            raise SystemExit("The official template changed during publication. Review it before retrying.")
        # Both refs must still match the inspected parent, or both must be absent.
        try:
            git(repo, "push", "--atomic", f"--force-with-lease={REF}:{head}",
                f"--force-with-lease={CHECKPOINT}:{head}", URL, f"{commit}:{REF}", f"{commit}:{CHECKPOINT}",
                token=token)
        except subprocess.CalledProcessError:
            raise SystemExit("Template publication failed. Check main and last-published, repository rules, "
                             "atomic push support, and token permissions before retrying.") from None
        print(f"Published {selection['revision']} for add-on {selection['addon']}.")


if __name__ == "__main__":
    try:
        publish()
    except (OSError, subprocess.CalledProcessError, ValueError, SyntaxError, LookupError,
            TypeError, AttributeError, yaml.YAMLError):
        raise SystemExit("Template publication failed. Check the builder preview, template setup, "
                         "and GitHub access before retrying.") from None
