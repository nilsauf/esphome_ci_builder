"""Unprivileged receiver-side child. No GitHub credentials or Supervisor access."""
import asyncio
import os
from pathlib import Path
import sys
import subprocess

if __package__:
    from .command import ESPHomeCommand
    from . import common as c, transfer as t
else:
    from command import ESPHomeCommand
    import common as c
    import transfer as t


async def compile_remote(config, log=print, *, skip_bootloader=False):
    if type(skip_bootloader) is not bool:
        raise ValueError("Invalid compile option")
    phase = "validating the project path"
    writer = None
    try:
        scoped = os.environ.get("ESPHOME_DATA_DIR")
        subdir = None
        if scoped and Path(scoped) != t.ROOT.parent:
            subdir = str(Path(scoped).absolute().relative_to(t.ROOT))
        path, source, data = t.project(str(config.relative_to(t.ROOT)), subdir)
        phase = "packaging the project"
        blob = await c.run_blocking(t.pack, t.ROOT / source, shared=source == data)
        phase = "connecting to the build server"
        reader, writer = await asyncio.open_unix_connection(t.SOCK, limit=c.MAX_LINE)
        log(c.LOG_PREFIX + "Requesting build…")
        # The local session enforces start and transfer limits after dequeue.
        # A queued job may outlive several builds. The socket closes on exit.
        phase = "sending the project"
        await c.send(writer, {"command": "compile", "path": str(path),
                              "skip_bootloader": skip_bootloader})
        while True:
            msg = await c.receive(reader, None)
            if msg.get("event") == "log":
                log(str(msg["line"]))
            elif msg.get("event") == "send":
                phase = "sending the project"
                await c.send(writer, {"path": str(path), "data": str(data), "size": len(blob)})
                writer.write(blob)
                await writer.drain()
                break
            else:
                return 1
        phase = "receiving the build result"
        while True:
            msg = await c.receive(reader, None)
            if msg.get("event") == "log":
                log(str(msg["line"]))
                continue
            if msg.get("event") != "result" or msg.get("rc") != 0:
                log(c.LOG_PREFIX + "Compilation failed.")
                return 1
            result = await t.read_blob(reader, msg["size"])
            phase = "validating and installing firmware"
            await c.run_blocking(t.FirmwareStore(t.ROOT / data).publish, result)
            await c.send(writer, {"event": "published"})
            # The bridge commits the history entry and releases the session before EOF.
            phase = "confirming firmware delivery"
            if await asyncio.wait_for(reader.read(1), 5):
                raise c.Problem("The receiver did not confirm firmware delivery.")
            log(c.LOG_PREFIX + "Firmware is ready on the local build server.")
            return 0
    except Exception as exc:
        exc.add_note(f"Build phase: {phase}")
        raise
    finally:
        if writer is not None:
            writer.close()
            await writer.wait_closed()


CLEAN_ALL = object()


async def clean_remote(config, log=print):
    if config is CLEAN_ALL:
        request = {"command": "clean-all"}
    else:
        path, _, _ = t.project(str(config.relative_to(t.ROOT)))
        request = {"command": "clean", "path": str(path)}
    reader, writer = await asyncio.open_unix_connection(t.SOCK, limit=c.MAX_LINE)
    try:
        await c.send(writer, request)
        while True:
            msg = await c.receive(reader, None)
            if msg.get("event") == "log":
                log(str(msg["line"]))
            else:
                return 0 if msg == {"event": "result", "rc": 0} else 1
    finally:
        writer.close()
        await writer.wait_closed()


def mirror_clean(argv):
    command = ESPHomeCommand.parse(argv)
    if command is None or command.action not in ("clean", "clean-all"):
        print("Cache unchanged. Could not identify an ESPHome clean command.")
        return 1
    # Keep the native clean, including its venv, even if remote cleanup fails.
    local = subprocess.run(argv, check=False).returncode
    if command.action == "clean-all":
        paths = (CLEAN_ALL,)
    else:
        paths = command.paths
        try:
            for path in paths:
                t.project(str(path.relative_to(t.ROOT)))
        except ValueError:
            print("Cache unchanged. Invalid device path for clean.")
            return 1
    failed = bool(local)
    for path in paths:
        try:
            rc = asyncio.run(clean_remote(path, lambda line: print(line, flush=True)))
            failed |= bool(rc)
        except Exception as exc:
            print(f"Could not confirm GitHub cache cleanup ({type(exc).__name__}).")
            failed = True
    return int(failed)


def main(args):
    if args[:1] == ["--mirror-clean"]:
        return mirror_clean(args[1:])
    if args == ["--version-mismatch"]:
        print("Use the same ESPHome version in Device Builder, the bridge and the workflow.")
        return 1
    if (len(args) not in (2, 3) or args[0] != "--compile" or
            args[2:] not in ([], ["--skip-bootloader"])):
        print("The bridge supports one full firmware build at a time.")
        return 1
    try:
        return asyncio.run(compile_remote(
            Path(args[1]).absolute(), lambda line: print(line, flush=True),
            skip_bootloader=args[2:] == ["--skip-bootloader"]))
    except Exception as exc:
        phase = next((note.removeprefix("Build phase: ")
                      for note in getattr(exc, "__notes__", ())
                      if note.startswith("Build phase: ")), None)
        package_detail = None
        if phase == "packaging the project":
            package_detail = {
                "Invalid path":
                    "A project path is empty, invalid, or exceeds the supported length.",
                "Missing or redirected directory":
                    "The project directory is missing or resolves outside its expected path.",
                "Unsafe path":
                    "A project path contains an unsupported character or traversal component.",
                "Link in project":
                    "A project file is a symbolic link or has multiple hard links.",
                "Project too large":
                    "The project exceeds the file-count or size limit.",
                "Invalid build payload":
                    "No eligible project files were found.",
            }.get(str(exc), "The project contains an invalid or unsupported file entry.")
        if phase:
            print(f"{c.LOG_PREFIX}No firmware received while {phase} "
                  f"({type(exc).__name__}). Check the add-on, ESPHome versions and project path.")
            if package_detail:
                print(f"{c.LOG_PREFIX}{package_detail}")
        else:
            print(f"{c.LOG_PREFIX}No firmware received ({type(exc).__name__}). "
                  "Check the add-on, ESPHome versions and project path.")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
