"""Web server: polls the apps in the background and serves the latest snapshot."""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from . import demo, state
from .config import Settings
from .sources import SourceError, make_sources

log = logging.getLogger("arr_status")
STATIC = Path(__file__).parent / "static"


class Poller:
    def __init__(self, settings: Settings, transport=None):
        self.settings = settings
        self.sources = make_sources(settings, transport)
        self.raw: dict[str, dict] = {}
        self.errors: dict[str, str] = {}
        self.snapshot: dict | None = None

    async def _read(self, key: str) -> None:
        try:
            data = await self.sources[key].fetch()
            # Trial run, so data in an unexpected shape is rejected here and not in the real build
            state.build({key: data}, {}, {}, self.settings, datetime.now(UTC))
            self.raw[key] = data
            self.errors.pop(key, None)
        except SourceError as error:
            self.errors[key] = str(error)
        except Exception as error:  # an unexpected response shape must not stop the other apps
            # Only the type: the message or traceback could contain a URL with a key in it.
            log.warning("%s: unexpected %s", key, type(error).__name__)
            self.errors[key] = "Sent something unexpected"

    async def _titles(self) -> dict[tuple[str, int], dict]:
        seerr = self.sources.get("seerr")
        if not seerr or "seerr" in self.errors:
            return {}
        limit = asyncio.Semaphore(5)

        async def one(key):
            async with limit:
                try:
                    return key, await seerr.title(*key)
                except Exception:
                    return key, None

        found = await asyncio.gather(*(one(key) for key in state.untitled(self.raw)))
        return {key: value for key, value in found if value}

    async def refresh(self) -> dict:
        await asyncio.gather(*(self._read(key) for key in self.sources))
        titles = await self._titles()
        self.snapshot = state.build(self.raw, self.errors, titles, self.settings, datetime.now(UTC))
        return self.snapshot

    async def loop(self) -> None:
        while True:
            try:
                await self.refresh()
            except Exception as error:
                log.warning("refresh failed: %s", type(error).__name__)
            await asyncio.sleep(max(5, self.settings.arr_status_refresh_seconds))

    async def close(self) -> None:
        for source in self.sources.values():
            await source.client.aclose()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    # httpx logs full URLs at INFO, and SABnzbd takes its key in the URL.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    transport = None
    if settings.arr_status_demo:
        settings = demo.settings(settings)
        transport = demo.transport()
    poller = Poller(settings, transport)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        task = asyncio.create_task(poller.loop())
        yield
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await poller.close()

    app = FastAPI(title="arr-status", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.poller = poller

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'self'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/api/state")
    async def get_state():
        return poller.snapshot or {"loading": True}

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    app.mount("/", StaticFiles(directory=STATIC, html=True))
    return app


def run() -> None:
    settings = Settings()
    uvicorn.run(create_app(settings), host=settings.arr_status_host, port=settings.arr_status_port)


if __name__ == "__main__":
    run()
