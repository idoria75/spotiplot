-- Fair shuffle (Stage 3, step 2). A session runs from switching Spotify's regular shuffle on
-- until it is switched off, the context changes, or playback stays idle; each new session
-- has a new random order.

CREATE TABLE shuffle_sessions (
    id          INTEGER PRIMARY KEY,
    context_uri TEXT NOT NULL,
    seed        INTEGER NOT NULL,
    started_at  TEXT NOT NULL,
    ended_at    TEXT,
    end_reason  TEXT
);

-- Each song spotiplot added to Spotify's queue.
-- outcome: play/skip once heard; stale = still queued when the session ended (it plays once
-- anyway: the API can't remove it); missed = gone from the queue without being seen playing.
CREATE TABLE shuffle_picks (
    id         INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES shuffle_sessions (id),
    track_uri  TEXT NOT NULL,
    queued_at  TEXT NOT NULL,
    outcome    TEXT CHECK (outcome IN ('play', 'skip', 'stale', 'missed'))
);

CREATE INDEX shuffle_picks_session ON shuffle_picks (session_id);
