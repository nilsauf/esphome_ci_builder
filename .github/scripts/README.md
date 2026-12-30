# Preview the compatible builder

From a full, up-to-date clone of `nilsauf/esphome_ci_builder`, run
`python3 -B .github/scripts/select_builder.py`. Use Python 3.11 or later,
PyYAML, Git, and an authenticated GitHub CLI with read access to Contents
and Actions. The preview only reads source history and GitHub metadata.

The JSON output identifies the most recently published add-on, including
experimental releases, and the ESPHome and build exchange protocol versions.
With `status: selected`, `revision` is the newest compatible commit that passed
**Tests** on a push to `main`. Check `held` for newer tested commits and their
mismatches, including missing template or builder files. A published bridge
can predate the template. With `status: hold`, keep the current template and
check again after the matching add-on ships. A lookup failure exits nonzero. Check GitHub
access and fetch the latest source history before retrying.

## Inspect the private repository

From the repository root, render the preview into a new local directory.

```sh
python3 -B .github/scripts/select_builder.py | python3 -B .github/scripts/render_template.py ../esphome-build-preview
```

The renderer reads the workflows, lock parser, README, and license from the
selected commit. Both workflows include the same checkout and validation steps
from `.github/template/bootstrap.yml`. A hold produces no files. The renderer
leaves existing directories untouched and never publishes the result.

Review the five files before distribution. Keep changes to the update check
in `.github/scripts/update_builder.py`. Private copies run this script from
their approved commit. For changes that require owners to replace workflow
files, increment `WORKFLOW_VERSION` in `.github/scripts/builder_lock.py` and
update the manual instructions in `.github/template/README.md`.

## Test against a published bridge offline

From the candidate source checkout, use the test dependencies listed in `AGENTS.md`.
Replace the example tag with the local tag or `addon_revision` from the preview.

```sh
python3 -B -W error::ResourceWarning tests/check_published_bridge.py v0.11.1
```

The check extracts the published `bridge/` and its dispatch workflow into a
temporary directory. The publication, build, and update tests run the candidate
workflows and runner against that bridge using local Git repositories, simulated
GitHub APIs, and a simulated compiler. The check removes the temporary directory
on exit. It runs separately from ordinary test discovery so shallow checkouts
do not need release tags.

## Set up the public template once

Review all changes in `nilsauf/esphome_ci_builder`. Restrict changes to its
`main` branch to trusted maintainers. The publisher runs code from that branch
and writes directly to the template. You need no other checkout or Git remote.

1. On GitHub, create **nilsauf/esphome_ci_builder_template** as a public
   repository with `main` as its default branch. Leave it empty. Skip the
   README, license, and `.gitignore` options. In **Settings → General**, enable
   [Template repository](https://docs.github.com/en/repositories/creating-and-managing-repositories/creating-a-template-repository).
   Limit write access. Allow the publishing maintainer to push to `main` and
   create and move the lightweight tag `last-published`. Leave both absent
   until the publisher creates them together on the first successful push.
2. In **nilsauf/esphome_ci_builder → Settings → Environments**, create
   [an environment](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)
   named `template-publication`. Choose **Selected branches and tags** and
   allow only the branch `main`. Review changes to any workflow that requests
   this environment.
3. Create a [fine-grained personal access token](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens#creating-a-fine-grained-personal-access-token)
   with a limited lifetime. Choose owner **nilsauf**, **Only select repositories**,
   and **esphome_ci_builder_template** alone. Give **Contents** and **Workflows**
   **Read and write**. Verify that no private copy is selected.
4. Save the token as the `TEMPLATE_TOKEN` **environment secret** in
   `template-publication`. Keep it out of repository secrets, Home Assistant,
   private workflows, and local Git configuration. The source workflow uses its
   built-in read-only token for source history, releases, and test results.
5. After **Tests** passes on a push to `main`, check **Actions → Publish builder
   template** in the source repository. To start it yourself, choose **Run
   workflow** on `main`. Confirm that `main` and `last-published` point to the
   same commit. Verify that the template contains only
   `.github/workflows/esphome-remote.yml`, `.github/workflows/update-builder.yml`,
   `README.md`, `LICENSE`, and `builder.lock`. Compare the lock to the preview
   and test a fresh private copy before directing users to the template.

Before the token expires, create a replacement with the same scope, update
the environment secret, and run **Publish builder template**. Confirm that
GitHub accepted the credential, then revoke the old token. An unchanged run
checks access to template metadata. The next push verifies write access.

## Understand publication results and retry

Successful **Tests** runs for pushes to `main` and successful **Release ESPHome CI
Builder** runs on `main` trigger the same publisher. Jobs run one at a time.
Before using the template token, the workflow checks out the newest commit in
the first-parent history of `main` that passed **Tests** on a push to `main`.
That commit supplies the publisher and renderer. If it lacks the publisher,
wait for a push with the publication tools to pass **Tests**.

Each run selects a compatible builder from current test results, including
when you retry. The latest published add-on includes experimental prereleases
and excludes drafts.

- **Compatibility hold** means a tested commit requires a different add-on or
  lacks builder files. The newest compatible revision can still publish.
  If none qualifies, the previous template stays in place. The next add-on
  release triggers another check, even if `main` has advanced. A newer release
  can require an earlier builder if the previous pin fails compatibility checks.
  Private copies still only propose updates to newer builder commits.
- **Unchanged** means all five files already match. No commit is created.
- **Failure** means you should check the preview, token, template settings,
  and branch and tag rules. The publisher rechecks the selection and destination
  before an atomic push. Both `main` and `last-published` must still match the
  last inspected commit. If the server cannot update both together, the push fails.

If either reference is missing or they disagree, preserve and review independent
work before making repairs. Verify the last successful publication against its
workflow run, `builder.lock`, and the tree recorded in the template commit.
Have a maintainer restore both `main` and the lightweight `last-published` tag
to that verified commit. Bring intended changes through source review.

After resolving a failure, run **Actions → Publish builder template → Run
workflow** on `main`. This retries publication independently of the add-on
image and GitHub release.

## Verify the rollout on GitHub

Complete these checks before switching the dashboard and setup guides. Record
the date, versions, run IDs, builder revisions, pull request number, and each
result or blocker in private rollout notes. Keep offline and Home Assistant
results separate. Omit tokens, device projects, and log contents.

1. Require `status: selected` from the preview. Confirm the official repository
   is public with **Template repository** enabled. Compare all five files on
   `main` with the rendered preview. Check the publisher token's repository
   selection in GitHub settings. It must cover only the public template.
2. While signed in, open the [repository form](https://github.com/new?template_owner=nilsauf&template_name=esphome_ci_builder_template&name=esphome-build&visibility=private).
   Verify `nilsauf/esphome_ci_builder_template`, the suggested `esphome-build`
   name, editable owner and name, and **Private**. Create a fresh private copy
   and confirm the same five files. Open the [token form](https://github.com/settings/personal-access-tokens/new?name=ESPHome+CI+Builder&actions=write&contents=write).
   Verify **Actions** and **Contents** both show **Read and write**. Select
   only the test repository. The self-test needs no personal token.
3. In the copy, run **Actions → ESPHome Remote Build → Run workflow** on the
   default branch with all defaults. This uses runner minutes. Verify encrypted
   transfer, draft release deletion, the isolated receiver test, and cold and
   warm probe compilations.
4. Confirm the test repository allows GitHub Actions to create pull requests
   as described in its README. Wait for the template to publish a newer
   compatible builder with the same `workflow` version in `builder.lock`. Run
   **Check for builder updates** twice on the private default branch. Expect
   one open pull request changing only `builder.lock`. Review
   the comparison and required versions. Repeat the self-test while review
   is pending. Expect the original revision.
5. Have the owner merge the pull request. Start a fresh self-test and expect
   the proposed revision. Repeat the update check and confirm it finds no update.

For each self-test, open `builder.lock` at the private commit linked from the
run. Compare its full `revision` with the expected public builder commit.
Require **Fetch the approved builder** to pass. That step checks the detached
builder's full `HEAD` against the lock from that run.
