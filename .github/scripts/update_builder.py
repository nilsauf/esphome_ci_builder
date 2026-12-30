"""Check the official template from the builder this private copy approved."""
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen

from builder_lock import parse_lock

SOURCE = "nilsauf/esphome_ci_builder"
TEMPLATE = "nilsauf/esphome_ci_builder_template"


def github(path, accept="application/vnd.github+json"):
    request = Request(f"{os.environ['GITHUB_API_URL']}/repos/{path}", headers={"Accept": accept})
    with urlopen(request, timeout=30) as response:
        return response.read()


def check():
    approved = parse_lock(Path("approved/builder.lock").read_text())
    candidate = parse_lock(github(f"{TEMPLATE}/contents/builder.lock?ref=main", "application/vnd.github.raw+json"))
    if candidate["workflow"] != approved["workflow"]:
        print(f"::notice::The official template requires workflow version {candidate['workflow']}. "
              "Review esphome-remote.yml and update-builder.yml before changing builder.lock. "
              f"See https://github.com/{TEMPLATE}#manual-workflow-changes")
        return
    old, new = approved["revision"], candidate["revision"]
    if old == new:
        print("The approved builder revision is up to date.")
        return
    comparison = json.loads(github(f"{SOURCE}/compare/{old}...{new}"))
    # Without pagination, GitHub includes the comparison head even for long histories.
    if comparison["status"] != "ahead" or comparison["commits"][-1]["sha"] != new:
        raise SystemExit("The template does not identify a newer builder commit.")
    print(f"Builder update available from {old} to {new}.")


if __name__ == "__main__":
    try:
        check()
    except OSError:
        raise SystemExit("Update check failed. The official template or builder commit is unavailable.") from None
    except (ValueError, LookupError, TypeError):
        raise SystemExit("Update check failed. Invalid builder.lock or GitHub response.") from None
