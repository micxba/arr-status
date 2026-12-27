"""Made-up apps for demo mode and tests. Answers over HTTP, so the real clients are exercised."""

from datetime import UTC, datetime, timedelta

import httpx

from .config import APPS, Settings

GIB = 1024**3


def settings(base: Settings) -> Settings:
    urls = {f"{key}_url": f"http://{key}.demo" for key in APPS}
    keys = {f"{key}_api_key": "demo" for key in APPS}
    public = {f"{key}_public_url": "" for key in APPS}
    # model_validate keeps .env values out, so demo mode can never contact a real app
    kept = base.model_dump(include={n for n in type(base).model_fields if n.startswith("arr_")})
    return Settings(_env_file=None, **{**urls, **keys, **public, **kept, "arr_status_demo": True})


def ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def movie(n: int, **extra) -> dict:
    return {
        "id": n, "title": f"Movie {n}", "year": 2000 + n % 26, "tmdbId": 1000 + n,
        "titleSlug": str(1000 + n), "hasFile": False, "monitored": True, "isAvailable": True,
        "sizeOnDisk": 0, **extra,
    }  # fmt: skip


def show(n: int, have: int, aired: int, **season) -> dict:
    stats = {"episodeFileCount": have, "episodeCount": aired, "totalEpisodeCount": aired,
             "sizeOnDisk": have * 2 * GIB, **season}  # fmt: skip
    return {
        "id": n, "title": f"Series {n}", "year": 1998 + n % 27, "tvdbId": 5000 + n,
        "titleSlug": f"series-{n}", "monitored": True, "statistics": stats,
        "seasons": [{"seasonNumber": 1, "monitored": True, "statistics": stats}],
    }  # fmt: skip


def request(n: int, kind: str, ref: int, days: float, status=2, media=3, **extra) -> dict:
    return {
        "id": n, "type": kind, "status": status, "createdAt": ago(days), "is4k": False,
        "media": {"tmdbId": (1000 if kind == "movie" else 9000) + ref, "tvdbId": 5000 + ref,
                  "status": media, "mediaAddedAt": ago(days / 2), "updatedAt": ago(days / 2)},
        "seasons": [{"seasonNumber": 1}] if kind == "tv" else [],
        "requestedBy": {"displayName": "Demo user"}, **extra,
    }  # fmt: skip


def queued(n: int, kind: str, ref: int, days: float, state="downloading", status="downloading",
           tds="ok", messages=(), left=0.5, episode=1, **extra) -> dict:  # fmt: skip
    name = "Movie" if kind == "movie" else "Series"
    record = {
        "id": n, "title": f"{name}.{ref}.1080p.WEB.H264-DEMO", "added": ago(days),
        "size": 4 * GIB, "sizeleft": 4 * GIB * left, "status": status,
        "trackedDownloadState": state, "trackedDownloadStatus": tds, "indexer": "NZBGeek",
        "downloadClient": "SABnzbd", "downloadId": f"SABnzbd_nzo_{kind}{n}",
        "statusMessages": [{"title": "demo", "messages": list(messages)}] if messages else [],
    }  # fmt: skip
    if kind == "movie":
        record |= {"movieId": ref, "movie": movie(ref)}
    else:
        record |= {
            "seriesId": ref, "series": show(ref, 1, 10), "episodeId": ref * 100 + episode,
            "seasonNumber": 1, "episode": {"seasonNumber": 1, "episodeNumber": episode},
        }  # fmt: skip
    return record | extra


def data() -> dict[str, dict]:
    blocked = {"state": "importBlocked", "status": "completed", "tds": "warning", "left": 0}
    pending = {**blocked, "state": "importPending"}
    movies = [movie(n, hasFile=True, sizeOnDisk=(3 + n % 9) * GIB) for n in range(100, 1123)]
    movies += [movie(n) for n in (4, 8, 17, 21, 30, 42, 43, 44)]
    movies += [
        movie(n, isAvailable=False, digitalRelease=ago(-40 - n), year=2027) for n in (3, 12, 15)
    ]
    shows = [show(n, 20 + n % 60, 20 + n % 60) for n in range(100, 261)]
    shows += [show(10, 1, 125), show(11, 0, 116), show(12, 8, 117), show(16, 33, 62)]
    shows += [show(n, 1, 10) for n in (39, 40, 41, 51, 52)]
    shows += [show(60, 4, 4, nextAiring=ago(-5))]
    movie_queue = [
        queued(1, "movie", 42, 9, status="warning", tds="warning", left=0.29,
               messages=["Aborted, cannot be completed - https://sabnzbd.org/not-complete"]),
        queued(2, "movie", 43, 3, state="failedPending", status="failed", left=1,
               errorMessage="Unpacking failed, archive requires a password"),
        queued(3, "movie", 44, 0.02, left=0.37),
    ]  # fmt: skip
    tv_queue = [
        queued(10, "tv", 39, 6, **blocked, episode=7,
               messages=["Found matching series via grab history, but release was matched to "
                         "series by ID. Automatic import is not possible."]),
        *(queued(10 + e, "tv", 40, 6, **pending, episode=e,
                 messages=["Not an upgrade for existing episode file(s)"]) for e in range(1, 6)),
        queued(20, "tv", 41, 5, **pending, episode=4,
               messages=["No files found are eligible for import"]),
        *(queued(30 + e, "tv", 52, 0.05, episode=e, left=0.8, downloadId="SABnzbd_nzo_pack")
          for e in range(1, 9)),
        queued(50, "tv", 51, 4, left=0.95, episode=9),
    ]  # fmt: skip
    open_requests = [
        *(request(i, "tv", n, 33) for i, n in enumerate((10, 11, 12, 16), 1)),
        *(request(i, "movie", n, 33) for i, n in enumerate((4, 8, 17, 21), 10)),
        *(request(i, "movie", n, 38) for i, n in enumerate((3, 12, 15), 20)),
        request(30, "movie", 30, 0.1), request(31, "tv", 60, 20, media=4),
        request(32, "movie", 42, 9), request(33, "movie", 90, 1, status=1, media=2),
        request(34, "movie", 91, 12),
    ]  # fmt: skip
    available = [request(100 + n, "movie", 100 + n, 1 + n, status=5, media=5) for n in range(14)]
    available += [request(200 + n, "tv", 100 + n, 2 + n, status=5, media=5) for n in range(8)]
    now = datetime.now(UTC).timestamp()

    def arr(library, queue, root, health=()):
        return {
            "/api/v3/queue": {"records": queue, "totalRecords": len(queue)},
            "/health": list(health),
            "/indexer": [{"name": "NZBGeek", "enableRss": True, "enableAutomaticSearch": True}],
            "/rootfolder": [{"path": root, "freeSpace": 9100 * GIB}],
            "/diskspace": [
                {"path": "/", "freeSpace": 61 * GIB, "totalSpace": 230 * GIB},
                {"path": root, "freeSpace": 9100 * GIB, "totalSpace": 30000 * GIB},
            ],
            "library": library,
        }

    def prefix(app):
        return {
            (k if k.startswith("/api") else "/api/v3" + k): v
            for k, v in app.items()
            if k != "library"
        }

    radarr = arr(movies, movie_queue, "/movies")
    sonarr = arr(shows, tv_queue, "/tv")
    task = {"source_display_name": "Prowlarr", "format": "m4b"}
    return {
        "radarr": {**prefix(radarr), "/api/v3/movie": movies},
        "sonarr": {**prefix(sonarr), "/api/v3/series": shows},
        "seerr": {
            "unavailable": open_requests, "failed": [], "available": available,
            "/api/v1/movie/1090": {"title": "Movie 90", "releaseDate": "2024-05-01"},
            "/api/v1/movie/1091": {"title": "Movie 91", "releaseDate": "2023-05-01"},
        },
        "sabnzbd": {
            "queue": {"queue": {
                "paused": False, "kbpersec": "48230.10", "noofslots_total": 3, "noofslots": 3,
                "timeleft": "0:08:12", "diskspace2": "9100.00",
                "slots": [
                    {"nzo_id": "SABnzbd_nzo_movie3", "percentage": "63", "status": "Downloading"},
                    {"nzo_id": "SABnzbd_nzo_pack", "percentage": "20", "status": "Queued"},
                    {"nzo_id": "SABnzbd_nzo_tv50", "percentage": "5", "status": "Queued"},
                ],
            }},
            "history": {"history": {"slots": [{"status": "Failed"}, {"status": "Completed"}]}},
            "fullstatus": {"status": {"servers": [
                {"servername": "news.newshosting.com", "serveractive": True,
                 "serveractiveconn": 28, "servertotalconn": 30, "servererror": ""}]}},
        },
        "bazarr": {"/api/badges": {"episodes": 212, "movies": 37, "providers": 0}},
        "jellyfin": {
            "/Sessions": [
                {"UserName": "Demo user", "PlayState": {"IsPaused": False},
                 "NowPlayingItem": {"Name": "Pilot", "SeriesName": "Series 104"}},
                {"UserName": "Idle user"},
            ],
            "/Items/Counts": {"MovieCount": 1023, "SeriesCount": 170, "EpisodeCount": 8104},
        },
        "audiobookshelf": {
            "/api/libraries": {"libraries": [
                {"id": "a", "name": "Audiobooks",
                 "stats": {"totalItems": 318, "totalSize": 212 * GIB}}]},
            "/api/users/online": {"openSessions": [
                {"displayTitle": "Book 12", "updatedAt": now * 1000}]},
        },
        "shelfmark": {"/api/status": {
            "downloading": {"b1": {**task, "title": "Book 1", "author": "Author A",
                                   "progress": 44.0, "added_time": now - 600}},
            "error": {"b2": {**task, "title": "Book 2", "author": "Author B",
                             "status_message": "No matching files in the release",
                             "added_time": now - 2 * 86400}},
            "complete": {"b3": {**task, "title": "Book 3", "author": "Author C",
                                "added_time": now - 90000, "finished_at": now - 86400}},
        }},
    }  # fmt: skip


def transport(overrides: dict[str, httpx.Response] | None = None) -> httpx.MockTransport:
    def handle(req: httpx.Request) -> httpx.Response:
        app = req.url.host.removesuffix(".demo")
        if overrides and app in overrides:
            return overrides[app]
        answers, path = data()[app], req.url.path
        if app == "sabnzbd":
            path = req.url.params["mode"]
        elif path == "/api/v1/request":
            return httpx.Response(200, json={"results": answers[req.url.params["filter"]]})
        if path not in answers:
            return httpx.Response(404, json={})
        return httpx.Response(200, json=answers[path])

    return httpx.MockTransport(handle)
