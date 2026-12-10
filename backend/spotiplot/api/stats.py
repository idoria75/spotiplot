"""Read-only stats for the dashboard. The SQL lives in db/stats.py.

Every endpoint takes the same filter: `from` and `to` are local dates (inclusive) in the
time zone `tz` (IANA name, e.g. Europe/Madrid; default: the server's TZ setting).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query

from spotiplot.api import get_ctx
from spotiplot.context import AppContext
from spotiplot.db import stats
from spotiplot.timeutil import to_db

router = APIRouter(prefix="/api/stats", tags=["stats"])


@dataclass(frozen=True)
class Filter:
    range: stats.Range
    first_day: date | None
    last_day: date | None

    def echo(self) -> dict[str, Any]:
        return {
            "from": self.first_day.isoformat() if self.first_day else None,
            "to": self.last_day.isoformat() if self.last_day else None,
            "tz": self.range.tz,
        }


def date_filter(
    from_: date | None = Query(None, alias="from", description="First local day, inclusive"),
    to: date | None = Query(None, description="Last local day, inclusive"),
    tz: str | None = Query(None, description="IANA time zone, e.g. Europe/Madrid"),
    ctx: AppContext = Depends(get_ctx),
) -> Filter:
    tz_name = tz or ctx.settings.timezone
    try:
        zone = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise HTTPException(400, f"Unknown time zone: {tz_name}") from e
    if from_ and to and from_ > to:
        raise HTTPException(400, "'from' is after 'to'")

    def start_of(day: date) -> str:
        return to_db(datetime.combine(day, time.min, zone))

    return Filter(
        range=stats.Range(
            start=start_of(from_) if from_ else None,
            end=start_of(to + timedelta(days=1)) if to else None,
            tz=tz_name,
        ),
        first_day=from_,
        last_day=to,
    )


@router.get("/overview")
async def overview(
    f: Filter = Depends(date_filter), ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    return {**f.echo(), **stats.overview(ctx.conn, f.range)}


@router.get("/top")
async def top(
    by: stats.TopBy = "track",
    limit: int = Query(10, ge=1, le=100),
    f: Filter = Depends(date_filter),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    return {**f.echo(), "by": by, "items": stats.top(ctx.conn, f.range, by, limit)}


@router.get("/timeline")
async def timeline(
    bucket: stats.Bucket = "day",
    f: Filter = Depends(date_filter),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    points = stats.timeline(ctx.conn, f.range, bucket, f.first_day, f.last_day)
    return {**f.echo(), "bucket": bucket, "points": points}


@router.get("/heatmap")
async def heatmap(
    f: Filter = Depends(date_filter), ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    return {**f.echo(), "cells": stats.heatmap(ctx.conn, f.range)}


@router.get("/podcasts")
async def podcasts(
    limit: int = Query(100, ge=1, le=500),
    f: Filter = Depends(date_filter),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    """Podcasts (shows, not episodes) by time listened."""
    return {**f.echo(), "items": stats.podcasts(ctx.conn, f.range, limit=limit)}


@router.get("/skips")
async def skips(
    limit: int = Query(50, ge=1, le=500),
    min_skips: int = Query(1, ge=1),
    context: str | None = Query(None, description="Only tracks in this synced context URI"),
    f: Filter = Depends(date_filter),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    items = stats.skips(ctx.conn, f.range, limit=limit, min_skips=min_skips, context_uri=context)
    return {**f.echo(), "items": items}
