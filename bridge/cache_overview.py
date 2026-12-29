"""Read-only, bounded-rate cache reporting for this installation and its repository."""
import asyncio
import time

if __package__:
    from .common import Problem
else:
    from common import Problem


def summarize(rows, names):
    files = {}
    totals = {"tools": 0, "objects": 0}
    for row in rows:
        # Remote.cache_entries already verifies the full key, ref, owner and ID.
        parts = row["key"].split("-")
        digest, group = parts[3], parts[6]
        size = row.get("size_in_bytes")
        if type(size) is not int or size < 0:
            raise Problem("GitHub meldet eine ungültige Cache-Größe.")
        item = files.setdefault(digest, dict(name=names.get(digest), short=digest[:10],
                                             tools=0, objects=0, entries=0, last=""))
        item["entries"] += 1
        item[group] += size
        totals[group] += size
        last = row.get("last_accessed_at")
        if isinstance(last, str) and len(last) <= 40:
            item["last"] = max(last, item["last"])
    return dict(**totals, total=sum(totals.values()),
                files=sorted(files.values(), key=lambda item: item["last"], reverse=True))


class CacheOverview:
    def __init__(self, remote, registry, history):
        self.remote, self.registry, self.history = remote, registry, history
        self._lock = asyncio.Lock()
        self._last = None
        self._snapshot = {}
        self._error = ""
        self._generation = 0

    def invalidate(self):
        self._generation += 1
        self._last = None

    def reset(self):
        self.invalidate()
        self._snapshot = {}
        self._error = ""

    async def read(self, refresh=False):
        async with self._lock:
            age = time.monotonic() - self._last if self._last is not None else None
            if age is not None and age < (10 if refresh else 60):
                return dict(self._snapshot, error=self._error)
            # A reset or clean may finish while the API request is in flight.
            while True:
                generation = self._generation
                try:
                    async with asyncio.timeout(45):
                        snapshot = await self._fetch()
                    error = ""
                except Exception as exc:
                    snapshot = self._snapshot
                    error = str(exc) if isinstance(exc, Problem) else "GitHub-Cache derzeit nicht abrufbar."
                if generation == self._generation:
                    self._last = time.monotonic()
                    self._snapshot, self._error = snapshot, error
                    return dict(snapshot, error=error)

    async def _fetch(self):
        branch = await self.remote.branch()
        registry = self.registry()
        rows = await self.remote.cache_entries(registry.prefix, branch) if registry else []
        data = summarize(rows, self.history.names(self.remote.repo))
        # Optional endpoints may be unavailable to a restricted token.
        used, limit = await asyncio.gather(
            self._number("cache/usage", "active_caches_size_in_bytes"),
            self._number("cache/storage-limit", "max_cache_size_gb"))
        return dict(data, branch=branch, repo_bytes=used, limit_gb=limit, checked=int(time.time()))

    async def _number(self, path, key):
        try:
            async with asyncio.timeout(10):
                value = (await self.remote.github("GET", path)).get(key)
        except (Problem, AttributeError, ValueError, TimeoutError):
            return None
        return value if type(value) is int and value >= 0 else None
