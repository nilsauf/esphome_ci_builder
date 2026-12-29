# ESPHome CI Builder

ESPHome CI Builder lets Device Builder request a remote compilation and receive the resulting firmware through the ESPHome receiver.

## Language

**Remote build**:
One compilation request from Device Builder through firmware delivery. A remote build succeeds when the ESPHome receiver accepts the firmware.
_Avoid_: CI job, flash

**CI provider**:
The system that schedules and runs a CI job for a remote build. It may also provide storage for the build exchange.
_Avoid_: Repository host, runner

**CI job**:
One execution scheduled by a CI provider for a remote build. The job can still be running after the receiver accepts the firmware.
_Avoid_: Remote build

**Runner**:
The worker that compiles a device project for a CI job. The bridge verifies the runner's identity for that job before sending the project.
_Avoid_: CI provider, ESPHome receiver

**Build exchange**:
The communication between the bridge and the runner for one remote build. It includes runner verification and the encrypted transfer of the device project, compiler output, and build result.
_Avoid_: Draft release, build cache

**Exchange storage**:
Temporary storage for the files of one build exchange. It can be supplied by the CI provider or separately.
_Avoid_: Build cache

**Build cache**:
An optional collection of encrypted toolchains and compiler objects that later remote builds can reuse for the same installation and relative YAML path.
_Avoid_: Exchange storage
