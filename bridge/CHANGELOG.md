# ESPHome CI Builder changelog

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
