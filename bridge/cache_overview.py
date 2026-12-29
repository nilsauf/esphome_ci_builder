"""Report cache usage and bind dashboard actions to the current snapshot."""
import asyncio
import secrets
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
            raise Problem("GitHub returned an invalid cache size.")
        item = files.setdefault(digest, dict(name=names.get(digest), short=digest[:10],
                                             tools=0, objects=0, entries=0, last=""))
        item["entries"] += 1
        item[group] += size
        totals[group] += size
        last = row.get("last_accessed_at")
        if isinstance(last, str) and len(last) <= 40:
            item["last"] = max(last, item["last"])
    # Never accept a cache key, GitHub ID, path or abbreviated digest as a selector.
    targets = {}
    for digest, item in files.items():
        item["delete_id"] = secrets.token_urlsafe(18)
        targets[("yaml", item["delete_id"])] = digest
    data = dict(**totals, total=sum(totals.values()),
                files=sorted(files.values(), key=lambda item: item["last"], reverse=True))
    if files:
        data["delete_all_id"] = secrets.token_urlsafe(18)
        targets[("all", data["delete_all_id"])] = None
    return data, targets


class CacheOverview:
    def __init__(self, remote, registry, history):
        self.remote, self.registry, self.history = remote, registry, history
        self._lock = asyncio.Lock()
        self._last = None
        self._snapshot = {}
        self._targets = {}
        self._prefix = None
        self._error = ""
        self.revision = 0

    def invalidate(self):
        self.revision += 1
        self._last = None
        self._targets = {}

    def reset(self):
        self.invalidate()
        self._snapshot = {}
        self._error = ""

    def selection(self, scope, delete_id):
        key = (scope, delete_id)
        if key not in self._targets or self._last is None or time.monotonic() - self._last > 120:
            return None
        registry = self.registry()
        if not registry or registry.prefix != self._prefix:
            return None
        return registry, self._targets[key], self._snapshot["branch"]

    async def read(self, refresh=False):
        async with self._lock:
            age = time.monotonic() - self._last if self._last is not None else None
            if age is not None and age < (10 if refresh else 60):
                return dict(self._snapshot, error=self._error)
            # A reset or clean may finish while the API request is in flight.
            while True:
                generation = self.revision
                try:
                    async with asyncio.timeout(45):
                        snapshot, targets, prefix = await self._fetch()
                    error = ""
                except Exception as exc:
                    snapshot, targets, prefix = self._snapshot, {}, None
                    error = str(exc) if isinstance(exc, Problem) else "GitHub cache data is currently unavailable."
                if generation == self.revision:
                    self._last = time.monotonic()
                    self._snapshot, self._error = snapshot, error
                    self._targets, self._prefix = targets, prefix
                    return dict(snapshot, error=error)

    async def _fetch(self):
        branch = await self.remote.branch()
        registry = self.registry()
        rows = await self.remote.cache_entries(registry.prefix, branch) if registry else []
        data, targets = summarize(rows, self.history.names(self.remote.repo))
        # Optional endpoints may be unavailable to a restricted token.
        used, limit = await asyncio.gather(
            self._number("cache/usage", "active_caches_size_in_bytes"),
            self._number("cache/storage-limit", "max_cache_size_gb"))
        data.update(branch=branch, repo_bytes=used, limit_gb=limit, checked=int(time.time()))
        return data, targets, registry.prefix if registry else None

    async def _number(self, path, key):
        try:
            async with asyncio.timeout(10):
                value = (await self.remote.github("GET", path)).get(key)
        except (Problem, AttributeError, ValueError, TimeoutError):
            return None
        return value if type(value) is int and value >= 0 else None
