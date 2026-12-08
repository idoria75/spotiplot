"""Fair shuffle. Step 1: a preview of the next picks for any context; nothing is sent to
Spotify."""

from __future__ import annotations

import random
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from spotiplot.api import get_ctx
from spotiplot.context import AppContext
from spotiplot.db import shuffle as db
from spotiplot.shuffle.engine import ShuffleRound, chances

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
