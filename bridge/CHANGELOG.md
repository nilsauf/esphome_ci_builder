# ESPHome CI Builder changelog

## 0.12.7

- Retry transient GitHub 404 responses while polling for a new run and draft assets.

## 0.12.6

- Send workflow dispatch inputs as strings and request GitHub's workflow run details.

## 0.12.5

- Fixed packaging projects containing files with timestamps before 1980.

## 0.12.4

- Added safe diagnostics for invalid and unsupported project paths, with a fallback for unclassified packaging errors.

## 0.12.3

- Added safe details to project-packaging failures so invalid links, missing directories, and payload limits are easier to diagnose without exposing project paths or filenames.

## 0.12.2

- Added phase-specific build failure messages and Home Assistant add-on logs for receiver status, build transfers, and firmware delivery.

## 0.12.1

- Forward ESPHome's `--skip-bootloader` compile option to the remote build so the requested firmware artifacts are produced.

## 0.12.0

- The add-on no longer serves a repository ZIP. For a new setup, choose **Create build repository** in **Settings** to use the GitHub template. Existing private repositories and custom workflows need no changes.
- For local development, build the add-on directly from `bridge/` in the public source checkout. Remove the `image` line from your local copy of `config.yaml` so Home Assistant builds your changes.

## 0.11.2

- Set up a private build repository and a limited GitHub token in your browser. The guide opens on first start and stays available in **Settings**.
- **Check GitHub** verifies read access and reports the default branch. Open your configured workflow to run the manual self-test, then try the linked sample with **Install → Manual download**.
- New repositories pin the builder to a commit and can propose updates for review. Your current builder stays in use until you merge. Existing private repositories and custom workflow names keep working without migration.

## 0.11.1

- Fixed a startup timeout that kept **Open web UI** unavailable even after the dashboard was listening. A local health check now tells Home Assistant when the bridge responds, including before GitHub setup and pairing.

## 0.11.0

- **Check your pairing before updating.** The receiver now listens on `127.0.0.1` by default. Existing explicit settings still apply. If Device Builder uses the host's LAN address, check `listen_lan` before restarting. Enable it only on a trusted network.
- Home Assistant assigns a free Ingress port at startup. The receiver still uses the configured build port.
- Added an AppArmor profile and marked the app experimental pending a complete Home Assistant OS build test.

## 0.10.5

- Home Assistant now downloads a prebuilt image for amd64 and aarch64. The private template still builds from source for local installations.
- Each release checks the Home Assistant configuration and tests the ESPHome receiver on both architectures.

## 0.10.4

- Licensed the project and its build repository template under GPL-3.0-only. New downloads include the license.
- Added release notes to the Home Assistant update screen.

## 0.10.3

- Added an introduction, an icon, and a logo to the Home Assistant app store listing.

## 0.10.2

- Updated the build environment to ESPHome 2026.12.3. Use the same version in Device Builder and the private build repository.

## 0.10.1

- Renamed the project to ESPHome CI Builder and added installation from the public Home Assistant app repository.
- Added automated checks for ESPHome updates and improved cleanup after a receiver disconnect.
