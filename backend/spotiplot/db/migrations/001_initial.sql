-- spotiplot v2 initial schema. Timestamps are ISO 8601 UTC text ("...Z").

CREATE TABLE tracks (
    uri           TEXT PRIMARY KEY,
    title         TEXT NOT NULL,
    -- JSON array of {"name": ..., "uri": ...}; JSON (not a joined string) so
    -- per-artist stats work even for names that contain commas.
    artists       TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(artists)),
    album         TEXT NOT NULL DEFAULT '',
    album_uri     TEXT,
    duration_ms   INTEGER NOT NULL CHECK (duration_ms >= 0),
    first_seen_at TEXT NOT NULL
);

CREATE TABLE plays (
    id            INTEGER PRIMARY KEY,
    track_uri     TEXT NOT NULL REFERENCES tracks (uri),
    started_at    TEXT NOT NULL,
    ended_at      TEXT,
    -- Milliseconds actually heard. NULL = unknown (backfilled from recently-played).
    played_ms     INTEGER CHECK (played_ms IS NULL OR played_ms >= 0),
    outcome       TEXT NOT NULL CHECK (outcome IN ('play', 'skip')),
    context_uri   TEXT,
    context_type  TEXT,
    shuffle_state TEXT CHECK (shuffle_state IN ('off', 'shuffle', 'smart')),
    source        TEXT NOT NULL DEFAULT 'organic' CHECK (source IN ('organic', 'fair_shuffle')),
    session_id    INTEGER
);

CREATE INDEX plays_started_at ON plays (started_at);
CREATE INDEX plays_track_started_at ON plays (track_uri, started_at);

CREATE TABLE settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
