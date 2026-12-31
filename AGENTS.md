# Working on ESPHome CI Builder

Use `esphome_ci_builder` for the project name and **ESPHome CI Builder** for the display name. GitHub Actions is the current CI provider.

## Language

Use US English throughout this repository. This includes documentation, dashboard text and accessibility labels, Home Assistant configuration labels, workflow steps, logs, errors, comments, examples, tests, and new commit messages. Use `en-US` for dashboard dates and numbers. Preserve user-supplied filenames and device names. Keep protocol values, API keys, and CLI identifiers stable when editing display text.

## Project structure

- `bridge/` is the Home Assistant add-on and its Docker build context. `app.py` handles Ingress and receiver startup. `session.py` manages one build at a time. `remote.py` coordinates GitHub requests and the transfer of encrypted assets.
- `bridge/index.html`, `bridge/ui.js`, and `bridge/ui.css` implement the dashboard. Use relative URLs for Ingress, render dynamic values as text, and keep the CSRF check on state-changing requests.
- `.github/workflows/esphome-remote.yml` supports existing private repositories. New private copies use the workflow from `.github/template/` to fetch the builder commit in `builder.lock`. Both start a fresh GitHub-hosted runner per build. `runner.py` and `build_cache.py` run the compiler and manage its workspace. `.github/actions/remote/` integrates the GitHub cache.
- `README.md` describes setup and architecture. `bridge/DOCS.md` is the standalone guide that Home Assistant displays. Keep both in sync with the dashboard and `bridge/translations/en.yaml`.

## Behavior to preserve

- Use the ESPHome receiver for pairing and delivery. Send compiler output to Device Builder. Mark a build successful after the receiver accepts the firmware.
- Use the GitHub API and the private repository's default branch for remote jobs. Protect tokens, keys, device projects, and log contents. Keep them out of source control, the repository template, and build history.
- Keep caches isolated by installation and relative YAML path. A single-device clean must leave other devices untouched. Use `tests/cache_keys.json` to check that Python and JavaScript agree on cache keys.
- Match the ESPHome image in `bridge/Dockerfile`, `bridge/remote.py`, and the workflow. For a release, update the version in `bridge/config.yaml`, the dashboard footer, and both guides. Add the new version to the public `bridge/CHANGELOG.md`. Keep the publishing workflow and script out of the private build template.

## Template and verification

Build the add-on directly from `bridge/`. Check the Dockerfile's `COPY` instructions when runtime files change. Review the GitHub template in `.github/template/` and `.github/scripts/`. Publish only `.github/workflows/esphome-remote.yml`, `.github/workflows/update-builder.yml`, `builder.lock`, `README.md`, and `LICENSE`. See [.github/scripts/README.md](.github/scripts/README.md) for compatibility checks, publication, and retries.

Run these commands from the repository root with Python 3.11 or later, aiohttp, cryptography, PyYAML, Node.js, Git, GNU tar, jq, and zstd available.

```sh
python3 -B -W error::ResourceWarning -m unittest discover -s tests -v
node tests/ui.cjs
node tests/cache_action.cjs
git diff --check
```

The offline suite simulates GitHub and compilation. Report live GitHub and Home Assistant checks separately. Use `examples/probe.yaml` only for a manual download test. Never flash the probe to a device.
