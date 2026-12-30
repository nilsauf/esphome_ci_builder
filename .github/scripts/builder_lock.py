"""Embedded in both private workflows before fetching any public code."""
import json
from pathlib import Path
import re

WORKFLOW_VERSION = 1


def unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def parse_lock(text):
    try:
        lock = json.loads(text, object_pairs_hook=unique)
        if (set(lock) != {"revision", "addon", "esphome", "workflow"}
                or type(lock["workflow"]) is not int or lock["workflow"] < 1
                or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", lock["addon"])
                or not re.fullmatch(r"[0-9]{4}\.[0-9]{1,2}\.[0-9]+", lock["esphome"])
                or not re.fullmatch(r"[a-f0-9]{40}", lock["revision"])):
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("Invalid builder.lock.") from None
    return lock


if __name__ == "__main__":
    path = Path("approved/builder.lock")
    if path.is_symlink() or not path.is_file():
        raise SystemExit("Expected a regular builder.lock file at the approved commit.")
    try:
        approved = parse_lock(path.read_text())
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    if approved["workflow"] != WORKFLOW_VERSION:
        raise SystemExit("Unsupported workflow version in builder.lock.")
    print(approved["revision"])
