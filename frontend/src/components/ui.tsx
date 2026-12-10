import type { ReactNode } from "react";
import { ApiError } from "../api";
import { spotifyUrl } from "../format";
import { PRESETS, presetRange, rangeDays, useRange } from "../range";

export function Card({ title, subtitle, actions, className, children }: {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section className={className ? `card ${className}` : "card"}>
      {(title || actions) && (
        <header className="card-head">
          <div>
            {title && <h2>{title}</h2>}
            {subtitle && <p className="muted small">{subtitle}</p>}
          </div>
          {actions && <div className="card-actions">{actions}</div>}
        </header>
      )}
      {children}
    </section>
  );
}

export function StatTile({ label, value, note }: { label: string; value: ReactNode; note?: ReactNode }) {
  return (
    <div className="tile">
      <div className="tile-label">{label}</div>
      <div className="tile-value">{value}</div>
      {note && <div className="tile-note muted small">{note}</div>}
    </div>
  );
}

/** A small segmented control (tabs within a card). */
export function Segmented<T extends string>({ value, options, onChange, label }: {
  value: T;
  /** `short`: shown instead of `label` on phones, so every option fits on one line. */
  options: { id: T; label: string; short?: string }[];
  onChange: (v: T) => void;
  label: string;
}) {
  return (
    <div className="segmented" role="radiogroup" aria-label={label}>
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          role="radio"
          aria-checked={o.id === value}
          className={o.id === value ? "on" : ""}
          aria-label={o.short ? o.label : undefined}
          onClick={() => onChange(o.id)}
        >
          {o.short ? (
            <>
              <span className="seg-long">{o.label}</span>
              <span className="seg-short">{o.short}</span>
            </>
          ) : (
            o.label
          )}
        </button>
      ))}
    </div>
  );
}

/** The one filter row: presets first, then a custom range. Scopes every chart below it. */
export function FilterBar() {
  const { range, setRange } = useRange();
  const days = rangeDays(range);
  return (
    <div className="filters" role="group" aria-label="Date range">
      <Segmented
        label="Date range preset"
        value={range.preset}
        options={[...PRESETS.map((p) => ({ id: p.id, label: p.label, short: p.short })), { id: "custom", label: "Custom" }]}
        onChange={(id) => {
          if (id === "custom") setRange({ ...range, preset: "custom" });
          else setRange(presetRange(id));
        }}
      />
      {range.preset === "custom" && (
        <div className="custom-range">
          <label>
            <span className="sr-only">From</span>
            <input
              type="date"
              value={range.from ?? ""}
              max={range.to ?? undefined}
              onChange={(e) => setRange({ ...range, from: e.target.value || null })}
            />
          </label>
          <span className="muted">to</span>
          <label>
            <span className="sr-only">To</span>
            <input
              type="date"
              value={range.to ?? ""}
              min={range.from ?? undefined}
              onChange={(e) => setRange({ ...range, to: e.target.value || null })}
            />
          </label>
        </div>
      )}
      {days !== null && range.preset === "custom" && <span className="muted small">{days} days</span>}
    </div>
  );
}

/** Collapsible table under a chart, so no value is reachable only by hovering. */
export function TableView({ children, summary = "Show as table" }: { children: ReactNode; summary?: string }) {
  return (
    <details className="table-view">
      <summary>{summary}</summary>
      <div className="table-scroll">{children}</div>
    </details>
  );
}

export function ErrorNote({ error }: { error: Error | undefined }) {
  if (!error) return null;
  const msg = error instanceof ApiError ? error.message : `Could not reach spotiplot (${error.message})`;
  return (
    <p className="notice error" role="alert">
      <span aria-hidden="true">⚠</span> {msg}
    </p>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="empty muted">{children}</p>;
}

export function SpotifyLink({ uri, children }: { uri: string | null | undefined; children: ReactNode }) {
  const url = spotifyUrl(uri);
  if (!url) return <>{children}</>;
  return (
    <a href={url} target="_blank" rel="noreferrer noopener">
      {children}
    </a>
  );
}

const VU_SEGMENTS = 20;

/** Segmented meter in the logo's style. The gap before segment 11 marks 50% (a play). */
export function VuMeter({ share }: { share: number }) {
  const lit = Math.round(share * VU_SEGMENTS);
  return (
    <div className="vu" aria-hidden="true">
      {Array.from({ length: VU_SEGMENTS }, (_, i) => {
        const tone = i < 12 ? "g" : i < 17 ? "y" : "r";
        const cls = ["vu-seg", tone, i < lit ? "on" : "", i === VU_SEGMENTS / 2 ? "threshold" : ""];
        return <span key={i} className={cls.join(" ")} />;
      })}
    </div>
  );
}

/** Bouncing equalizer bars in the logo's colours (green, then yellow, then red at the top):
 * marks the song playing now. Still while paused or when the system asks for reduced motion. */
export function Equalizer({ playing }: { playing: boolean }) {
  return (
    <span className={`eq ${playing ? "" : "paused"}`} aria-hidden="true">
      <span />
      <span />
      <span />
      <span />
    </span>
  );
}
