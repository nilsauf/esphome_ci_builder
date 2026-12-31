"""Run the selected checkout in a private job against the loopback GitHub API."""
import asyncio
from contextlib import suppress
import os
import signal
import sys
from unittest.mock import patch

import yaml

from bridge import remote
from builder_repo import ROOT, commit, copy_source, git, init_repo
from test_session import SimulatedGitHub


# The hosted runner uses /usr/bin/python3. Run those commands in the same
# virtual environment as this test, routing only the HTTP transport to loopback.
TRANSPORT = """
import os, sys
if sys.executable != os.environ["TEST_PYTHON"]:
    os.execv(os.environ["TEST_PYTHON"], [os.environ["TEST_PYTHON"], *sys.orig_argv[1:]])

from aiohttp import ClientSession
request = ClientSession._request
async def route(client, method, url, **kwargs):
    sys.modules["bridge.exchange"].POLL = .025
    return await request(client, method, os.environ["TEST_API"] + str(url).removeprefix("https://"), **kwargs)
ClientSession._request = route
"""

DOCKER = r"""#!/bin/bash
set -eu
[[ -z ${ESP_API_TOKEN:-} && $* != *workflow* ]]
echo "$*" >> "$RUNNER_TEMP/docker.log"
case "$1" in
  pull|image) echo "fixture image" ;;
  build)
    cd "${!#}"
    test -f Dockerfile
    python3 -B -c 'import app, compiler, receiver, smoke'
    ;;
  run)
    if [[ $* == *ccache*--version ]]; then echo "ccache 4"; exit 0; fi
    if [[ $* == *esp-bridge:test* ]]; then
        [[ $* == *"--network none"* ]]
        exit 0
    fi
    for arg in "$@"; do
        case "$arg" in
          type=bind,src=*,dst=/config) config=${arg#*src=}; config=${config%,*} ;;
          type=bind,src=*,dst=/cache) cache=${arg#*src=}; cache=${cache%,*} ;;
          ESPHOME_DATA_DIR=*) data=${arg#*/config/} ;;
        esac
    done
    test -f "$config/${arg#/config/}"
    mkdir -p "$config/$data/build/device" "$cache/idf" "$cache/ccache"
    echo "fixture firmware" > "$config/$data/build/device/firmware.bin"
    echo "{}" > "$config/$data/build/device/idedata.json"
    echo "private compiler output"
    echo "tool" > "$cache/idf/tool"
    echo "object" > "$cache/ccache/object"
    ;;
  *) exit 1 ;;
esac
"""


# Save the encrypted archive only after the test releases the simulated upload.
CACHE = r"""
const fs = require('node:fs');
const env = process.env;
if (env.ESP_API_TOKEN || env.GITHUB_REPOSITORY !== 'test/esp') process.exit(1);
if (env['INPUT_RESTORE-KEYS']) {
  fs.appendFileSync('restore.log', env['INPUT_RESTORE-KEYS'] + '\n');
} else {
  const wait = setInterval(() => {
    if (fs.existsSync('../hold-upload')) return;
    clearInterval(wait);
    fs.copyFileSync(env.INPUT_PATH, env.INPUT_KEY);
  }, 20);
  setTimeout(() => process.exit(1), 5000).unref();
}
"""


class BuilderSession(SimulatedGitHub):
    def checkout_cache(self, workspace, checkout):
        self.assertEqual(checkout["repository"], "actions/cache")
        self.assertRegex(checkout["ref"], r"^[0-9a-f]{40}$")
        self.assertIs(checkout["persist-credentials"], False)
        for mode in ("restore", "save"):
            folder = workspace / checkout["path"] / mode
            folder.mkdir(parents=True)
            (folder / "action.yml").write_text("runs:\n  main: index.js\n")
            (folder / "index.js").write_text(CACHE)

    async def run_builder(self, workspace, run, args, action="./builder/.github/actions/build"):
        """Execute the composite and Node action in a fresh private workspace."""
        temp = self.root / f"runner-{run}"
        temp.mkdir()
        (temp / "sitecustomize.py").write_text(TRANSPORT)
        (temp / "docker").write_text(DOCKER)
        (temp / "docker").chmod(0o700)
        (temp / "sudo").symlink_to("/bin/false")
        env_file = temp / "env"
        env = dict(PATH=f'{temp}:{os.environ["PATH"]}', RUNNER_TEMP=str(temp),
                   LD_LIBRARY_PATH=os.environ.get("LD_LIBRARY_PATH", ""),
                   RUNNER_OS="Linux", RUNNER_ARCH="X64", GITHUB_WORKSPACE=str(workspace),
                   GITHUB_ENV=str(env_file), GITHUB_REF_NAME=self.default_branch, GITHUB_REPOSITORY="test/esp",
                   GITHUB_RUN_ID=str(run), GITHUB_RUN_ATTEMPT="1", PYTHONPATH=str(temp),
                   TEST_PYTHON=sys.executable, TEST_API=self.api_root)
        manifest = yaml.safe_load((workspace / action / "action.yml").read_text())
        self.assertEqual(manifest["runs"]["using"], "composite")
        expressions = {"${{ github.token }}": "workflow"}
        for name, value in args.items():
            text = str(value).lower() if isinstance(value, bool) else str(value)
            expressions["${{ github.event.inputs." + name + " }}"] = text
        manual = args["release_id"] == ""
        conditions = {
            "github.event.inputs.release_id == ''": manual,
            "github.event.inputs.release_id != ''": not manual,
            "github.event.inputs.use_cache == 'true' && github.event.inputs.release_id != ''":
                str(args["use_cache"]).lower() == "true" and not manual,
        }
        for step in manifest["runs"]["steps"]:
            if "if" in step and not conditions[step["if"]]:
                continue
            if step.get("uses", "").startswith("actions/checkout@"):
                self.checkout_cache(workspace, step["with"])
                continue
            if "run" in step:
                cmd = [step["shell"], "-eo", "pipefail", "-c", step["run"]]
            else:
                local = workspace / step["uses"]
                node = yaml.safe_load((local / "action.yml").read_text())
                cmd = ["node", local / node["runs"]["main"]]
            step_env = {key: expressions[value] for key, value in step.get("env", {}).items()}
            proc = await asyncio.create_subprocess_exec(
                *cmd, env=env | step_env, cwd=workspace / step.get("working-directory", "."),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, start_new_session=True)
            try:
                output, _ = await proc.communicate()
            finally:
                if proc.returncode is None:
                    with suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)
                    await proc.wait()
            self.assertEqual(proc.returncode, 0, output.decode())
            if env_file.exists():
                env.update(line.split("=", 1) for line in env_file.read_text().splitlines())
        return 0

    async def run_self_test(self, workflow):
        flow = yaml.load(workflow, Loader=yaml.BaseLoader)
        inputs = flow["on"]["workflow_dispatch"]["inputs"]
        defaults = {k: v["default"] for k, v in inputs.items()}
        self.assertEqual(defaults, {"release_id": "", "channel": "", "bridge_public": "",
                                    "job_timeout_minutes": "45", "use_cache": "true"})
        self.owner_token = "workflow"
        await self.run_job(92, defaults)
        self.assertEqual(self.redirects, 1)
        self.assertFalse(self.releases)
        docker = (self.root / "runner-92/docker.log").read_text()
        self.assertIn("/app/smoke.py", docker)
        self.assertIn("probe-cold", docker)
        self.assertIn("probe-warm", docker)
        self.assertEqual(docker.count("/probe.yaml"), 2)
        self.assertFalse((self.root / "workspace-92/.actions-cache").exists())


class Checkout(BuilderSession):
    """Existing private repositories carry their own builder and have no builder.lock."""

    workflow = ROOT / ".github/workflows/esphome-remote.yml"

    async def run_job(self, run, args):
        workspace = self.root / f"workspace-{run}"
        steps = yaml.safe_load(self.workflow.read_text())["jobs"]["builder"]["steps"]
        checkout = next(step["with"] for step in steps if step.get("uses", "").startswith("actions/checkout@"))
        self.assertEqual(checkout["ref"], "${{ github.sha }}")
        repo = workspace / checkout["path"]
        init_repo(repo, self.default_branch)
        copy_source(repo)
        revision = commit(repo, "Existing private builder")
        git(repo, "sparse-checkout", "set", "--no-cone", *checkout["sparse-checkout"].splitlines())
        git(repo, "checkout", "-q", "--detach", revision)
        action = next(step["uses"] for step in steps if step.get("uses", "").startswith("./"))
        return await self.run_builder(workspace, run, args, action)

    async def test_private_job_delivers_without_cache(self):
        self.bridge.remote.cache_enabled = False
        logs = []
        with patch.object(remote, "STATUS_INTERVAL", .05):
            code = await self.request(logs=logs)
        await self.wait_runner()
        self.assertEqual(code, 0, logs)
        self.assertIn("private compiler output", logs)
        result = self.builds / "abcd/.esphome/build/device/firmware.bin"
        self.assertEqual(result.read_text(), "fixture firmware\n")
        self.assertFalse(self.releases)
        self.assertFalse((self.root / "workspace-41/.actions-cache").exists())

    async def test_firmware_arrives_before_the_private_cache_upload_finishes(self):
        hold = self.root / "hold-upload"
        hold.touch()
        try:
            self.assertEqual(await self.request(), 0)
            self.assertEqual(self.bridge.history.completed()[0]["status"], "success")
            self.assertTrue((self.builds / "abcd/.esphome/build/device/firmware.bin").exists())
            self.assertFalse(self.workers[41].done())
        finally:
            hold.unlink()
        await self.wait_runner()
        workspace = self.root / "workspace-41"
        self.assertEqual(len((workspace / "restore.log").read_text().splitlines()), 2)
        self.assertEqual(len(list(workspace.glob("esp-v3-*-41-1-*"))), 2)
        self.assertFalse(self.releases)

    async def test_manual_defaults_run_transfer_receiver_and_cold_warm_probe(self):
        await self.run_self_test(self.workflow.read_text())
