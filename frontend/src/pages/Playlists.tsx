import { useMemo, useState } from "react";
import { apiFetch, type ContextSummary, type ContextType, type Coverage, type Skips, type Status } from "../api";
import { axisDefaults, Chart, useTokens, type EChartsOption } from "../components/Chart";
import { Card, Empty, ErrorNote, Segmented, SpotifyLink, StatTile, TableView } from "../components/ui";
import { artistNames, fmtCount, fmtDate, fmtPercent, fmtRelative } from "../format";
import { useApi } from "../hooks";

const TYPE_LABEL: Record<ContextType, string> = {
  playlist: "Playlist",
  collection: "Liked Songs",
  album: "Album",
};

type Filter = "lists" | "album";

export function PlaylistsPage() {
  const list = useApi<{ items: ContextSummary[] }>("/api/contexts");
  const [show, setShow] = useState<Filter>("lists");
  const items = (list.data?.items ?? []).filter((c) => (show === "album" ? c.type === "album" : c.type !== "album"));

  return (
    <>
      <SyncBar onSynced={list.reload} />
      <Card
        title="Playlist coverage"
        subtitle="How much of each list you have actually heard. Counts are all-time, from plays anywhere."
        actions={
          <Segmented
            label="Show"
            value={show}
            options={[
              { id: "lists", label: "Playlists" },
              { id: "album", label: "Albums" },
            ]}
            onChange={setShow}
          />
        }
      >
        <ErrorNote error={list.error} />
        {list.data && items.length === 0 && (
          <Empty>
            {show === "album"
              ? "No albums yet. Albums appear here after you play one as an album."
              : "Nothing synced yet. Your own and collaborative playlists and Liked Songs appear after the first library sync."}
          </Empty>
        )}
        <ul className="context-list">
          {items.map((c) => (
            <li key={c.uri}>
              <a href={`#/playlists/${encodeURIComponent(c.uri)}`} className="context-row">
                <div className="context-main">
                  <div className="ranked-name">{c.name}</div>
                  <div className="small muted">
                    {TYPE_LABEL[c.type]} · {fmtCount(c.tracks)} songs · {fmtCount(c.never_played)} never played
                  </div>
                  <CoverageBar played={c.played} total={c.tracks} />
                </div>
                <div className="ranked-value">
                  <strong>{fmtPercent(c.coverage)}</strong>
                  <div className="small muted">heard</div>
                </div>
              </a>
            </li>
          ))}
        </ul>
      </Card>
    </>
  );
}

/** Thin segmented bar: heard vs never heard. */
function CoverageBar({ played, total }: { played: number; total: number }) {
  const share = total ? played / total : 0;
  return (
    <div className="seg-thin" role="img" aria-label={`${played} of ${total} songs heard`}>
      {played > 0 && <div className="seg-a" style={{ flexGrow: share }} />}
      {played < total && <div className="seg-b" style={{ flexGrow: 1 - share }} />}
    </div>
  );
}

function SyncBar({ onSynced }: { onSynced: () => void }) {
  const status = useApi<Status>("/api/status", {}, 5_000);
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
  const cov = useApi<Coverage>(`/api/contexts/${encodeURIComponent(uri)}/coverage`, { limit: 100 });
  const skips = useApi<Skips>("/api/stats/skips", { context: uri, limit: 10 });
  const c = cov.data;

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
            {TYPE_LABEL[c.type]} · synced {fmtRelative(c.synced_at)}
          </p>
          <div className="tiles">
            <StatTile label="Heard" value={fmtPercent(c.coverage)} note={`${fmtCount(c.played)} of ${fmtCount(c.tracks)} songs`} />
            <StatTile label="Never played" value={fmtCount(c.never_played)} />
          </div>
          <DistributionCard coverage={c} />
          <Card title="Least played" subtitle="The songs fair shuffle will favour. Never-played first.">
            <TrackTable rows={c.least_played} />
          </Card>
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

/** Songs per play count, with the long tail folded into "10+". */
function DistributionCard({ coverage }: { coverage: Coverage }) {
  const t = useTokens();
  const buckets = useMemo(() => {
    const out = Array.from({ length: 11 }, (_, i) => ({ label: i === 10 ? "10+" : String(i), tracks: 0 }));
    for (const d of coverage.distribution) out[Math.min(d.plays, 10)].tracks += d.tracks;
    while (out.length > 2 && out[out.length - 1].tracks === 0) out.pop();
    return out;
  }, [coverage]);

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
          return `<b>${fmtCount(b.tracks)}</b> <span style="color:${t.textMuted}">songs played ${b.label} ${b.label === "1" ? "time" : "times"}</span>`;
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
          itemStyle: { color: t.series[0], borderRadius: [4, 4, 0, 0] },
          emphasis: { itemStyle: { opacity: 0.85 } },
          label: { show: true, position: "top", color: t.textMuted, fontSize: 11, formatter: (p: { value: number }) => (p.value ? fmtCount(p.value) : "") },
          data: buckets.map((b) => b.tracks),
        },
      ],
    };
  }, [buckets, t]);

  return (
    <Card title="Songs by play count" subtitle="A fair spread moves this mass to the right over time">
      <Chart option={option} height={240} label="Columns: number of songs per play count" />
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
                <td>{b.label}</td>
                <td className="num">{fmtCount(b.tracks)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableView>
    </Card>
  );
}

function TrackTable({ rows }: { rows: Coverage["least_played"] }) {
  if (rows.length === 0) return <Empty>No songs.</Empty>;
  return (
    <div className="table-scroll">
      <table className="responsive">
        <thead>
          <tr>
            <th>Song</th>
            <th className="num">Plays</th>
            <th className="num">Skips</th>
            <th>Last played</th>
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
