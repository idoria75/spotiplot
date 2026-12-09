import { useEffect, useMemo, useState } from "react";
import {
  apiFetch,
  type ContextSummary,
  type ContextType,
  type Coverage,
  type CoverageTrack,
  type Skips,
  type Status,
} from "../api";
import { axisDefaults, Chart, useTokens, type EChartsOption } from "../components/Chart";
import { Card, Empty, ErrorNote, Segmented, SpotifyLink, StatTile, TableView } from "../components/ui";
import { artistNames, fmtCount, fmtDate, fmtDateTime, fmtPercent, fmtRelative } from "../format";
import { useApi, useNarrow, type ApiState } from "../hooks";

const TYPE_LABEL: Record<ContextType, string> = {
  playlist: "Playlist",
  collection: "Liked Songs",
  album: "Album",
};

type Filter = "lists" | "album";

type Dir = "asc" | "desc";
type Sort<K extends string> = { key: K; dir: Dir };

/** The next sort after clicking header `key`: flip it if active, else its first direction. */
function nextSort<K extends string>(s: Sort<K>, key: K, first: Record<K, Dir>): Sort<K> {
  return s.key === key ? { key, dir: s.dir === "asc" ? "desc" : "asc" } : { key, dir: first[key] };
}

type ListSort = "name" | "heard" | "plays" | "last";
const LIST_FIRST_DIR: Record<ListSort, Dir> = { name: "asc", heard: "desc", plays: "desc", last: "desc" };

const byName = (a: { name: string }, b: { name: string }) =>
  a.name.localeCompare(b.name, undefined, { sensitivity: "base" });

/** Compare two possibly missing values; missing ones go last whatever the direction. */
function nullsLast<T extends number | string>(a: T | null, b: T | null, sign: number): number {
  if (a === null || b === null) return a === b ? 0 : a === null ? 1 : -1;
  return a === b ? 0 : sign * (a < b ? -1 : 1);
}

function sortContexts(items: ContextSummary[], sort: Sort<ListSort>): ContextSummary[] {
  const sign = sort.dir === "asc" ? 1 : -1;
  const cmp = (a: ContextSummary, b: ContextSummary): number => {
    switch (sort.key) {
      case "name":
        return sign * byName(a, b);
      case "heard":
        return nullsLast(a.coverage, b.coverage, sign);
      case "plays":
        return sign * (a.context_plays - b.context_plays);
      case "last":
        return nullsLast(a.last_listened_at, b.last_listened_at, sign);
    }
  };
  return [...items].sort((a, b) => cmp(a, b) || byName(a, b));
}

/** Publishes the sticky top bar's height as --topbar-h, so sticky table headers sit below it. */
function useTopbarHeight() {
  useEffect(() => {
    const bar = document.querySelector<HTMLElement>(".topbar");
    if (!bar) return;
    const set = () => document.documentElement.style.setProperty("--topbar-h", `${bar.offsetHeight}px`);
    set();
    const ro = new ResizeObserver(set);
    ro.observe(bar);
    return () => ro.disconnect();
  }, []);
}

export function PlaylistsPage() {
  useTopbarHeight();
  const list = useApi<{ items: ContextSummary[] }>("/api/contexts");
  const status = useApi<Status>("/api/status", {}, 5_000);
  const [show, setShow] = useState<Filter>("lists");
  const [sort, setSort] = useState<Sort<ListSort>>({ key: "name", dir: "asc" });

  const nowPlaying = status.data?.monitor.now_playing ?? null;
  const items = useMemo(
    () =>
      sortContexts(
        (list.data?.items ?? []).filter((c) => (show === "album" ? c.type === "album" : c.type !== "album")),
        sort,
      ),
    [list.data, show, sort],
  );
  // The list being played is pinned above the others instead of sorted with them.
  const current = nowPlaying?.context_uri ? (items.find((c) => c.uri === nowPlaying.context_uri) ?? null) : null;
  const rest = current ? items.filter((c) => c !== current) : items;
  const onSort = (key: ListSort) => setSort((s) => nextSort(s, key, LIST_FIRST_DIR));
  const head = { sort, onSort };

  return (
    <>
      <SyncBar status={status} onSynced={list.reload} />
      <Card
        title="Playlist coverage"
        subtitle="How much of each list you have heard (plays from anywhere), and how often you play from the list itself."
      >
        <div className="centered-tabs">
          <Segmented
            label="Show"
            value={show}
            options={[
              { id: "lists", label: "Playlists" },
              { id: "album", label: "Albums" },
            ]}
            onChange={setShow}
          />
        </div>
        <ErrorNote error={list.error} />
        {list.data && items.length === 0 ? (
          <Empty>
            {show === "album"
              ? "No albums yet. Albums appear here after you play one as an album."
              : "Nothing synced yet. Your own and collaborative playlists, Liked Songs and any playlist you listen to appear after the first library sync."}
          </Empty>
        ) : (
          <table className="context-table">
            <colgroup>
              <col />
              <col className="col-heard" />
              <col className="col-plays" />
              <col className="col-last" />
            </colgroup>
            <thead>
              <tr>
                <th aria-sort={ariaSort(sort, "name")}>
                  <SortButton id="name" label="Name" {...head} />
                </th>
                <th className="num" aria-sort={ariaSort(sort, "heard")}>
                  <SortButton id="heard" label="Heard" {...head} />
                </th>
                <th className="num" aria-sort={ariaSort(sort, "plays")} title="Plays started from this list">
                  <SortButton id="plays" label="Plays" {...head} />
                </th>
                <th aria-sort={ariaSort(sort, "last")}>
                  <SortButton id="last" label="Last listened" {...head} />
                </th>
              </tr>
              {current && nowPlaying && (
                <ContextRow c={current} playing={{ title: nowPlaying.title, paused: !nowPlaying.is_playing }} />
              )}
            </thead>
            <tbody>
              {rest.map((c) => (
                <ContextRow key={c.uri} c={c} />
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

function ContextRow({ c, playing }: { c: ContextSummary; playing?: { title: string; paused: boolean } }) {
  return (
    <tr className={playing ? "playing-row" : undefined}>
      <td>
        {playing && (
          <div className="now-playing-badge small">
            <span aria-hidden="true">{playing.paused ? "❚❚" : "▶"}</span> {playing.paused ? "Paused" : "Now playing"}
            <span className="muted ellipsis"> · {playing.title}</span>
          </div>
        )}
        <a href={`#/playlists/${encodeURIComponent(c.uri)}`} className="ranked-name context-name">
          {c.name}
        </a>
        <div className="small muted">{contextLine(c)}</div>
        {c.tracks !== null && <CoverageBar played={c.played} total={c.tracks} />}
      </td>
      <td className="num">{fmtPercent(c.coverage)}</td>
      <td className="num">{fmtCount(c.context_plays)}</td>
      <td className="small" title={c.last_listened_at ? fmtDateTime(c.last_listened_at) : undefined}>
        {c.last_listened_at ? fmtRelative(c.last_listened_at) : <span className="muted">Never</span>}
      </td>
    </tr>
  );
}

/** One-line summary under a context's name. */
function contextLine(c: ContextSummary): string {
  if (c.complete) {
    return `${TYPE_LABEL[c.type]} · ${fmtCount(c.tracks ?? 0)} songs · ${fmtCount(c.never_played ?? 0)} never played`;
  }
  const by = c.owner_name ? `By ${c.owner_name}` : "Not yours";
  const size = c.tracks !== null ? `${fmtCount(c.played)} of ${fmtCount(c.tracks)} songs heard` : `${fmtCount(c.known_tracks)} songs heard here so far`;
  return `${by} · ${size}`;
}

/** Thin segmented bar: heard vs never heard. */
function CoverageBar({ played, total }: { played: number; total: number }) {
  played = Math.min(played, total);
  const share = total ? played / total : 0;
  return (
    <div className="seg-thin" role="img" aria-label={`${played} of ${total} songs heard`}>
      {played > 0 && <div className="seg-a" style={{ flexGrow: share }} />}
      {played < total && <div className="seg-b" style={{ flexGrow: 1 - share }} />}
    </div>
  );
}

function SyncBar({ status, onSynced }: { status: ApiState<Status>; onSynced: () => void }) {
  const lib = status.data?.library;
  const [requested, setRequested] = useState(false);
  const running = lib?.state === "running";

  async function syncNow() {
    setRequested(true);
    try {
      await apiFetch("/api/contexts/sync", { method: "POST" });
    } finally {
      // The sync runs in the background; refresh the list a little later.
      window.setTimeout(() => {
        setRequested(false);
        status.reload();
        onSynced();
      }, 4_000);
    }
  }

  return (
    <div className="filters">
      <button type="button" className="button" onClick={syncNow} disabled={requested || running}>
        {running || requested ? "Syncing…" : "Sync library now"}
      </button>
      <span className="muted small">
        {lib ? `Last synced ${fmtRelative(lib.last_sync_at)}` : ""}
        {lib?.last_error ? ` · ${lib.state}: ${lib.last_error}` : ""}
      </span>
    </div>
  );
}

export function PlaylistDetailPage({ uri }: { uri: string }) {
  const cov = useApi<Coverage>(`/api/contexts/${encodeURIComponent(uri)}/coverage`);
  const skips = useApi<Skips>("/api/stats/skips", { context: uri, limit: 10 });
  const c = cov.data;
  const [groupBy, setGroupBy] = useState<GroupBy>("1");
  const [range, setRange] = useState<PlayRange | null>(null);
  const songs = useMemo(
    () => (c && range ? c.songs.filter((r) => inRange(r.plays, range)) : (c?.songs ?? [])),
    [c, range],
  );

  return (
    <>
      <p>
        <a href="#/playlists">← All playlists</a>
      </p>
      <ErrorNote error={cov.error} />
      {c && (
        <>
          <h1 className="page-title">
            <SpotifyLink uri={c.uri}>{c.name}</SpotifyLink>
          </h1>
          <p className="muted small">
            {c.complete ? TYPE_LABEL[c.type] : c.owner_name ? `Playlist by ${c.owner_name}` : "Someone else's playlist"} · updated{" "}
            {fmtRelative(c.synced_at)}
          </p>
          {!c.complete && (
            <p className="notice">
              Spotify doesn't share the song list of playlists you don't own, so spotiplot only knows the songs you have
              played or skipped from this one. Copy it into a playlist of your own to see every song (and, later, to fair-shuffle
              it).
            </p>
          )}
          <div className="tiles">
            <StatTile
              label="Heard"
              value={fmtPercent(c.coverage)}
              note={c.tracks !== null ? `${fmtCount(c.played)} of ${fmtCount(c.tracks)} songs` : "Size unknown"}
            />
            <StatTile label="Never played" value={c.never_played !== null ? fmtCount(c.never_played) : "–"} />
            {!c.complete && <StatTile label="Songs heard from it" value={fmtCount(c.known_tracks)} />}
          </div>
          {c.complete && (
            <DistributionCard
              coverage={c}
              groupBy={groupBy}
              onGroupBy={(g) => {
                setGroupBy(g);
                setRange(null); // the old range no longer matches a bar
              }}
              selected={range}
              onSelect={setRange}
            />
          )}
          <SongsCard
            title={
              range
                ? `${rangeTitle(range)} (${fmtCount(songs.length)})`
                : c.complete
                  ? "Songs"
                  : "Songs heard from this playlist"
            }
            subtitle={
              c.complete
                ? "Play counts are all-time, from anywhere. Sort by plays, lowest first, to see what fair shuffle will favour."
                : "Play counts are all-time, from anywhere."
            }
            rows={songs}
          />
          <Card title="Most skipped in this list" subtitle="All time. Remove them in Spotify if you no longer want them.">
            <ErrorNote error={skips.error} />
            {skips.data && skips.data.items.length === 0 && <Empty>No skips recorded for songs in this list.</Empty>}
            <ul className="plain-list">
              {skips.data?.items.map((s) => (
                <li key={s.uri}>
                  <SpotifyLink uri={s.uri}>{s.name}</SpotifyLink>{" "}
                  <span className="muted small">
                    {artistNames(s.artists)} · {fmtCount(s.skips)} skips, {fmtCount(s.plays)} plays
                  </span>
                </li>
              ))}
            </ul>
          </Card>
        </>
      )}
    </>
  );
}

type GroupBy = "1" | "5" | "10" | "20";

/** Plays from lo to hi inclusive; hi null = lo or more. */
interface PlayRange {
  lo: number;
  hi: number | null;
}
interface Bucket extends PlayRange {
  label: string;
  tracks: number;
}

/** Bars after the "0" one; the last is open-ended ("46+"). */
const MAX_BARS = 10;

const inRange = (plays: number, r: PlayRange) => plays >= r.lo && (r.hi === null || plays <= r.hi);
const sameRange = (a: PlayRange | null, b: PlayRange) => a !== null && a.lo === b.lo && a.hi === b.hi;

function rangeLabel(r: PlayRange): string {
  if (r.hi === null) return `${r.lo}+`;
  return r.lo === r.hi ? String(r.lo) : `${r.lo}–${r.hi}`;
}

function rangeTitle(r: PlayRange): string {
  if (r.hi === 0) return "Never played songs";
  return `Songs played ${rangeLabel(r)} ${r.lo === 1 && r.hi === 1 ? "time" : "times"}`;
}

/** "0" (never played) always has its own bar, then groups of `size` plays. */
function makeBuckets(distribution: Coverage["distribution"], size: number): Bucket[] {
  const ranges: PlayRange[] = [{ lo: 0, hi: 0 }];
  for (let k = 0; k < MAX_BARS; k++) {
    const lo = 1 + k * size;
    ranges.push({ lo, hi: k === MAX_BARS - 1 ? null : lo + size - 1 });
  }
  const out = ranges.map((r) => ({ ...r, label: rangeLabel(r), tracks: 0 }));
  for (const d of distribution) {
    const b = out.find((r) => inRange(d.plays, r));
    if (b) b.tracks += d.tracks;
  }
  while (out.length > 2 && out[out.length - 1].tracks === 0) out.pop();
  return out;
}

/** Songs per play count. Clicking a bar filters the songs table below to that range. */
function DistributionCard({
  coverage,
  groupBy,
  onGroupBy,
  selected,
  onSelect,
}: {
  coverage: Coverage;
  groupBy: GroupBy;
  onGroupBy: (g: GroupBy) => void;
  selected: PlayRange | null;
  onSelect: (r: PlayRange | null) => void;
}) {
  const t = useTokens();
  const narrow = useNarrow();
  const buckets = useMemo(() => makeBuckets(coverage.distribution, Number(groupBy)), [coverage, groupBy]);

  function toggle(b: Bucket) {
    onSelect(sameRange(selected, b) ? null : { lo: b.lo, hi: b.hi });
  }

  const option = useMemo<EChartsOption>(() => {
    const d = axisDefaults(t);
    return {
      textStyle: d.textStyle,
      grid: { left: 8, right: 8, top: 16, bottom: 24, containLabel: true },
      tooltip: {
        ...d.tooltip,
        trigger: "item",
        formatter: (p: { dataIndex: number }) => {
          const b = buckets[p.dataIndex];
          const times = b.lo === 1 && b.hi === 1 ? "time" : "times";
          return `<b>${fmtCount(b.tracks)}</b> <span style="color:${t.textMuted}">songs played ${b.label} ${times}</span><br><span style="color:${t.textMuted}">Click to list them</span>`;
        },
      },
      xAxis: {
        type: "category",
        data: buckets.map((b) => b.label),
        name: "plays",
        nameLocation: "middle",
        nameGap: 26,
        nameTextStyle: { color: t.textMuted },
        ...d.category,
      },
      yAxis: { type: "value", minInterval: 1, ...d.value },
      series: [
        {
          type: "bar",
          barMaxWidth: 24,
          cursor: "pointer",
          itemStyle: { color: t.series[0], borderRadius: [4, 4, 0, 0] },
          emphasis: { itemStyle: { opacity: 0.85 } },
          // On a phone, numbers over many thin bars overlap: the tooltip and table view carry them.
          label: { show: !narrow || buckets.length <= 10, position: "top", color: t.textMuted, fontSize: 11, formatter: (p: { value: number }) => (p.value ? fmtCount(p.value) : "") },
          // With a selection, the other bars recede.
          data: buckets.map((b) => ({
            value: b.tracks,
            itemStyle: selected && !sameRange(selected, b) ? { opacity: 0.3 } : undefined,
          })),
        },
      ],
    };
  }, [buckets, selected, t, narrow]);

  return (
    <Card
      title="Songs by play count"
      subtitle="Click a bar to list its songs below. A fair spread moves this mass to the right over time."
      actions={
        <>
          <Segmented
            label="Group plays by"
            value={groupBy}
            options={[
              { id: "1", label: "Each" },
              { id: "5", label: "By 5" },
              { id: "10", label: "By 10" },
              { id: "20", label: "By 20" },
            ]}
            onChange={onGroupBy}
          />
          {selected && (
            <button type="button" className="button" onClick={() => onSelect(null)}>
              Clear selection
            </button>
          )}
        </>
      }
    >
      <Chart
        option={option}
        height={240}
        label="Columns: number of songs per play count. Use the table view to select a range."
        onClick={(i) => buckets[i] && toggle(buckets[i])}
      />
      <TableView>
        <table>
          <thead>
            <tr>
              <th>Plays</th>
              <th className="num">Songs</th>
            </tr>
          </thead>
          <tbody>
            {buckets.map((b) => (
              <tr key={b.label}>
                <td>
                  <button
                    type="button"
                    className={`sort-header${sameRange(selected, b) ? " on" : ""}`}
                    aria-pressed={sameRange(selected, b)}
                    onClick={() => toggle(b)}
                  >
                    {b.label}
                  </button>
                </td>
                <td className="num">{fmtCount(b.tracks)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableView>
    </Card>
  );
}

type SongSort = "plays" | "skips" | "last" | "name" | "artist";
type SortState = Sort<SongSort>;

/** The direction a column starts in: text A→Z, numbers and dates highest/latest first. */
const FIRST_DIR: Record<SongSort, Dir> = { plays: "desc", skips: "desc", last: "desc", name: "asc", artist: "asc" };
const PAGE = 100;

function compareSongs(a: CoverageTrack, b: CoverageTrack, key: SongSort): number {
  const text = (x: string, y: string) => x.localeCompare(y, undefined, { sensitivity: "base" });
  switch (key) {
    case "plays":
      return a.plays - b.plays;
    case "skips":
      return a.skips - b.skips;
    case "last": {
      // Never played sorts as the oldest.
      const x = a.last_played_at;
      const y = b.last_played_at;
      return x === y ? 0 : x === null ? -1 : y === null ? 1 : x < y ? -1 : 1;
    }
    case "name":
      return text(a.name, b.name);
    case "artist":
      return text(artistNames(a.artists), artistNames(b.artists));
  }
}

function SongsCard({
  title,
  subtitle,
  rows,
}: {
  title: string;
  subtitle: string;
  rows: CoverageTrack[];
}) {
  const [sort, setSort] = useState<SortState>({ key: "plays", dir: "desc" });
  const [showAll, setShowAll] = useState(false);

  const sorted = useMemo(() => {
    const sign = sort.dir === "asc" ? 1 : -1;
    return [...rows].sort((a, b) => sign * compareSongs(a, b, sort.key) || compareSongs(a, b, "name"));
  }, [rows, sort]);
  const shown = showAll ? sorted : sorted.slice(0, PAGE);

  /** Click a header: sort by it, or flip the direction if it is already the sort. */
  function onSort(key: SongSort) {
    setSort((s) => nextSort(s, key, FIRST_DIR));
  }

  return (
    <Card title={title} subtitle={subtitle}>
      <TrackTable rows={shown} sort={sort} onSort={onSort} />
      {sorted.length > PAGE && (
        <p>
          <button type="button" className="button" onClick={() => setShowAll(!showAll)}>
            {showAll ? `Show the first ${PAGE}` : `Show all ${fmtCount(sorted.length)} songs`}
          </button>
        </p>
      )}
    </Card>
  );
}

/** A column header that sorts the table; aria-sort goes on its <th>. */
function SortButton<K extends string>({
  id,
  label,
  sort,
  onSort,
}: {
  id: K;
  label: string;
  sort: Sort<K>;
  onSort: (k: K) => void;
}) {
  const active = sort.key === id;
  return (
    <button type="button" className={`sort-header${active ? " on" : ""}`} onClick={() => onSort(id)}>
      {label}
      <span className="sort-arrow" aria-hidden="true">
        {active ? (sort.dir === "asc" ? "▲" : "▼") : "↕"}
      </span>
    </button>
  );
}

const ariaSort = <K extends string>(sort: Sort<K>, ...ids: K[]) =>
  ids.includes(sort.key) ? (sort.dir === "asc" ? "ascending" : "descending") : undefined;

function TrackTable({ rows, sort, onSort }: { rows: CoverageTrack[]; sort: SortState; onSort: (k: SongSort) => void }) {
  if (rows.length === 0) return <Empty>No songs.</Empty>;
  const head = { sort, onSort };
  return (
    <div className="table-scroll">
      <table className="responsive sortable">
        <thead>
          <tr>
            <th aria-sort={ariaSort(sort, "name", "artist")}>
              <SortButton id="name" label="Song" {...head} />
              <span className="muted"> · </span>
              <SortButton id="artist" label="Artist" {...head} />
            </th>
            <th className="num" aria-sort={ariaSort(sort, "plays")}>
              <SortButton id="plays" label="Plays" {...head} />
            </th>
            <th className="num" aria-sort={ariaSort(sort, "skips")}>
              <SortButton id="skips" label="Skips" {...head} />
            </th>
            <th aria-sort={ariaSort(sort, "last")}>
              <SortButton id="last" label="Last played" {...head} />
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.uri}>
              <td data-label="Song">
                <SpotifyLink uri={r.uri}>{r.name}</SpotifyLink>
                <div className="small muted">{artistNames(r.artists)}</div>
              </td>
              <td data-label="Plays" className="num">{fmtCount(r.plays)}</td>
              <td data-label="Skips" className="num">{fmtCount(r.skips)}</td>
              <td data-label="Last played">{r.last_played_at ? fmtDate(r.last_played_at) : "Never"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
