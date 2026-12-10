"""Fair shuffle: what the feeder is doing now (live), and a preview of the next picks for
any context (nothing is sent to Spotify)."""

from __future__ import annotations

import random
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from spotiplot.api import get_ctx
from spotiplot.context import AppContext
from spotiplot.db import shuffle as db
from spotiplot.shuffle.engine import ShuffleRound, chances
from spotiplot.timeutil import to_db

router = APIRouter(prefix="/api/shuffle", tags=["shuffle"])

PREVIEW_SIZE = 10


@router.get("/preview")
async def preview(
    context: str = Query(..., description="Context URI (playlist, album or Liked Songs)"),
    seed: int | None = Query(None, ge=0, description="Repeat an earlier order; omit to reshuffle"),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    info = db.context(ctx.conn, context)
    if info is None:
        raise HTTPException(404, "Unknown context: sync the library or play from it first")
    pool = db.pool(ctx.conn, context)
    if not pool:
        raise HTTPException(404, "No songs known for this context yet")
    if seed is None:
        seed = random.SystemRandom().randrange(2**31)

    picks = ShuffleRound(pool, random.Random(seed)).peek(PREVIEW_SIZE)
    first = chances(pool)
    details = db.track_details(ctx.conn, [c.uri for c in picks])
    return {
        "context": info,
        "seed": seed,
        "pool_size": len(pool),
        "never_played": sum(1 for c in pool if c.plays == 0),
        "min_plays": min(c.plays for c in pool),
        "items": [
            {
                "position": i,
                "uri": c.uri,
                **details.get(c.uri, {"name": c.uri, "artists": [], "album": ""}),
                "plays": c.plays,
                "chance": round(first[c.uri], 6),
            }
            for i, c in enumerate(picks, start=1)
        ],
    }


UPCOMING_SIZE = 9  # shown after the pick waiting in Spotify's queue: 10 in all


@router.get("/state")
async def state(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    m = ctx.monitor
    feeder = m.shuffle
    if feeder is None:
        return {"state": "disabled", "reason": "SPOTIPLOT_FAIR_SHUFFLE is off", "error": None}
    s = feeder.session
    base: dict[str, Any] = {
        "state": feeder.state,
        "reason": feeder.reason,
        "error": m.shuffle_error,
        "context": None,
        "session_id": None,
        "started_at": None,
        "now_playing": None,
        "pending": None,
        "upcoming": [],
    }
    if s is None:
        return base

    upcoming = [c.uri for c in feeder.upcoming(UPCOMING_SIZE)]
    uris = [u for u in (s.current, s.pending, *upcoming) if u]
    details = db.track_details(ctx.conn, uris)
    # A song is stored when its play is recorded (at its end) or by the library sync, so the
    # one playing now may be unknown yet (e.g. from a playlist that isn't synced): its title
    # comes from the live player then, as on Overview.
    pending = m.tracker.pending
    if s.current and s.current not in details and pending and pending.track.uri == s.current:
        info = pending.track
        details[s.current] = {
            "name": info.title,
            "artists": [{"name": a.name, "uri": a.uri} for a in info.artists],
            "album": info.album,
        }
    counts = db.play_counts(ctx.conn, uris)

    def track(uri: str | None) -> dict[str, Any] | None:
        if uri is None:
            return None
        info = details.get(uri, {"name": uri, "artists": [], "album": ""})
        return {"uri": uri, **info, "plays": counts.get(uri, 0)}

    return {
        **base,
        "context": db.context(ctx.conn, s.context_uri) or {"uri": s.context_uri, "name": None},
        "session_id": s.id,
        "started_at": to_db(s.started_at),
        "now_playing": {**track(s.current), "is_pick": s.playing_pick == s.current}
        if s.current
        else None,
        "pending": track(s.pending),
        "upcoming": [track(u) for u in upcoming],
    }
