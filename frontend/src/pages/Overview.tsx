import { useState } from "react";
import type { Overview as OverviewData, Status, Top, TopBy } from "../api";
import { Card, Empty, ErrorNote, FilterBar, Segmented, SpotifyLink, StatTile } from "../components/ui";
import { artistNames, fmtCount, fmtDate, fmtDuration, fmtPercent } from "../format";
import { useApi } from "../hooks";
import { useRange } from "../range";

export function OverviewPage() {
  const { params } = useRange();
  const overview = useApi<OverviewData>("/api/stats/overview", params);
  const o = overview.data;

  return (
    <>
      <FilterBar />
      <NowPlaying />
      <ErrorNote error={overview.error} />
      <div className={`tile-group ${overview.loading ? "refreshing" : ""}`}>
        <div className="tile hero">
          <div className="tile-label">Listening time</div>
          <div className="tile-value">{o ? fmtDuration(o.listening_ms) : "–"}</div>
          <div className="tile-note muted small">
            {o?.tracking_since ? `Tracking since ${fmtDate(o.tracking_since)}` : "No plays recorded yet"}
          </div>
        </div>
        <div className="tiles">
          <StatTile label="Plays" value={o ? fmtCount(o.plays) : "–"} note="More than half heard" />
          <StatTile
            label="Skips"
            value={o ? fmtCount(o.skips) : "–"}
            note={o ? `${fmtPercent(o.skip_rate)} of tracks started` : undefined}
          />
          <StatTile label="Songs" value={o ? fmtCount(o.tracks) : "–"} note="Distinct tracks heard" />
          <StatTile label="Artists" value={o ? fmtCount(o.artists) : "–"} />
          <StatTile label="Albums" value={o ? fmtCount(o.albums) : "–"} />
        </div>
      </div>
      <TopLists />
    </>
  );
}

function NowPlaying() {
  const { data } = useApi<Status>("/api/status", {}, 10_000);
  const np = data?.monitor.now_playing;
  if (!np) return null;
  const share = np.duration_ms ? Math.min(1, np.played_ms / np.duration_ms) : 0;
  return (
    <section className="now-playing" aria-label="Now playing">
      <span className={`np-dot ${np.is_playing ? "live" : ""}`} aria-hidden="true" />
      <div className="np-text">
        <div className="small muted">{np.is_playing ? "Now playing" : "Paused"}</div>
        <div className="np-title">
          <SpotifyLink uri={np.uri}>{np.title}</SpotifyLink>
        </div>
        <div className="small muted">{np.artists}</div>
      </div>
      <div className="np-share" title="Share heard so far; more than 50% counts as a play">
        <VuMeter share={share} />
        <div className="small muted">{fmtPercent(share)} heard</div>
      </div>
    </section>
  );
}

const VU_SEGMENTS = 20;

/** Segmented meter in the logo's style. The gap before segment 11 marks 50% (a play). */
function VuMeter({ share }: { share: number }) {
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

const TOP_TABS: { id: TopBy; label: string }[] = [
  { id: "track", label: "Songs" },
  { id: "artist", label: "Artists" },
  { id: "album", label: "Albums" },
];

function TopLists() {
  const { params } = useRange();
  const [by, setBy] = useState<TopBy>("track");
  const [limit, setLimit] = useState(10);
  const top = useApi<Top>("/api/stats/top", { ...params, by, limit });
  const items = top.data?.by === by ? top.data.items : [];
  const max = Math.max(1, ...items.map((i) => i.plays));

  return (
    <Card
      title="Most played"
      subtitle="Ranked by plays; listening time breaks ties"
      actions={<Segmented label="Group by" value={by} options={TOP_TABS} onChange={setBy} />}
    >
      <ErrorNote error={top.error} />
      {top.data && items.length === 0 && <Empty>No plays in this period.</Empty>}
      <ol className={`ranked ${top.loading ? "refreshing" : ""}`}>
        {items.map((item, i) => (
          <li key={item.uri ?? item.name}>
            <span className="rank muted">{i + 1}</span>
            <div className="ranked-main">
              <div className="ranked-name">
                <SpotifyLink uri={item.uri}>{item.name}</SpotifyLink>
              </div>
              {item.artists && <div className="small muted ellipsis">{artistNames(item.artists)}</div>}
              <div className="bar-track" aria-hidden="true">
                <div className="bar" style={{ width: `${(item.plays / max) * 100}%` }} />
              </div>
            </div>
            <div className="ranked-value">
              <strong>{fmtCount(item.plays)}</strong>
              <div className="small muted">{fmtDuration(item.listening_ms)}</div>
            </div>
          </li>
        ))}
      </ol>
      {items.length === limit && limit < 50 && (
        <button type="button" className="link-button" onClick={() => setLimit(50)}>
          Show top 50
        </button>
      )}
    </Card>
  );
}
