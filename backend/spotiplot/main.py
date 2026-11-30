from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

import httpx
from fastapi import FastAPI

from spotiplot.api import auth, pages, status
from spotiplot.config import Settings
from spotiplot.context import AppContext
from spotiplot.db import connect
from spotiplot.monitor.service import MonitorService
from spotiplot.spotify.client import SpotifyClient
from spotiplot.spotify.oauth import OAuth
from spotiplot.spotify.tokens import TokenStore

log = logging.getLogger("spotiplot")


def create_app(
    settings: Settings | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    start_monitor: bool = True,
) -> FastAPI:
    settings = settings or Settings.from_env()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if not settings.configured:
            log.warning("SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET or PUBLIC_URL missing")
        conn = connect(settings.db_path)
        http = httpx.AsyncClient(timeout=httpx.Timeout(10.0), transport=transport)
        store = TokenStore(settings.token_path)
        oauth = OAuth(settings, store, http)
        client = SpotifyClient(oauth, http)
        monitor = MonitorService(settings=settings, store=store, client=client, conn=conn)
        app.state.ctx = AppContext(
            settings=settings, conn=conn, store=store, oauth=oauth, client=client, monitor=monitor
        )
        task = asyncio.create_task(monitor.run(), name="monitor") if start_monitor else None
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            monitor.shutdown()
            await http.aclose()
            conn.close()

    app = FastAPI(title="spotiplot", version="2.0.0.dev0", lifespan=lifespan)
    app.include_router(auth.router)
    app.include_router(status.router)
    app.include_router(pages.router)
    return app


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # httpx logs full request URLs at INFO; keep it quiet.
    logging.getLogger("httpx").setLevel(logging.WARNING)


_configure_logging()
app = create_app()
