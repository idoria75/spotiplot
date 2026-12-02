from __future__ import annotations

import logging
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse

from spotiplot.api import get_ctx
from spotiplot.context import AppContext
from spotiplot.db import repo
from spotiplot.spotify.errors import SpotifyError

log = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])


def _back_home(error: str | None = None) -> RedirectResponse:
    url = "/" if error is None else f"/?login_error={quote(error)}"
    return RedirectResponse(url, status_code=303)


@router.get("/login")
async def login(ctx: AppContext = Depends(get_ctx)) -> RedirectResponse:
    if not ctx.settings.configured:
        raise HTTPException(
            503, "Set SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET and PUBLIC_URL, then restart."
        )
    return RedirectResponse(ctx.oauth.authorize_url(ctx.login_states.issue()), status_code=302)


@router.get("/callback")
async def callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    ctx: AppContext = Depends(get_ctx),
) -> RedirectResponse:
    if error:
        return _back_home(error)
    if not code or not state or not ctx.login_states.consume(state):
        return _back_home("invalid_state")
    try:
        await ctx.oauth.exchange_code(code)
    except SpotifyError as e:
        log.warning("Code exchange failed: %s", e)
        return _back_home("exchange_failed")

    try:
        me = await ctx.client.me()
        name = me.get("display_name") or me.get("id") or ""
        repo.set_setting(ctx.conn, "spotify_display_name", name)
        if me.get("id"):
            repo.set_setting(ctx.conn, "spotify_user_id", me["id"])
    except SpotifyError as e:
        log.warning("GET /me failed after login: %s", e)

    ctx.monitor.wake(reconcile=True)
    ctx.library.wake()
    return _back_home()
