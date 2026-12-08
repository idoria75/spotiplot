import { useState } from "react";
import type { ContextSummary, Coverage, ShufflePreview, Status } from "../api";
import { Card, Empty, ErrorNote, SpotifyLink } from "../components/ui";
import { artistNames, fmtCount, fmtPercent } from "../format";
import { useApi } from "../hooks";

/** Step 1 of fair shuffle: preview the next picks for any context. Nothing is sent to Spotify. */
export function ShufflePage() {
  const contexts = useApi<{ items: ContextSummary[] }>("/api/contexts");
  const status = useApi<Status>("/api/status");
  const [chosen, setChosen] = useState<string | null>(null);

  const items = contexts.data?.items ?? [];
  const playing = status.data?.monitor.now_playing?.context_uri ?? null;
  // Default: what's playing now, if spotiplot knows it; else the first playlist.
  const uri = chosen ?? (playing && items.some((c) => c.uri === playing) ? playing : (items[0]?.uri ?? null));

  const preview = useApi<ShufflePreview>(uri ? "/api/shuffle/preview" : null, { context: uri });
  const coverage = useApi<Coverage>(uri ? `/api/contexts/${encodeURIComponent(uri)}/coverage` : null, {
    limit: 1,
  });
  const p = preview.data;

  const picker = (
    <>
      <label>
        <span className="sr-only">Playlist or album</span>
        <select value={uri ?? ""} onChange={(e) => setChosen(e.target.value)} disabled={items.length === 0}>
          {items.map((c) => (
            <option key={c.uri} value={c.uri}>
              {`${c.name}${c.type === "album" ? " (album)" : ""}${c.complete ? "" : " (songs heard so far)"}${
                c.uri === playing ? " · playing now" : ""
              }`}
            </option>
          ))}
        </select>
      </label>
      <button type="button" className="button" onClick={preview.reload} disabled={!uri || preview.loading}>
        ⟳ Reshuffle
      </button>
    </>
  );

  return (
    <>
      <Card
        title="Fair shuffle"
        subtitle="The next 10 songs fair shuffle would play, favouring songs with fewer plays. Preview only: nothing is sent to Spotify yet."
        actions={picker}
      >
        <ErrorNote error={contexts.error ?? preview.error} />
        {contexts.data && items.length === 0 && (
          <Empty>No playlists yet. Sync your library on the Playlists page, or play something.</Empty>
        )}
        {p && (
          <>
            <p className="muted small">
              {fmtCount(p.pool_size)} songs · {fmtCount(p.never_played)} never played · least played:{" "}
              {fmtCount(p.min_plays)} {p.min_plays === 1 ? "play" : "plays"}
              {!p.context.complete && " · only the songs heard from this playlist so far"}
            </p>
            <div className={`table-scroll ${preview.loading ? "refreshing" : ""}`}>
              <table className="responsive">
                <thead>
                  <tr>
                    <th className="num">#</th>
                    <th>Song</th>
                    <th>Artist</th>
                    <th className="num">Plays</th>
                    <th className="num" title="Chance of being picked first">
                      Chance first
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {p.items.map((i) => (
                    <tr key={`${i.position}-${i.uri}`}>
                      <td data-label="#" className="num">
                        {i.position}
                      </td>
                      <td data-label="Song">
                        <SpotifyLink uri={i.uri}>{i.name}</SpotifyLink>
                        <div className="small muted">{i.album}</div>
                      </td>
                      <td data-label="Artist">{artistNames(i.artists)}</td>
                      <td data-label="Plays" className="num">
                        {fmtCount(i.plays)}
                      </td>
                      <td data-label="Chance first" className="num">
                        {fmtPercent(i.chance, 2)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="muted small">
              Chance first: how likely each song was to be the first pick. Every song comes up once before any
              repeats.
            </p>
          </>
        )}
      </Card>
      {coverage.data && coverage.data.distribution.length > 0 && <Distribution data={coverage.data} />}
    </>
  );
}

/** How many songs of the pool have each play count: what the weighting evens out. */
function Distribution({ data }: { data: Coverage }) {
  const max = Math.max(1, ...data.distribution.map((d) => d.tracks));
  return (
    <Card title="Plays in this list" subtitle="Songs by number of plays. Fair shuffle pulls from the left.">
      <table className="responsive">
        <thead>
          <tr>
            <th className="num">Plays</th>
            <th>Songs</th>
          </tr>
        </thead>
        <tbody>
          {data.distribution.map((d) => (
            <tr key={d.plays}>
              <td data-label="Plays" className="num">
                {fmtCount(d.plays)}
              </td>
              <td data-label="Songs">
                <div className="bar-row">
                  <div className="bar-track" aria-hidden="true">
                    <div className="bar" style={{ width: `${(d.tracks / max) * 100}%` }} />
                  </div>
                  <span className="num">{fmtCount(d.tracks)}</span>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}
