const int = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });
const compact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });

/** 1,284 below 10,000; 12.9K above. */
export function fmtCount(n: number): string {
  return Math.abs(n) < 10_000 ? int.format(n) : compact.format(n);
}

export function fmtPercent(rate: number | null | undefined, digits = 0): string {
  if (rate === null || rate === undefined) return "–";
  return `${(rate * 100).toFixed(digits)}%`;
}

/** Listening time, always in minutes (never hours or fractions): "45 s", "12 min 30 s",
 * and from an hour on, whole minutes: "1,800 min". Not for track lengths (see fmtClock). */
export function fmtDuration(ms: number): string {
  const total = Math.round(ms / 1000);
  const m = Math.floor(total / 60);
  const s = total % 60;
  if (m === 0) return `${s} s`;
  if (m >= 60) return `${int.format(Math.round(total / 60))} min`;
  return s === 0 ? `${m} min` : `${m} min ${s} s`;
}

/** Track position: "3:07". */
export function fmtClock(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "–";
  const s = Math.round(ms / 1000);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

const dateFmt = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
const dateTimeFmt = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

export function fmtDate(iso: string | null | undefined): string {
  return iso ? dateFmt.format(new Date(iso)) : "–";
}

export function fmtDateTime(iso: string | null | undefined): string {
  return iso ? dateTimeFmt.format(new Date(iso)) : "–";
}

/** A local calendar day ("2026-03-01") formatted without a time-zone shift. */
export function fmtDay(day: string, opts: Intl.DateTimeFormatOptions = { month: "short", day: "numeric" }): string {
  const [y, m, d] = day.split("-").map(Number);
  return new Intl.DateTimeFormat(undefined, opts).format(new Date(y, m - 1, d));
}

export function fmtRelative(iso: string | null | undefined): string {
  if (!iso) return "never";
  const seconds = (new Date(iso).getTime() - Date.now()) / 1000;
  const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  const abs = Math.abs(seconds);
  if (abs < 60) return rtf.format(Math.round(seconds), "second");
  if (abs < 3600) return rtf.format(Math.round(seconds / 60), "minute");
  if (abs < 86400) return rtf.format(Math.round(seconds / 3600), "hour");
  return rtf.format(Math.round(seconds / 86400), "day");
}

export function artistNames(artists: { name: string }[] | undefined): string {
  return (artists ?? []).map((a) => a.name).join(", ");
}

/** spotify:track:abc -> https://open.spotify.com/track/abc (null for local files etc.). */
export function spotifyUrl(uri: string | null | undefined): string | null {
  const m = uri?.match(/^spotify:(track|album|artist|playlist|show|episode):([A-Za-z0-9]+)$/);
  if (m) return `https://open.spotify.com/${m[1]}/${m[2]}`;
  if (uri && /^spotify:user:[^:]+:collection$/.test(uri)) return "https://open.spotify.com/collection/tracks";
  return null;
}
