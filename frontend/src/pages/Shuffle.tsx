import { ApiError, type Coverage, type ShufflePreview, type Status } from "../api";
import { Card, Empty, ErrorNote, SpotifyLink } from "../components/ui";
import { artistNames, fmtCount, fmtPercent } from "../format";
import { useApi } from "../hooks";

/** Step 1 of fair shuffle: preview the next picks for the playlist playing now. Nothing is
 * sent to Spotify. */
export function ShufflePage() {
  // Polled, so the preview follows you when you start another playlist.
  const status = useApi<Status>("/api/status", {}, 15_000);
  const nowPlaying = status.data?.monitor.now_playing ?? null;
  const uri = nowPlaying?.kind === "track" ? nowPlaying.context_uri : null;

  const preview = useApi<ShufflePreview>(uri ? "/api/shuffle/preview" : null, { context: uri });
  const coverage = useApi<Coverage>(uri ? `/api/contexts/${encodeURIComponent(uri)}/coverage` : null, {
    limit: 1,
  });
  // The preview of a previous playlist stays in `data` while the new one loads: don't show it.
  const p = preview.data?.context.uri === uri ? preview.data : undefined;
  const unknown = preview.error instanceof ApiError && preview.error.status === 404;

  return (
    <>
      <Card
        className="shuffle-card"
        title={p ? `Fair shuffle · ${p.context.name}` : "Fair shuffle"}
        subtitle="The next 10 songs fair shuffle would play from the playlist playing now, favouring songs with fewer plays. Preview only: nothing is sent to Spotify yet."
        actions={
          <button type="button" className="button" onClick={preview.reload} disabled={!uri || preview.loading}>
            ⟳ Reshuffle
          </button>
        }
      >
        <ErrorNote error={status.error ?? (unknown ? undefined : preview.error)} />
        {status.data && !nowPlaying && (
          <Empty>Nothing is playing. Start a playlist, Liked Songs or an album on Spotify.</Empty>
        )}
        {nowPlaying && !uri && (
          <Empty>
            {nowPlaying.kind === "episode"
              ? "A podcast is playing. Fair shuffle works on playlists, Liked Songs and albums."
              : "This song isn't playing from a playlist, Liked Songs or an album (e.g. from search or radio)."}
          </Empty>
        )}
        {uri && unknown && (
          <Empty>
            Spotiplot doesn't know the songs of what's playing yet. It syncs your playlists every 6 hours (or use
            Sync library now on the Playlists page); for someone else's playlist, songs appear as you hear them.
          </Empty>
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
      {p && coverage.data?.uri === uri && coverage.data.distribution.length > 0 && (
        <Distribution data={coverage.data} />
      )}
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
