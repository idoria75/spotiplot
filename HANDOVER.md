# Spotiplot v2 — Handover

Last updated: 2026-12-02 · Branch `v2` · Plan: [SPOTIPLOT_PLAN.md](SPOTIPLOT_PLAN.md)

## 1. Where we stand

| Stage | Status |
|---|---|
| Stage 1 — Collector (OAuth, Spotify client, play/skip tracking, SQLite, Docker) | **Code complete; running locally.** Day-long acceptance check pending. |
| Stage 2 — Dashboard (React + FastAPI) | **Code complete, unverified**: backend tested; frontend builds and was smoke-tested against synthetic data, but never looked at in a browser. Docker image and CI not yet run. |
| Stage 3 — Fair shuffle | Not started. Begins with a spike on the real account. |

What is confirmed:

- 78 backend tests pass; `npm run build` (tsc + Vite) is clean; `ruff check` and `ruff format --check` are clean.
- The Docker image builds and boots. Without credentials it reports `not_configured` and keeps running.
- On 2026-12-01 it ran on the owner's Mac (`PUBLIC_URL=http://127.0.0.1:8000`). Login worked, and the monitor reached `running` and showed the current track and the share heard.

Not yet confirmed:

- **Real play and skip rows.** None had been recorded when this was written; the first one appears when a track changes.
- **The Stage 1 acceptance check:** listen for a day, then spot-check about 20 tracks against what was actually played and skipped.
- **Recently-played backfill** against the real API. It is only covered by tests with a fake client.
- **Deployment on the home server** behind the HTTPS reverse proxy.
- **Spotify responses.** The test fixtures are hand-written in the API's shape, not recorded from the account.

## 2. What the application is

Spotiplot is a self-hosted, single-user Spotify listening tracker. It is one container with one Python process. A background task polls the Spotify player, and each song you hear is recorded in SQLite as a **play** (more than 50% heard) or a **skip**. Later stages add a dashboard and a "fair shuffle" that feeds the Spotify queue with your least-played songs.

v1 (spotipy + MySQL + Adminer + Metabase, with a manual authentication step in the terminal) stopped working after Spotify's API changes. It is preserved under the git tag `v1` (`ba675a3`). v2 started from a fresh, empty database and imports nothing from v1.

## 3. Architecture

```
Browser ──HTTPS──▶ reverse proxy ──▶ :8000  uvicorn / FastAPI  (one process)
                                           ├─ /            status page (inline HTML, Stage 1 only)
                                           ├─ /api/status  JSON status
                                           ├─ /auth/*      OAuth login + callback
                                           └─ monitor task (asyncio) ──▶ Spotify Web API
                                                     │
                                         /data volume: spotiplot.db (SQLite, WAL) + tokens.json
```

### Code map (`backend/spotiplot/`)

| Path | Responsibility |
|---|---|
| `main.py` | `create_app()`: wiring, lifespan (opens the DB and HTTP client, starts/stops the monitor), logging |
| `config.py` | `Settings.from_env()`: `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`, `PUBLIC_URL`, `SPOTIPLOT_DATA_DIR`, `SPOTIPLOT_RECORD_DIR` |
| `context.py` | `AppContext` (shared services) and `LoginStates` (one-time OAuth `state`, 10-minute TTL, in memory) |
| `spotify/oauth.py` | Authorization URL, code exchange, refresh (one lock shared by concurrent callers), `invalid_grant` → tokens cleared + `NeedsLogin` |
| `spotify/client.py` | Thin `httpx` client: `me()`, `player()`, `recently_played()`. Handles 401 (refresh once), 429 (`RateLimited`), and 5xx/network errors (back-off, then `SpotifyUnavailable`) |
| `spotify/tokens.py` | `TokenStore`: `tokens.json` written atomically, mode 0600; the refresh token is treated as valid for 182 days from login |
| `spotify/models.py` | Defensive parsing of player and track JSON into `PlayerSnapshot` / `TrackInfo` |
| `monitor/tracker.py` | **Pure play/skip state machine** (no I/O; time is passed in). The core logic; see §4 |
| `monitor/service.py` | Polling loop, error states, adaptive intervals, recently-played backfill, raw-response recording |
| `db/database.py` | `connect()` (WAL, foreign keys), migration runner, `transaction()` |
| `db/migrations/001_initial.sql` | Schema (§5) |
| `db/migrations/002_contexts.sql` | `contexts` + `context_tracks` (Stage 2) |
| `db/repo.py` | Plays, tracks and settings writes |
| `db/library.py` | Writes for synced contexts |
| `db/stats.py` | All read-only stats/coverage SQL. Registers nothing; uses the `local_ts(ts, tz)` SQL function that `database.connect()` registers (DST-correct local time) |
| `library/sync.py` | `LibrarySync`: background sync of owned/collaborative playlists (by `snapshot_id`), Liked Songs (first-page fingerprint), and played albums (once). Startup +20 s, every 6 h, after login, or `POST /api/contexts/sync` |
| `api/auth.py`, `api/status.py`, `api/pages.py` | HTTP routes |
| `api/stats.py`, `api/contexts.py` | `/api/stats/{overview,top,timeline,heatmap,skips}`, `/api/contexts`, `/api/contexts/{uri}/coverage`. Shared filter: `from`/`to` local dates (inclusive) + `tz` (IANA; default env `TZ`, else UTC) |

Tests are in `backend/tests/`: `test_tracker.py` (state machine scenarios), `test_client.py` (HTTP error handling via `httpx.MockTransport`), `test_monitor.py` (service → SQLite), `test_api.py` (login flow), `test_models.py` (parsing the fixture files).

## 4. Behaviour worth knowing

**Play/skip rules** (`monitor/tracker.py`)

- Listening time is accumulated from the change in `progress_ms` between polls. Each gain is capped at the wall-clock time between those polls plus 1.5 s, so seeking forward doesn't count as listening.
- Time only counts if playback was running at either of the two polls. Scrubbing while paused counts nothing.
- When the track changes, the closed track is also credited for the time between the last poll and the change. That is estimated as elapsed time minus the new item's `progress_ms`, never more than what was left of the track.
- Pausing or stopping is neither a play nor a skip; the track stays open until a different one appears.
- A jump from near the end back to near the start of the same track (repeat-one) counts as a new play.
- Ads and empty items are ignored. A podcast episode closes the open track, and episodes themselves are not recorded.
- At startup, a track already playing gets its current `progress_ms` credited, on the assumption it was heard from the start.
- On shutdown, the open track is kept only if it already counts as a play.

**Polling:** every 3 s while playing, 10 s when paused, 15 s with no active device, 30 s after errors, 60 s while waiting for login. On a 429 it waits for the `Retry-After` value. The loop never exits.

**Backfill:** runs at startup, after login, and after any outage longer than 60 s, always *after* the current poll so that a track which ended during the outage isn't inserted twice. It only looks at plays newer than the latest recorded one, and does nothing while the database is empty (fresh start). Two plays of the same track within a ±2-minute window count as the same play. Backfilled rows have `played_ms = NULL` and `outcome = 'play'`.

**Monitor states** (`/api/status` → `monitor.state`): `starting`, `not_configured`, `needs_login`, `running`, `rate_limited`, `unavailable`, `error`.

## 5. Data model (SQLite, timestamps are UTC `YYYY-MM-DDTHH:MM:SS.mmmZ`)

- `tracks(uri PK, title, artists JSON [{name, uri}], album, album_uri, duration_ms, first_seen_at)`
- `plays(id, track_uri FK, started_at, ended_at, played_ms NULL=backfilled, outcome play|skip, context_uri, context_type, shuffle_state off|shuffle|smart, source organic|fair_shuffle, session_id)`. Indexed on `started_at` and `(track_uri, started_at)`.
- `settings(key, value)`: `spotify_display_name`, `spotify_user_id` (needed for the Liked Songs URI `spotify:user:<id>:collection`).
- `contexts(uri PK, type playlist|album|collection, name, snapshot_id, synced_at)` and `context_tracks(context_uri FK cascade, position, track_uri FK)`. Synced tracks are upserted into `tracks`, so never-played songs have rows there too.
- `schema_migrations(version, applied_at)`

Places where this differs from the plan: `album_uri` and `ended_at` were added, and `artists` is stored as JSON rather than a joined string, so names like "Tyler, The Creator" stay in one piece.

## 6. Running it

Setup and operations are in [README.md](README.md). In short:

1. **Spotify app.** Your Spotify app's Redirect URI must be **exactly** `<PUBLIC_URL>/auth/callback`. For local use that is `http://127.0.0.1:8000/auth/callback` (use `127.0.0.1`, not `localhost`, and no trailing slash).
2. **Configure and start.** Copy `.env.example` to `.env`, fill in the client ID, secret and `PUBLIC_URL`, then run `docker compose up -d --build`.
3. **Log in.** Open `PUBLIC_URL` and click **Log in with Spotify**.

Problems hit during the first setup:

- **"redirect_uri: Not matching configuration"** from Spotify: `PUBLIC_URL` had been left at its example value. `/api/status` and the status page show the redirect URI actually being sent, so compare that with the dashboard entry character by character.
- **`.env` changes ignored:** `.env` is only read when the container is created. Apply changes with `docker compose up -d`; `docker compose restart` does not reload them.
- **Noisy logs:** they are full of `GET /api/status` lines from the status page (every 5 s) and the health check (every 60 s). Use `docker compose logs -f | grep -v /api/status`.

**Data** is in the named volume `spotiplot-data`. Back it up with `docker compose cp spotiplot:/data ./backup`. `docker compose down -v` **deletes** it. The image has no `sqlite3` binary, so query the database with `docker compose exec spotiplot python -c "import sqlite3; …"`.

**Development** (from `backend/`):

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
.venv/bin/ruff check .
```

## 7. Next steps

### Finish Stage 1

1. **Record real player responses.** Set `SPOTIPLOT_RECORD_DIR=/data/recordings` and listen normally. Turn the recordings into real test fixtures (and keep them for the Stage 3 spike).
2. **Acceptance check:** spot-check about 20 tracks after a day of listening, and fix anything that's off.
3. **Quiet the logs:** stop logging successful `/api/status` requests. Not done yet.
4. **Deploy to the home server:** set the real `PUBLIC_URL`, add its Redirect URI to the Spotify app, and protect access at the proxy or with LAN/VPN only.
5. **Merge:** when Stage 1 is accepted, open a PR from `v2` into `master`.

### Stage 2: decisions (owner, 2026-12-02)

| # | Question | Decision |
|---|---|---|
| 1 | Charting library | **ECharts** |
| 2 | How to protect the UI | **LAN/VPN only for now**: no auth in spotiplot or at the proxy; README must say not to expose it publicly |
| 3 | Publish prebuilt GHCR images (amd64 + arm64)? | **Yes** |

### Stage 2 work

Done (2026-12-02):

- **Context sync** (`library/sync.py`, migration 002). Not yet run against the real API; the Feb 2026 shapes (`items`/`item`) are handled along with the older `tracks`/`track`.
- **Stats endpoints** (`api/stats.py`, `api/contexts.py`, `db/stats.py`), plus a `library` block in `/api/status`.

Also done (2026-12-02):

- **Frontend** in `frontend/` (React 19, Vite 8, TypeScript 7, ECharts 6). Hash routing (`#/time`, `#/playlists/<uri>` …), so the backend needs no SPA fallback. Pages: Overview · Over time · Playlists (+ detail) · Skipped · Status. One shared date filter (presets stored in localStorage) sends the browser's time zone. Chart colors follow the validated dataviz palette (light and dark); every chart has a table view.
- **Serving:** `main.py` mounts `SPOTIPLOT_STATIC_DIR` (default `spotiplot/static`) at `/` when it holds an `index.html`; otherwise the old `api/pages.py` status page is used.
- **Delivery:** multi-stage `Dockerfile` (Node build stage on `$BUILDPLATFORM` → `/app/static`), `docker-compose.yaml` pulls `ghcr.io/idoria75/spotiplot` (or builds with `--build`), `.github/workflows/ci.yml` (ruff + pytest, `npm run build`, then a buildx amd64+arm64 image pushed on `master`/`v2`/`vX.Y.Z`). README rewritten for the dashboard.

Still to do for Stage 2:

1. **Look at it**: open every page on a phone and a desktop, in light and dark mode, and fix layout issues. No browser was available in the dev container.
2. **Build the image** (`docker compose up -d --build`); this Dockerfile has not been built yet.
3. **First CI run**: push `v2` and check all three jobs. After the first push, make the GHCR package public (GitHub → Packages → spotiplot → settings) so `docker compose pull` works without login.
4. **Real data**: check the library sync against the real account and the four views against real listening (plan acceptance criteria).
5. **Screenshots** for the README.

### Stage 3

Run the queue-behaviour spike (plan §3.0) on the real account; it can happen alongside Stage 2. Then build the weighting engine, the one-ahead queue feeder, and the shuffle UI.

## 8. Known limitations and caveats

- **Track relinking.** A playlist can hold one URI while the player reports another for the same song (market relinking; `linked_from` was removed from the API). Coverage would then show the song as never played. Watch for this in real data.
- **Others' playlists** are not synced (Spotify no longer serves their items), so they have no coverage view.

- **Up to 50 missed plays.** The backfill can only recover 50 plays per outage, and has no skip information for them.
- **Long outages.** If an outage lasts long enough for the open track to end unseen, it is closed when polling resumes and credited with up to its remaining time, so it most likely counts as a play.
- **Restarts drop partial tracks.** The open track lives in memory, so a restart drops it unless it already counts as a play.
- **Polling granularity.** A skip is located to within one poll interval (about 3 s), corrected by the next track's `progress_ms`.
- **Login exposure.** Until Stage 2 adds protection, anyone who can reach the page can start the login flow and link a different Spotify account.
- **Login lifetime.** The 182-day expiry is spotiplot's own estimate of Spotify's "6 months after authorization" rule. The status page shows a **Renew login** button when 14 days or fewer remain.
- **Data volume.** The container runs as UID 10001 and uses a named volume instead of `./data`, to avoid permission problems on a NAS.
