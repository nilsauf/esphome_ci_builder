"""Run the upstream headless receiver. Delegate builds and mirror native clean commands."""
import asyncio
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

if __package__:
    from .command import ESPHomeCommand
else:
    from command import ESPHomeCommand

ADAPTER = str(Path(__file__).with_name("compiler.py"))


def redirect(argv):
    command = ESPHomeCommand.parse(argv)
    if command is None:
        return argv
    if command.action in ("clean", "clean-all"):
        return [sys.executable, ADAPTER, "--mirror-clean", *map(os.fsdecode, argv)]
    forwarded = [sys.executable, ADAPTER, "--" + command.action, *map(str, command.paths)]
    if command.skip_bootloader:
        forwarded.append("--skip-bootloader")
    return forwarded


class Child(subprocess.Popen):
    def __init__(self, args, *rest, **kwargs):
        new = redirect(args)
        if new is not args:
            kwargs.pop("executable", None)
        super().__init__(new, *rest, **kwargs)


_spawn = asyncio.create_subprocess_exec


async def spawn(*args, **kwargs):
    # Also handle event loops with their own subprocess implementation.
    new = redirect(args)
    if new is not args:
        kwargs.pop("executable", None)
    return await _spawn(*new, **kwargs)


def install():
    subprocess.Popen = Child
    asyncio.create_subprocess_exec = spawn


if __name__ == "__main__":
    executable = shutil.which("esphome-device-builder")
    if not executable:
        raise SystemExit("Device Builder missing")
    install()
    runpy.run_path(executable, run_name="__main__")
