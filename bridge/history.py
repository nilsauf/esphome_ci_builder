"""Small local build journal. It never accepts raw logs, project data or credentials."""
import asyncio
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass
import json
import os
import re
import tempfile
import time

if __package__:
    from .cache_keys import file_id
    from .github_api import parse_repository
else:
    from cache_keys import file_id
    from github_api import parse_repository

KEEP = 100
PHASES = ("runner", "project", "prepare", "compile", "return")
FINAL = ("success", "failed", "cancelled", "interrupted")
CHECKING = "Checking…"
CACHE_LABELS = {CHECKING, "Off", "Miss", "Compiler", "Toolchains", "Toolchains, Compiler", "Unknown"}


@dataclass
class Entry:
    name: str
    digest: str
    repo: str
    started: int
    cache: str
    run: int | None = None
    phase: str = PHASES[0]
    duration: int = 0
    status: str = "running"

    def finish(self, status):
        self.status = status
        if self.cache == CHECKING:
            self.cache = "Unknown"

    def public(self):
        data = asdict(self)
        data["short"] = data.pop("digest")[:10]
        # Older journals stored localized labels. Leave the original record intact.
        if self.cache not in CACHE_LABELS:
            data["cache"] = "Unknown"
        return data

    @classmethod
    def load(cls, row):
        entry = cls(**row)
        if (not isinstance(entry.name, str) or not 1 <= len(entry.name) <= 1024
                or not re.fullmatch("[0-9a-f]{64}", entry.digest)
                or not isinstance(entry.repo, str) or parse_repository(entry.repo) != entry.repo
                or type(entry.started) is not int or type(entry.duration) is not int
                or entry.duration < 0 or entry.started < 0
                or not isinstance(entry.cache, str) or len(entry.cache) > 80
                or (entry.run is not None and (type(entry.run) is not int or entry.run < 1))
                or entry.phase not in PHASES or entry.status not in (*FINAL, "running")):
            raise ValueError("Invalid history record")
        return entry


class BuildHistory:
    def __init__(self, path):
        self.path = path
        self.warning = ""
        self._rows = []
        self._current = None
        self._start = 0
        self.revision = 0
        try:
            if path.stat().st_size > 1024 * 1024:
                raise ValueError()
            rows = json.loads(path.read_text())
            if not isinstance(rows, list):
                raise ValueError()
            self._rows = [Entry.load(item) for item in rows[:KEEP]]
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, AttributeError, RecursionError):
            self.warning = "Could not load the saved build history."
            return
        # A runner may have finished, but a restarted bridge cannot confirm delivery.
        running = [entry for entry in self._rows if entry.status == "running"]
        for entry in running:
            entry.finish("interrupted")
        if running:
            self._save()

    def _save(self):
        try:
            out = tempfile.NamedTemporaryFile("w", dir=self.path.parent, delete=False)
            try:
                with out:
                    json.dump([asdict(r) for r in self._rows], out, ensure_ascii=False)
                os.replace(out.name, self.path)
            finally:
                with suppress(FileNotFoundError):
                    os.unlink(out.name)
        except (OSError, ValueError):
            self.warning = "Could not save the build history. Check available storage."

    def names(self, repo):
        return {row.digest: row.name for row in reversed(self._rows) if row.repo == repo}

    def completed(self, count=KEEP):
        start = 1 if self._current else 0
        return [r.public() for r in self._rows[start:start + count]]

    def current(self):
        if self._current:
            return dict(self._current.public(), duration=self._elapsed())
        return None

    def _elapsed(self):
        return max(0, int(time.monotonic() - self._start))

    @contextmanager
    def track(self, path, repo, cache):
        # The receiver serializes compilation. Start measuring at admission.
        entry = Entry(path.name, file_id(path), repo, int(time.time()), cache)
        self._current = entry
        self._start = time.monotonic()
        self._rows.insert(0, entry)
        self._rows = self._rows[:KEEP + 1]
        self._save()
        try:
            yield
        except (asyncio.CancelledError, ConnectionError):
            entry.finish("cancelled")
            raise
        except Exception:
            entry.finish("failed")
            raise
        else:
            entry.finish("success")
        finally:
            entry.duration = self._elapsed()
            self._current = None
            self._rows = self._rows[:KEEP]
            self.revision += 1
            self._save()

    def advance(self, phase, run, cache):
        row = self._current
        if row and phase in PHASES:
            row.phase, row.run, row.cache = phase, run, cache
            row.duration = self._elapsed()
            self._save()
