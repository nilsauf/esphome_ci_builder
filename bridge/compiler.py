"""Unprivileged receiver-side child. No GitHub credentials or Supervisor access."""
import asyncio
import os
from pathlib import Path
import sys
import subprocess

if __package__:
    from . import common as c, transfer as t
else:
    import common as c
    import transfer as t


async def compile_remote(config, log=print):
    scoped = os.environ.get("ESPHOME_DATA_DIR")
    subdir = None
    if scoped and Path(scoped) != t.ROOT.parent:
        subdir = str(Path(scoped).absolute().relative_to(t.ROOT))
    path, source, data = t.project(str(config.relative_to(t.ROOT)), subdir)
    blob = await asyncio.to_thread(t.pack, t.ROOT / source, shared=source == data)
    reader, writer = await asyncio.open_unix_connection(t.SOCK, limit=c.MAX_LINE)
    try:
        log("GitHub Actions · Fordere Build an …")
        await c.send(writer, {"command": "compile", "path": str(path)})
        while True:
            msg = await c.receive(reader, 1900)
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
            msg = await c.receive(reader, 1900)
            if msg.get("event") == "log":
                log(str(msg["line"]))
                continue
            if msg.get("event") != "result" or msg.get("rc") != 0:
                log("GitHub Actions · Kompilierung fehlgeschlagen.")
                return 1
            result = await t.read_blob(reader, msg["size"])
            await asyncio.to_thread(t.extract, result, t.ROOT / data, outputs=True)
            log("GitHub Actions · Firmware im lokalen Buildserver bereit.")
            return 0
    finally:
        writer.close()
        await writer.wait_closed()


async def clean_remote(config=None, log=print):
    if config is None:
        request = {"command": "clean-all"}
    else:
        path, _, _ = t.project(str(config.relative_to(t.ROOT)))
        request = {"command": "clean", "path": str(path)}
    reader, writer = await asyncio.open_unix_connection(t.SOCK, limit=c.MAX_LINE)
    try:
        await c.send(writer, request)
        while True:
            msg = await c.receive(reader, 1900)
            if msg.get("event") == "log":
                log(str(msg["line"]))
            else:
                return 0 if msg == {"event": "result", "rc": 0} else 1
    finally:
        writer.close()
        await writer.wait_closed()


def mirror_clean(argv):
    # This process has no receiver hooks installed. Run the exact native
    # command once, even when the network is down or cleanup fails remotely.
    local = subprocess.run(argv, check=False).returncode
    verb = "clean-all" if "clean-all" in argv else "clean"
    args = argv[argv.index(verb) + 1:]
    paths = [Path(arg).absolute() for arg in args if arg.lower().endswith((".yaml", ".yml"))]
    if not paths:
        # Only an unambiguous whole-receiver reset may affect all YAMLs.
        operands = [Path(arg).absolute() for arg in args if not arg.startswith("-")]
        if verb != "clean-all" or any(p != t.ROOT.parent.parent for p in operands):
            print("Cache unverändert. Kein eindeutiger Gerätepfad für Clean.")
            return 1
        paths = [None]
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
    if "--version-mismatch" in args:
        print("ESPHome-Versionen von Device Builder, Brücke und Workflow angleichen.")
        return 1
    configs = [Path(arg).absolute() for arg in args if arg.lower().endswith((".yaml", ".yml"))]
    if len(configs) != 1 or "compile" not in args or "--only-generate" in args:
        print("Diese Brücke unterstützt jeweils einen vollständigen Firmware-Build.")
        return 1
    try:
        return asyncio.run(compile_remote(configs[0], lambda line: print(line, flush=True)))
    except Exception as exc:
        print(f"GitHub Actions · Keine Firmware übernommen ({type(exc).__name__}). "
              "Add-on, Versionsgleichheit und Projektpfad prüfen.")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
