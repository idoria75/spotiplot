# Spotiplot v2 — Handover

Last updated: 2026-12-07 · Branch `v2` · Plan: [SPOTIPLOT_PLAN.md](SPOTIPLOT_PLAN.md)

## 1. Where we stand

| Stage | Status |
|---|---|
| Stage 1 — Collector (OAuth, Spotify client, play/skip tracking, SQLite, Docker) | **Code complete; running locally since 2026-12-02** (98 plays, 16 skips by 2026-12-07). Acceptance check pending. |
| Stage 2 — Dashboard (React + FastAPI) | **Code complete, in use**: the owner runs it daily in dark mode on real data. Light mode, phone layout and the Podcasts page not yet checked. CI not yet run. |
| Stage 3 — Fair shuffle | **Steps 1 and 2 written 2026-12-08; step 2 never run against Spotify.** The first real run doubles as the spike (plan §3.2.0). Design: `SPOTIPLOT_PLAN.md` §3. |

What is confirmed:

- 78 backend tests pass; `npm run build` (tsc + Vite) is clean; `ruff check` and `ruff format --check` are clean.
- The Docker image builds and boots. Without credentials it reports `not_configured` and keeps running.
- On 2026-12-01 it ran on the owner's Mac (`PUBLIC_URL=http://127.0.0.1:8000`). Login worked, and the monitor reached `running` and showed the current track and the share heard.

Not yet confirmed:

- **The Stage 1 acceptance check:** listen for a day, then spot-check about 20 tracks against what was actually played and skipped.
- **Recently-played backfill** against the real API. It is only covered by tests with a fake client.
- **Podcast tracking** against the real API: no episode has been listened to yet (`/api/stats/podcasts` is empty).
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
| `monitor/episodes.py` | **Pure podcast state machine**: `EpisodeTracker` turns the same snapshots into listening segments (§4) |
| `monitor/service.py` | Polling loop, error states, adaptive intervals, recently-played backfill, raw-response recording |
| `db/database.py` | `connect()` (WAL, foreign keys), migration runner, `transaction()` |
| `db/migrations/001_initial.sql` | Schema (§5) |
| `db/migrations/002_contexts.sql` | `contexts` + `context_tracks` (Stage 2) |
| `db/migrations/003_observed_playlists.sql` | Others' playlists as observed contexts (§8) |
| `db/migrations/004_podcasts.sql` | `shows`, `episodes`, `episode_listens` |
| `db/repo.py` | Plays, tracks and settings writes |
| `db/library.py` | Writes for synced contexts |
| `db/stats.py` | All read-only stats/coverage SQL. Registers nothing; uses the `local_ts(ts, tz)` SQL function that `database.connect()` registers (DST-correct local time) |
| `library/sync.py` | `LibrarySync`: background sync of owned/collaborative playlists (by `snapshot_id`), Liked Songs (first-page fingerprint), and played albums (once). Startup +20 s, every 6 h, after login, or `POST /api/contexts/sync` |
| `api/auth.py`, `api/status.py`, `api/pages.py` | HTTP routes |
| `shuffle/engine.py` | **Pure fair-shuffle sampler** (`ShuffleRound`): weight `1/(1 + plays − min)²`, drawn one song at a time, no repeats within a round |
| `shuffle/feeder.py` | **Pure fair-shuffle state machine** (`FairShuffleFeeder`): sessions follow Spotify's regular-shuffle switch; keeps one pick in Spotify's queue; emits events the monitor carries out |
| `db/shuffle.py`, `api/shuffle.py` | Pool of a context (reuses the coverage CTEs), session/pick writes, `GET /api/shuffle/{state,preview}` |
| `db/migrations/005_fair_shuffle.sql` | `shuffle_sessions`, `shuffle_picks` |
| `api/stats.py`, `api/contexts.py` | `/api/stats/{overview,top,timeline,heatmap,skips,podcasts}`, `/api/contexts`, `/api/contexts/{uri}/coverage`. Shared filter: `from`/`to` local dates (inclusive) + `tz` (IANA; default env `TZ`, else UTC) |

Tests are in `backend/tests/`: `test_tracker.py` (state machine scenarios), `test_episodes.py` (podcast segments), `test_library_sync.py`, `test_stats_api.py`, `test_logging.py` (access-log filter), `test_client.py` (HTTP error handling via `httpx.MockTransport`), `test_monitor.py` (service → SQLite), `test_api.py` (login flow), `test_models.py` (parsing the fixture files).

## 4. Behaviour worth knowing

**Play/skip rules** (`monitor/tracker.py`)

- Listening time is accumulated from the change in `progress_ms` between polls. Each gain is capped at the wall-clock time between those polls plus 1.5 s, so seeking forward doesn't count as listening.
- Time only counts if playback was running at either of the two polls. Scrubbing while paused counts nothing.
- When the track changes, the closed track is also credited for the time between the last poll and the change. That is estimated as elapsed time minus the new item's `progress_ms`, never more than what was left of the track.
- Pausing or stopping is neither a play nor a skip; the track stays open until a different one appears.
- A jump back to the start of the same track (repeat-one, "previous", scrubbing to 0:00) is a restart, from anywhere in the track. If more than half had been heard, that listen is recorded as a play and a new one starts, so one restart can give two plays. Otherwise the earlier listen is dropped (not a skip, and its time isn't counted) and the share heard starts over. Rewinding to a point that isn't the start is not a restart.
- Ads and empty items are ignored. A podcast episode closes the open track; episodes are tracked separately (below).
- At startup, a track already playing gets its current `progress_ms` credited, on the assumption it was heard from the start.
- On shutdown, the open track is kept only if it already counts as a play.

**Podcasts** (`monitor/episodes.py`). Episodes are not plays: no play/skip, and they are often heard over several sittings. They are recorded as *listening segments* (`episode_listens`): stretches of one episode heard without a pause. Time comes from `progress_ms` gains capped by wall-clock time, so seeking forward isn't counted and 1.5×/2× playback counts real time spent. A segment ends on pause, when something else plays, or after 15 minutes (so long sittings spread over the right hours in the heatmap). Segments under 1 s are dropped. Resuming an episode (even after a restart) credits only progress made since. The player is polled with `additional_types=episode`, or Spotify would return episodes as empty items. Overview listening time and the heatmap include podcast time; the Podcasts page lists shows by time listened.

**Polling:** every 3 s while playing, 10 s when paused, 15 s with no active device, 30 s after errors, 60 s while waiting for login. On a 429 it waits for the `Retry-After` value. The loop never exits.

**Backfill:** runs at startup, after login, and after any outage longer than 60 s, always *after* the current poll so that a track which ended during the outage isn't inserted twice. It only looks at plays newer than the latest recorded one, and does nothing while the database is empty (fresh start). Two plays of the same track within a ±2-minute window count as the same play. Backfilled rows have `played_ms = NULL` and `outcome = 'play'`.

**Monitor states** (`/api/status` → `monitor.state`): `starting`, `not_configured`, `needs_login`, `running`, `rate_limited`, `unavailable`, `error`.

## 5. Data model (SQLite, timestamps are UTC `YYYY-MM-DDTHH:MM:SS.mmmZ`)

- `tracks(uri PK, title, artists JSON [{name, uri}], album, album_uri, duration_ms, first_seen_at)`
- `plays(id, track_uri FK, started_at, ended_at, played_ms NULL=backfilled, outcome play|skip, context_uri, context_type, shuffle_state off|shuffle|smart, source organic|fair_shuffle, session_id)`. Indexed on `started_at` and `(track_uri, started_at)`.
- `settings(key, value)`: `spotify_display_name`, `spotify_user_id` (needed for the Liked Songs URI `spotify:user:<id>:collection`).
- `contexts(uri PK, type playlist|album|collection, name, snapshot_id, synced_at)` and `context_tracks(context_uri FK cascade, position, track_uri FK)`. Synced tracks are upserted into `tracks`, so never-played songs have rows there too.
- `shows(uri PK, name, publisher, first_seen_at)`, `episodes(uri PK, show_uri FK, title, duration_ms, first_seen_at)`, `episode_listens(id, episode_uri FK, started_at, ended_at, listened_ms)`.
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

**Development** (from `backend/`; needs Python ≥ 3.12, and the Claude dev container's Debian image only has 3.11, so use `uv venv --python 3.13 .venv` there):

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
3. ~~**Quiet the logs**~~: done 2026-12-07 (`_StatusPollFilter` in `main.py` drops successful `GET /api/status` access lines).
4. **Deploy to the home server** (postponed by the owner, 2026-12-07): set the real `PUBLIC_URL`, add its Redirect URI to the Spotify app, and protect access at the proxy or with LAN/VPN only.
5. **Podcasts:** listen to a few episodes (with pauses and a speed change) and check the segments on the Podcasts page and in `episode_listens`.
6. **Merge:** when Stage 1 is accepted, open a PR from `v2` into `master`.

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
- **Visual style** from the logo (`spotiplot.jpeg`): charcoal `#212121` page with `#2a2a2a` cards in dark mode and a white light mode; brand green accent (`#37751f` light, lifted to `#4a9a2a` on charcoal); the wordmark in Lobster (OFL, bundled via `@fontsource/lobster`, header only); the equalizer as `public/vu.svg` and `favicon.svg`. Charts: plays green, skips blue. Green with the logo's yellow failed the color-vision check. Yellow and red appear only in the decorative now-playing VU meter. Top-list bars are segmented like the equalizer.
- **Serving:** `main.py` mounts `SPOTIPLOT_STATIC_DIR` (default `spotiplot/static`) at `/` when it holds an `index.html`; otherwise the old `api/pages.py` status page is used.
- **Delivery:** multi-stage `Dockerfile` (Node build stage on `$BUILDPLATFORM` → `/app/static`), `docker-compose.yaml` pulls `ghcr.io/idoria75/spotiplot` (or builds with `--build`), `.github/workflows/ci.yml` (ruff + pytest, `npm run build`, then a buildx amd64+arm64 image pushed on `master`/`v2`/`vX.Y.Z`). README rewritten for the dashboard.

Still to do for Stage 2:

1. **Look at it**: dark mode on desktop is in daily use. Still to check: light mode (the theme follows the OS/browser `prefers-color-scheme`; there is no in-app toggle), a phone, and the Podcasts page with data.
2. **Build the image** (`docker compose up -d --build`); this Dockerfile has not been built yet.
3. **First CI run**: push `v2` and check all three jobs. After the first push, make the GHCR package public (GitHub → Packages → spotiplot → settings) so `docker compose pull` works without login.
4. **Real data**: check the library sync against the real account and the four views against real listening (plan acceptance criteria).
5. **Screenshots** for the README.

### Stage 3

Redesigned with the owner on 2026-12-08 (see `SPOTIPLOT_PLAN.md` §3): Spotify's own regular-shuffle switch turns fair shuffle on and off, and each switch-on reshuffles.

1. **Step 1 (done):** the engine, `GET /api/shuffle/preview` and the preview on the Shuffle page (for the playlist playing now; no picker, owner's request).
2. **Step 2 (first real run 2026-12-08: picks are queued and play next):** `shuffle/feeder.py`, its wiring in `monitor/service.py` (`_feed_shuffle`), `GET /api/shuffle/state`, live mode on the Shuffle page, migration 005, `SPOTIPLOT_FAIR_SHUFFLE` (default on). First real run, with `SPOTIPLOT_RECORD_DIR` on, answers the spike questions:
   - Does the queued pick play next with shuffle on? (Logs: `Fair shuffle: queued …`, then `PLAY (fair shuffle)`.)
   - What context does the player report while a queued song plays? The feeder assumes it may be null or different and tolerates that for its own picks and for songs outside the playlist.
   - `queue-*.jsonl` recordings: the shape of `GET /me/player/queue`.
   - Check `shuffle_picks.outcome`: many `missed` would mean picks are not found in the queue.
   - **Fixed 2026-12-08: a second song was queued on resume.** A session that ended (30 min paused, shuffle toggled, context change, container restart) left its pick in Spotify's queue, and the next session queued another behind it. Now, at every song start (and session start), the feeder reads the queue and looks for the last song spotiplot added (owner's rule): still there, nothing is added (a new session adopts it as its first pick: `Enqueue.already_queued`, log `kept … still in Spotify's queue`); gone, the next pick is added. You can queue your own songs freely around it. A restart finds the last added song via `end_open_sessions`. Cost: one `GET /me/player/queue` per song. Paused snapshots are also ignored entirely, so pause/resume never ends or reshuffles a session (the switch is read again on resume). Not yet confirmed which of these causes the owner hit: check the `Fair shuffle off (…)` log lines.

## 8. Known limitations and caveats

- **Track relinking.** A playlist can hold one URI while the player reports another for the same song (market relinking; `linked_from` was removed from the API). Coverage would then show the song as never played. Watch for this in real data.
- **Others' playlists** are stored as *observed* contexts (`contexts.complete = 0`, migration 003): name, owner and item count from `GET /playlists/{id}`, refreshed daily, created as soon as a play lands in them (the monitor wakes the sync). Spotify won't list their items, so their songs are those played or skipped in them, and coverage is heard / Spotify's count. Spotify's own editorial/algorithmic playlists 404 even for metadata and show as "Unavailable playlist". They can't be a Stage 3 shuffle pool. Not yet checked against the real API.

- **`POST /me/player/queue` answers 200 with a non-JSON body** (seen 2026-12-08). `SpotifyClient.request(expect_json=False)` skips parsing it; parsing it raised after the song was already queued.
- **Up to 50 missed plays.** The backfill can only recover 50 plays per outage, and has no skip information for them.
- **Long outages.** If an outage lasts long enough for the open track to end unseen, it is closed when polling resumes and credited with up to its remaining time, so it most likely counts as a play.
- **Restarts drop partial tracks.** The open track lives in memory, so a restart drops it unless it already counts as a play.
- **Polling granularity.** A skip is located to within one poll interval (about 3 s), corrected by the next track's `progress_ms`.
- **Login exposure.** Until Stage 2 adds protection, anyone who can reach the page can start the login flow and link a different Spotify account.
- **Login lifetime.** The 182-day expiry is spotiplot's own estimate of Spotify's "6 months after authorization" rule. The status page shows a **Renew login** button when 14 days or fewer remain.
- **Data volume.** The container runs as UID 10001 and uses a named volume instead of `./data`, to avoid permission problems on a NAS.
