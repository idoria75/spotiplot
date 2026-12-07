from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
T0 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)


def load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / "player" / name).read_text())


def player(
    uri: str,
    progress_ms: int,
    *,
    playing: bool = True,
    duration_ms: int = 200_000,
    title: str | None = None,
    context_uri: str | None = "spotify:playlist:p1",
    shuffle: bool = False,
) -> dict[str, Any]:
    """A minimal GET /me/player body with the same shape as the real API."""
    return {
        "device": {"id": "d1", "is_active": True, "name": "Test", "type": "Computer"},
        "shuffle_state": shuffle,
        "smart_shuffle": False,
        "repeat_state": "off",
        "context": {"type": "playlist", "uri": context_uri} if context_uri else None,
        "progress_ms": progress_ms,
        "is_playing": playing,
        "item": {
            "album": {"name": "Album", "uri": "spotify:album:al"},
            "artists": [{"name": "Artist", "uri": "spotify:artist:ar"}],
            "duration_ms": duration_ms,
            "name": title or uri.rsplit(":", 1)[-1],
            "type": "track",
            "uri": uri,
        },
        "currently_playing_type": "track",
    }


def episode(
    uri: str,
    progress_ms: int,
    *,
    playing: bool = True,
    duration_ms: int = 3_600_000,
    show: str = "spotify:show:s1",
    show_name: str = "Some show",
) -> dict[str, Any]:
    """A minimal GET /me/player?additional_types=episode body for a podcast episode."""
    return {
        "device": {"id": "d1", "is_active": True, "name": "Test", "type": "Computer"},
        "shuffle_state": False,
        "repeat_state": "off",
        "context": {"type": "show", "uri": show},
        "progress_ms": progress_ms,
        "is_playing": playing,
        "item": {
            "duration_ms": duration_ms,
            "name": uri.rsplit(":", 1)[-1],
            "type": "episode",
            "uri": uri,
            "show": {"name": show_name, "publisher": "Pub", "uri": show},
        },
        "currently_playing_type": "episode",
    }


class FakeClock:
    def __init__(self, start: datetime = T0):
        self.start = start
        self.t = 0.0

    def now(self) -> datetime:
        return self.start + timedelta(seconds=self.t)

    def mono(self) -> float:
        return 1000.0 + self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()
