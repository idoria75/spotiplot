import { createContext, useContext, useMemo, useState, type ReactNode } from "react";

/** The date filter shared by every stats page: presets, or a custom from/to (local days). */
export type Preset = "7d" | "30d" | "90d" | "365d" | "all" | "custom";

/** `short` labels are for phones, where all six options sit on one line. */
export const PRESETS: { id: Exclude<Preset, "custom">; label: string; short: string; days: number | null }[] = [
  { id: "7d", label: "7 days", short: "7D", days: 7 },
  { id: "30d", label: "30 days", short: "30D", days: 30 },
  { id: "90d", label: "90 days", short: "90D", days: 90 },
  { id: "365d", label: "12 months", short: "1Y", days: 365 },
  { id: "all", label: "All time", short: "All", days: null },
];

export interface DateRange {
  preset: Preset;
  from: string | null; // YYYY-MM-DD, inclusive
  to: string | null;
}

export const TZ = Intl.DateTimeFormat().resolvedOptions().timeZone;

export function isoDay(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

export function presetRange(preset: Exclude<Preset, "custom">): DateRange {
  const days = PRESETS.find((p) => p.id === preset)?.days ?? null;
  if (days === null) return { preset, from: null, to: null };
  const to = new Date();
  const from = new Date(to.getFullYear(), to.getMonth(), to.getDate() - (days - 1));
  return { preset, from: isoDay(from), to: isoDay(to) };
}

/** Span in days, or null for an open range. */
export function rangeDays(r: DateRange): number | null {
  if (!r.from || !r.to) return null;
  return Math.round((Date.parse(r.to) - Date.parse(r.from)) / 86_400_000) + 1;
}

interface RangeCtx {
  range: DateRange;
  setRange: (r: DateRange) => void;
  /** Query parameters every /api/stats call takes. */
  params: { from: string | null; to: string | null; tz: string };
}

const Ctx = createContext<RangeCtx | null>(null);
const STORAGE_KEY = "spotiplot.range";

function initialRange(): DateRange {
  const saved = localStorage.getItem(STORAGE_KEY);
  if (saved && saved !== "custom" && PRESETS.some((p) => p.id === saved)) {
    return presetRange(saved as Exclude<Preset, "custom">);
  }
  return presetRange("30d");
}

export function RangeProvider({ children }: { children: ReactNode }) {
  const [range, setRangeState] = useState<DateRange>(initialRange);
  const value = useMemo<RangeCtx>(
    () => ({
      range,
      setRange: (r) => {
        setRangeState(r);
        if (r.preset !== "custom") localStorage.setItem(STORAGE_KEY, r.preset);
      },
      params: { from: range.from, to: range.to, tz: TZ },
    }),
    [range],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useRange(): RangeCtx {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useRange outside RangeProvider");
  return ctx;
}
