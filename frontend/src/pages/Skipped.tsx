import { useState } from "react";
import type { Skips } from "../api";
import { Card, Empty, ErrorNote, FilterBar, Segmented, SpotifyLink } from "../components/ui";
import { artistNames, fmtClock, fmtCount, fmtDate, fmtPercent } from "../format";
import { useApi } from "../hooks";
import { useRange } from "../range";

type MinSkips = "1" | "2" | "3" | "5";

export function SkippedPage() {
  const { params } = useRange();
  const [min, setMin] = useState<MinSkips>("2");
  const skips = useApi<Skips>("/api/stats/skips", { ...params, min_skips: min, limit: 100 });
  const items = skips.data?.items ?? [];

  return (
    <>
      <FilterBar />
      <Card
        title="Most skipped songs"
        subtitle="Candidates to remove from your playlists. spotiplot never edits playlists; open the song in Spotify to do it."
        actions={
          <Segmented
            label="Minimum skips"
            value={min}
            options={[
              { id: "1", label: "1+" },
              { id: "2", label: "2+" },
              { id: "3", label: "3+" },
              { id: "5", label: "5+" },
            ]}
            onChange={setMin}
          />
        }
      >
        <ErrorNote error={skips.error} />
        {skips.data && items.length === 0 && <Empty>No song was skipped {min === "1" ? "" : `${min} or more times `}in this period.</Empty>}
        {items.length > 0 && (
          <div className={`table-scroll ${skips.loading ? "refreshing" : ""}`}>
            <table className="responsive">
              <thead>
                <tr>
                  <th>Song</th>
                  <th className="num">Skips</th>
                  <th className="num">Plays</th>
                  <th className="num">Skip rate</th>
                  <th className="num" title="Average position when skipped">Skipped at</th>
                  <th>Last skipped</th>
                </tr>
              </thead>
              <tbody>
                {items.map((s) => (
                  <tr key={s.uri}>
                    <td data-label="Song">
                      <SpotifyLink uri={s.uri}>{s.name}</SpotifyLink>
                      <div className="small muted">{artistNames(s.artists)}</div>
                    </td>
                    <td data-label="Skips" className="num">
                      <strong>{fmtCount(s.skips)}</strong>
                    </td>
                    <td data-label="Plays" className="num">{fmtCount(s.plays)}</td>
                    <td data-label="Skip rate" className="num">{fmtPercent(s.skip_rate)}</td>
                    <td data-label="Skipped at" className="num">
                      {fmtClock(s.avg_skip_at_ms)}
                      <span className="muted"> / {fmtClock(s.duration_ms)}</span>
                    </td>
                    <td data-label="Last skipped">{fmtDate(s.last_skipped_at)}</td>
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
