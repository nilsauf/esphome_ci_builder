# Preview the compatible builder

From a full, up-to-date clone of `nilsauf/esphome_ci_builder`, run
`python3 -B .github/scripts/select_builder.py`. Use Python 3.11 or later,
PyYAML, Git, and an authenticated GitHub CLI with read access to Contents
and Actions. The preview only reads source history and GitHub metadata.

The JSON output identifies the most recently published add-on, including
experimental releases, and the ESPHome and build exchange protocol versions.
With `status: selected`, `revision` is the newest compatible commit that passed
**Tests** on a push to `main`. Check `held` for newer tested commits and their
mismatches. With `status: hold`, keep the current template and check again
after the matching add-on ships. A lookup failure exits nonzero. Check GitHub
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
