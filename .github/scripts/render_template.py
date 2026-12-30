"""Render a selected builder from Git objects into a new local directory."""
import json
from pathlib import Path
import subprocess
import sys
from textwrap import indent

from builder_lock import parse_lock
from select_builder import BOOTSTRAP, PARSER, README, WORKFLOWS, commit_id, constant, source


def render(selection):
    if selection["status"] != "selected":
        raise ValueError("No compatible builder selected.")
    revision = commit_id(selection["revision"], "builder")
    lock = dict(revision=revision, addon=selection["addon"], esphome=selection["esphome"],
                workflow=constant(revision, PARSER, "WORKFLOW_VERSION"))
    content = json.dumps(lock, indent=2) + "\n"
    parse_lock(content)

    bootstrap = source(revision, BOOTSTRAP).replace(
        "    # Validate builder.lock", indent(source(revision, PARSER).rstrip(), "    "))
    files = {
        "builder.lock": content,
        "README.md": source(revision, README).replace("@REVISION@", revision),
        "LICENSE": source(revision, "LICENSE"),
    }
    for path, template in WORKFLOWS.items():
        files[path] = source(revision, template).replace(
            "      # Include the approved builder", indent(bootstrap.rstrip(), "      "))
    return files


if __name__ == "__main__":
    try:
        files = render(json.load(sys.stdin))
        destination = Path(sys.argv[1])
        destination.mkdir()
        (destination / ".github/workflows").mkdir(parents=True)
        for name, content in files.items():
            (destination / name).write_text(content)
    except (OSError, subprocess.CalledProcessError, ValueError, LookupError, TypeError) as exc:
        raise SystemExit(f"Cannot render template. {exc}") from None
