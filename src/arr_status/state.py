"""Pure logic: turn raw API data from every app into the one snapshot the page draws."""

import re
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from .config import APPS, Settings

READY_DAYS = 30
SEARCH_GRACE_HOURS = 6  # a new request isn't "stuck" until the apps had time to search

# Seerr enums (server/constants/media.ts)
REQ_PENDING, REQ_DECLINED, REQ_FAILED = 1, 3, 4
MEDIA_AVAILABLE = 5

# key: (title, explanation, is it stuck)
GROUPS = {
    "import": (
        "Downloaded, but not moved to the library",
        "Each says why. Import it by hand from the app's queue, or remove it there.",
        True,
    ),
    "download": (
        "Download not finishing",
        "Failed, blocked or far too slow. Remove it in the app's queue and search again "
        "for another release.",
        True,
    ),
    "missing": (
        "Nothing found to download",
        "No release fits the quality profile yet. Search by hand in the app, or choose a "
        "looser profile.",
        True,
    ),
    "handoff": (
        "Requested, but not in Radarr or Sonarr",
        "Seerr couldn't hand these over, or they were removed since. Retry them in Seerr.",
        True,
    ),
    "active": ("On the way", "Downloading, unpacking or being imported now.", False),
    "searching": (
        "Just requested",
        f"Requested in the last {SEARCH_GRACE_HOURS} hours and not found yet.",
        False,
    ),
    "approval": ("Waiting for approval", "Approve or decline these in Seerr.", False),
    "unreleased": (
        "Not released yet",
        "Sonarr and Radarr search for these by themselves once they're out.",
        False,
    ),
    "ready": ("Ready to watch or listen", f"Arrived in the last {READY_DAYS} days.", False),
}


def parse_time(value: Any) -> datetime | None:
    if value in (None, "", 0):
        return None
    try:
        if isinstance(value, int | float):
            return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, UTC)
        # SQLite-backed Seerr can send "2025-01-02 03:04:05"; everything is UTC
        text = re.sub(r"(\.\d{6})\d+", r"\1", str(value).replace("Z", "+00:00"))
        parsed = datetime.fromisoformat(text)
    except (ValueError, OverflowError, OSError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def number(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def hours_since(when: datetime | None, now: datetime) -> float:
    return (now - when).total_seconds() / 3600 if when else 0.0


def seerr_requests(raw: dict, kind: str) -> list[dict]:
    return (raw.get("seerr", {}).get(kind) or {}).get("results") or []


def library(raw: dict, app: str) -> list[dict]:
    return raw.get(app, {}).get("library") or []


def find_series(raw: dict) -> dict[int, dict]:
    return {s["tvdbId"]: s for s in library(raw, "sonarr") if s.get("tvdbId")}


def find_movies(raw: dict) -> dict[int, dict]:
    return {m["tmdbId"]: m for m in library(raw, "radarr") if m.get("tmdbId")}


def match(request: dict, movies: dict, series: dict) -> dict | None:
    media = request.get("media") or {}
    if request.get("type") == "movie":
        return movies.get(media.get("tmdbId"))
    return series.get(media.get("tvdbId"))


def untitled(raw: dict) -> set[tuple[str, int]]:
    """Requests whose title has to come from Seerr, because no other app knows them."""
    movies, series = find_movies(raw), find_series(raw)
    return {
        (request["type"], request["media"]["tmdbId"])
        for kind in ("open", "failed", "available")
        for request in seerr_requests(raw, kind)
        if (request.get("media") or {}).get("tmdbId") and not match(request, movies, series)
    }


class Builder:
    def __init__(self, raw, errors, titles, settings: Settings, now: datetime):
        self.raw, self.errors, self.titles = raw, errors, titles
        self.settings, self.now = settings, now
        self.items: list[dict] = []
        self.movies, self.series = find_movies(raw), find_series(raw)
        self.queued_movies: set[int] = set()
        self.queued_episodes: dict[tuple[int, int | None], set[int]] = defaultdict(set)
        sab = raw.get("sabnzbd", {})
        self.sab_slots = {s.get("nzo_id"): s for s in (sab.get("queue") or {}).get("slots") or []}
        self.sab_paused = bool((sab.get("queue") or {}).get("paused"))

    def link(self, app: str, path: str = "") -> str | None:
        config = self.settings.app(app)
        return config.public_url + path if config else None

    def links(self, *entries: tuple[str, str | None]) -> list[dict]:
        return [{"label": label, "url": url} for label, url in entries if url]

    def add(self, **item) -> None:
        defaults = {
            "year": None, "sub": "", "detail": "", "reasons": [], "facts": [],
            "progress": None, "since": None, "links": [],
        }  # fmt: skip
        item = defaults | item
        item["since"] = iso(item["since"])
        item["stuck"] = GROUPS[item["group"]][2]
        self.items.append(item)

    # ---- Radarr and Sonarr queues ----

    def queue(self) -> None:
        requested = {}
        for request in seerr_requests(self.raw, "open"):
            found = match(request, self.movies, self.series)
            if found:
                requested.setdefault((request["type"], found["id"]), request)

        for app, kind in (("radarr", "movie"), ("sonarr", "tv")):
            downloads = defaultdict(list)  # a season pack is one record per episode
            for record in self.raw.get(app, {}).get("queue") or []:
                downloads[record.get("downloadId") or f"id-{record['id']}"].append(record)
            for download_id, records in downloads.items():
                self.queue_item(app, kind, download_id, records, requested)

    def queue_item(self, app, kind, download_id, records, requested) -> None:
        record = records[0]
        media = record.get("movie" if kind == "movie" else "series") or {}
        media_id = record.get("movieId" if kind == "movie" else "seriesId")
        title = media.get("title") or record.get("title") or "Unknown"
        if kind == "movie":
            self.queued_movies.add(media_id)
        else:
            for r in records:
                if r.get("episodeId"):
                    self.queued_episodes[(media_id, r.get("seasonNumber"))].add(r["episodeId"])
            title += self.episode_label(records)

        group, detail = self.classify(records)
        reasons: list[str] = []
        for r in records:
            for message in r.get("statusMessages") or []:
                reasons += message.get("messages") or [message.get("title")]
            reasons.append(r.get("errorMessage"))
        reasons = list(dict.fromkeys(text for text in reasons if text))

        slot = self.sab_slots.get(download_id)
        # A season pack repeats the whole pack's size on every record, so use just one.
        size, left = number(record.get("size")), number(record.get("sizeleft"))
        if slot:
            progress = number(slot.get("percentage"))
        else:
            progress = round(100 * (size - left) / size) if size else None
        added = min((t for r in records if (t := parse_time(r.get("added")))), default=None)

        if group == "active" and detail in ("Downloading", "Queued"):
            if self.sab_paused:
                detail = "SABnzbd is paused"
            elif hours_since(added, self.now) > self.settings.arr_status_stall_hours:
                group = "download"
                detail = "Queued for too long" if detail == "Queued" else "Not finished in time"
            elif slot and slot.get("status") not in (None, "Downloading"):
                detail = str(slot["status"])

        request = requested.get((kind, media_id))
        when = parse_time(request.get("createdAt")) if request else added
        name = APPS[app]
        self.add(
            id=f"{app}-{download_id}",
            type=kind,
            app=app,
            title=title,
            year=media.get("year"),
            group=group,
            stage="downloads" if group == "import" else "sabnzbd",
            sub="requested" if request else f"found by {name}",
            sub_date=iso(when),
            detail=detail,
            reasons=reasons,
            progress=progress if group != "import" else None,
            since=added,
            facts=self.facts(
                Release=record.get("title"),
                Indexer=record.get("indexer"),
                Client=record.get("downloadClient"),
                Requester=self.requester(request),
            ),
            links=self.links(
                (f"{name} queue", self.link(app, "/activity/queue")),
                (f"Open in {name}", self.media_link(app, media)),
            ),
        )

    def classify(self, records: list[dict]) -> tuple[str, str]:
        """Which group a download belongs in. The worst record of a season pack decides."""
        states = {r.get("trackedDownloadState") for r in records}
        statuses = {r.get("status") for r in records}
        trouble = any(r.get("trackedDownloadStatus") in ("warning", "error") for r in records)
        if states & {"failed", "failedPending"} or "failed" in statuses:
            return "download", "Failed"
        if "importBlocked" in states:
            return "import", "Import blocked"
        if states & {"importPending", "importing"}:
            return ("import", "Import needs attention") if trouble else ("active", "Importing")
        if "downloadClientUnavailable" in statuses:
            return "download", "SABnzbd can't be reached"
        if trouble or "warning" in statuses:
            return (
                ("import", "Import needs attention")
                if "completed" in statuses
                else ("download", "Warning")
            )
        for status, label in (
            ("downloading", "Downloading"),
            ("queued", "Queued"),
            ("paused", "Paused"),
            ("delay", "Waiting for a better release"),
            ("completed", "Importing"),
        ):
            if status in statuses:
                return "active", label
        return "active", "In the queue"

    @staticmethod
    def episode_label(records: list[dict]) -> str:
        first = records[0].get("episode") or {}
        season = first.get("seasonNumber", records[0].get("seasonNumber"))
        if season is None:
            return ""
        if len(records) > 1:
            return f" · S{season:02d} · {len(records)} episodes"
        if first.get("episodeNumber") is None:
            return f" · S{season:02d}"
        return f" · S{season:02d}E{first['episodeNumber']:02d}"

    @staticmethod
    def facts(**facts) -> list[list[str]]:
        return [[key, str(value)] for key, value in facts.items() if value]

    @staticmethod
    def requester(request: dict | None) -> str | None:
        user = (request or {}).get("requestedBy") or {}
        return user.get("displayName") or user.get("jellyfinUsername") or user.get("username")

    def media_link(self, app: str, media: dict) -> str | None:
        if not media.get("titleSlug"):
            return None
        return self.link(app, f"/{'movie' if app == 'radarr' else 'series'}/{media['titleSlug']}")

    # ---- Seerr requests ----

    def requests(self) -> None:
        seen = set()
        for kind in ("open", "failed", "available"):
            for request in seerr_requests(self.raw, kind):
                if request["id"] not in seen and request.get("status") != REQ_DECLINED:
                    seen.add(request["id"])
                    self.request_item(request)

    def request_item(self, request: dict) -> None:
        kind, media = request["type"], request.get("media") or {}
        found = match(request, self.movies, self.series)
        named = found or self.titles.get((kind, media.get("tmdbId"))) or {}
        app = "radarr" if kind == "movie" else "sonarr"
        requested = parse_time(request.get("createdAt"))
        title = named.get("title") or f"Unknown title (TMDB {media.get('tmdbId')})"
        seasons = sorted(
            s["seasonNumber"] for s in request.get("seasons") or [] if "seasonNumber" in s
        )
        if kind == "tv" and seasons and len(seasons) <= 3:
            title += " · " + ", ".join(f"S{n:02d}" for n in seasons)

        status = media.get("status4k" if request.get("is4k") else "status")
        since = requested
        if status == MEDIA_AVAILABLE:
            since = parse_time(media.get("mediaAddedAt")) or parse_time(media.get("updatedAt"))
            if hours_since(since, self.now) > READY_DAYS * 24:
                return
            group, detail, stage = "ready", "In Jellyfin", "jellyfin"
        elif request.get("status") == REQ_PENDING:
            group, detail, stage = "approval", "Not approved yet", "seerr"
        elif request.get("status") == REQ_FAILED:
            group, detail, stage = "handoff", f"Seerr couldn't send it to {APPS[app]}", "seerr"
        elif app not in self.raw:
            return  # nothing is known about it until Radarr/Sonarr has answered once
        elif not found:
            group, detail, stage = "handoff", f"Not in {APPS[app]}", "seerr"
        else:
            result = (
                self.movie_progress(found)
                if kind == "movie"
                else self.series_progress(found, seasons)
            )
            if not result:
                return
            group, detail, stage = result
            if group == "missing" and hours_since(requested, self.now) < SEARCH_GRACE_HOURS:
                group = "searching"

        page = f"/{kind}/{media.get('tmdbId')}"
        self.add(
            id=f"request-{request['id']}",
            type=kind,
            app=app,
            title=title,
            year=named.get("year"),
            group=group,
            stage=stage,
            sub="requested",
            sub_date=iso(requested),
            detail=detail,
            since=since,
            facts=self.facts(
                Requester=self.requester(request), Quality="4K" if request.get("is4k") else None
            ),
            links=self.links(
                (f"Open in {APPS[app]}", self.media_link(app, found or {})),
                ("Open in Seerr", self.link("seerr", page)),
            ),
        )

    def movie_progress(self, movie: dict) -> tuple[str, str, str] | None:
        if movie["id"] in self.queued_movies:
            return None  # its queue row already tells the story
        if movie.get("hasFile"):
            return "active", "In the library, waiting for Seerr to notice", "library"
        if not movie.get("monitored", True):
            return "missing", "Not monitored in Radarr, so nobody is searching", "radarr"
        if not movie.get("isAvailable"):
            dates = [
                d
                for key in ("digitalRelease", "physicalRelease")
                if (d := parse_time(movie.get(key))) and d > self.now
            ]
            return "unreleased", f"Out {min(dates):%b %-d, %Y}" if dates else "", "radarr"
        searched = parse_time(movie.get("lastSearchTime"))
        return (
            "missing",
            f"Last searched {searched:%b %-d}" if searched else "No release found yet",
            "indexer",
        )

    def series_progress(self, series: dict, wanted: list[int]) -> tuple[str, str, str] | None:
        chosen = [
            s
            for s in series.get("seasons") or []
            if (s["seasonNumber"] in wanted if wanted else s["seasonNumber"] > 0)
        ]
        stats = [s.get("statistics") or {} for s in chosen]
        have = sum(s.get("episodeFileCount") or 0 for s in stats)
        aired = sum(s.get("episodeCount") or 0 for s in stats)  # monitored and aired
        queued = sum(len(self.queued_episodes[(series["id"], s["seasonNumber"])]) for s in chosen)
        upcoming = [t for s in stats if (t := parse_time(s.get("nextAiring")))]
        following = f"Next episode {min(upcoming):%b %-d}" if upcoming else ""
        count = f"{have} of {aired} aired episodes downloaded"

        if aired > have:
            if queued >= aired - have:
                return None  # every missing episode has its own queue row
            return "missing", count, "indexer"
        if queued:
            return None
        if upcoming:
            return "unreleased", f"{count}. {following}" if aired else following, "sonarr"
        if aired:
            return "active", "In the library, waiting for Seerr to notice", "library"
        if any(s.get("previousAiring") for s in stats):
            return "missing", "Not monitored in Sonarr, so nobody is searching", "sonarr"
        return "unreleased", "", "sonarr"

    # ---- Audiobooks ----

    def books(self) -> None:
        status = self.raw.get("shelfmark", {}).get("status") or {}
        groups = {
            "error": "download", "queued": "active", "resolving": "active",
            "locating": "active", "downloading": "active", "complete": "ready",
        }  # fmt: skip
        for name, group in groups.items():
            for task_id, task in (status.get(name) or {}).items():
                added = parse_time(task.get("added_time"))
                finished = parse_time(task.get("finished_at"))
                since = (finished or added) if group == "ready" else added
                if group == "ready" and hours_since(since, self.now) > READY_DAYS * 24:
                    continue
                message = task.get("status_message") or ""
                self.add(
                    id=f"shelfmark-{task_id}",
                    type="book",
                    app="shelfmark",
                    title=task.get("title") or "Unknown",
                    group=group,
                    stage="audiobookshelf" if group == "ready" else "shelfmark",
                    sub=f"{task['author']} · added" if task.get("author") else "added",
                    sub_date=iso(added),
                    detail={"error": "Failed", "complete": "Delivered"}.get(
                        name, name.capitalize()
                    ),
                    reasons=[message] if message and name != "complete" else [],
                    progress=round(number(task.get("progress"))) if name == "downloading" else None,
                    since=since,
                    facts=self.facts(
                        Source=task.get("source_display_name"), Format=task.get("format")
                    ),
                    links=self.links(("Open Shelfmark", self.link("shelfmark"))),
                )

    # ---- Cards ----

    def cards(self) -> dict[str, dict]:
        raw = self.raw
        stuck = defaultdict(int)
        queued = defaultdict(int)
        for item in self.items:
            if item["stuck"]:
                stuck[item["app"]] += 1
                stuck[item["group"]] += 1
            if item["group"] in ("import", "download", "active") and item["app"] != "shelfmark":
                queued[item["app"]] += 1
        cards: dict[str, dict] = {}

        def card(key, app, name, role, value, tone="info", badge="", about=(), path="", url=None):
            config = self.settings.app(app) if app else None
            error = self.errors.get(app)
            if app and not config:
                value, tone, badge, about = "not set up", "muted", "", ()
            elif error:
                value, tone, badge = "not answering", "bad", ""
                about = [error, *about]
            elif app and app not in raw:
                value, tone, badge = "waiting", "muted", ""
            cards[key] = {
                "name": name, "role": role, "value": value, "tone": tone, "badge": badge,
                "about": [line for line in about if line],
                "url": url or (config.public_url + path if config else None),
            }  # fmt: skip

        open_count = sum(
            r.get("status") not in (REQ_DECLINED, REQ_FAILED) for r in seerr_requests(raw, "open")
        )
        approval = sum(i["group"] == "approval" for i in self.items)
        card(
            "seerr", "seerr", "Seerr", "Requests", f"{open_count} open",
            badge=f"{stuck['handoff']} lost" if stuck["handoff"] else "",
            about=[f"{approval} waiting for approval" if approval else ""], path="/requests",
        )  # fmt: skip
        for app, noun in (("radarr", "movies"), ("sonarr", "TV")):
            health = [h.get("message") for h in raw.get(app, {}).get("health") or []]
            card(
                app, app, APPS[app], f"Finds {noun}",
                f"{queued[app]} in queue" if queued[app] else "queue empty",
                badge=f"{stuck[app]} stuck" if stuck[app] else "", about=health,
            )  # fmt: skip
        self.indexer_card(card)

        sab = raw.get("sabnzbd", {})
        queue = sab.get("queue") or {}
        speed = number(queue.get("kbpersec")) / 1024
        jobs = int(number(queue.get("noofslots_total") or queue.get("noofslots")))
        servers = (sab.get("status") or {}).get("servers") or []
        failed = sum(
            s.get("status") == "Failed" for s in (sab.get("history") or {}).get("slots") or []
        )
        server_errors = [s for s in servers if s.get("servererror")]
        if queue.get("paused"):
            value, tone = f"paused · {jobs} waiting", "warn"
        elif jobs and speed > 0.05:
            value, tone = f"{speed:.1f} MB/s", "info"
        else:
            value, tone = (f"{jobs} waiting", "info") if jobs else ("idle", "muted")
        card(
            "sabnzbd", "sabnzbd", "SABnzbd", "Downloads them", value, tone,
            badge="server error" if server_errors else "",
            about=[
                *(
                    f"{s.get('servername')}: "
                    + (
                        s.get("servererror")
                        or f"{s.get('serveractiveconn', 0)} of {s.get('servertotalconn', 0)}"
                        " connections in use"
                    )
                    for s in servers
                    if s.get("serveractive") or s.get("servererror")
                ),
                f"{jobs} in the queue, {queue.get('timeleft')} left" if jobs else "",
                f"{failed} failed in the last 100 downloads" if failed else "",
            ],
        )  # fmt: skip
        waiting = stuck["import"]
        free = number(queue.get("diskspace2")) * 1024**3
        card(
            "downloads", "sabnzbd", "Downloads", "Finished folder",
            f"{size_text(free)} free" if free else "",
            badge=f"{waiting} waiting" if waiting else "",
            about=[f"{waiting} finished but not imported" if waiting else ""],
        )  # fmt: skip

        movies = [m for m in library(raw, "radarr") if m.get("hasFile")]
        shows = [s for s in library(raw, "sonarr") if series_size(s)]
        card(
            "movies", "radarr", "Movies", f"{len(movies):,} movies",
            size_text(sum(movie_size(m) for m in movies)),
            about=[f"{len(library(raw, 'radarr')) - len(movies):,} more wanted or unreleased"],
        )  # fmt: skip
        episodes = sum((s.get("statistics") or {}).get("episodeFileCount") or 0 for s in shows)
        card(
            "tv", "sonarr", "TV shows", f"{len(shows):,} shows",
            size_text(sum(map(series_size, shows))), about=[f"{episodes:,} episodes"],
        )  # fmt: skip

        badges = raw.get("bazarr", {}).get("badges") or {}
        missing = (badges.get("episodes") or 0) + (badges.get("movies") or 0)
        card(
            "bazarr", "bazarr", "Bazarr", "Subtitles",
            f"{missing:,} missing" if missing else "all found", "warn" if missing else "good",
            badge="provider issue" if badges.get("providers") else "",
            about=[
                f"{badges.get('movies') or 0:,} for movies, "
                f"{badges.get('episodes') or 0:,} for episodes",
                f"{badges['providers']} providers throttled" if badges.get("providers") else "",
            ],
        )  # fmt: skip

        playing = [
            s for s in raw.get("jellyfin", {}).get("sessions") or [] if s.get("NowPlayingItem")
        ]
        card(
            "jellyfin", "jellyfin", "Jellyfin", "Plays them",
            f"{len(playing)} streaming" if playing else "nobody watching",
            "good" if playing else "muted",
            about=[stream_text(s) for s in playing],
        )  # fmt: skip

        active_books = sum(i["app"] == "shelfmark" and i["group"] == "active" for i in self.items)
        card(
            "shelfmark", "shelfmark", "Shelfmark", "Finds audiobooks",
            f"{active_books} in progress" if active_books else "idle",
            "info" if active_books else "muted",
            badge=f"{stuck['shelfmark']} failed" if stuck["shelfmark"] else "",
        )  # fmt: skip
        listening = self.listening()
        books, book_size = self.book_totals()
        card(
            "audiobookshelf", "audiobookshelf", "Audiobookshelf", f"{books:,} titles",
            f"{len(listening)} listening" if listening else size_text(book_size),
            "good" if listening else "info",
            about=[
                size_text(book_size) if listening else "",
                *listening,
                "Use an admin API key to see who is listening"
                if raw.get("audiobookshelf", {}).get("sessions", 0) is None
                else "",
            ],
        )  # fmt: skip
        return cards

    def indexer_card(self, card) -> None:
        names, users, problems = {}, [], []
        for app in ("radarr", "sonarr"):
            enabled = [
                i
                for i in self.raw.get(app, {}).get("indexers") or []
                if i.get("enableRss") or i.get("enableAutomaticSearch")
            ]
            if enabled:
                users.append(APPS[app])
            for indexer in enabled:
                names[indexer.get("name")] = "geek" in str(indexer.get("name")).lower()
            problems += [
                f"{APPS[app]}: {h.get('message')}"
                for h in self.raw.get(app, {}).get("health") or []
                if str(h.get("source")).startswith("Indexer")
            ]
        known = any(app in self.raw for app in ("radarr", "sonarr"))
        geek = any(names.values()) or not names
        others = len(names) - sum(names.values())
        name = "NZBGeek" if geek else (next(iter(names)) if len(names) == 1 else "Indexers")
        if not known:
            value, tone = "unknown", "muted"
        elif not names:
            value, tone = "not enabled", "bad"
        elif problems:
            value, tone = "has problems", "bad"
        else:
            value, tone = "working", "good"
        card(
            "indexer", None, name, "Lists releases", value, tone,
            badge="check" if problems else "",
            about=[
                *problems,
                f"Used by {' and '.join(users)}" if users else "",
                f"Plus {others} more" if geek and others else "",
                "Status as reported by Radarr and Sonarr",
            ],
            url="https://nzbgeek.info" if geek else None,
        )  # fmt: skip

    def listening(self) -> list[str]:
        recent = []
        for session in self.raw.get("audiobookshelf", {}).get("sessions") or []:
            # Sessions stay open after someone stops, so only count ones updated just now.
            if hours_since(parse_time(session.get("updatedAt")), self.now) < 5 / 60:
                recent.append(session.get("displayTitle") or "Something")
        return recent

    def book_totals(self) -> tuple[int, float]:
        stats = [
            lib.get("stats") or {}
            for lib in self.raw.get("audiobookshelf", {}).get("libraries") or []
        ]
        return (
            int(sum(number(s.get("totalItems")) for s in stats)),
            sum(number(s.get("totalSize")) for s in stats),
        )

    # ---- Library & storage ----

    def storage(self) -> dict:
        disks: dict[tuple, dict] = {}
        for app in ("radarr", "sonarr"):
            data = self.raw.get(app, {})
            roots = [r.get("path") or "" for r in data.get("roots") or []]
            for disk in data.get("disks") or []:
                total, free = number(disk.get("totalSpace")), number(disk.get("freeSpace"))
                path = disk.get("path") or ""
                if not total:
                    continue
                # The apps see one disk under several container paths: same total means same disk.
                entry = disks.setdefault(
                    (int(total),), {"paths": [], "total": total, "free": free, "library": False}
                )
                if path not in entry["paths"]:
                    entry["paths"].append(path)
                entry["library"] |= any(
                    r == path or r.startswith(path.rstrip("/") + "/") for r in roots if path != "/"
                )
        largest = [
            {"title": m.get("title"), "type": "movie", "size": movie_size(m)}
            for m in library(self.raw, "radarr")
        ] + [
            {"title": s.get("title"), "type": "tv", "size": series_size(s)}
            for s in library(self.raw, "sonarr")
        ]
        largest = sorted((x for x in largest if x["size"]), key=lambda x: -x["size"])[:12]
        counts = self.raw.get("jellyfin", {}).get("counts") or {}
        books, book_size = self.book_totals()
        return {
            "disks": sorted(disks.values(), key=lambda d: (not d["library"], -d["total"])),
            "largest": largest,
            "sizes": [
                {"type": "movie", "label": "Movies",
                 "size": sum(map(movie_size, library(self.raw, "radarr")))},
                {"type": "tv", "label": "TV shows",
                 "size": sum(map(series_size, library(self.raw, "sonarr")))},
                {"type": "book", "label": "Audiobooks", "size": book_size},
            ],
            "jellyfin": {
                "movies": counts.get("MovieCount"), "shows": counts.get("SeriesCount"),
                "episodes": counts.get("EpisodeCount"),
            },
            "books": books,
        }  # fmt: skip

    def build(self) -> dict:
        self.queue()
        self.requests()
        self.books()
        self.items.sort(key=lambda i: i["since"] or "9999")
        cards = self.cards()
        groups = []
        for key, (title, note, stuck) in GROUPS.items():
            items = [i for i in self.items if i["group"] == key]
            if key == "ready":
                items.reverse()
            if items:
                groups.append(
                    {"key": key, "title": title, "note": note, "stuck": stuck,
                     "items": items, "links": self.group_links(key, items)}
                )  # fmt: skip
        flying = [i for i in self.items if i["group"] != "ready"]
        stuck_items = [i for i in flying if i["stuck"]]
        return {
            "time": iso(self.now),
            "demo": self.settings.arr_status_demo,
            "refresh": self.settings.arr_status_refresh_seconds,
            "apps": [
                {
                    "key": key,
                    "name": name,
                    "configured": self.settings.app(key) is not None,
                    "error": self.errors.get(key),
                }
                for key, name in APPS.items()
            ],
            "counts": {
                "flying": len(flying),
                "movies": sum(i["type"] == "movie" for i in flying),
                "tv": sum(i["type"] == "tv" for i in flying),
                "books": sum(i["type"] == "book" for i in flying),
                "stuck": len(stuck_items),
                "oldest": min((i["since"] for i in stuck_items if i["since"]), default=None),
                "ready": len(self.items) - len(flying),
            },
            "cards": cards,
            "groups": groups,
            "storage": self.storage(),
        }

    def group_links(self, key: str, items: list[dict]) -> list[dict]:
        apps = {i["app"] for i in items}
        paths = {
            "import": ("queue", "/activity/queue"),
            "download": ("queue", "/activity/queue"),
            "missing": ("missing list", "/wanted/missing"),
        }
        if key in paths:
            label, path = paths[key]
            return self.links(
                *(
                    (f"{APPS[app]} {label}", self.link(app, path))
                    for app in ("radarr", "sonarr")
                    if app in apps
                ),
                *([("Shelfmark", self.link("shelfmark"))] if "shelfmark" in apps else []),
            )
        if key in ("handoff", "approval"):
            return self.links(("Seerr requests", self.link("seerr", "/requests")))
        return []


def movie_size(movie: dict) -> float:
    return number(movie.get("sizeOnDisk") or (movie.get("statistics") or {}).get("sizeOnDisk"))


def series_size(series: dict) -> float:
    return number((series.get("statistics") or {}).get("sizeOnDisk"))


def size_text(size: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024:
            return f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} TiB"


def stream_text(session: dict) -> str:
    item = session["NowPlayingItem"]
    title = " · ".join(x for x in (item.get("SeriesName"), item.get("Name")) if x)
    paused = " (paused)" if (session.get("PlayState") or {}).get("IsPaused") else ""
    return f"{session.get('UserName') or 'Someone'}: {title}{paused}"


def build(raw, errors, titles, settings: Settings, now: datetime) -> dict:
    return Builder(raw, errors, titles, settings, now).build()
