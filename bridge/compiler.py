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


async def compile_remote(config, log=print):
    scoped = os.environ.get("ESPHOME_DATA_DIR")
    subdir = None
    if scoped and Path(scoped) != t.ROOT.parent:
        subdir = str(Path(scoped).absolute().relative_to(t.ROOT))
    path, source, data = t.project(str(config.relative_to(t.ROOT)), subdir)
    blob = await c.run_blocking(t.pack, t.ROOT / source, shared=source == data)
    reader, writer = await asyncio.open_unix_connection(t.SOCK, limit=c.MAX_LINE)
    try:
        log("GitHub Actions · Fordere Build an …")
        # The local session enforces start and transfer limits after dequeue.
        # A queued job may outlive several builds. The socket closes on exit.
        await c.send(writer, {"command": "compile", "path": str(path)})
        while True:
            msg = await c.receive(reader, None)
            if msg.get("event") == "log":
                log(str(msg["line"]))
            elif msg.get("event") == "send":
                await c.send(writer, {"path": str(path), "data": str(data), "size": len(blob)})
                writer.write(blob)
                await writer.drain()
                break
            else:
                return 1
        while True:
            msg = await c.receive(reader, None)
            if msg.get("event") == "log":
                log(str(msg["line"]))
                continue
            if msg.get("event") != "result" or msg.get("rc") != 0:
                log("GitHub Actions · Kompilierung fehlgeschlagen.")
                return 1
            result = await t.read_blob(reader, msg["size"])
            await c.run_blocking(t.FirmwareStore(t.ROOT / data).publish, result)
            await c.send(writer, {"event": "published"})
            # The bridge commits the history entry and releases the session before EOF.
            if await asyncio.wait_for(reader.read(1), 5):
                raise c.Problem("Übernahme der Firmware nicht bestätigt.")
            log("GitHub Actions · Firmware im lokalen Buildserver bereit.")
            return 0
    finally:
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
        print("Cache unverändert. Kein eindeutiger ESPHome-Clean.")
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
            print("Cache unverändert. Ungültiger Gerätepfad für Clean.")
            return 1
    failed = bool(local)
    for path in paths:
        try:
            rc = asyncio.run(clean_remote(path, lambda line: print(line, flush=True)))
            failed |= bool(rc)
        except Exception as exc:
            print(f"GitHub-Cache konnte nicht bestätigt werden ({type(exc).__name__}).")
            failed = True
    return int(failed)


def main(args):
    if args[:1] == ["--mirror-clean"]:
        return mirror_clean(args[1:])
    if args == ["--version-mismatch"]:
        print("ESPHome-Versionen von Device Builder, Brücke und Workflow angleichen.")
        return 1
    if len(args) != 2 or args[0] != "--compile":
        print("Diese Brücke unterstützt jeweils einen vollständigen Firmware-Build.")
        return 1
    try:
        return asyncio.run(compile_remote(Path(args[1]).absolute(), lambda line: print(line, flush=True)))
    except Exception as exc:
        print(f"GitHub Actions · Keine Firmware übernommen ({type(exc).__name__}). "
              "Add-on, Versionsgleichheit und Projektpfad prüfen.")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
