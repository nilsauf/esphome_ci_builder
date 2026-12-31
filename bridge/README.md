# ESPHome CI Builder

Compile firmware on GitHub Actions while you keep using ESPHome Device Builder. Start a build in Device Builder, follow the compiler output there, and download or install the returned firmware. A separate encrypted cache for each device speeds up repeat builds.

## What you need

- Home Assistant OS on amd64 or aarch64 and a matching version of ESPHome Device Builder.
- A private GitHub.com repository with Actions enabled. The setup guide opens GitHub’s repository and token forms.
- A fine-grained token limited to that repository with read and write access to Actions and Contents.

**Before you build**, review the workflow and repository access. The runner can read the device secrets needed for compilation. GitHub may charge for runner minutes and cache storage.

For a new setup, install the latest ESPHome CI Builder add-on. Start the app with its default settings, select **Open web UI**, and follow the setup guide. See **Documentation** for pairing and a first test using **Manual download**. This community project is experimental.

[Setup guide](https://github.com/nilsauf/esphome_ci_builder#install-the-add-on) · [Report an issue](https://github.com/nilsauf/esphome_ci_builder/issues)
