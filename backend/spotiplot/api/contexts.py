"""Synced contexts (playlists, Liked Songs, albums) and their play coverage."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from spotiplot.api import get_ctx
from spotiplot.context import AppContext
from spotiplot.db import stats

router = APIRouter(prefix="/api/contexts", tags=["contexts"])


@router.get("")
async def list_contexts(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return {"items": stats.contexts(ctx.conn)}


@router.post("/sync", status_code=202)
async def sync_now(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """Start a library sync now instead of waiting for the next scheduled one."""
    ctx.library.wake()
    return {"state": ctx.library.state}


@router.get("/{uri}/coverage")
async def coverage(
    uri: str,
    limit: int = Query(50, ge=1, le=500, description="Size of the least-played list"),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    result = stats.coverage(ctx.conn, uri, limit=limit)
    if result is None:
        raise HTTPException(
            404,
            "Context not synced (only owned or collaborative playlists, "
            "Liked Songs and played albums are)",
        )
    return result
