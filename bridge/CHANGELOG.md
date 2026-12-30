# ESPHome CI Builder changelog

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
