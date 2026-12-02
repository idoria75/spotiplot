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
  cells: (Counts & { weekday: number; hour: number })[];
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

export interface ContextSummary {
  uri: string;
  type: ContextType;
  name: string;
  synced_at: string;
  tracks: number;
  played: number;
  never_played: number;
  plays: number;
  coverage: number | null;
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

export interface Coverage {
  uri: string;
  type: ContextType;
  name: string;
  synced_at: string;
  tracks: number;
  played: number;
  never_played: number;
  coverage: number | null;
  distribution: { plays: number; tracks: number }[];
  least_played: CoverageTrack[];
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
