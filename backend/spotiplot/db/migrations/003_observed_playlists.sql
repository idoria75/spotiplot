-- Playlists the user listens to but doesn't own. Spotify won't list their items to apps,
-- so only their metadata is stored; their songs are known only from plays made in them.

-- 1 = context_tracks holds the full track list; 0 = "observed": no track list.
ALTER TABLE contexts ADD COLUMN complete INTEGER NOT NULL DEFAULT 1 CHECK (complete IN (0, 1));
-- Number of items Spotify reports for the context (NULL if unknown).
ALTER TABLE contexts ADD COLUMN track_total INTEGER;
ALTER TABLE contexts ADD COLUMN owner_name TEXT;

CREATE INDEX plays_context ON plays (context_uri, track_uri);
