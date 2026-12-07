"""LibrarySync: playlists, Liked Songs and played albums -> contexts / context_tracks."""

from __future__ import annotations

from datetime import timedelta

import pytest
from conftest import T0, FakeClock, player

from spotiplot.config import Settings
from spotiplot.db import connect, repo
from spotiplot.library.sync import SYNC_INTERVAL, LibrarySync, liked_songs_uri
from spotiplot.spotify.errors import RateLimited, SpotifyAPIError
from spotiplot.spotify.models import parse_track
from spotiplot.spotify.tokens import Tokens, TokenStore

ME = "me123"


def track(n: int | str) -> dict:
    return player(f"spotify:track:{n}", 0)["item"]


def page(items: list, *, offset: int = 0, total: int | None = None, more: bool = False) -> dict:
    return {
        "items": items,
        "offset": offset,
        "total": total if total is not None else len(items),
        "next": "https://api.spotify.com/v1/next" if more else None,
    }


def playlist(pid: str, *, owner: str = ME, snapshot: str = "s1", collaborative=False) -> dict:
    return {
        "id": pid,
        "uri": f"spotify:playlist:{pid}",
        "name": f"List {pid}",
        "owner": {"id": owner},
        "collaborative": collaborative,
        "snapshot_id": snapshot,
        "items": {"total": 0},
    }


class FakeClient:
    def __init__(self):
        self.playlists: list[dict] = []
        self.items: dict[str, list | Exception] = {}  # playlist id -> playlist item entries
        self.liked: list[dict] = []
        self.albums: dict[str, dict] = {}
        self.meta: dict[str, dict] = {}  # playlist id -> GET /playlists/{id} body
        self.calls: list[tuple] = []
        self.me_result: dict | Exception = {"id": ME, "display_name": "Me"}

    async def me(self):
        if isinstance(self.me_result, Exception):
            raise self.me_result
        return self.me_result

    @staticmethod
    def _slice(items, offset, size=2):
        chunk = items[offset : offset + size]
        return page(chunk, offset=offset, total=len(items), more=offset + size < len(items))

    async def my_playlists(self, *, offset=0):
        self.calls.append(("playlists", offset))
        return self._slice(self.playlists, offset)

    async def playlist_items(self, pid, *, offset=0):
        self.calls.append(("items", pid, offset))
        entries = self.items[pid]
        if isinstance(entries, Exception):
            raise entries
        return self._slice(entries, offset)

    async def saved_tracks(self, *, offset=0, limit=50):
        self.calls.append(("liked", offset))
        return self._slice(self.liked, offset)

    async def playlist(self, pid):
        self.calls.append(("playlist", pid))
        meta = self.meta.get(pid)
        if meta is None:
            raise SpotifyAPIError(404, "Not found")
        return meta

    async def album(self, aid):
        self.calls.append(("album", aid))
        a = self.albums[aid]
        return {
            "uri": f"spotify:album:{aid}",
            "name": a["name"],
            "tracks": self._slice(a["tracks"], 0),
        }

    async def album_tracks(self, aid, *, offset=0):
        self.calls.append(("album_tracks", aid, offset))
        return self._slice(self.albums[aid]["tracks"], offset)


async def no_sleep(_):
    return None


@pytest.fixture
def env(tmp_path):
    settings = Settings("cid", "secret", "https://x.test", tmp_path)
    store = TokenStore(settings.token_path)
    store.save(Tokens("a", "r", T0 + timedelta(hours=1), T0))
    conn = connect(settings.db_path)
    client = FakeClient()
    clock = FakeClock()
    sync = LibrarySync(
        settings=settings, store=store, client=client, conn=conn, now=clock.now, sleep=no_sleep
    )
    yield sync, client, conn
    conn.close()


def members(conn, uri):
    rows = conn.execute(
        "SELECT track_uri FROM context_tracks WHERE context_uri = ? ORDER BY position", (uri,)
    )
    return [r[0].rsplit(":", 1)[-1] for r in rows]


def context_names(conn):
    return {r["uri"]: r["name"] for r in conn.execute("SELECT * FROM contexts")}


async def test_syncs_owned_and_collaborative_playlists_only(env):
    sync, client, conn = env
    client.playlists = [
        playlist("mine"),
        playlist("collab", owner="friend", collaborative=True),
        playlist("theirs", owner="friend"),
    ]
    client.items = {
        # New field name (`item`), old one (`track`), an episode, a removed (null) entry.
        "mine": [
            {"item": track(1)},
            {"track": track(2)},
            {"item": {"type": "episode", "uri": "spotify:episode:e"}},
            {"item": None},
            {"item": track(3)},
        ],
        "collab": [{"item": track(1)}],
    }
    result = await sync.sync()
    assert result["playlists_synced"] == 2
    assert set(context_names(conn)) == {
        "spotify:playlist:mine",
        "spotify:playlist:collab",
        liked_songs_uri(ME),
    }
    assert members(conn, "spotify:playlist:mine") == ["1", "2", "3"]  # paged 2 at a time
    assert ("items", "theirs", 0) not in client.calls
    assert repo.get_setting(conn, "spotify_user_id") == ME
    # Tracks from playlists exist in `tracks` even though never played.
    assert conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 3


async def test_unchanged_snapshot_is_not_refetched_and_removed_playlists_go(env):
    sync, client, conn = env
    client.playlists = [playlist("a"), playlist("b")]
    client.items = {"a": [{"item": track(1)}], "b": [{"item": track(2)}]}
    await sync.sync()

    client.calls.clear()
    renamed = playlist("a")
    renamed["name"] = "Renamed"
    client.playlists = [renamed]  # b was deleted or unfollowed
    result = await sync.sync()
    assert result["playlists_synced"] == 0 and result["playlists_removed"] == 1
    assert not [c for c in client.calls if c[0] == "items"]
    assert context_names(conn)["spotify:playlist:a"] == "Renamed"
    assert "spotify:playlist:b" not in context_names(conn)
    assert (
        conn.execute("SELECT COUNT(*) FROM context_tracks WHERE context_uri LIKE '%:b'").fetchone()[
            0
        ]
        == 0
    )

    client.playlists = [playlist("a", snapshot="s2")]
    client.items["a"] = [{"item": track(4)}, {"item": track(1)}]
    assert (await sync.sync())["playlists_synced"] == 1
    assert members(conn, "spotify:playlist:a") == ["4", "1"]


async def test_unreadable_playlist_is_skipped_and_kept(env):
    sync, client, conn = env
    client.playlists = [playlist("a"), playlist("b")]
    client.items = {"a": [{"item": track(1)}], "b": [{"item": track(2)}]}
    await sync.sync()

    client.playlists = [playlist("a", snapshot="s2"), playlist("b", snapshot="s2")]
    client.items["a"] = SpotifyAPIError(403, "Forbidden")
    client.items["b"] = [{"item": track(3)}]
    result = await sync.sync()
    assert result["playlists_synced"] == 1 and result["playlists_removed"] == 0
    assert members(conn, "spotify:playlist:a") == ["1"]  # old list kept
    assert members(conn, "spotify:playlist:b") == ["3"]


async def test_liked_songs_refetched_only_when_first_page_changes(env):
    sync, client, conn = env
    client.liked = [{"added_at": f"2026-11-0{i}T00:00:00Z", "track": track(i)} for i in (3, 2, 1)]
    assert (await sync.sync())["liked_songs_synced"] == 1
    assert members(conn, liked_songs_uri(ME)) == ["3", "2", "1"]
    assert context_names(conn)[liked_songs_uri(ME)] == "Liked Songs"

    client.calls.clear()
    assert (await sync.sync())["liked_songs_synced"] == 0
    assert [c for c in client.calls if c[0] == "liked"] == [("liked", 0)]

    client.liked.insert(0, {"added_at": "2026-11-09T00:00:00Z", "track": track(9)})
    assert (await sync.sync())["liked_songs_synced"] == 1
    assert members(conn, liked_songs_uri(ME)) == ["9", "3", "2", "1"]


async def test_played_albums_are_synced_once(env):
    sync, client, conn = env
    played = parse_track(track("x"))
    for ctx in ("spotify:album:al1", "spotify:playlist:not-an-album"):
        repo.record_play(
            conn,
            track=played,
            started_at=T0,
            ended_at=T0,
            played_ms=1,
            outcome="skip",
            context_uri=ctx,
            context_type=ctx.split(":")[1],
            shuffle_state="off",
        )
    simplified = [{k: v for k, v in track(n).items() if k != "album"} for n in (1, 2, 3)]
    client.albums = {"al1": {"name": "First Album", "tracks": simplified}}

    assert (await sync.sync())["albums_synced"] == 1
    assert members(conn, "spotify:album:al1") == ["1", "2", "3"]
    row = conn.execute(
        "SELECT album, album_uri FROM tracks WHERE uri = 'spotify:track:3'"
    ).fetchone()
    assert tuple(row) == ("First Album", "spotify:album:al1")

    client.calls.clear()
    assert (await sync.sync())["albums_synced"] == 0
    assert not [c for c in client.calls if c[0].startswith("album")]


async def test_tick_states(env):
    sync, client, conn = env
    assert await sync.tick() == SYNC_INTERVAL
    assert sync.state == "idle" and sync.last_sync_at is not None

    client.me_result = RateLimited(5)
    assert await sync.tick() == 60.0
    assert sync.state == "rate_limited"

    client.me_result = RuntimeError("boom")
    await sync.tick()
    assert sync.state == "error" and "boom" in sync.last_error

    sync.store.clear()
    await sync.tick()
    assert sync.state == "needs_login"


def _play(conn, n, context_uri, started=T0):
    repo.record_play(
        conn,
        track=parse_track(track(n)),
        started_at=started,
        ended_at=started,
        played_ms=200_000,
        outcome="play",
        context_uri=context_uri,
        context_type=context_uri.split(":")[1],
        shuffle_state="off",
    )


def context_row(conn, uri):
    return dict(conn.execute("SELECT * FROM contexts WHERE uri = ?", (uri,)).fetchone())


async def test_played_playlists_of_others_are_stored_as_observed(env):
    sync, client, conn = env
    _play(conn, 1, "spotify:playlist:friends")
    _play(conn, 2, "spotify:playlist:37i9dQZF1DX")  # Spotify editorial: metadata 404s
    client.meta["friends"] = {
        **playlist("friends", owner="friend", snapshot="x"),
        "owner": {"id": "friend", "display_name": "A Friend"},
        "items": {"total": 120},
    }
    result = await sync.sync()
    assert result["observed_playlists_synced"] == 2
    assert not [c for c in client.calls if c[0] == "items"]  # Spotify would refuse

    friends = context_row(conn, "spotify:playlist:friends")
    assert (friends["name"], friends["owner_name"], friends["track_total"]) == (
        "List friends",
        "A Friend",
        120,
    )
    assert friends["complete"] == 0 and members(conn, "spotify:playlist:friends") == []
    editorial = context_row(conn, "spotify:playlist:37i9dQZF1DX")
    assert editorial["name"] == "Unavailable playlist" and editorial["track_total"] is None

    # Not refetched until a day has passed, and never deleted by the library sync.
    client.calls.clear()
    assert (await sync.sync())["observed_playlists_synced"] == 0
    assert not [c for c in client.calls if c[0] == "playlist"]
    sync.now = lambda: T0 + timedelta(days=1, minutes=1)
    assert (await sync.sync())["observed_playlists_synced"] == 2
    assert "spotify:playlist:friends" in context_names(conn)


async def test_played_own_playlist_not_followed_gets_full_track_list(env):
    sync, client, conn = env
    _play(conn, 1, "spotify:playlist:mine-unfollowed")
    client.meta["mine-unfollowed"] = playlist("mine-unfollowed")
    client.items["mine-unfollowed"] = [{"item": track(1)}, {"item": track(5)}]
    await sync.sync()
    row = context_row(conn, "spotify:playlist:mine-unfollowed")
    assert row["complete"] == 1 and row["track_total"] == 2
    assert members(conn, "spotify:playlist:mine-unfollowed") == ["1", "5"]
