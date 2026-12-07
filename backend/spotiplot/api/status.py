from __future__ import annotations

import math
from typing import Any

from fastapi import APIRouter, Depends

from spotiplot.api import get_ctx
from spotiplot.context import AppContext
from spotiplot.db import repo
from spotiplot.timeutil import to_db

router = APIRouter(prefix="/api", tags=["status"])


@router.get("/status")
async def status(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    now = ctx.monitor.now()
    tokens = ctx.store.get()

    if not ctx.settings.configured:
        auth: dict[str, Any] = {"state": "not_configured"}
    elif tokens is None:
        auth = {"state": "needs_login"}
    else:
        seconds_left = (tokens.refresh_expires_at - now).total_seconds()
        auth = {
            "state": "ok",
            "user": repo.get_setting(ctx.conn, "spotify_display_name"),
            "authorized_at": to_db(tokens.authorized_at),
            "refresh_token_expires_at": to_db(tokens.refresh_expires_at),
            "days_until_expiry": max(0, math.floor(seconds_left / 86400)),
        }

    m = ctx.monitor
    now_playing = None
    pending = m.tracker.pending
    if pending is not None:
        snap = m.last_snapshot
        now_playing = {
            "uri": pending.track.uri,
            "title": pending.track.title,
            "artists": pending.track.artist_names,
            "album": pending.track.album,
            "duration_ms": pending.track.duration_ms,
            "played_ms": pending.played_ms,
            "is_playing": bool(
                snap and snap.track and snap.track.uri == pending.track.uri and snap.is_playing
            ),
            "context_uri": pending.context_uri,
            "kind": "track",
        }
    elif (last := m.last_snapshot) is not None and (ep := last.episode) is not None:
        now_playing = {
            "uri": ep.uri,
            "title": ep.title,
            "artists": ep.show_name,
            "album": ep.show_name,
            "duration_ms": ep.duration_ms,
            "played_ms": last.progress_ms,
            "is_playing": last.is_playing,
            "context_uri": ep.show_uri,
            "kind": "episode",
        }

    return {
        "configured": ctx.settings.configured,
        "redirect_uri": ctx.settings.redirect_uri if ctx.settings.public_url else None,
        "auth": auth,
        "monitor": {
            "state": m.state,
            "last_error": m.last_error,
            "last_poll_at": to_db(m.last_poll_at) if m.last_poll_at else None,
            "next_poll_at": to_db(m.retry_at) if m.retry_at else None,
            "now_playing": now_playing,
        },
        "library": {
            "state": ctx.library.state,
            "last_error": ctx.library.last_error,
            "last_sync_at": to_db(ctx.library.last_sync_at) if ctx.library.last_sync_at else None,
            "next_sync_at": to_db(ctx.library.next_sync_at) if ctx.library.next_sync_at else None,
            "last_result": ctx.library.last_result,
        },
        "stats": repo.play_counts(ctx.conn),
    }
