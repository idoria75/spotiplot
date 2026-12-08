from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from spotiplot.api import auth, contexts, pages, shuffle, stats, status
from spotiplot.config import Settings
from spotiplot.context import AppContext
from spotiplot.db import connect
from spotiplot.library.sync import LibrarySync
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
        library = LibrarySync(settings=settings, store=store, client=client, conn=conn)
        # A play in a playlist/album we haven't stored yet: fetch it now, not in 6 hours.
        monitor.on_new_context = lambda _uri: library.wake()
        app.state.ctx = AppContext(
            settings=settings,
            conn=conn,
            store=store,
            oauth=oauth,
            client=client,
            monitor=monitor,
            library=library,
        )
        tasks = (
            [
                asyncio.create_task(monitor.run(), name="monitor"),
                asyncio.create_task(library.run(), name="library-sync"),
            ]
            if start_monitor
            else []
        )
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            monitor.shutdown()
            await http.aclose()
            conn.close()

    app = FastAPI(title="spotiplot", version="2.0.0.dev0", lifespan=lifespan)
    app.include_router(auth.router)
    app.include_router(status.router)
    app.include_router(stats.router)
    app.include_router(contexts.router)
    app.include_router(shuffle.router)
    static = settings.static_dir or Path(__file__).parent / "static"
    if (static / "index.html").is_file():
        # The React dashboard. Mounted last so /api and /auth routes win.
        app.mount("/", StaticFiles(directory=static, html=True), name="ui")
    else:
        # No frontend build (backend-only development): the Stage 1 status page.
        app.include_router(pages.router)
    return app


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # httpx logs full request URLs at INFO; keep it quiet.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # The status page, the dashboard and the health check poll /api/status.
    logging.getLogger("uvicorn.access").addFilter(_StatusPollFilter())


class _StatusPollFilter(logging.Filter):
    """Drop access-log lines for successful /api/status polls; errors still show."""

    def filter(self, record: logging.LogRecord) -> bool:
        # uvicorn's access record args: (client, method, path, http_version, status)
        args = record.args
        if isinstance(args, tuple) and len(args) == 5:
            _, method, path, _, status = args
            if (
                method == "GET"
                and str(path).split("?", 1)[0] == "/api/status"
                and isinstance(status, int)
                and status < 400
            ):
                return False
        return True


_configure_logging()
app = create_app()
