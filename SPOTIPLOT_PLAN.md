# Spotiplot v2 — Implementation Plan

Date: 2026-11-15 · Based on repo state at commit `ba675a3` (Feb 2024) and the Spotify Web API as documented in Nov 2026.

## 0. Decisions on record (from the interview)

| Topic | Decision |
|---|---|
| Current state | Monitor stopped a while ago. **Start fresh**: no data migration, no import. |
| Spotify account | Premium (required for dev-mode apps and for playback control). |
| Hosting | Home server / NAS, reached through an **HTTPS domain / reverse proxy**. |
| Users | Single Spotify user per install. Others self-host with their own Spotify app. |
| Audio features | **Dropped entirely** (endpoint deprecated, no replacement). |
| Database | **SQLite** (one file, no DB container). MySQL and Adminer are removed. |
| Spotify client | **Thin own client on `httpx`**; spotipy is removed. |
| Frontend | **React** frontend + **Python (FastAPI)** backend, shipped as one container. Metabase is removed. |
| Dashboard needs | Versioned in git, custom/interactive charts, shuffle controls in the same UI, good on phone, easy to set up and share on GitHub. |
| First views | Overview totals + top lists · Listening over time · Playlist coverage · Most skipped songs. |
| Shuffle pool | **Whatever is playing now** (the current context). |
| Shuffle delivery | **Live queue feeding**. |
| Fairness | **Adjustable weight in the UI** (pure random ↔ strict least-played). User can **start at any song**. **Songs the user queues are respected.** |
| Play rule | A play = **more than 50% of the track heard**. Skips are **penalized and tracked**, to surface most-skipped songs the user may remove manually. |
| Count scope | **Global per song** (every play anywhere counts). |
| Unsupported contexts | **Refuse with a clear message.** |

## 1. What changed at Spotify (why v1 is broken)

| Area | v1 behaviour | Status now | Action |
|---|---|---|---|
| Audio features | `audio_features()` on every new track | Deprecated 27 Nov 2024, no replacement | Remove call and 11 columns |
| Redirect URI | `http://0.0.0.0:8083` | Must be HTTPS, or `http://127.0.0.1` for loopback | `https://<your-domain>/auth/callback` |
| Refresh token | Assumed permanent | Expires 6 months after authorization; token endpoint returns `invalid_grant` | Detect, surface in UI, re-login flow |
| Dev mode | — | Owner needs Premium; 5 users per app | Fine for single user |
| `GET /me` | `display_name` used as user key | `country`, `email`, `product`, `followers`, `explicit_content` removed | No users table; don't rely on removed fields |
| Track object | — | `popularity`, `available_markets`, `linked_from` removed | Don't store them |
| Playlists | not used | `/playlists/{id}/tracks` → `/items`; fields `tracks`→`items`, `track`→`item`; items only for playlists you own or collaborate on | Use new paths and field names |
| Batch fetch | not used | `GET /tracks?ids=` etc. removed | One request per item, cache in DB |
| Player endpoints | `current_playback`, `queue`, `recently_played` | Not in the Feb 2026 removal list | Keep, re-verify in Stage 1 |
| Quota | — | Dev-mode quota counted per account; 429 can carry `QUOTA_EXCEEDED` | Back-off, adaptive polling |

Code-level problems in v1 found during review (fix in Stage 1): `exit()` on any exception; playtime estimated from wall-clock ticks instead of `progress_ms`; `result["smart_shuffle"]` and `result["context"]["type"]` accessed without null checks; `item` can be `None` (ads, podcasts); secrets printed by `authenticator.py`; interactive `docker run` needed to authenticate.

## 2. Target architecture

```
spotiplot/
  backend/            FastAPI app (one process)
    spotify/          httpx client, OAuth, token store, retry/back-off
    monitor/          polling loop -> play/skip events
    shuffle/          fair-shuffle engine (Stage 3)
    api/              REST endpoints for the frontend
    db/               SQLite schema + migrations
  frontend/           React + Vite + TypeScript, built to static files
  docker-compose.yaml one service, one volume (./data: sqlite file + tokens)
  .env.example        SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET, PUBLIC_URL
```

The backend serves the built frontend, so the reverse proxy points at a single port.

---

## Stage 1 — Correct the Spotify integration (collector works again)

**Goal:** a headless-capable service that authenticates through the browser, records plays and skips reliably into SQLite, and survives errors and token expiry.

### Tasks

1. **Spotify dashboard housekeeping**
   - Confirm the old app still exists and the owner account has Premium.
   - Replace the redirect URI with `https://<your-domain>/auth/callback`.
2. **Repo restructure**: create `backend/`, move logic out of `app/monitor.py`, delete `authenticator.py`, MySQL init scripts, Adminer, Metabase docs. Tag the old state as `v1` first.
3. **OAuth (Authorization Code flow, server side)**
   - `GET /auth/login` → redirect to Spotify; `GET /auth/callback` → exchange code, store tokens and `authorized_at` in the data volume.
   - Request all scopes needed by all three stages now, to avoid a second consent: `user-read-playback-state`, `user-read-currently-playing`, `user-read-recently-played`, `user-modify-playback-state`, `playlist-read-private`, `playlist-read-collaborative`, `user-library-read`.
   - On `invalid_grant`: discard tokens, set state `needs_login`, keep the service running.
   - Expose `GET /api/status` with auth state and days until the 6-month expiry.
4. **Thin client (`httpx`)**: only the endpoints used. Central handling for 401 (refresh once), 429 (`Retry-After`, `QUOTA_EXCEEDED`), 5xx (exponential back-off). No `exit()` anywhere.
   - Stage 1 endpoints: `GET /me`, `GET /me/player`, `GET /me/player/recently-played`.
5. **SQLite schema (v2)**
   - `tracks(uri PK, title, artists, album, duration_ms, first_seen_at)`
   - `plays(id, track_uri, started_at, played_ms, outcome, context_uri, context_type, shuffle_state, source, session_id)` with `outcome ∈ {play, skip}` and `source ∈ {organic, fair_shuffle}`
   - `settings(key, value)`; WAL mode; a migrations folder from day one.
6. **Monitor rewrite**
   - Use `progress_ms` and `is_playing` from `GET /me/player` to accumulate listened time.
   - On track change: `played_ms > 50% of duration_ms` → `play`, otherwise → `skip`. A pause or stop is neither until the track changes.
   - Handle `item == None`, non-track items, missing `context`, missing `smart_shuffle`.
   - Adaptive polling: ~3 s while playing, slower when idle.
   - On startup, reconcile with `recently-played` to catch plays missed during downtime (max 50, no skip information).
7. **Tests**: unit tests for the play/skip state machine using recorded `GET /me/player` fixtures; client tests for 401/429/`invalid_grant`.
8. **Packaging**: one Dockerfile, one compose service, `.env.example`, README rewritten.

### Acceptance criteria

- `docker compose up` + one browser login is the whole setup.
- Listening for a day yields correct play and skip rows (spot-check 20 tracks).
- Killing the network or revoking the token does not crash the process; status shows `needs_login`.
- No reference to spotipy, MySQL, Metabase, audio features.

---

## Stage 2 — New visualization layer (React + FastAPI)

**Goal:** replace Metabase with a git-versioned, phone-friendly web app that also hosts the Stage 3 controls.

### Tasks

1. **API endpoints** (read-only, SQL lives in the backend, versioned in git)
   - `/api/stats/overview` — totals, listening time, distinct tracks, running since.
   - `/api/stats/top?by=track|artist|album&from=&to=`
   - `/api/stats/timeline?bucket=day|week` and `/api/stats/heatmap` (weekday × hour).
   - `/api/stats/skips` — skip count, skip rate, last skipped, per track.
   - `/api/contexts` and `/api/contexts/{uri}/coverage` — never played, least played, play-count distribution.
2. **Context sync** (needed by Playlist coverage, reused by Stage 3)
   - Tables `contexts(uri, type, name, snapshot_id, synced_at)` and `context_tracks(context_uri, track_uri, position)`.
   - Sources: `GET /me/playlists`, `GET /playlists/{id}/items` (owned/collaborative only), `GET /me/tracks` (Liked Songs), `GET /albums/{id}`.
   - Re-sync when `snapshot_id` changes; paginate politely.
3. **Frontend**
   - React + Vite + TypeScript, mobile-first layout, date-range filter shared across views.
   - Pages: Overview · Over time · Playlists (coverage) · Skipped · Settings/Status (login button, token expiry countdown).
   - "Most skipped" rows link to the track in Spotify so you can remove it yourself; spotiplot does not modify playlists.
4. **Delivery**: multi-stage Docker build (frontend build → served by FastAPI). CI on GitHub Actions: lint, tests, build.
5. **Docs**: README with screenshots and a 5-step self-hosting guide (create Spotify app, set redirect URI, fill `.env`, `docker compose up`, log in).

### Acceptance criteria

- All four views render correctly on a phone and on desktop from real data.
- A new chart is added by one SQL query + one endpoint + one component, all in git.
- A fresh clone reaches a working dashboard using the README only.

---

## Stage 3 — Fair shuffle (bias-free, least-played-first)

**Goal:** from the UI, start a session on the current context; spotiplot feeds the Spotify queue with songs weighted toward those played least, honoring your queue and your chosen starting song.

### 3.0 Spike first (1–2 evenings, before any design is locked)

The Web API can only **append** to the queue; it cannot remove or reorder items, and `GET /me/player/queue` does not label which entries you added manually. Verify on your own account:

1. What `context` looks like for Liked Songs, albums, own playlists, others' playlists, artist pages, radio.
2. Whether a track appended via `POST /me/player/queue` plays before the context's own next track, with Spotify shuffle on and off.
3. What `GET /me/player/queue` returns when you add songs by hand in the app, and whether they can be told apart from spotiplot's picks and context tracks.
4. Timing: how late a track can be appended and still play next without a gap.

Outcome: confirm or adjust the just-in-time design below. If (3) fails, the fallback is "user-queued songs play right after spotiplot's single pending pick".

### 3.1 Engine

- **Session start**: `POST /api/shuffle/start` reads the current playback. The currently playing song is the starting point (pick any song in Spotify, even your most played, then press Start). Context is resolved to a pool from `context_tracks`.
- **Unsupported context** (not an album, Liked Songs, or an owned/collaborative playlist): refuse with a message saying why.
- **Weighting** (bias slider `b` from 0 to 1, stored in `settings`, changeable mid-session):
  - `weight = skip_factor / (1 + global_play_count) ^ (k · b)`
  - `b = 0` → uniform random; `b = 1` → strict least-played with random tie-break.
  - `skip_factor` shrinks with recent skips and recovers over time.
  - No repeats within a session until the pool is exhausted.
  - `k`, the skip penalty size and its recovery period are tunables; propose defaults, then tune on real listening.
- **Queue feeding (just-in-time, one track ahead)**: near the end of the current track, if no spotiplot pick is pending and you have not queued something yourself, append one pick. Keeping only one pick pending is what lets your own queued songs go first.
- **Accounting**: plays made in a session are stored with `source = fair_shuffle` and `session_id`; counts stay global per song as decided.
- **Session end**: explicit Stop, context change, or playback idle for a configurable time.
- Tables: `shuffle_sessions(id, context_uri, start_track_uri, bias, started_at, ended_at)`, `shuffle_picks(session_id, track_uri, enqueued_at, outcome)`.

### 3.2 UI

- Shuffle page: current context, Start/Stop, bias slider, next pick preview, session history.
- Pool view: play-count distribution of the context, "never played" count, most-skipped in this context.

### 3.3 Tests

- Property tests on the sampler: `b = 0` is uniform, `b = 1` never picks a track while a less-played one remains, skip penalty lowers pick probability.
- Simulation: 1,000 picks over a synthetic playlist; assert play-count spread narrows as `b` rises.
- Integration test of the feeder against recorded player/queue fixtures from the spike.

### Acceptance criteria

- Starting on a song of an owned playlist continues with picks matching the slider.
- A song you queue by hand plays before spotiplot's next pick (or per the documented fallback).
- After a few weeks, the Playlist coverage view shows the "never played" count for that playlist falling toward zero.
- Unsupported contexts produce a clear refusal, not a silent failure.

---

## Open decisions (not asked yet — please confirm before the stage starts)

| # | Stage | Question | My suggestion |
|---|---|---|---|
| 1 | 2 | Charting library | Reuse whatever your two existing React apps use; otherwise Recharts or ECharts |
| 2 | 2 | Protect the UI (it will control playback)? | Auth at the reverse proxy, or LAN/VPN only |
| 3 | 2 | Publish a prebuilt image (GHCR, amd64 + arm64) for self-hosters? | Yes, cheap win for "easy to share" |
| 4 | 3 | Default bias value and skip-penalty recovery period | Decide after the spike with real data |
| 5 | 3 | Cold start: all counts are zero after the fresh start, so early sessions behave like plain random | Accept, or reconsider importing Spotify's streaming-history export |

## Sources

- [February 2026 Web API Dev Mode Changes — Migration Guide](https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide)
- [Web API Changelog — February 2026](https://developer.spotify.com/documentation/web-api/references/changes/february-2026)
- [Introducing refresh token expiration (Spotify, 18 Jun 2026)](https://developer.spotify.com/blog/2026-06-18-refresh-token-expiration)
- [TechCrunch: Spotify changes developer mode API (6 Feb 2026)](https://techcrunch.com/2026/02/06/spotify-changes-developer-mode-api-to-require-premium-accounts-limits-test-users/)
- [Tekore auth guide — redirect URI requirements](https://tekore.readthedocs.io/en/latest/auth_guide.html)
- [Spotify API changes 2026 tracker (Vorp Labs)](https://vorplabs.com/agent-tools/spotify-api-changes)
