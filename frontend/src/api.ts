// Types mirror the JSON of backend/spotiplot/api/*.py and db/stats.py.

export interface ArtistRef {
  name: string;
  uri: string | null;
}

export interface Echo {
  from: string | null;
  to: string | null;
  tz: string;
}

export interface Overview extends Echo {
  plays: number;
  skips: number;
  skip_rate: number | null;
  listening_ms: number;
  tracks: number;
  artists: number;
  albums: number;
  first_play_at: string | null;
  last_play_at: string | null;
  tracking_since: string | null;
}

export type TopBy = "track" | "artist" | "album";

export interface TopItem {
  uri: string | null;
  name: string;
  artists?: ArtistRef[];
  album?: string;
  plays: number;
  skips: number;
  listening_ms: number;
}

export interface Top extends Echo {
  by: TopBy;
  items: TopItem[];
}

export type Bucket = "day" | "week";

export interface Counts {
  plays: number;
  skips: number;
  listening_ms: number;
}

export interface Timeline extends Echo {
  bucket: Bucket;
  points: (Counts & { bucket: string })[];
}

export interface Heatmap extends Echo {
  /** listening_ms = music_ms + podcast_ms. */
  cells: (Counts & { weekday: number; hour: number; music_ms: number; podcast_ms: number })[];
}

export interface Podcast {
  uri: string;
  name: string;
  publisher: string;
  listening_ms: number;
  /** Distinct episodes heard in the period. */
  episodes: number;
  last_listened_at: string;
}

export interface Podcasts extends Echo {
  items: Podcast[];
}

export interface SkippedTrack {
  uri: string;
  name: string;
  artists: ArtistRef[];
  album: string;
  duration_ms: number;
  skips: number;
  plays: number;
  skip_rate: number | null;
  last_skipped_at: string | null;
  avg_skip_at_ms: number | null;
}

export interface Skips extends Echo {
  items: SkippedTrack[];
}

export type ContextType = "playlist" | "album" | "collection";

/** complete = false: someone else's playlist. Spotify doesn't share its track list, so its
 * known songs are the ones heard in it, and `tracks` is Spotify's item count (null if unknown). */
interface ContextBase {
  uri: string;
  type: ContextType;
  name: string;
  synced_at: string;
  complete: boolean;
  owner_name: string | null;
  track_total: number | null;
  known_tracks: number;
  tracks: number | null;
  played: number;
  never_played: number | null;
  coverage: number | null;
}

export interface ContextSummary extends ContextBase {
  /** All-time plays of its songs, wherever they were played. */
  plays: number;
  /** Plays made from this context itself. */
  context_plays: number;
  last_listened_at: string | null;
}

export interface CoverageTrack {
  uri: string;
  name: string;
  artists: ArtistRef[];
  album: string;
  duration_ms: number;
  plays: number;
  skips: number;
  last_played_at: string | null;
}

export interface Coverage extends ContextBase {
  distribution: { plays: number; tracks: number }[];
  least_played: CoverageTrack[];
  /** Every known song, most played first. */
  songs: CoverageTrack[];
}

/** GET /api/shuffle/preview: the next picks fair shuffle would make (step 1: preview only). */
export interface ShufflePreview {
  context: { uri: string; type: ContextType; name: string; complete: boolean };
  /** Pass it back to see the same order again; omit it to reshuffle. */
  seed: number;
  pool_size: number;
  never_played: number;
  min_plays: number;
  items: {
    position: number;
    uri: string;
    name: string;
    artists: ArtistRef[];
    album: string;
    /** All-time plays, from anywhere. */
    plays: number;
    /** Probability of this song being the very first pick. */
    chance: number;
  }[];
}

export interface ShuffleTrack {
  uri: string;
  name: string;
  artists: ArtistRef[];
  album: string;
  /** All-time plays, from anywhere. */
  plays: number;
}

/** GET /api/shuffle/state: what fair shuffle is doing now. */
export interface ShuffleState {
  /** on: feeding Spotify's queue; off: Spotify's regular shuffle is off (or Smart Shuffle);
   * unsupported: shuffle is on, but in a context with no known songs; disabled: by setting. */
  state: "on" | "off" | "unsupported" | "disabled";
  reason: string | null;
  /** Last problem talking to Spotify's queue (e.g. no Premium, no active device). */
  error: string | null;
  context: { uri: string; name: string | null; type?: ContextType; complete?: boolean } | null;
  session_id: number | null;
  started_at: string | null;
  now_playing: (ShuffleTrack & { is_pick: boolean }) | null;
  /** The one pick waiting in Spotify's queue. */
  pending: ShuffleTrack | null;
  /** What comes after it; redrawn on every reshuffle. */
  upcoming: ShuffleTrack[];
}

export interface Status {
  configured: boolean;
  redirect_uri: string | null;
  auth:
    | { state: "not_configured" | "needs_login" }
    | {
        state: "ok";
        user: string | null;
        authorized_at: string;
        refresh_token_expires_at: string;
        days_until_expiry: number;
      };
  monitor: {
    state: string;
    last_error: string | null;
    last_poll_at: string | null;
    next_poll_at: string | null;
    now_playing: null | {
      uri: string;
      title: string;
      artists: string;
      album: string;
      duration_ms: number;
      played_ms: number;
      is_playing: boolean;
      context_uri: string | null;
      kind: "track" | "episode";
    };
  };
  library: {
    state: string;
    last_error: string | null;
    last_sync_at: string | null;
    next_sync_at: string | null;
    last_result: Record<string, number> | null;
  };
  stats: { plays: number; skips: number; tracks: number };
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export type Params = Record<string, string | number | null | undefined>;

export function apiUrl(path: string, params: Params = {}): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== null && v !== undefined && v !== "") q.set(k, String(v));
  }
  const qs = q.toString();
  return qs ? `${path}?${qs}` : path;
}

export async function apiFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, { headers: { Accept: "application/json" }, ...init });
  if (!resp.ok) {
    let message = `${resp.status} ${resp.statusText}`;
    try {
      const body = await resp.json();
      if (typeof body?.detail === "string") message = body.detail;
    } catch {
      /* not JSON */
    }
    throw new ApiError(resp.status, message);
  }
  return (await resp.json()) as T;
}
