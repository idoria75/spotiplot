-- Podcast listening. Episodes aren't plays (no play/skip, often heard over several
-- sittings), so they get their own tables: one row per uninterrupted listening segment.

CREATE TABLE shows (
    uri           TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    publisher     TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL
);

CREATE TABLE episodes (
    uri           TEXT PRIMARY KEY,
    show_uri      TEXT NOT NULL REFERENCES shows (uri),
    title         TEXT NOT NULL,
    duration_ms   INTEGER NOT NULL CHECK (duration_ms >= 0),
    first_seen_at TEXT NOT NULL
);

CREATE TABLE episode_listens (
    id          INTEGER PRIMARY KEY,
    episode_uri TEXT NOT NULL REFERENCES episodes (uri),
    started_at  TEXT NOT NULL,
    ended_at    TEXT NOT NULL,
    listened_ms INTEGER NOT NULL CHECK (listened_ms >= 0)
);

CREATE INDEX episode_listens_started_at ON episode_listens (started_at);
CREATE INDEX episode_listens_episode ON episode_listens (episode_uri);
