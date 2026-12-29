"""Run the upstream headless receiver. Delegate builds and mirror native clean commands."""
import asyncio
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

ADAPTER = str(Path(__file__).with_name("compiler.py"))


def redirect(argv):
    if not isinstance(argv, (tuple, list)) or not argv:
        return argv
    words = [os.fsdecode(arg) for arg in argv]
    if ADAPTER in words[:2]:
        return argv
    if not {"compile", "analyze-memory", "clean", "clean-all"}.intersection(words):
        return argv
    # Match the console script, python -m esphome, and python /path/to/esphome.
    if not any(Path(word).name in ("esphome", "esphome.__main__")
               for word in words) and not Path(words[0]).name.startswith("python"):
        return argv
    if "clean" in words or "clean-all" in words:
        # Keep the original command, including an optional provisioned venv.
        return [sys.executable, ADAPTER, "--mirror-clean", *words]
    # A provisioned venv must never silently select a different compiler image.
    if any("/.remote_builds/venvs/" in word for word in words):
        return [sys.executable, ADAPTER, "--version-mismatch"]
    return [sys.executable, ADAPTER, *words[1:]]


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
