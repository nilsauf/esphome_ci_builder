# ESPHome CI Builder 0.11.1

ESPHome CI Builder is a Home Assistant add-on that connects ESPHome Device Builder to a remote CI runner. When you select **Install** and Device Builder requests a compilation, the add-on starts a fresh runner. The runner returns the firmware to ESPHome for download or installation over USB or OTA.

**GitHub Actions is currently the only supported CI provider.** You need a private GitHub.com repository and a token scoped to that repository. The add-on acts as a bridge to GitHub over outbound HTTPS, so you can run it without a VPN, a public IP address, or port forwarding.

**Experimental release.** The offline tests simulate GitHub and compilation. A complete build with GitHub, Home Assistant OS, and a paired Device Builder still needs verification. The adapter depends on ESPHome's CLI and directory layout. Start with the workflow self-test, then use **Install → Manual download** with the sample project. Do not flash the sample to a device.

[Setup](#install-the-add-on) · [Dashboard](#dashboard) · [Configuration](#configuration) · [Architecture](#how-builds-and-file-transfers-work) · [Caching](#cache-isolation-and-clean-builds) · [Add-on guide](bridge/DOCS.md)

## Install the add-on

On Home Assistant OS (amd64 or aarch64), use this button to add the public ESPHome CI Builder repository to the app store.

[![Add the ESPHome CI Builder repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fnilsauf%2Fesphome_ci_builder)

1. Select **Add** in Home Assistant. If the button doesn't open the dialog, go to **Settings → Apps → Install app → ⋮ → Repositories**, enter `https://github.com/nilsauf/esphome_ci_builder`, and select **Add**.
2. Find **ESPHome CI Builder** in the app store and select **Install**. Home Assistant downloads the matching image from the GitHub Container Registry (GHCR).
3. Enable **Start on boot**, select **Start**, then **Open web UI**.

Leave `repository` and `github_token` blank for the first start. The dashboard and template download work before GitHub setup or pairing. You'll configure your **private build repository** below.

<details>
<summary>Install a local copy for development</summary>

Copy the contents of `bridge/`, including `repo-assets.zip`, to `/local_apps/esphome_ci_builder/` on Home Assistant OS. If you copied the public source tree, remove the top-level `image` line from the local copy of `config.yaml` to build your changes. Older installations use `/addons` for local apps. In the app store, select **⋮ → Check for updates**, then install **ESPHome CI Builder** under **Local apps**. Stop any other copy before starting this one so the ports are available.

</details>

## Set up your build repository

### 1. Download the template

Open **Settings → Set up your build repository → Download repository template** in the add-on. If you haven't configured a repository yet, the guide also appears on **Overview**. Extract `esphome-build-repo.zip` into an empty folder. Use this template instead of copying the public `esphome_ci_builder/` source tree into your private repository. It omits the public release workflow and the `image` setting so local installations build from source.

The folder containing `runner.py` is the repository root. Include hidden files when copying the contents. Check for these paths before publishing.

| Path | Purpose |
| --- | --- |
| `.github/workflows/esphome-remote.yml` | Remote builds and the manual self-test |
| `.github/workflows/tests.yml` | Automated Python and JavaScript tests on every branch push |
| `.github/workflows/update-esphome.yml` and `.github/scripts/update_esphome.py` | Daily checks and pull requests for stable ESPHome releases |
| `.github/dependabot.yml` | Weekly checks for GitHub Actions updates, grouped into one pull request |
| `.github/actions/build/` | Selects the ESPHome image and runs the build or self-test |
| `.github/actions/remote/` | Local action with `action.yml`, `main.cjs`, and `cache.cjs` |
| `runner.py` and `build_cache.py` | Compilation, transfer, and caching |
| `bridge/` | Home Assistant add-on with the embedded `repo-assets.zip` archive. Keep the inner ZIP intact. |
| `examples/probe.yaml` | ESP32 test project without device credentials |
| `tests/`, `README.md`, `AGENTS.md`, `LICENSE`, and `.gitignore` | Tests, documentation, contributor instructions, the project license, and Git exclusions |

### 2. Create a private GitHub repository

Use a dedicated private repository. Only grant write access to people you trust with your device secrets. Review the files before publishing. Keep device configurations, `secrets.yaml`, Home Assistant data, and tokens out of Git.

**GitHub Desktop.** Select **File → New repository** in [GitHub Desktop](https://desktop.github.com/). Choose a name such as `esphome-build`, then copy the extracted files into the new repository. Under **Changes**, verify that all three workflows, the update script, and both local actions are present. Commit on the default branch and select **Publish repository**. Leave **Keep this code private** selected.

**Git and GitHub CLI.** Open a terminal in the extracted folder. Allow GitHub CLI to configure Git access when you sign in.

```sh
gh auth login --scopes workflow
git init -b main
git add .github .gitignore AGENTS.md LICENSE README.md runner.py build_cache.py bridge examples tests
git status --short
```

Review the list, then publish the repository.

```sh
git commit -m "Set up ESPHome CI Builder"
gh repo create esphome-build --private --source=. --remote=origin --push
```

Enable GitHub Actions. Each branch push runs the offline Python, dashboard, and cache action tests under **Actions → Tests**. Tag pushes and branch deletions skip these tests. The test job only needs read access to repository contents. It does not compile firmware or create releases.

### 3. Configure GitHub access

Create a [fine-grained personal access token](https://github.com/settings/personal-access-tokens/new) for this private repository only. Give it a limited lifetime and store it in the add-on.

- **Actions → Read and write** lets the bridge start, monitor, and cancel workflow runs and delete caches.
- **Contents → Read and write** lets it manage draft releases and their assets. This permission also gives the token write access to repository contents.

### 4. Connect the add-on and check access

In Home Assistant, open the add-on's **Configuration** tab. Enter your repository URL in `repository` and the token in `github_token`. If you renamed the workflow, set `workflow_file` to its filename without the path. Save and restart the add-on.

In the dashboard, select **Settings → Check GitHub**. This read-only check verifies repository privacy, reports the default branch, and confirms the configured workflow is active and the add-on can read releases. The first remote build tests the add-on token’s write access.

If GitHub cannot find the workflow, check that Actions is enabled and that the configured file is under `.github/workflows/` on the default branch. For access errors, verify the repository URL, token expiration, repository selection, and both permissions above.

### 5. Run the manual self-test

After the check passes, select **Open workflow** under **Connection**. Opening the link and checking access do not start a CI job. The self-test consumes runner minutes and uses the workflow’s built-in `GITHUB_TOKEN`. Check that your organization allows `contents: write` for this token to manage draft releases. You do not need to configure any Actions secrets.

Select **Run workflow** and choose the default branch reported by the check. Leave all three text inputs (`release_id`, `channel`, and `bridge_public`) empty. Keep the 45-minute timeout. Select **Run workflow** again to start these checks.

1. Create a draft release, upload 64 KiB of encrypted random data, check the bot identity on download, verify the data, and delete the draft.
2. Build the amd64 add-on, start the official ESPHome receiver, and test the pairing banner, CLI forwarding, and firmware delivery with local test data.
3. Compile `examples/probe.yaml` twice in separate workspaces. The second build restores the encrypted archives from the first. Compare the times in the workflow log.

## Network access and upgrades

The app uses the host network so Device Builder can pair over loopback and the dashboard can request direct builds. The Supervisor assigns the Ingress port at startup. The web UI accepts requests only from the Supervisor. The app uses Supervisor API access with the default role to read its own Ingress port and the port of ESPHome Device Builder. Leave protection mode on. The AppArmor profile limits program execution and file access.

**Upgrading from a version before 0.11.0?** Check `listen_lan` under **Configuration** before restarting. Explicit settings still apply. If the pairing uses the host's LAN address, keep LAN access enabled for that pairing or pair again over loopback. Restrict LAN access to trusted clients and never forward the build port to the internet.

## Pair with ESPHome and test a build

1. Open **Settings → Send builds → Pair with a build server** in ESPHome Device Builder. When both apps share the host network, use `127.0.0.1` and the displayed TCP port (default `16055`). For a separate trusted client, enable `listen_lan`, restart the app, and use the Home Assistant host's LAN address. Direct builds require loopback.
2. Compare the fingerprints before entering the one-time key shown on **Overview**. Restart the unpaired add-on if the pairing window has closed.
3. Wait for **Connected**. Enable automatic routing, select only this bridge as the active receiver, set the version policy to `exact_required`, and disable the local pool.
4. Copy `examples/probe.yaml` into the top level of Device Builder. Choose **Install → Manual download** and check the compiler output in ESPHome. **Do not flash the probe.**
5. Wait for the GitHub workflow to finish saving its cache. Request a second manual download of the same YAML file. Check **Build cache** on **Overview** for the restored groups and compare both runs in GitHub Actions.

## Update ESPHome

Device Builder, the add-on, and the remote build must use the same ESPHome version. This release uses `ghcr.io/esphome/esphome:2026.12.3`. The remote workflow reads the image from `bridge/Dockerfile`. The add-on checks it against `IMAGE` in `bridge/remote.py`.

1. In the repository, open **Settings → Actions → General → Workflow permissions**, enable **Allow GitHub Actions to create and approve pull requests**, and save. The updater uses the built-in `GITHUB_TOKEN`. It never approves or merges a pull request.
2. **Update ESPHome** checks for a newer stable release daily at 05:23 UTC. To check now, select **Actions → Update ESPHome → Run workflow** on the default branch. The workflow opens or refreshes one pull request from `automation/update-esphome` with both image references, both guides, and the refreshed template.
3. Review the **Tests** run on the pull request branch. The updater starts it explicitly so it runs the offline suite, builds the add-on, and tests the receiver in a container without network access. Wait for a matching Device Builder release. If you installed from the app store, also wait for an ESPHome CI Builder release that uses the same ESPHome version.
4. Merge the private build repository update and update Device Builder. For an app store installation, update **ESPHome CI Builder** in Home Assistant. For a local installation, copy the updated `bridge/` files to Home Assistant and rebuild the add-on. Repeat the workflow self-test and manual download checks above.

To manage updates yourself, disable **Update ESPHome** in Actions. From the repository root, run `python3 -B .github/scripts/update_esphome.py YYYY.M.P` with the desired stable version, then run `python3 -B bridge/repo_template.py` and review the changes.

## Update GitHub Actions

Dependabot updates GitHub Actions. The template includes the test, remote build, and ESPHome update workflows. Before merging a Dependabot pull request, check out its branch, run `python3 -B bridge/repo_template.py` from the repository root, and commit and push the refreshed `bridge/repo-assets.zip`. The template test checks that the archive matches the workflow files.

## Dashboard

| Tab | What you can do |
| --- | --- |
| **Overview** | Check receiver status, the repository, the current or most recent build, cache usage, and the four latest results. When paired with direct builds enabled, choose **New build → Select a device → Start build** to compile without flashing. |
| **History** | Search the last 100 completed builds by YAML filename, short ID, or GitHub run number. Filter by result or follow a link to the corresponding GitHub run. |
| **Cache** | Check the size, entry count, and last access time for each YAML file on the default branch. The chart separates toolchains and compiler objects. When GitHub supplies the data, it also shows other repository caches and free space. |
| **Settings** | View the active configuration, test GitHub access, manage pairing, and download the repository template. |

### Read the progress bar

The bar counts completed phases. **Runner** covers startup, **Upload** sends the project, **Prepare** includes cache restore, **Compile** builds the firmware, and **Delivery** returns the result to ESPHome. The highlighted phase is in progress. Compilation often takes the longest. The clock shows elapsed time. The countdown shows how long the bridge will wait for the transfer. Read compiler logs in ESPHome.

The dashboard checks local status every two seconds, so short phases may pass between updates. **Overview** and **Cache** refresh cache usage about once a minute. **Refresh** can fetch new GitHub data every ten seconds. A successful build or clean invalidates the previous reading. GitHub may take longer to show a completed cache upload. A warning identifies stale data if a refresh fails.

### Clear one cache or all caches

1. Open **Cache**. Select **Delete** next to a YAML file or **Clear entire cache** for every YAML file managed by this bridge on the displayed default branch. Use the short ID in **History** to distinguish identical filenames. The dashboard also shows this ID when the original name is unavailable. Caches listed as **Other** are unaffected.
2. Check the selection, repository, branch, number of entries, and storage size. Confirm or choose **Cancel**. Deletion is unavailable during a build or cleanup and when the data is stale. If the selection expires, choose **Refresh** and select it again.
3. The bridge invalidates the selected caches and deletes all saved versions of both groups, even if caching is disabled. The view refreshes automatically. If GitHub only deletes some entries, the old versions remain blocked. Check the token's Actions write permission and retry.

Clearing the cache starts no runner. It preserves YAML files, local build files, firmware, pairing, and history. The next build may take longer. Use **Clean Build Files** in ESPHome to clean local build files as well.

### Build history and pairing

A build succeeds when the local receiver accepts the firmware. ESPHome handles flashing separately. After an unexpected restart, the bridge marks unfinished builds as **Interrupted** and shows the minimum elapsed time up to the last saved phase.

The local file `/data/build-history.json` stores the YAML filename, a hash of the relative path, repository, run ID, start time, duration, phase, result, and cache status. It excludes project contents, compiler output, and tokens. **Remove pairing** deletes the local cache master key and keeps the history. Remove the server in ESPHome as well before pairing again.

## Configuration

Only `repository` and `github_token` are required for your first build. Save changes under **Configuration** in Home Assistant. Wait for active builds to finish before restarting the add-on. The dashboard shows the effective values under **Settings → Active settings** and **Connection**. The token stays hidden.

| Option | Default | Effect |
| --- | --- | --- |
| `repository` | Empty | Private GitHub.com repository URL, such as `https://github.com/YOUR-USERNAME/esphome-build`, or `owner/repo`. |
| `github_token` | Empty | Fine-grained token with read and write access to Actions and Contents for this repository. |
| `workflow_file` | `esphome-remote.yml` | Filename under `.github/workflows/` on the default branch. Omit the path. If you rename the file, update this setting too. |
| `listen_lan` | `false` | Listen only on `127.0.0.1`. Enable to listen on all IPv4 interfaces for a trusted LAN client. |
| `build_port` | `16055` | Available TCP port from 1024 to 65535. Choose a different port if it conflicts with Ingress. Update the pairing in ESPHome after changing the port. |
| `direct_build_enabled` | `true` | Enable the device list and **New build** in the add-on. **Install** in ESPHome also works when this is off. |
| `esphome_slug` | `5c53de3b_esphome` | Identifier of the local Device Builder app for device discovery and direct builds. |
| `runner_start_timeout_minutes` | `10` | Wait 1–30 minutes for the runner's public key, including time in GitHub's queue. |
| `build_timeout_minutes` | `25` | Allow 5–60 minutes for cache restore, compilation, and result upload. |
| `compile_process_limit` | `0` | Let ESPHome choose automatically or set a limit of 1–16 compiler processes per build. The device YAML takes precedence. |
| `cache_enabled` | `true` | Restore and save encrypted GitHub caches for each main YAML file. Disabling caching preserves existing entries. |
| `cache_mode` | `all` | Transfer both groups, only toolchains (`tools`), or only compiler objects (`objects`). Cleaning a YAML file removes both groups. |
| `ccache_size_mb` | `512` | Allow 64–2048 MB per ccache directory on the runner. GitHub applies a separate storage limit. |
| `log_interval_seconds` | `12` | Upload new compiler output every 10–60 seconds. The runner reports the start of compilation and sends the last batch immediately. |
| `poll_interval_seconds` | `5` | Check GitHub for new files every 3–30 seconds. Shorter intervals consume more API requests. |

### Tuning examples

- For faster feedback in ESPHome, try `log_interval_seconds: 10` and `poll_interval_seconds: 3`. Normal log delivery then takes up to about 13 seconds plus API latency. Compilation speed stays the same.
- For a long first build, set `build_timeout_minutes: 40`. The bridge allows up to 45 minutes for the transfer and the GitHub job allows 60 minutes including setup and cache saving. The bridge returns the result as soon as it arrives.
- If the runner runs low on memory, try `compile_process_limit: 1`.
- For smaller cache transfers, set `cache_mode: tools`. Each run then builds fresh compiler objects.
- If you always install from ESPHome, you can hide the device list and direct builds with `direct_build_enabled: false`.

## How builds and file transfers work

The add-on runs the official headless ESPHome receiver. It forwards full compilation requests to GitHub and leaves pairing and firmware delivery to the local receiver. Opening the install dialog, pairing, and reading device logs do not start a runner. **New build** in the add-on asks the paired local Device Builder to start a remote compilation without flashing. Direct builds require pairing with `127.0.0.1`.

One bridge processes one request at a time. Each compilation starts its own runner. The bridge and runner communicate through the GitHub API and GitHub's signed download URLs. They never need a direct network connection.

### One draft release per build

| Step | What happens |
| --- | --- |
| Dispatch | The bridge verifies the private repository and creates an unpublished `esp-build-…` draft release with a random name. It sends `workflow_dispatch` to the default branch with the release ID, channel, one-time public key, job timeout, and cache flag. GitHub returns the run ID. |
| Key exchange | The runner uploads `hello-<run>.json` with its public key, run ID, protocol, and ESPHome image. The bridge checks the GitHub Actions bot identity and job details. Each side derives a shared key for this build using X25519 and HKDF-SHA-256. |
| Project | The bridge packages the relative path, data directory, validated build options, optional per-file cache information, and project archive in `project.enc`. The runner decrypts it, validates paths, and builds in a fresh Docker container. |
| Logs | The runner uploads numbered batches such as `log-0000.enc`. The bridge forwards them in order to Device Builder. |
| Delivery | The runner uploads `result.enc` with the exit code, log count, and, on success, firmware and metadata. The bridge verifies the package. The receiver checks the files and makes them available through ESPHome. |
| Cleanup | The bridge deletes the draft. The runner saves changed cache groups and exits. Firmware may be available before the cache upload finishes. |

The bridge and runner encrypt each project, log, and result file separately with AES-256-GCM and bind it to its filename. Each private key stays in the process that generated it. Only the bridge uses the personal access token. The workflow uses its own `GITHUB_TOKEN`. The project is never committed, and the draft is never published.

### Logs and timeouts

The runner reports the start of compilation immediately. It uploads new compiler output every 12 seconds by default and sends the final batch on completion. The bridge polls every 5 seconds. Allow up to about 17 seconds plus API latency for a normal batch. The runner buffers up to 1 MiB per interval. If a batch is missing or damaged, the bridge warns you and forwards later batches. It rejects damaged firmware. The Actions log reports operational details. Compiler output travels in encrypted batches to ESPHome. GitHub API rate limits apply.

| Time limit | Default |
| --- | --- |
| Bridge waits for the runner's public key | 10 minutes |
| Runner waits for the project | 5 minutes |
| Runner restores caches, compiles, and uploads the result | 25 minutes |
| Bridge uploads the project and receives the result | 30 minutes |
| Entire Actions job including setup and cache saving | 45 minutes |

Local waiting time before a request is admitted does not count toward startup or build timeouts. The bridge allows an extra five minutes beyond the configured build limit for transfers. The full GitHub job allows an extra twenty minutes. A manually triggered self-test uses workflow defaults independently of Home Assistant settings.

### Cancellation and cleanup

Cancel a build in ESPHome to stop that request. **Cancel build** in the add-on also drops any requests the bridge has already received. The bridge asks GitHub to cancel the running workflow. If draft deletion fails, the bridge warns you. Before the next build, it checks locally recorded IDs, verifies that each matching release is still a draft, and retries cleanup.

After a crash, lost API response, or permissions error, check **Actions** and **Releases** for active runs and leftover drafts. Start a new build in ESPHome. GitHub's **Re-run jobs** cannot recover the original one-time keys.

## Cache isolation and clean builds

The bridge hashes the relative path of the main YAML file in the received ESPHome project, including its dashboard and device folders. Two files with the same name in different directories have separate caches. Editing file contents preserves the cache. Moving or renaming the file starts a new cache.

The local action in `.github/actions/remote/` uses the restore and save programs from the pinned `actions/cache` commit. Each `esp-v3-` key identifies the installation, YAML path hash, clean generation, image, ccache version, operating system, architecture, and cache group. A unique suffix separates builds. Restores stay within that exact scope.

| Group | Contents |
| --- | --- |
| `tools` | ESP-IDF, ESP8266 Arduino, SDK-NRF, and host toolchains, plus PlatformIO platforms and packages |
| `objects` | ccache compiler objects, including the ESP-IDF subdirectory. The default limit is 512 MB per ccache directory. |

The runner only archives selected directories under `/cache`. It keeps the project and finished firmware in a temporary directory under `/config`. Pairing files stay in Home Assistant.

Compiled objects may contain secrets. The runner encrypts each compressed archive with AES-256-GCM. The bridge creates a local master key in `/data/build-cache.key` and derives a separate key for each YAML file and clean generation using HMAC-SHA-256. Only the derived key goes to the runner, inside the encrypted project. Workflow inputs contain neither the derived key nor the bridge token. Caching needs no extra GitHub secret.

The runner starts with an empty cache if a key or archive is unusable. After a successful build, it saves only changed groups. It compares paths and sizes, plus modification times for tools. Changes to ccache statistics alone normally skip the upload. A failed or canceled build discards the writable workspace. The next build can restore the last successful upload.

To compare cold and warm runs, wait for the first workflow's cache upload to complete, then rebuild the same file. Check **Build cache** in the dashboard and look for `esp-v3-` under **Actions → Caches** on GitHub. Include the transfer time in your comparison. A new ESPHome image, a changed key, cache eviction, or a clean can require a full download again. Set `cache_enabled: false` to skip restores and saves while keeping existing entries. An explicit clean still removes them.

### Clean build files in ESPHome

1. Check that the bridge is **Connected** in Device Builder. Choose **Clean Build Files** for a device. The receiver runs the local ESPHome clean and forwards the matching `esphome clean <file.yaml>` request to the bridge. A local clean while disconnected cannot reach GitHub.
2. The bridge records a new cache generation in `/data/cache-generations.json` and deletes both cache groups on the default branch, including versions from older images. Explicit YAML paths limit the operation to those files. Only a recognized `esphome clean-all` with no arguments or the receiver's root directory resets every YAML file on this installation. Other installations are unaffected.
3. Wait for confirmation. The clean itself uses no runner. The next **Install** starts with an empty cache for the affected file. Later builds can reuse the new cache.
4. If GitHub rejects the deletion, the new generation still prevents the old entries from being restored. Check the token's Actions write permission and repeat the clean to delete the remaining entries.

## Trust and limits

- **The runner sees the decrypted project.** It can contain Wi-Fi passwords, OTA and API keys, and private components. Trust in GitHub, repository writers, and the workflow code is essential. Review components and workflow changes before running them.
- Protect Home Assistant data and backups, including the local pairing key and cache master key. Restrict the build port to trusted clients. Keep the port closed to the public internet.
- The bridge uses a private GitHub.com repository and its default branch. The code fixes the API host, compiler command, and image. Version checks, sender validation, draft cleanup, and transfer limits remain active.
- Each project or firmware archive is limited to 64 MiB and 4,096 files. The bridge processes archives in memory. Allow enough RAM for large builds. The adapter handles one full build at a time in the usual ESPHome layout. The sample targets an ESP32 with ESP-IDF.
- The receiver replaces firmware and metadata together, rolling back a failed write. After an interrupted replacement it checks the transaction journal before the next delivery to the same directory.
- Runner minutes and cache storage may incur charges. Set a budget and use this setup only for builds associated with the repository project.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| GitHub returns HTTP 403 or 404 | Check repository privacy, token scope, both write permissions, Actions access, and the workflow path on the default branch. |
| GitHub returns HTTP 422 | Verify `workflow_file` and update the add-on and build repository together. |
| No runner key arrives | Open the GitHub run. Check the image, draft release permissions, queue time, and version compatibility. |
| No compiler output | Allow time for runner setup and cache restore. Check GitHub rate limits and access to GitHub API, upload, and download hosts. |
| Cache stays empty | Wait for the workflow to finish. Check the YAML path, image, ccache version, and local cache key. |
| Installation reports an image download error | Check the public release status and GHCR availability. Your private build token is unrelated to installation. |
| **Start** keeps spinning while the app log says `Running on` | If Supervisor reports a 120-second startup timeout, update to 0.11.1 or later and start the app. You can leave the GitHub settings blank. |
| Ingress fails at startup | Check Supervisor access. If the assigned port conflicts with `build_port`, choose a free build port, restart, and update the pairing. |
| Pairing fails | Check the address, `listen_lan`, port, fingerprint, and saved identity. Removing the pairing also deletes the local cache master key. |
| A draft release remains | Check **Releases** and **Actions**. The bridge retries cleanup of known drafts before the next build. Start a fresh build from ESPHome after a failure. |

## License and support

Copyright © 2026 ESPHome CI Builder contributors. The project's own code and build repository template are licensed under the [GNU General Public License, version 3 only](https://github.com/nilsauf/esphome_ci_builder/blob/main/LICENSE) (`GPL-3.0-only`). The template includes the full text in `LICENSE`. Third-party components retain their own licenses.

See the [changelog](https://github.com/nilsauf/esphome_ci_builder/blob/main/bridge/CHANGELOG.md) for updates. [Report an issue](https://github.com/nilsauf/esphome_ci_builder/issues) with your app and ESPHome versions. Remove secrets, device files, and private log content before posting.

## Development

### Publish the app

Home Assistant discovers the app through `repository.yaml` and `bridge/config.yaml` on the public repository's default branch. The private template omits the store manifest, release workflow, and publishing script.

1. Update `version` in `bridge/config.yaml`, the dashboard footer, and both guides. Add an entry at the top of `bridge/CHANGELOG.md` under `## X.Y.Z`. Refresh the template and run the tests below.
2. A push changing `bridge/config.yaml` on `main` starts **Release ESPHome CI Builder**. The workflow validates the configuration, runs the test suite, then builds and tests the receiver on native amd64 and arm64 runners. It uses the repository's workflow token with package and release write permissions.
3. On the first run, open the GitHub package settings for `esphome_ci_builder` and set visibility to **Public** once the candidates appear. If the anonymous access check failed, rerun the failed job. The workflow publishes both architectures under `ghcr.io/nilsauf/esphome_ci_builder:X.Y.Z` and creates a GitHub release tagged `vX.Y.Z`. Experimental builds are prereleases.
4. Verify a fresh install and an update in Home Assistant OS. Home Assistant can see the new version before GHCR has the image. If the download fails, check the release job and package visibility before retrying. Retry the original run after an interruption. Use a new version for code changes.

### Source layout

| Module | Responsibility |
| --- | --- |
| `bridge/app.py` and `bridge/receiver.py` | Serve the dashboard through Home Assistant Ingress and run the local ESPHome receiver. |
| `bridge/healthcheck.py` | Check that the dashboard event loop responds over the private Unix socket, even during a build. |
| `bridge/settings.py` | Validate Home Assistant options in `Settings`. Restrict what crosses to the runner through `BuildOptions` and validate the options again there. |
| `bridge/session.py` | Serialize requests and wait for confirmation of local firmware delivery in `BuildSession`. |
| `bridge/history.py` | Record local phase transitions and build results in `BuildHistory`. |
| `bridge/cache_overview.py` and `bridge/cache_keys.py` | Group GitHub entries by YAML file, bind deletion to a current selection, and manage cache generations. |
| `bridge/index.html`, `bridge/ui.js`, and `bridge/ui.css` | Use relative Ingress paths to read `/status`, `/history`, and `/cache`. Send confirmed deletions to `POST /cache/clear`. |
| `bridge/remote.py` | Dispatch workflows, retrieve logs, and manage draft releases. |
| `bridge/github_api.py` and `bridge/exchange.py` | Share GitHub API operations, release validation, and encrypted file handling across the bridge and runner. |
| `runner.py` and `build_cache.py` | Compile the project in an isolated `Workspace.for_build()` context. Saving requires `commit()` and a successful exit. |
| `bridge/transfer.py` | Validate and publish firmware and metadata under one lock in `FirmwareStore.publish()`. |
| `bridge/command.py` and `bridge/compiler.py` | Validate the program, subcommand, and arguments in `ESPHomeCommand.parse()` before forwarding an ESPHome command. |
| `bridge/dashboard.py` | Manage the local WebSocket and job acknowledgment in `Dashboard.request_compile()`. Retry only before sending a request. |

### Refresh the repository template

The add-on serves an archive assembled from an explicit list of installed files and `bridge/repo-assets.zip`. The inner archive contains approved sources outside the add-on's Docker build context. Review new files for secrets before adding them to `bridge/repo_template.py`. After changing those sources, including the workflow, runner, tests, or root documentation, regenerate the archive.

```sh
python3 -B bridge/repo_template.py
```

The template test compares the downloaded files with the source tree. Rebuild the add-on to serve an updated template. See [AGENTS.md](AGENTS.md) for the repository conventions.

### Run offline tests

Use Linux with Python 3.11 or later, `aiohttp`, `cryptography`, `PyYAML`, Git, GNU tar, jq, zstd, and Node.js. From the repository root, run the following checks.

```sh
python3 -B -W error::ResourceWarning -m unittest discover -s tests -v
node tests/ui.cjs
node tests/cache_action.cjs
git diff --check
```

The tests simulate the GitHub API on a local HTTP server, GitHub caching, and compilation. They use local connections, real keys, encrypted packages, and temporary directories. The Unix socket tests can fall back to TCP loopback in restricted environments. Python and JavaScript share the cases in `tests/cache_keys.json` to keep key generation and deletion filters consistent.

## Reference documentation

- [Home Assistant app repositories](https://contributors.home-assistant.io/apps/guides/repository/), [app configuration](https://contributors.home-assistant.io/apps/reference/configuration/), [local apps](https://contributors.home-assistant.io/apps/first-app/), and [Ingress](https://developers.home-assistant.io/docs/apps/presentation/)
- [ESPHome Device Builder pairing](https://github.com/esphome/device-builder#send-builds-to-another-dashboard), [receiver architecture](https://github.com/esphome/device-builder/blob/main/docs/ARCHITECTURE.md), and [WebSocket API](https://github.com/esphome/device-builder/blob/main/docs/API.md)
- [ESPHome bundles and secrets](https://esphome.io/blog/2026/04/15/esphome-2026-4/), [compiler processes](https://esphome.io/components/esphome/), [ESP-IDF](https://esphome.io/guides/esp_idf/), and [ESPHome CLI](https://esphome.io/guides/cli/)
- [GitHub workflow dispatch](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event), [workflow contexts](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts), and [Actions terms](https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features#actions)
- [GitHub cache management API](https://docs.github.com/en/rest/actions/cache) and [dependency caching](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching)
- [GitHub releases](https://docs.github.com/en/rest/releases/releases), [release assets](https://docs.github.com/en/rest/releases/assets), and [REST API rate limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api)
