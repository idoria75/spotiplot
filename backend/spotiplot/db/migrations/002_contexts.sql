-- Stage 2: the track lists of playable contexts (playlists, Liked Songs, albums).
-- Used by the Playlist coverage view and, in Stage 3, as the fair-shuffle pool.

CREATE TABLE contexts (
    -- Same URI the player reports as context.uri, e.g. spotify:playlist:..., spotify:album:...,
    -- or spotify:user:<id>:collection for Liked Songs.
    uri         TEXT PRIMARY KEY,
    type        TEXT NOT NULL CHECK (type IN ('playlist', 'album', 'collection')),
    name        TEXT NOT NULL,
    -- Change marker: the playlist snapshot_id, a fingerprint of Liked Songs, NULL for albums
    -- (albums do not change, so they are synced once).
    snapshot_id TEXT,
    synced_at   TEXT NOT NULL
);

CREATE TABLE context_tracks (
    context_uri TEXT NOT NULL REFERENCES contexts (uri) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    track_uri   TEXT NOT NULL REFERENCES tracks (uri),
    PRIMARY KEY (context_uri, position)
);

CREATE INDEX context_tracks_track ON context_tracks (track_uri);
