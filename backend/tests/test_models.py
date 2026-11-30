from conftest import load_fixture

from spotiplot.spotify.models import parse_player, parse_track


def test_track_in_playlist_with_shuffle():
    s = parse_player(load_fixture("track_playlist_shuffle.json"))
    assert s.kind == "track"
    assert s.is_playing
    assert s.progress_ms == 61234
    assert s.track.uri == "spotify:track:02ppMPbg1OtEdHgoPqoqju"
    assert s.track.title == "Reckoner"
    assert s.track.duration_ms == 318680
    assert s.track.album_uri == "spotify:album:5vkqYmiPBYLaalcmjujWxK"
    assert s.context_type == "playlist"
    assert s.context_uri == "spotify:playlist:37i9dQZF1DX0XUsuxWHRQd"
    assert s.shuffle_state == "shuffle"


def test_null_context_and_missing_smart_shuffle():
    s = parse_player(load_fixture("track_no_context_no_smart_shuffle.json"))
    assert s.kind == "track"
    assert s.context_uri is None and s.context_type is None
    assert s.shuffle_state == "off"
    assert not s.is_playing
    # Artist names containing commas survive as separate artists.
    assert [a.name for a in s.track.artists] == ["Tyler, The Creator", "Kali Uchis"]


def test_smart_shuffle():
    assert parse_player(load_fixture("smart_shuffle_liked_songs.json")).shuffle_state == "smart"


def test_ad_has_no_track():
    s = parse_player(load_fixture("ad.json"))
    assert s.kind == "ad"
    assert s.track is None


def test_episode():
    s = parse_player(load_fixture("episode.json"))
    assert s.kind == "episode"
    assert s.track is None


def test_local_file_is_a_track():
    s = parse_player(load_fixture("local_file.json"))
    assert s.kind == "track"
    assert s.track.uri.startswith("spotify:local:")
    assert s.track.album_uri is None


def test_no_playback():
    assert parse_player(None).kind == "none"


def test_garbage_is_tolerated():
    assert parse_player({"item": "x", "progress_ms": "nope"}).kind == "unknown"
    assert parse_track({"type": "track"}) is None
    assert (
        parse_track({"type": "track", "uri": "spotify:track:x", "duration_ms": -5}).duration_ms == 0
    )
