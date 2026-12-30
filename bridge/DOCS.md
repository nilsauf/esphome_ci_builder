# ESPHome CI Builder 0.11.1

ESPHome CI Builder is a Home Assistant add-on that connects ESPHome Device Builder to a remote CI runner. When you select **Install** and Device Builder requests a compilation, the add-on starts a fresh runner. The runner returns the firmware to ESPHome for download or installation over USB or OTA.

**GitHub Actions is currently the only supported CI provider.** You need a private GitHub.com repository and a token scoped to that repository. The add-on acts as a bridge to GitHub over outbound HTTPS, so you can run it without a VPN, a public IP address, or port forwarding.

**Experimental release.** The offline tests simulate GitHub and compilation. A complete build with GitHub, Home Assistant OS, and a paired Device Builder still needs verification. The adapter depends on ESPHome's CLI and directory layout. Start with the workflow self-test, then use **Install → Manual download** with the sample project. Do not flash the sample to a device.

## Set up your build repository

The [public app repository](https://github.com/nilsauf/esphome_ci_builder#install-the-add-on) supplies ESPHome CI Builder to the Home Assistant app store. Home Assistant downloads the matching image from GHCR. Start the add-on with the default settings and select **Open web UI**.

Leave `repository` and `github_token` blank for the first start. The dashboard and template download work before GitHub setup or pairing. You'll configure your **private build repository** below.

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

## Running builds

The bridge starts a new runner for each compilation request. Pairing, opening the install dialog, or viewing logs alone will not start a build. **New build** uses the local Device Builder to request a remote compilation without flashing. This option requires pairing with `127.0.0.1`.

Each build uses a private draft release. The bridge and runner exchange one-time public keys, then use encrypted files to transfer the project, log batches, and firmware. The runner reports the start of compilation immediately. By default, it uploads new output every 12 seconds and the bridge checks GitHub every 5 seconds. The bridge deletes the draft after transfer. The runner finishes saving the cache and exits automatically.

Cancel a single job in Device Builder. **Cancel build** in the add-on also cancels requests the bridge has already received. The one-time keys expire with the processes. Start a new build in ESPHome if you need to retry.

### How the cache works

Each main YAML file has a separate cache based on its relative path. Editing its contents preserves the cache. Moving or renaming the file starts a new cache. If a build fails or is canceled, the runner discards its changes. The next build can use the last successfully uploaded cache for that file.

### Clean build files in ESPHome

1. Check that the bridge is **Connected** in Device Builder. Choose **Clean Build Files** for a device. The receiver runs the local ESPHome clean and forwards the matching `esphome clean <file.yaml>` request to the bridge. A local clean while disconnected cannot reach GitHub.
2. The bridge records a new cache generation in `/data/cache-generations.json` and deletes both cache groups on the default branch, including versions from older images. Explicit YAML paths limit the operation to those files. Only a recognized `esphome clean-all` with no arguments or the receiver's root directory resets every YAML file on this installation. Other installations are unaffected.
3. Wait for confirmation. The clean itself uses no runner. The next **Install** starts with an empty cache for the affected file. Later builds can reuse the new cache.
4. If GitHub rejects the deletion, the new generation still prevents the old entries from being restored. Check the token's Actions write permission and repeat the clean to delete the remaining entries.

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

## Protect your device data

The runner can read the credentials needed for compilation, including Wi-Fi passwords and API keys. Use a private, trusted repository, review components and workflow changes, and protect Home Assistant backups. Restrict the build port to trusted clients. Keep the port closed to the public internet. Check GitHub usage and billing for runner minutes and cache storage.

## License and support

Copyright © 2026 ESPHome CI Builder contributors. The project's own code and build repository template are licensed under the [GNU General Public License, version 3 only](https://github.com/nilsauf/esphome_ci_builder/blob/main/LICENSE) (`GPL-3.0-only`). The template includes the full text in `LICENSE`. Third-party components retain their own licenses.

See the [changelog](https://github.com/nilsauf/esphome_ci_builder/blob/main/bridge/CHANGELOG.md) for updates. [Report an issue](https://github.com/nilsauf/esphome_ci_builder/issues) with your app and ESPHome versions. Remove secrets, device files, and private log content before posting.
