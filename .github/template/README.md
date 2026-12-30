# ESPHome CI Builder

Keep this repository **private**. Limit write access to people you trust with
your device secrets. Store the GitHub token only in Home Assistant.

## Verify the build

1. In **Actions → ESPHome Remote Build**, select **Run workflow** on the
   default branch. Keep all defaults for the manual self-test. It uses runner minutes.
2. With Device Builder paired, copy [probe.yaml](https://github.com/nilsauf/esphome_ci_builder/blob/@REVISION@/examples/probe.yaml)
   into Device Builder. Choose **Install → Manual download**. Verify compiler
   output and firmware delivery. **Never flash the probe.**
3. Wait for the job to finish, then repeat the download to check cache reuse.

## Review updates

**Check for builder updates** runs daily or from **Actions**. It uses GitHub's
built-in token to propose a change to `builder.lock`. Reserve the
`esphome-ci-builder/update` branch for this workflow. Later updates refresh
the same open pull request. Review the comparison and required add-on and
ESPHome versions before merging. Your approved builder stays in use until
you merge. Repeat the checks above with the probe linked in the pull request.

If GitHub denies pull request creation, open **Settings → Actions → General →
Workflow permissions**, select **Allow GitHub Actions to create and approve
pull requests**, save, and rerun the check. The updater never approves or
merges changes. Builds and manual self-tests work with this setting off.

## Manual workflow changes

If a check reports a new workflow version, compare both files under
[`.github/workflows`](https://github.com/nilsauf/esphome_ci_builder_template/tree/main/.github/workflows)
and [`builder.lock`](https://github.com/nilsauf/esphome_ci_builder_template/blob/main/builder.lock)
with your copy. Review and apply the matching workflow and lock changes
together in a pull request, preserving any custom workflow filename. Merge
when ready and repeat the checks above.
