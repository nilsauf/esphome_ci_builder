"""Recognize receiver CLI calls. Never infer a verb from an arbitrary argument."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
from typing import Literal

if __package__:
    from . import transfer
else:
    import transfer


def _entry(words):
    """Return the index after a supported console script or Python invocation."""
    program = Path(words[0]).name
    if program == "esphome":
        return 1
    if not re.fullmatch(r"python(?:3(?:\.\d+)?)?", program):
        return None
    pos = 1
    while pos < len(words) and words[pos] in ("-u", "-B", "-I", "-E"):
        pos += 1
    if words[pos:pos+2] in (["-m", "esphome"], ["-m", "esphome.__main__"]):
        return pos + 2
    if pos < len(words) and Path(words[pos]).name == "esphome":
        return pos + 1
    return None


@dataclass(frozen=True)
class ESPHomeCommand:
    action: Literal["compile", "clean", "clean-all", "unsupported", "version-mismatch"]
    paths: tuple[Path, ...] = ()
    skip_bootloader: bool = False

    @classmethod
    def parse(cls, argv):
        """None means pass through unchanged, including unknown option layouts."""
        if not isinstance(argv, (tuple, list)) or not argv:
            return None
        words = [os.fsdecode(arg) for arg in argv]
        start = _entry(words)
        if start is None:
            return None
        pos = start
        while pos < len(words):
            option = words[pos]
            if option in ("--dashboard", "--no-color", "--verbose", "-v", "--quiet", "-q"):
                pos += 1
            elif option in ("-s", "--substitution"):
                pos += 3  # Name and value can both look like verbs.
            else:
                break
        if pos >= len(words):
            return None
        verb, args = words[pos], words[pos+1:]
        if verb in ("clean", "clean-all"):
            if verb == "clean-all" and (not args or (
                    len(args) == 1 and Path(args[0]) == transfer.ROOT.parent.parent)):
                return cls("clean-all")
            if not args or any(arg.startswith("-") or Path(arg).suffix.lower()
                               not in (".yaml", ".yml") for arg in args):
                return None
            # A clean-all scoped to YAMLs is still a per-file clean.
            return cls("clean", tuple(Path(arg).absolute() for arg in args))
        if verb not in ("compile", "analyze-memory"):
            return None
        if any("/.remote_builds/venvs/" in arg for arg in words[:start]):
            return cls("version-mismatch")
        if (verb != "compile" or not args or args[0].startswith("-") or
                Path(args[0]).suffix.lower() not in (".yaml", ".yml") or
                args[1:] not in ([], ["--skip-bootloader"])):
            return cls("unsupported")
        return cls("compile", (Path(args[0]),), args[1:] == ["--skip-bootloader"])
