# Spotiplot

Self-hosted tracker for your Spotify listening. It records every song you play and every song
you skip into a single SQLite file, and shows what you really listen to in a phone-friendly
dashboard.

> The old v1 code (spotipy + MySQL + Metabase) is available under the `v1` tag.

## How it works

- One container: a Python (FastAPI) service that polls Spotify every few seconds while you listen.
- A song counts as a **play** when you heard more than 50% of it, and as a **skip** otherwise.
  Pausing is neither. Seeking forward doesn't count as listening. Restarting a song (repeat-one, "previous", scrubbing back to the start) is never a skip: if more than half was heard it counts as a play, and the replay can be a second one.
- After downtime, it fills in missed plays from Spotify's recently-played list (up to 50,
  with no skip information).
- If Spotify revokes or expires your login (refresh tokens last 6 months), the service keeps
  running and the status page asks you to log in again.

## The dashboard

| Page | Shows |
|---|---|
| **Overview** | Listening time, plays, skips, distinct songs/artists/albums, what's playing now, and the most played songs, artists and albums |
| **Over time** | Plays and skips per day or week, and a weekday × hour heatmap in your time zone |
| **Playlists** | For each of your playlists, Liked Songs and played albums: how many songs you have actually heard, the play-count spread, the least-played songs and the most skipped ones |
| **Shuffle** | Fair shuffle (below): what's playing, the next pick waiting in Spotify's queue and the 9 after it, with their plays. When it's off, a preview of what it would play in the current playlist (*Reshuffle* draws a new one) |
| **Podcasts** | The shows you listen to, by time listened, with how many episodes you heard. Podcast time also counts in the Overview total and the heatmap |
| **Skipped** | The songs you skip most, with skip rate and where in the song you usually skip. Each links to Spotify so you can remove it there (spotiplot never edits your playlists) |
| **Status** | Spotify login (and renewal), recorder and library-sync state |

One date filter (7 / 30 / 90 days, 12 months, all time, or custom) applies to every chart on the
page. Every chart has a table view.

The dashboard has a light and a dark theme and follows your system's setting (on most systems,
the appearance or dark-mode switch in the OS settings; some browsers can override it per site).

### Fair shuffle

Spotify's shuffle switch controls it. Turn on Spotify's **regular** shuffle (not Smart Shuffle) in
a playlist, Liked Songs or an album, and spotiplot starts adding songs to your queue, strongly
favouring the ones you've played least: a song's chance is `1 / (1 + plays above the least
played)²`. No song repeats until all have come up. Turn shuffle off and it stops; turn it on
again and it draws a new order.

Spotify only lets apps add to the queue, never remove from it, so spotiplot keeps exactly one
song waiting there. Songs you queue yourself play after at most that one, and after you turn
shuffle off that one song still plays. It needs Spotify Premium (like every app that controls
playback). Set `SPOTIPLOT_FAIR_SHUFFLE=off` to switch the feature off entirely.

Playlist coverage needs the track lists of your playlists. spotiplot copies them in the
background every 6 hours (or when you press *Sync library now*): playlists you own or collaborate
on, Liked Songs, and albums you have played. Playlists you listen to that aren't yours appear too,
as soon as you play something from them. Spotify doesn't let apps read the song list of other
people's playlists, so for those spotiplot shows only the songs you have heard from them and, when
Spotify reports the playlist's size, how much of it you have heard.

## Quick start

Runs spotiplot on your own computer. You need:

- A Spotify **Premium** account. Spotify requires Premium for the owner of a development-mode app.
- [Docker](https://docs.docker.com/get-docker/) with Docker Compose
- Git

1. **Get the code:**

   ```sh
   git clone https://github.com/idoria75/spotiplot.git
   cd spotiplot
   ```

2. **Create a Spotify app** at <https://developer.spotify.com/dashboard>. Select *Web API*, and
   add this Redirect URI: `http://127.0.0.1:8000/auth/callback`

3. **Configure:** run `cp .env.example .env`, then edit `.env`:

   ```sh
   SPOTIFY_CLIENT_ID=<from your Spotify app's settings>
   SPOTIFY_CLIENT_SECRET=<from your Spotify app's settings>
   PUBLIC_URL=http://127.0.0.1:8000
   ```

4. **Start:** `docker compose up -d`. This uses the prebuilt image
   (`ghcr.io/idoria75/spotiplot`, amd64 and arm64). Add `--build` to build it from your checkout
   instead.

5. **Log in:** open <http://127.0.0.1:8000>, go to *Status* and click *Log in with Spotify*.

Listen to some music; the charts fill in as plays are recorded.

> **Fair shuffle is on by default.** If you turn on Spotify's regular shuffle, spotiplot adds
> songs to your queue. To stop it doing that, set `SPOTIPLOT_FAIR_SHUFFLE=off` in `.env`.

To update: `git pull && docker compose pull && docker compose up -d`

## Running it on a server

To record around the clock, use an always-on machine (home server, NAS or Raspberry Pi). Spotify
only accepts HTTPS redirect URIs apart from `127.0.0.1`, so you need a reverse proxy with HTTPS.

Follow the quick start, but use `https://<your-domain>` as `PUBLIC_URL`, use
`https://<your-domain>/auth/callback` as the Redirect URI, and point the proxy at port 8000.

> **Keep it private: LAN or VPN only.** spotiplot has no login of its own. Anyone who can reach
> the dashboard sees your listening history, can link a different Spotify account and can affect
> playback. If you put it on a public proxy, put authentication in front of it.

## Troubleshooting

- **"redirect_uri: Not matching configuration":** the Redirect URI on your Spotify app must be
  exactly `<PUBLIC_URL>/auth/callback`. Use `127.0.0.1`, not `localhost`. The *Status* page shows
  the URI being sent.
- **Changes to `.env` have no effect:** run `docker compose up -d`. `docker compose restart`
  doesn't reload the file.
- **Port 8000 is taken:** set `SPOTIPLOT_PORT` in `.env`, and use the same port in `PUBLIC_URL`
  and the Redirect URI.
- **Anything else:** check `docker compose logs -f`.

## Data

Everything is in the `spotiplot-data` Docker volume: `spotiplot.db` (SQLite) and `tokens.json`.
To back it up:

```sh
docker compose cp spotiplot:/data ./backup
```

Main tables:

| Table | Contents |
|---|---|
| `tracks` | `uri`, `title`, `artists` (JSON array), `album`, `album_uri`, `duration_ms`, `first_seen_at` |
| `plays` | `track_uri`, `started_at`, `ended_at`, `played_ms` (NULL when backfilled), `outcome` (`play`/`skip`), `context_uri`, `context_type`, `shuffle_state`, `source`, `session_id` |
| `settings` | key/value |
| `contexts` | Synced playlists, Liked Songs and albums: `uri`, `type`, `name`, `snapshot_id`, `synced_at` |
| `context_tracks` | `context_uri`, `position`, `track_uri` |

Timestamps are UTC ISO 8601 strings. Example query:

```sh
sqlite3 spotiplot.db "SELECT t.title, COUNT(*) FROM plays p JOIN tracks t ON t.uri = p.track_uri
  WHERE p.outcome = 'skip' GROUP BY 1 ORDER BY 2 DESC LIMIT 10"
```

## API

| Endpoint | |
|---|---|
| `GET /` | Dashboard |
| `GET /auth/login` | Starts the Spotify login |
| `GET /auth/callback` | Spotify redirects here |
| `GET /api/status` | Login state, days until the login expires, monitor and library-sync state, now playing, counts |
| `GET /api/stats/overview` | Totals for the period |
| `GET /api/stats/top?by=track\|artist\|album&limit=` | Most played |
| `GET /api/stats/timeline?bucket=day\|week` | Plays, skips and listening time per local day or week (weeks start Monday) |
| `GET /api/stats/heatmap` | 7 × 24 cells, weekday 0 = Monday; minutes of music and podcasts (`music_ms`, `podcast_ms`, `listening_ms`) plus play/skip counts |
| `GET /api/stats/podcasts?limit=` | Podcasts (shows) by time listened, with episodes heard and when |
| `GET /api/stats/skips?min_skips=&context=&limit=` | Most skipped songs, optionally only those in one playlist |
| `GET /api/shuffle/state` | What fair shuffle is doing: `on`/`off`/`unsupported`/`disabled`, the context, now playing, the pick in Spotify's queue and the next 9, each with plays |
| `GET /api/shuffle/preview?context=&seed=` | The next 10 fair-shuffle picks for a context, with plays and each song's chance of being first. Omit `seed` for a new order |
| `GET /api/contexts` | Synced playlists/albums with how much of each you have heard, plays made from each and when you last listened to it |
| `GET /api/contexts/{uri}/coverage?limit=` | Play-count distribution, least-played songs and every song (most played first) of one of them |
| `POST /api/contexts/sync` | Sync the library now |

All `/api/stats` endpoints take `from` and `to` (local dates, inclusive) and `tz` (an IANA time
zone such as `Europe/Madrid`; default: the `TZ` setting, else UTC). Interactive docs are at
`/docs`.

## Development

```sh
cd backend
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .

# run without Docker (needs a .env-style environment)
set -a; source ../.env; set +a
SPOTIPLOT_DATA_DIR=../data .venv/bin/uvicorn spotiplot.main:app --reload
```

The dashboard lives in `frontend/` (React, Vite, TypeScript, ECharts). With the backend running
on port 8000:

```sh
cd frontend
npm install
npm run dev        # http://localhost:5173, forwards /api and /auth to :8000
npm run build      # type-check + production build into frontend/dist
```

To have the backend serve a build, set `SPOTIPLOT_STATIC_DIR=../frontend/dist`. Without a build
it serves a minimal status page.

A new chart is one SQL query in `backend/spotiplot/db/stats.py`, one endpoint in
`backend/spotiplot/api/stats.py` and one component in `frontend/src/pages/`.

CI (`.github/workflows/ci.yml`) lints and tests both halves, then builds the image for amd64 and
arm64 and pushes it to GHCR on pushes to `master`/`v2` and on `vX.Y.Z` tags.

Set `SPOTIPLOT_RECORD_DIR` to save every raw `GET /me/player` (and `GET /me/player/queue`) response as JSONL. That's useful
for turning real listening into test fixtures.

Schema changes go in `backend/spotiplot/db/migrations/NNN_name.sql`. They are applied in order
on startup.

## License

[MIT](LICENSE). Licenses of bundled libraries and fonts are in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
