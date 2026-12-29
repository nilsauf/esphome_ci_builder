"""One extracted Device Builder project per job. No peer keys or parent dirs."""
import io
import os
from pathlib import Path
import stat
import tempfile
from zipfile import ZipFile, ZIP_STORED

ROOT = Path("/config/esp-bridge/.esphome/.remote_builds")
SOCK = "/run/esp-compile.sock"
LIMIT = 64 * 1024 * 1024
COUNT = 4096
IMAGES = {".bin", ".uf2", ".hex", ".rbl", ".ota", ".gbl"}


def relative(name):
    if not isinstance(name, str) or not name or len(name.encode()) > 1024:
        raise ValueError("Invalid path")
    path = Path(name)
    if (path.is_absolute() or str(path) != name or not path.parts or ".." in path.parts
            or "\\" in name or any(ord(ch) < 32 for ch in name)):
        raise ValueError("Unsafe path")
    return path


def project(name, subdir=None):
    path = relative(name)
    if (len(path.parts) < 3 or path.suffix.lower() not in (".yaml", ".yml")
            or any(item.startswith(".") for item in path.parts[:2])
            or path.parts[0] == "venvs"):
        raise ValueError("Unknown receiver layout")
    peer = Path(path.parts[0])
    source = peer / path.parts[1]
    data = relative(subdir) if subdir is not None else peer / ".esphome"
    if data not in (peer / ".esphome", source / ".esphome", source):
        raise ValueError("Unexpected ESPHOME_DATA_DIR")
    return path, source, data


def firmware(path):
    return path.suffix.lower() in IMAGES or path.name.endswith(".bin.gz")


def artifact(path):
    # Paths relative to the sending dashboard's isolated data directory.
    if len(path.parts) < 2:
        return False
    if path.parts[0] in ("storage", "idedata"):
        return path.suffix == ".json"
    return (path.parts[0] == "build" and len(path.parts) >= 3 and
            (firmware(path) or path.name in ("idedata.json", "build_info.json",
             "flasher_args.json", "manifest.json", "project_description.json") or
             path.name in ("flash_args", "flash_project_args", "flash_app_args")))


def pack(folder, *, outputs=False, shared=False):
    if not folder.is_dir() or folder.resolve() != folder:
        raise ValueError("Missing or redirected directory")
    buf = io.BytesIO()
    count = 0
    found = False
    with ZipFile(buf, "w") as archive:
        for directory, dirs, names in os.walk(folder):
            base = Path(directory)
            if shared and base == folder:
                dirs[:] = [d for d in dirs if d not in ("storage", "idedata", "build")]
            if outputs and base == folder:
                dirs[:] = [d for d in dirs if d in ("storage", "idedata", "build")]
            dirs[:] = [d for d in dirs if d not in (".git", ".esphome", "__pycache__")
                       and not (base / d).is_symlink()]
            for name in names:
                file = base / name
                rel = relative(str(file.relative_to(folder)))
                if outputs and not artifact(rel):
                    continue
                attrs = file.lstat()
                if not stat.S_ISREG(attrs.st_mode) or attrs.st_nlink != 1:
                    if outputs:
                        continue
                    raise ValueError("Link in project")
                count += 1
                if count > COUNT or buf.tell() + attrs.st_size > LIMIT:
                    raise ValueError("Project too large")
                archive.write(file, str(rel))
                found |= firmware(rel)
    if buf.tell() > LIMIT or (outputs and not found) or not count:
        raise ValueError("Invalid build payload")
    return buf.getvalue()


def _unpack(blob, folder, outputs):
    if not 0 < len(blob) <= LIMIT or folder.resolve() != folder:
        raise ValueError("Bad transfer")
    with ZipFile(io.BytesIO(blob)) as archive:
        items = archive.infolist()
        if not 0 < len(items) <= COUNT or sum(i.file_size for i in items) > LIMIT:
            raise ValueError("Bad archive size")
        names = set()
        for item in items:
            rel = relative(item.filename)
            if (item.compress_type != ZIP_STORED or item.file_size != item.compress_size
                    or rel in names or not stat.S_ISREG(item.external_attr >> 16)
                    or (outputs and not artifact(rel)) or ".esphome" in rel.parts):
                raise ValueError("Unexpected entry")
            names.add(rel)
        if outputs:
            targets = {p.parts[1] for p in names if p.parts[0] == "build"}
            if len(targets) != 1 or not any(map(firmware, names)):
                raise ValueError("Ambiguous firmware")
            if not any("idedata" in p.parts or p.name == "idedata.json" for p in names):
                raise ValueError("Missing idedata")
        if archive.testzip() is not None:
            raise ValueError("Damaged archive")
        for item in items:
            dest = folder / item.filename
            if dest.resolve() != dest:
                raise ValueError("Redirected destination")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
                try:
                    tmp.write(archive.read(item))
                    tmp.close()
                    os.replace(tmp.name, dest)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)


def extract(blob, folder, *, outputs=False):
    if not outputs:
        return _unpack(blob, folder, False)
    if folder.resolve() != folder:
        raise ValueError("Redirected destination")
    folder.mkdir(parents=True, exist_ok=True)
    # A previous OTA or factory binary must not survive a fresh build of
    # the same device. Keep other devices' output and peer state intact.
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        stage = Path(temp)
        _unpack(blob, stage, True)
        target, = (stage / "build").iterdir()
        dest = folder / "build" / target.name
        if dest.resolve() != dest:
            raise ValueError("Redirected build directory")
        for group in ("storage", "idedata"):
            for src in (stage / group).rglob("*.json"):
                dst = folder / src.relative_to(stage)
                if dst.resolve() != dst:
                    raise ValueError("Redirected metadata")
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.replace(src, dst)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            os.replace(dest, stage / "old")
        os.replace(target, dest)


async def read_blob(reader, size):
    import asyncio
    if type(size) is not int or not 0 < size <= LIMIT:
        raise ValueError("Invalid transfer size")
    return await asyncio.wait_for(reader.readexactly(size), 180)
