"""GitHub.com REST and release-asset transport, shared by add-on and runner."""
import asyncio
import json
import re
import secrets
from urllib.parse import urlencode, urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout
from yarl import URL

if __package__:
    from .common import Problem
else:
    from common import Problem


class APIError(Problem):
    def __init__(self, status):
        self.status = status
        super().__init__(f"GitHub HTTP {status}. Privates Repo, Actions- und Contents-Rechte prüfen.")


def parse_repository(value):
    match = re.fullmatch(r"(?:(?i:https://github[.]com)/)?"
                         r"([a-zA-Z0-9-]+)/([a-zA-Z0-9_.-]+)/?", value.strip())
    if not match:
        return ""
    owner, repo = match.groups()
    repo = repo.removesuffix(".git")
    return f"{owner}/{repo}" if repo not in ("", ".", "..") else ""


def positive(value):
    if type(value) is not int or value <= 0:
        raise Problem("GitHub-ID fehlt oder ist ungültig.")
    return value


async def bounded(response, limit):
    body = bytearray()
    async for part in response.content.iter_chunked(65536):
        if len(body) + len(part) > limit:
            raise Problem("GitHub-Antwort zu groß.")
        body.extend(part)
    return bytes(body)


def signed_url(location):
    target = urlsplit(location)
    if (target.scheme != "https" or not target.hostname or target.username is not None
            or target.port not in (443, None) or not target.hostname.endswith(".githubusercontent.com")):
        raise Problem("Unerwartete Weiterleitung beim GitHub-Download.")
    return location


class GitHub:
    def __init__(self, repo, token):
        self.repo = parse_repository(repo)
        self.token = token.strip()

    async def api(self, method, path="", body=None, *, binary=0, upload=None):
        if not self.repo or not self.token:
            raise Problem("GitHub-URL und API-Token in der Konfiguration eintragen.")
        url = f"https://api.github.com/repos/{self.repo}"
        if path:
            url += "/" + path
        headers = {"Authorization": "Bearer " + self.token,
                   "Accept": "application/octet-stream" if binary else "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2026-03-10"}
        if upload:
            # Only a validated uploads.github.com endpoint may receive the token.
            if not upload.startswith("https://uploads.github.com/repos/"):
                raise Problem("Ungültiges GitHub-Uploadziel.")
            url = upload
            headers["Content-Type"] = "application/octet-stream"
            args = {"data": body}
        else:
            args = {"json": body} if body is not None else {}
        timeout = ClientTimeout(total=180 if binary or upload else 25, connect=15)
        # Dispatch, release creation and uploads are not idempotent.
        async with ClientSession(timeout=timeout) as client:
            for attempt in range(3):
                try:
                    async with client.request(method, url, headers=headers,
                                              allow_redirects=False, **args) as resp:
                        if resp.status == 302 and binary:
                            location = signed_url(resp.headers.get("Location", ""))
                            # Preserve the signature bytes and never forward Authorization.
                            async with client.get(URL(location, encoded=True), allow_redirects=False) as data:
                                if data.status != 200:
                                    raise APIError(data.status)
                                return await bounded(data, binary)
                        if resp.status not in (200, 201, 202, 204):
                            raise APIError(resp.status)
                        if binary:
                            return await bounded(resp, binary)
                        raw = await bounded(resp, 8 * 1024 * 1024)
                        return json.loads(raw) if raw else {}
                except (ClientError, TimeoutError, APIError) as exc:
                    if isinstance(exc, APIError) and exc.status not in (500, 502, 503, 504):
                        raise
                    if method != "GET" or attempt == 2:
                        raise Problem("GitHub-Übertragung fehlgeschlagen. Actions prüfen.") from exc
                    await asyncio.sleep(2 ** attempt)


class Draft:
    """One unpublished release per build. Never modify a foreign or published release."""
    def __init__(self, api, number, name):
        if not re.fullmatch(r"esp-build-[a-f0-9]{32}", name):
            raise Problem("Ungültige Auftragskennung.")
        self.api = api
        self.number = positive(number)
        self.name = name
        self.path = f"releases/{number}"
        self._upload_url = None

    @classmethod
    async def create(cls, api, branch):
        name = "esp-build-" + secrets.token_hex(16)
        info = await api.api("POST", "releases", {"name": name, "tag_name": name,
                                                 "draft": True, "target_commitish": branch})
        return cls(api, info["id"], name).verify(info)

    def verify(self, info):
        if (info.get("draft") is not True or info.get("name") != self.name
                or info.get("id") != self.number):
            raise Problem("Release-Entwurf gehört nicht zu diesem Auftrag.")
        url = info["upload_url"].split("{")[0]
        if url.lower() != f"https://uploads.github.com/repos/{self.api.repo}/{self.path}/assets".lower():
            raise Problem("Release-Uploadziel passt nicht zum Repo.")
        self._upload_url = url
        return self

    async def open(self):
        return self.verify(await self.api.api("GET", self.path))

    async def remove(self):
        try:
            await self.open()
            await self.api.api("DELETE", self.path)
        except APIError as exc:
            if exc.status != 404:
                raise

    async def put(self, name, data):
        url = self._upload_url + "?" + urlencode({"name": name})
        item = await self.api.api("POST", "", data, upload=url)
        if item.get("state") != "uploaded" or item.get("name") != name or item.get("size") != len(data):
            raise Problem("GitHub hat den Upload nicht bestätigt.")

    async def assets(self):
        result = {}
        for page in range(1, 5):
            rows = await self.api.api("GET", f"{self.path}/assets?per_page=100&page={page}")
            if not isinstance(rows, list):
                raise Problem("Ungültige GitHub-Dateiliste.")
            for item in rows:
                if item["state"] == "uploaded":
                    result[item["name"]] = item
            if len(rows) < 100:
                return result
        raise Problem("Zu viele Dateien im Release-Entwurf.")

    async def get(self, asset, limit, *, from_runner=False):
        if from_runner and (asset.get("uploader") or {}).get("login") != "github-actions[bot]":
            raise Problem("Upload stammt nicht vom GitHub-Actions-Bot.")
        if positive(asset["size"]) > limit:
            raise Problem("Build-Datei zu groß.")
        number = positive(asset["id"])
        data = await self.api.api("GET", f"releases/assets/{number}", binary=limit)
        if len(data) != asset["size"]:
            raise Problem("Unvollständiger GitHub-Download.")
        return data
