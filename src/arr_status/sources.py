"""One small read-only client per app. Each `fetch()` returns raw API data for `state.build`."""

import asyncio
import time
from typing import Any

import httpx

from .config import AppConfig, Settings

LIBRARY_TTL = 300  # whole-library calls are heavy, so they refresh less often
REQUESTS_TTL = 60


class SourceError(Exception):
    """An error message that is safe to show: never contains URLs, since those can hold keys."""


class Source:
    def __init__(self, config: AppConfig, client: httpx.AsyncClient):
        self.config = config
        self.client = client
        self._cache: dict[tuple, tuple[float, Any]] = {}

    def headers(self) -> dict[str, str]:
        return {"X-Api-Key": self.config.api_key} if self.config.api_key else {}

    async def request(self, method: str, path: str, **kwargs) -> Any:
        try:
            response = await self.client.request(
                method, self.config.url + path, headers=self.headers(), **kwargs
            )
        except httpx.TimeoutException:
            raise SourceError("No answer in time") from None
        except (httpx.HTTPError, httpx.InvalidURL):
            raise SourceError("Can't connect. Check the URL") from None
        if response.status_code in (401, 403):
            raise SourceError("Refused. Check the API key")
        if response.status_code >= 400:
            raise SourceError(f"Answered with HTTP {response.status_code}")
        try:
            return response.json()
        except ValueError:
            raise SourceError("Didn't answer with JSON. Check the URL") from None

    async def get(self, path: str, ttl: float = 0, **params) -> Any:
        key = (path, tuple(sorted(params.items())))
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
        data = await self.request("GET", path, params=params)
        if ttl:
            self._cache[key] = (time.monotonic(), data)
        return data

    async def gather(self, **calls) -> dict[str, Any]:
        return dict(zip(calls, await asyncio.gather(*calls.values()), strict=True))

    async def fetch(self) -> dict[str, Any]:
        raise NotImplementedError


class Seerr(Source):
    async def fetch(self):
        def requests(kind: str, take: int):
            return self.get(
                "/api/v1/request", REQUESTS_TTL, filter=kind, take=take, skip=0, sort="added"
            )

        return await self.gather(
            open=requests("unavailable", 500),
            failed=requests("failed", 100),
            available=requests("available", 100),
        )

    async def title(self, media_type: str, tmdb_id: int) -> dict[str, Any]:
        """Name a request that Radarr/Sonarr doesn't know (Seerr's request list has no titles)."""
        data = await self.get(f"/api/v1/{media_type}/{tmdb_id}", ttl=86400)
        date = data.get("releaseDate") or data.get("firstAirDate") or ""
        return {"title": data.get("title") or data.get("name"), "year": date[:4]}


class Arr(Source):
    async def pages(self, path: str, **params) -> list[dict]:
        records: list[dict] = []
        for page in range(1, 11):
            data = await self.get(path, page=page, pageSize=500, **params)
            records += data["records"]
            if not data["records"] or len(records) >= data["totalRecords"]:
                break
        return records

    def common(self):
        return {
            "health": self.get("/api/v3/health", REQUESTS_TTL),
            "indexers": self.get("/api/v3/indexer", LIBRARY_TTL),
            "roots": self.get("/api/v3/rootfolder", LIBRARY_TTL),
            "disks": self.get("/api/v3/diskspace", LIBRARY_TTL),
        }


class Radarr(Arr):
    async def fetch(self):
        return await self.gather(
            queue=self.pages("/api/v3/queue", includeMovie="true", includeUnknownMovieItems="true"),
            library=self.get("/api/v3/movie", LIBRARY_TTL),
            **self.common(),
        )


class Sonarr(Arr):
    async def fetch(self):
        return await self.gather(
            queue=self.pages(
                "/api/v3/queue",
                includeSeries="true",
                includeEpisode="true",
                includeUnknownSeriesItems="true",
            ),
            library=self.get("/api/v3/series", LIBRARY_TTL),
            **self.common(),
        )


class Sabnzbd(Source):
    def headers(self):
        return {}

    async def call(self, mode: str, **params):
        data = await self.get(
            "/api", mode=mode, output="json", apikey=self.config.api_key, **params
        )
        if isinstance(data, dict) and data.get("status") is False and data.get("error"):
            raise SourceError("Refused. Check the API key")
        return data

    async def fetch(self):
        data = await self.gather(
            queue=self.call("queue", limit=500),
            history=self.call("history", limit=100),
            status=self.call("fullstatus", skip_dashboard=1),
        )
        return {
            "queue": data["queue"].get("queue") or {},
            "history": data["history"].get("history") or {},
            "status": data["status"].get("status") or {},
        }


class Bazarr(Source):
    async def fetch(self):
        return {"badges": await self.get("/api/badges", REQUESTS_TTL)}


class Jellyfin(Source):
    def headers(self):
        return {"Authorization": f'MediaBrowser Token="{self.config.api_key}"'}

    async def fetch(self):
        return await self.gather(
            sessions=self.get("/Sessions", activeWithinSeconds=600),
            counts=self.get("/Items/Counts", LIBRARY_TTL),
        )


class Audiobookshelf(Source):
    def headers(self):
        return {"Authorization": f"Bearer {self.config.api_key}"}

    async def fetch(self):
        data = await self.get("/api/libraries", LIBRARY_TTL, include="stats")
        libraries = []
        for library in data.get("libraries") or []:
            stats = library.get("stats")
            if not stats:  # older versions ignore ?include=stats
                stats = await self.get(f"/api/libraries/{library['id']}/stats", LIBRARY_TTL)
            libraries.append({**library, "stats": stats})
        try:
            sessions = (await self.get("/api/users/online")).get("openSessions") or []
        except SourceError:
            sessions = None  # needs an admin key; the rest still works
        return {"libraries": libraries, "sessions": sessions}


class Shelfmark(Source):
    def __init__(self, config, client, username: str = "", password: str = ""):
        super().__init__(config, client)
        self.username = username
        self.password = password
        self._login_refused = False

    async def fetch(self):
        try:
            return {"status": await self.get("/api/status")}
        except SourceError as error:
            if "Refused" not in str(error):
                raise
            if not (self.username and self.password):
                raise SourceError("Needs a login. Set its API key or username") from None
        # Shelfmark locks the account after repeated failures, so a wrong password is tried once.
        if self._login_refused:
            raise SourceError("Login refused. Fix the password and restart")
        try:
            await self.request(
                "POST",
                "/api/auth/login",
                json={"username": self.username, "password": self.password, "remember_me": True},
            )
        except SourceError as error:
            if "Refused" in str(error):
                self._login_refused = True
                raise SourceError("Login refused. Fix the password and restart") from None
            raise
        return {"status": await self.get("/api/status")}


CLASSES: dict[str, type[Source]] = {
    "seerr": Seerr,
    "radarr": Radarr,
    "sonarr": Sonarr,
    "sabnzbd": Sabnzbd,
    "bazarr": Bazarr,
    "jellyfin": Jellyfin,
    "shelfmark": Shelfmark,
    "audiobookshelf": Audiobookshelf,
}


def make_sources(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> dict[str, Source]:
    sources: dict[str, Source] = {}
    for key, cls in CLASSES.items():
        config = settings.app(key)
        if not config:
            continue
        # One client each, so that session cookies never cross between apps on the same host.
        client = httpx.AsyncClient(timeout=20, transport=transport, follow_redirects=False)
        if cls is Shelfmark:
            sources[key] = Shelfmark(
                config,
                client,
                settings.shelfmark_username,
                settings.shelfmark_password.get_secret_value(),
            )
        else:
            sources[key] = cls(config, client)
    return sources
