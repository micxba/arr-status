import asyncio
import json
import logging
from datetime import UTC, datetime

import httpx
import pytest

from arr_status import demo, state
from arr_status.config import Settings
from arr_status.main import Poller
from arr_status.sources import Shelfmark, SourceError

NOW = datetime(2026, 6, 1, tzinfo=UTC)


def config(**extra):
    return demo.settings(Settings(_env_file=None, **extra))


def refresh(overrides=None):
    poller = Poller(config(), demo.transport(overrides))
    return asyncio.run(poller.refresh()), poller


def groups(snapshot):
    return {g["key"]: [i["title"] for i in g["items"]] for g in snapshot["groups"]}


@pytest.fixture(scope="module")
def snapshot():
    return refresh()[0]


def test_every_title_lands_in_the_right_group(snapshot):
    found = groups(snapshot)
    assert "Series 39 · S01E07" in found["import"]
    assert sorted(found["download"]) == ["Book 2", "Movie 42", "Movie 43", "Series 51 · S01E09"]
    assert set(found["active"]) == {"Movie 44", "Series 52 · S01 · 8 episodes", "Book 1"}
    assert len(found["missing"]) == 8
    assert found["searching"] == ["Movie 30"]
    assert found["approval"] == ["Movie 90"]
    assert found["handoff"] == ["Movie 91"]
    assert len(found["unreleased"]) == 4
    assert len(found["ready"]) == 23


def test_counts_add_up(snapshot):
    c = snapshot["counts"]
    assert c["flying"] == c["movies"] + c["tv"] + c["books"]
    assert c["stuck"] == sum(len(g["items"]) for g in snapshot["groups"] if g["stuck"])
    ids = [i["id"] for g in snapshot["groups"] for i in g["items"]]
    assert len(ids) == len(set(ids))


def test_requested_title_in_queue_is_listed_once(snapshot):
    rows = [i for g in snapshot["groups"] for i in g["items"] if i["title"] == "Movie 42"]
    assert len(rows) == 1 and rows[0]["sub"] == "requested"


def test_one_app_down_keeps_the_rest():
    result, poller = refresh({"sonarr": httpx.Response(401)})
    assert result["cards"]["sonarr"]["value"] == "not answering"
    assert "API key" in poller.errors["sonarr"]
    assert "Movie 42" in groups(result)["download"]
    # Without Sonarr's answer, its requests must not be reported as lost
    assert groups(result)["handoff"] == ["Movie 91"]


def test_unexpected_shape_does_not_crash():
    result, _ = refresh({"jellyfin": httpx.Response(200, json="hello")})
    assert result["cards"]["jellyfin"]["value"] == "not answering"
    assert "Movie 42" in groups(result)["download"]


def test_no_secret_reaches_the_page_or_the_log(caplog):
    secret = "s3cr3t-key"
    keys = {f"{k}_api_key": secret for k in demo.APPS}
    settings = Settings(
        _env_file=None, **{f"{k}_url": f"http://{k}.demo" for k in demo.APPS}, **keys
    )

    def fail(request):
        raise httpx.ConnectError(f"failed for {request.url}")

    with caplog.at_level(logging.WARNING):
        for transport in (demo.transport(), httpx.MockTransport(fail)):
            result = asyncio.run(Poller(settings, transport).refresh())
            assert secret not in json.dumps(result)
    assert secret not in caplog.text


def record(**extra):
    return {"status": "downloading", "trackedDownloadState": "downloading",
            "trackedDownloadStatus": "ok"} | extra  # fmt: skip


@pytest.mark.parametrize(
    ("fields", "group"),
    [
        ({}, "active"),
        ({"trackedDownloadState": "importPending", "status": "completed"}, "active"),
        ({"trackedDownloadState": "importPending", "trackedDownloadStatus": "warning"}, "import"),
        ({"trackedDownloadState": "importBlocked", "status": "completed"}, "import"),
        ({"trackedDownloadState": "failedPending"}, "download"),
        ({"status": "downloadClientUnavailable"}, "download"),
        ({"status": "delay"}, "active"),
    ],
)
def test_classify(fields, group):
    builder = state.Builder({}, {}, {}, config(), NOW)
    assert builder.classify([record(**fields)])[0] == group


def test_series_with_some_episodes_queued_is_still_missing_the_rest():
    builder = state.Builder({}, {}, {}, config(), NOW)
    series = demo.show(1, 1, 10)
    builder.queued_episodes[(1, 1)] = {101}
    assert builder.series_progress(series, [1])[0] == "missing"
    builder.queued_episodes[(1, 1)] = set(range(9))
    assert builder.series_progress(series, [1]) is None


@pytest.mark.parametrize(
    "value",
    ["2026-01-02T03:04:05Z", "2026-01-02 03:04:05", "2026-01-02T03:04:05.1234567Z",
     1767323045, 1767323045000],
)  # fmt: skip
def test_parse_time(value):
    assert state.parse_time(value).replace(microsecond=0) == datetime(
        2026, 1, 2, 3, 4, 5, tzinfo=UTC
    )


def test_shelfmark_tries_a_wrong_password_once():
    logins = []

    def handle(request):
        if request.url.path.endswith("/login"):
            logins.append(1)
        return httpx.Response(401, json={})

    async def go():
        client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        source = Shelfmark(config().app("shelfmark"), client, "me", "wrong")
        for _ in range(3):
            with pytest.raises(SourceError):
                await source.fetch()

    asyncio.run(go())
    assert len(logins) == 1


def test_empty_setup_builds():
    result = state.build({}, {}, {}, Settings(_env_file=None), NOW)
    assert result["groups"] == [] and result["cards"]["seerr"]["value"] == "not set up"
