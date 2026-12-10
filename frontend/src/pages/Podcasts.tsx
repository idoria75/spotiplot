import type { Podcasts } from "../api";
import { Card, Empty, ErrorNote, FilterBar, SpotifyLink, StatTile } from "../components/ui";
import { fmtCount, fmtDateTime, fmtDuration, fmtRelative } from "../format";
import { useApi } from "../hooks";
import { useRange } from "../range";

export function PodcastsPage() {
  const { params } = useRange();
  const pods = useApi<Podcasts>("/api/stats/podcasts", { ...params, limit: 200 });
  const items = pods.data?.items ?? [];
  const total = items.reduce((s, p) => s + p.listening_ms, 0);
  const max = Math.max(1, ...items.map((p) => p.listening_ms));

  return (
    <>
      <FilterBar />
      <div className="tiles">
        <StatTile label="Time listened" value={fmtDuration(total)} />
        <StatTile label="Podcasts" value={fmtCount(items.length)} />
        <StatTile label="Episodes" value={fmtCount(items.reduce((s, p) => s + p.episodes, 0))} />
      </div>
      <Card
        title="Podcasts"
        subtitle="Shows by time actually listened: real time, so pauses and skipping ahead don't count and faster playback counts as the time it took."
      >
        <ErrorNote error={pods.error} />
        {pods.data && items.length === 0 && (
          <Empty>No podcasts in this period. Episodes you play on Spotify appear here from now on.</Empty>
        )}
        {items.length > 0 && (
          <div className={`table-scroll ${pods.loading ? "refreshing" : ""}`}>
            <table className="responsive">
              <thead>
                <tr>
                  <th>Podcast</th>
                  <th className="num">Time listened</th>
                  <th className="num">Episodes</th>
                  <th>Last listened</th>
                </tr>
              </thead>
              <tbody>
                {items.map((p) => (
                  <tr key={p.uri}>
                    <td data-label="Podcast">
                      <SpotifyLink uri={p.uri}>{p.name}</SpotifyLink>
                      {p.publisher && <div className="small muted">{p.publisher}</div>}
                      <div className="bar-track" aria-hidden="true">
                        <div className="bar" style={{ width: `${(p.listening_ms / max) * 100}%` }} />
                      </div>
                    </td>
                    <td data-label="Time listened" className="num">
                      {fmtDuration(p.listening_ms)}
                    </td>
                    <td data-label="Episodes" className="num">
                      {fmtCount(p.episodes)}
                    </td>
                    <td data-label="Last listened" title={fmtDateTime(p.last_listened_at)}>
                      {fmtRelative(p.last_listened_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
