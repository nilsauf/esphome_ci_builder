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
