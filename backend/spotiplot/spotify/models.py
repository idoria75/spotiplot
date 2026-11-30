"""Typed views of the Spotify responses spotiplot uses.

Parsing is defensive on purpose: `item` can be null (ads, private sessions),
`context` can be null (e.g. playing from search), `smart_shuffle` may be absent,
and fields keep being removed from the API.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

ShuffleState = Literal["off", "shuffle", "smart"]
SnapshotKind = Literal["track", "episode", "ad", "none", "unknown"]


@dataclass(frozen=True)
class Artist:
    name: str
    uri: str | None


@dataclass(frozen=True)
class TrackInfo:
    uri: str
    title: str
    artists: tuple[Artist, ...]
    album: str
    album_uri: str | None
    duration_ms: int

    @property
    def artist_names(self) -> str:
        return ", ".join(a.name for a in self.artists)


@dataclass(frozen=True)
class PlayerSnapshot:
    """One GET /me/player observation. kind="none" means no active playback (HTTP 204)."""

    kind: SnapshotKind
    is_playing: bool = False
    progress_ms: int = 0
    track: TrackInfo | None = None
    context_uri: str | None = None
    context_type: str | None = None
    shuffle_state: ShuffleState = "off"


def _non_negative_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0
    return max(0, int(value))


def parse_track(item: Any) -> TrackInfo | None:
    if not isinstance(item, dict) or item.get("type") != "track":
        return None
    uri = item.get("uri")
    if not isinstance(uri, str) or not uri:
        return None
    album = item.get("album") if isinstance(item.get("album"), dict) else {}
    artists = tuple(
        Artist(name=a.get("name") or "Unknown artist", uri=a.get("uri") or None)
        for a in item.get("artists") or []
        if isinstance(a, dict)
    )
    return TrackInfo(
        uri=uri,
        title=item.get("name") or "Unknown title",
        artists=artists,
        album=album.get("name") or "",
        album_uri=album.get("uri") or None,
        duration_ms=_non_negative_int(item.get("duration_ms")),
    )


def parse_shuffle(data: dict[str, Any]) -> ShuffleState:
    if data.get("smart_shuffle"):
        return "smart"
    if data.get("shuffle_state"):
        return "shuffle"
    return "off"


def parse_player(data: Any) -> PlayerSnapshot:
    if not isinstance(data, dict):
        return PlayerSnapshot(kind="none")

    item = data.get("item")
    playing_type = data.get("currently_playing_type")
    track = parse_track(item)
    kind: SnapshotKind
    if track is not None:
        kind = "track"
    elif playing_type == "episode" or (isinstance(item, dict) and item.get("type") == "episode"):
        kind = "episode"
    elif playing_type == "ad":
        kind = "ad"
    else:
        kind = "unknown"

    context = data.get("context") if isinstance(data.get("context"), dict) else {}
    return PlayerSnapshot(
        kind=kind,
        is_playing=bool(data.get("is_playing")),
        progress_ms=_non_negative_int(data.get("progress_ms")),
        track=track,
        context_uri=context.get("uri") or None,
        context_type=context.get("type") or None,
        shuffle_state=parse_shuffle(data),
    )
