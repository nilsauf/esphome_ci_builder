"""Propose the official template's lock from the builder this private copy approved."""
from base64 import b64encode
import json
import os
from pathlib import Path
import subprocess
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from builder_lock import parse_lock

SOURCE = "nilsauf/esphome_ci_builder"
TEMPLATE = "nilsauf/esphome_ci_builder_template"
BRANCH = "esphome-ci-builder/update"
REF = f"refs/heads/{BRANCH}"
BOT = "github-actions[bot]"


def github(path, accept="application/vnd.github+json"):
    request = Request(f"{os.environ['GITHUB_API_URL']}/repos/{path}", headers={"Accept": accept})
    with urlopen(request, timeout=30) as response:
        return response.read()


def private(path, method="GET", **fields):
    repo = os.environ["GITHUB_REPOSITORY"]
    request = Request(f"{os.environ['GITHUB_API_URL']}/repos/{repo}/{path}", method=method,
                      data=json.dumps(fields).encode() if fields else None,
                      headers={"Content-Type": "application/json"})
    request.add_unredirected_header("Authorization", f"Bearer {os.environ['GITHUB_TOKEN']}")
    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as exc:
        exc.close()
        if method == "POST" and exc.code == 403:
            raise SystemExit(
                "GitHub denied pull request creation. In Settings → Actions → General → Workflow permissions, "
                "enable “Allow GitHub Actions to create and approve pull requests”, save, and rerun this check. "
                f"https://github.com/{repo}/settings/actions") from None
        raise SystemExit(f"GitHub pull request operation failed (HTTP {exc.code}).") from None


def git(*args):
    # Keep credentials off the command line and out of the checkout.
    credentials = b64encode(f"x-access-token:{os.environ['GITHUB_TOKEN']}".encode()).decode()
    return subprocess.check_output(
        ["git", "--config-env=http.https://github.com/.extraHeader=AUTH", *args], cwd="approved",
        env=os.environ | {"AUTH": "Authorization: Basic " + credentials, "GIT_TERMINAL_PROMPT": "0"},
        text=True, stderr=subprocess.PIPE).strip()


def title(revision):
    return f"Update ESPHome CI Builder to {revision[:12]}"


def description(old, candidate):
    new = candidate["revision"]
    return f"""[Compare builders {old[:12]} → {new[:12]}](https://github.com/{SOURCE}/compare/{old}...{new}).

Before merging, check that your ESPHome CI Builder add-on is **{candidate['addon']}**
and Device Builder uses ESPHome **{candidate['esphome']}**.

After merging, run the **ESPHome Remote Build** self-test with the default inputs.
In Device Builder, use **Install → Manual download** with the
[matching probe](https://github.com/{SOURCE}/blob/{new}/examples/probe.yaml).
Verify compiler output and firmware delivery. Repeat to check cache reuse. Never flash the probe."""


def proposal_tip(base):
    refs = git("ls-remote", "--symref", "origin", "HEAD", REF).splitlines()
    if (base == BRANCH or f"ref: refs/heads/{base}\tHEAD" not in refs
            or f"{os.environ['GITHUB_SHA']}\tHEAD" not in refs):
        raise SystemExit("The default branch changed or is reserved for updates. Check the branch and retry.")
    return next((row.split("\t")[0] for row in refs if row.endswith("\t" + REF)), "")


def require_newer(old, new):
    comparison = json.loads(github(f"{SOURCE}/compare/{old}...{new}"))
    # Without pagination, GitHub includes the comparison head even for long histories.
    if comparison["status"] != "ahead" or comparison["commits"][-1]["sha"] != new:
        raise SystemExit("The template does not identify a newer builder commit.")


def propose(old, candidate):
    base = os.environ["GITHUB_REF_NAME"]
    repo = os.environ["GITHUB_REPOSITORY"]
    query = urlencode(dict(state="open", base=base, head=f"{repo.split('/')[0]}:{BRANCH}"))
    pulls = private(f"pulls?{query}")
    pull = pulls[0] if pulls else None
    tip = proposal_tip(base)
    if pull and (len(pulls) != 1 or not tip or pull["user"]["login"] != BOT
                 or pull["head"]["repo"]["full_name"] != repo):
        raise SystemExit(f"Review the unexpected pull request from {BRANCH}.")
    pending = None
    if tip:
        # A proposal adds exactly one lock commit to a default branch ancestor.
        # After a regular merge even that commit is already on the default branch.
        sha = os.environ["GITHUB_SHA"]
        deepen = ["--unshallow"] if git("rev-parse", "--is-shallow-repository") == "true" else []
        git("fetch", *deepen, "--no-tags", "origin", sha, tip)
        pending = parse_lock(git("show", f"{tip}:builder.lock"))
        parents = git("show", "-s", "--format=%P", tip).split()
        if (len(parents) != 1 or git("merge-base", sha, parents[0]) != parents[0]
                or git("show", "-s", "--format=%an%n%s", tip) != f"{BOT}\n{title(pending['revision'])}"
                or git("diff", "--name-only", parents[0], tip) != "builder.lock"):
            raise SystemExit(f"Review the unexpected changes to {BRANCH}.")
        if pending["revision"] not in (old, candidate["revision"]):
            require_newer(pending["revision"], candidate["revision"])
    subject = title(candidate["revision"])
    body = description(old, candidate)
    if pending != candidate:
        Path("approved/builder.lock").write_text(json.dumps(candidate, indent=2) + "\n")
        git("-c", f"user.name={BOT}", "-c", f"user.email=41898282+{BOT}@users.noreply.github.com",
            "commit", "-m", subject, "--", "builder.lock")
        git("push", f"--force-with-lease={REF}:{tip}", "origin", f"HEAD:{REF}")
    if not pull:
        private("pulls", "POST", head=BRANCH, base=base, title=subject, body=body)
    elif pull["title"] != subject or pull["body"] != body:
        private(f"pulls/{pull['number']}", "PATCH", title=subject, body=body)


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
    require_newer(old, new)
    print(f"Builder update available from {old} to {new}.")
    propose(old, candidate)


if __name__ == "__main__":
    try:
        check()
    except subprocess.CalledProcessError:
        raise SystemExit("Failed to prepare the builder update branch.") from None
    except OSError:
        raise SystemExit("Update check failed. The official template or builder commit is unavailable.") from None
    except (ValueError, LookupError, TypeError):
        raise SystemExit("Update check failed. Invalid builder.lock or GitHub response.") from None
