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

## Stage 3 — Fair shuffle (least-played-first, driven by Spotify's shuffle switch)

### Context

Spotify's shuffle feels like the same order every time, just starting from a different point, and it
keeps favouring the same songs. Fair shuffle replaces it with picks that strongly favour your
least-played songs. Each time you switch Spotify's shuffle on, the order is recomputed from scratch.
Spotify's regular shuffle switch is the control: on means fair shuffle is on, off means it is off.

It's built in two steps. **Step 1** checks the algorithm without touching Spotify: a Shuffle page
proposes the next 10 songs for the playlist playing now. **Step 2** connects it to Spotify's queue.

This replaces the earlier Start/Stop session design (bias slider, explicit sessions). The bias slider and
the skip penalty are postponed; tuning comes later.

#### Decisions (owner, 2026-12-08)

| Topic | Decision |
|---|---|
| What is sent to Spotify | **Only the next pick**; the other 9 are a preview inside spotiplot and can be recomputed freely |
| When it is sent | **As soon as the current song starts**, so an early skip still lands on a fair pick |
| Which mode switches it on | **Regular shuffle only**. Smart Shuffle and shuffle off mean fair shuffle is off |
| Count used for weighting and shown | **Global plays** (`outcome = 'play'`, from anywhere, all time). Skips are ignored for now |
| Weighting | **Strong, based on the gap to the least-played song**: `weight = 1 / (1 + plays − min)²`. 1001 vs 1003 plays behaves like 1 vs 3 |
| Repeats | **None until every song in the pool has come up**; then a new round starts |
| Others' playlists | **Use the songs already heard from them** (partial pool) |
| Your own queued songs | **Queue freely; spotiplot doesn't interfere.** It remembers the last song it added and, each time a song starts, looks for it in Spotify's queue: still there, nothing is added; gone, the next pick is added. Your songs play after at most one pick (2026-12-08: replaces the narrower "pending pick of this session" check, which double-queued after a pause, a toggle or a restart) |
| Tapping a song yourself | **The shuffle keeps going.** That song counts as used for this round and leaves the upcoming list. Only switching shuffle off and on again reshuffles |
| Step 1 view | **A new Shuffle page for the playlist, Liked Songs or album playing now** (no picker; revised 2026-12-08) |

---

### 3.1 Step 1: the algorithm and the preview page (nothing is sent to Spotify)

#### Engine: `backend/spotiplot/shuffle/engine.py` (new, pure, no I/O)

- `Candidate(uri, plays)` and `ShuffleRound(pool, rng)`:
  - `weights(remaining)`: `min` is the fewest plays among the songs **still available in this round**,
    and `w = 1 / (1 + plays − min) ** EXPONENT`, with `EXPONENT = 2` as a module constant (tunable later).
  - `peek(n)` / `take()`: songs are drawn **one at a time**, each with probability `w / Σw` over the
    songs not yet drawn this round, and only as far ahead as needed, so what's shown next is what
    comes next. When a round runs out, a new one starts with every song (never repeating the last
    song back to back).
  - `mark_used(uri)`: removes a song from this round (used for the current song and for songs you tap yourself).
  - `chances(candidates)`: `w / Σw`, the chance of being the first pick, shown on the page so the bias can be checked.
- The RNG is `random.Random(seed)`. The seed is random for each shuffle, so every reshuffle gives a new
  order, and tests pass a fixed seed to get repeatable results.

#### Pool query: `backend/spotiplot/db/shuffle.py` (new)

- `pool(conn, context_uri) -> list[Candidate]` reuses the `_TRACK_COUNTS` and `_MEMBERS` CTEs from
  `db/stats.py`, the same ones that drive `coverage()`. Those CTEs already return the full song list
  for complete contexts and only the heard songs for observed playlists. Global counts, no date range.
- The function returns an empty list when the context is unknown.

#### API: `backend/spotiplot/api/shuffle.py` (new, registered in `main.py`)

- `GET /api/shuffle/preview?context=<uri>&seed=<int?>` returns
  `{context: {uri, name, type, complete}, seed, pool_size, never_played, min_plays, items: [{position, uri, name, artists, album, plays, chance}]}`.
  Without a `seed` it picks a random one, and the Reshuffle button simply calls the endpoint again.
- If the pool is empty, it returns 404 with a reason.

#### UI: `frontend/src/pages/Shuffle.tsx` (new) + nav entry in `App.tsx` + `api.ts` types

```
 Fair shuffle · DEM BEATS                                        [ ⟳ Reshuffle ]
 The next 10 songs … from the playlist playing now …
 Pool 379 songs · 340 never played · least played: 0 plays
 ┌────┬──────────────────────────────┬──────────────────┬───────┬────────┐
 │ #  │ Song                         │ Artist           │ Plays │ Chance │
 ├────┼──────────────────────────────┼──────────────────┼───────┼────────┤
 │ 1  │ Calling (Lose My Mind)       │ Sebastian Ingr…  │   0   │ 0.29 % │
 │ 2  │ …                            │ …                │   0   │        │
 │ …  │                              │                  │       │        │
 │ 10 │ Lioness                      │ Swedish House M… │   3   │        │
 └────┴──────────────────────────────┴──────────────────┴───────┴────────┘
 Plays in this pool:  0 ████████████ 340 · 1 ██ 30 · 2 ▌ 6 · 3+ ▏ 3
```

- The context is whatever is playing now (from `/api/status`, polled every 15 s); there is no picker.
  Nothing playing, a podcast, a song outside any playlist, or a context spotiplot doesn't know yet
  each get a short explanation instead of the table.
- Only the first row's chance is exact, because the later rows depend on what was picked before them.
  The column shows the first-pick chance per song for checking the bias.
- The play-count spread reuses the `distribution` that `GET /api/contexts/{uri}/coverage` already returns.
- Follows the existing page patterns (`useApi`, card and table styles from `styles.css`).

#### Step 1 tests: `backend/tests/test_shuffle_engine.py`, `test_shuffle_api.py`

- No repeats until the pool is used up; the next round contains every song again.
- Gap invariance: with the same seed, a pool with plays {1, 3} gives the same order as {1001, 1003} and {0, 2}.
- Strong bias, statistically: over 10,000 seeded first picks, a 0-play song is about 9× as likely as a 2-play song (within tolerance).
- `mark_used` removes a song from the upcoming list; the same seed gives the same order; a new seed gives a different one.
- Pool for an observed playlist = the heard songs; an unknown context gives an empty pool and a 404.

**Done when:** you open the Shuffle page on a few playlists, reshuffle a few times, and agree the
order looks fresh and clearly favours songs with fewer plays.

---

### 3.2 Step 2: connecting to Spotify's queue

#### 3.2.0 Short spike on your account (with `SPOTIPLOT_RECORD_DIR` on)

Check these before writing the feeder, because they decide details below:

1. With shuffle **on**, does a song added with `POST /me/player/queue` play before the playlist's own next song?
2. What `GET /me/player/queue` returns, and whether a pending pick can be found in it by URI.
3. While a queued song plays, is `context.uri` still the playlist? This affects how a pick is recognised and which context its play is recorded under.
4. How soon a shuffle off/on toggle shows up in `shuffle_state` / `smart_shuffle`.

If (1) fails with shuffle on, stop and rethink before going further.

#### Backend

- `spotify/client.py`: add `queue()` (`GET /me/player/queue`) and `add_to_queue(uri)`
  (`POST /me/player/queue?uri=`). The OAuth scope `user-modify-playback-state` is already requested,
  so no new login is needed.
- Migration `005_fair_shuffle.sql`:
  - `shuffle_sessions(id, context_uri, seed, started_at, ended_at, end_reason)`
  - `shuffle_picks(id, session_id, track_uri, queued_at, outcome play|skip|stale|NULL)`
  - `plays.source` and `plays.session_id` already exist (migration 001).
- `shuffle/feeder.py` (new): `FairShuffleFeeder`, a state machine fed each `PlayerSnapshot`, with I/O
  kept in the service like `tracker.py` and `episodes.py`:
  - **Active** when `shuffle_state == "shuffle"` (not `smart`) and the context has a non-empty pool.
  - **New shuffle** (new random seed, new `ShuffleRound`) when shuffle turns off→on, the context
    changes while shuffle is on, or spotiplot starts with shuffle already on. The current song is
    marked used, 10 picks are computed, and pick #1 is queued immediately.
  - **Song change while active**:
    - The pending pick started: it is recorded as played (`source = 'fair_shuffle'`, `session_id`) and the next pick is queued.
    - Another song from the pool started (you tapped it): it is marked used and removed from the upcoming list. No new pick is queued if one is still pending.
    - A song from outside the pool started (one you queued yourself): nothing is queued until a pick is no longer pending.
  - **Ends** when shuffle turns off or to smart, the context changes, or there has been no playback for 30 minutes.
    The pending pick can't be removed from Spotify, so it is marked `stale` and plays once.
  - The rule "never send a second pick while one is waiting" is checked on every song start by looking for the last song spotiplot added in `GET /me/player/queue` (the listing mixes your songs with the playlist's upcoming ones, so "queue empty" can't be detected). The last added song outlives sessions and restarts.
- `monitor/service.py`: call the feeder after `tracker.observe()` in `tick()`. Pass the feeder's
  pending-pick URI and session to `repo.record_play` (`source`, `session_id`). Errors such as 429,
  403 (not Premium) or 404 (no device) are logged on the status page and never stop the monitor.
- `GET /api/shuffle/state` returns
  `{state: on|off|unsupported|error, reason, context, session_id, now_playing, pending: {track, plays}, upcoming: [9 × {track, plays}]}`.

#### UI: the Shuffle page gets a live mode at the top, and the step 1 preview stays below it

```
 Fair shuffle  ● ON · DEM BEATS            (turn Spotify's shuffle off to stop)
 Now playing   Lioness — Swedish House Mafia                         3 plays
 Up next  ▶   Calling (Lose My Mind) — Sebastian Ingrosso    0 plays  queued in Spotify
          2   Ultra Love — KSHMR, Jason Ross                 1 play
          …   (positions 2–10 are a preview and are recomputed on each reshuffle)
```

- Off: "Fair shuffle is off: turn on Spotify's shuffle (not Smart Shuffle) in a playlist to start."
- Unsupported: the reason, e.g. "No songs known for this playlist yet".
- It refreshes with the same polling `useApi` that the now-playing area uses.

#### Step 2 tests: `test_feeder.py` (pure) + `test_monitor.py` style with the fake client

- off→on creates a session and queues exactly one pick; on→off ends it, marks the pending pick stale, and queues nothing more.
- Toggling again gives a new seed and a different order (`seed` differs, upcoming lists differ).
- Smart Shuffle never activates it; a context change starts a new session.
- When the pending pick plays, it is recorded as `fair_shuffle` with `session_id`, and exactly one new pick is queued.
- A song you tap is removed from the upcoming list, and there are no duplicate picks while one is pending.
- A hand-queued song doesn't trigger a second pick.
- The recorded spike responses become fixtures for the queue and player parsing.

**Done when:** on your account, toggling shuffle on in a playlist plays the shown pick next; each
reshuffle shows a new order; turning shuffle off goes back to Spotify after at most one stray pick;
and a song you queue by hand plays after at most one pick.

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
