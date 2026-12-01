# Spotiplot

Self-hosted tracker for your Spotify listening. It records every song you play and every song
you skip into a single SQLite file, so you can see what you really listen to.

> **v2 is in progress.** Stage 1 (this version) is the collector, plus a small status page.
> Coming next: the dashboard (Stage 2) and a "fair shuffle" that favours your least-played songs
> (Stage 3). See [SPOTIPLOT_PLAN.md](SPOTIPLOT_PLAN.md) and [HANDOVER.md](HANDOVER.md). The v1 code (spotipy + MySQL + Metabase)
> is still available under the `v1` tag.

## How it works

- One container: a Python (FastAPI) service that polls Spotify every few seconds while you listen.
- A song counts as a **play** when you heard more than 50% of it, and as a **skip** otherwise.
  Pausing is neither. Seeking forward doesn't count as listening. Repeat-one loops each count.
- After downtime, it fills in missed plays from Spotify's recently-played list (up to 50,
  with no skip information).
- If Spotify revokes or expires your login (refresh tokens last 6 months), the service keeps
  running and the status page asks you to log in again.

## Requirements

- A Spotify **Premium** account. Spotify requires Premium for the owner of a development-mode app.
- An always-on machine with Docker (a home server, NAS or Raspberry Pi works).
- An **HTTPS** address for it, normally through a reverse proxy. Spotify only accepts HTTPS
  redirect URIs, or `http://127.0.0.1` for local testing.

## Setup

1. **Create a Spotify app** at <https://developer.spotify.com/dashboard>. Select *Web API*.
2. **Set the Redirect URI** to `https://<your-domain>/auth/callback`.
3. **Configure:** `cp .env.example .env`, then fill in `SPOTIFY_CLIENT_ID`,
   `SPOTIFY_CLIENT_SECRET` and `PUBLIC_URL` (`https://<your-domain>`).
4. **Start:** `docker compose up -d --build`, and point your reverse proxy at port 8000.
5. **Log in:** open `https://<your-domain>` and click *Log in with Spotify*.

That's it. Listen to some music and watch the counters on the status page.

> **Security:** anyone who can reach the page can open the login flow. Until Stage 2 adds
> protection, keep spotiplot behind your proxy's authentication or on your LAN/VPN.

### Trying it locally

Add `http://127.0.0.1:8000/auth/callback` as a second Redirect URI on your Spotify app, set
`PUBLIC_URL=http://127.0.0.1:8000`, then open <http://127.0.0.1:8000>.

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

Timestamps are UTC ISO 8601 strings. Example query:

```sh
sqlite3 spotiplot.db "SELECT t.title, COUNT(*) FROM plays p JOIN tracks t ON t.uri = p.track_uri
  WHERE p.outcome = 'skip' GROUP BY 1 ORDER BY 2 DESC LIMIT 10"
```

## API

| Endpoint | |
|---|---|
| `GET /` | Status page |
| `GET /auth/login` | Starts the Spotify login |
| `GET /auth/callback` | Spotify redirects here |
| `GET /api/status` | Login state, days until the login expires, monitor state, now playing, counts |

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

Set `SPOTIPLOT_RECORD_DIR` to save every raw `GET /me/player` response as JSONL. That's useful
for turning real listening into test fixtures.

Schema changes go in `backend/spotiplot/db/migrations/NNN_name.sql`. They are applied in order
on startup.

## License

MIT
