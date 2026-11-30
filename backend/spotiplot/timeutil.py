from __future__ import annotations

from datetime import UTC, datetime


def utcnow() -> datetime:
    return datetime.now(UTC)


def to_db(dt: datetime) -> str:
    """Serialize as ISO 8601 UTC with millisecond precision and a Z suffix.

    One fixed format keeps text comparison in SQL correct, and SQLite's
    date functions understand it.
    """
    dt = dt.astimezone(UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def from_db(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)
