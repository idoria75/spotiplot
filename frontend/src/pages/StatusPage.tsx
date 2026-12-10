import type { ReactNode } from "react";
import type { Status } from "../api";
import { LOGIN_ERROR } from "../loginError";
import { Card, ErrorNote } from "../components/ui";
import { fmtCount, fmtDateTime, fmtRelative } from "../format";
import { useApi } from "../hooks";

const LOGIN_ERRORS: Record<string, string> = {
  invalid_state: "The login link expired or was already used. Try again.",
  exchange_failed: "Spotify did not accept the login. Check the client ID, secret and Redirect URI.",
  access_denied: "You declined access on the Spotify page.",
};

const MONITOR_TEXT: Record<string, string> = {
  starting: "Starting",
  not_configured: "Not configured",
  needs_login: "Waiting for login",
  running: "Recording",
  rate_limited: "Paused by Spotify rate limit",
  unavailable: "Spotify unreachable, retrying",
  error: "Error, retrying",
};

/** Status label with an icon, so state never relies on color alone. */
function State({ ok, warn, children }: { ok?: boolean; warn?: boolean; children: ReactNode }) {
  const kind = ok ? "good" : warn ? "warning" : "critical";
  const icon = ok ? "✓" : warn ? "!" : "✕";
  return (
    <span className={`state state-${kind}`}>
      <span className="state-icon" aria-hidden="true">
        {icon}
      </span>
      {children}
    </span>
  );
}

export function StatusPage() {
  const { data: s, error } = useApi<Status>("/api/status", {}, 5_000);
  const loginError = LOGIN_ERROR;

  return (
    <>
      <ErrorNote error={error} />
      {loginError && (
        <p className="notice error" role="alert">
          <span aria-hidden="true">⚠</span> Login failed: {LOGIN_ERRORS[loginError] ?? loginError}
        </p>
      )}
      {s && (
        <>
          <Card title="Spotify account">
            {s.auth.state === "not_configured" && (
              <>
                <p>
                  <State>Not configured</State>
                </p>
                <p>
                  Set <code>SPOTIFY_CLIENT_ID</code>, <code>SPOTIFY_CLIENT_SECRET</code> and <code>PUBLIC_URL</code> in{" "}
                  <code>.env</code>, then run <code>docker compose up -d</code>.
                </p>
              </>
            )}
            {s.auth.state === "needs_login" && (
              <>
                <p>
                  <State warn>Not logged in</State>
                </p>
                <p>
                  <a className="button" href="/auth/login">
                    Log in with Spotify
                  </a>
                </p>
              </>
            )}
            {s.auth.state === "ok" && (
              <dl className="facts">
                <dt>Logged in as</dt>
                <dd>
                  <State ok>{s.auth.user || "Spotify user"}</State>
                </dd>
                <dt>Login renews by</dt>
                <dd>
                  {fmtDateTime(s.auth.refresh_token_expires_at)} ({s.auth.days_until_expiry} days)
                  {s.auth.days_until_expiry <= 14 && (
                    <div>
                      <a className="button" href="/auth/login">
                        Renew login
                      </a>
                    </div>
                  )}
                </dd>
              </dl>
            )}
            {s.redirect_uri && (
              <p className="muted small">
                Redirect URI sent to Spotify: <code>{s.redirect_uri}</code>
              </p>
            )}
          </Card>

          <Card title="Recorder">
            <dl className="facts">
              <dt>State</dt>
              <dd>
                <State ok={s.monitor.state === "running"} warn={["starting", "needs_login", "rate_limited", "unavailable"].includes(s.monitor.state)}>
                  {MONITOR_TEXT[s.monitor.state] ?? s.monitor.state}
                </State>
                {s.monitor.last_error && <div className="muted small">{s.monitor.last_error}</div>}
              </dd>
              <dt>Now playing</dt>
              <dd>{s.monitor.now_playing ? `${s.monitor.now_playing.artists} – ${s.monitor.now_playing.title}` : "Nothing"}</dd>
              <dt>Last poll</dt>
              <dd>{fmtRelative(s.monitor.last_poll_at)}</dd>
              <dt>Recorded</dt>
              <dd>
                {fmtCount(s.stats.plays)} plays, {fmtCount(s.stats.skips)} skips, {fmtCount(s.stats.tracks)} songs
              </dd>
            </dl>
          </Card>

          <Card title="Library sync">
            <dl className="facts">
              <dt>State</dt>
              <dd>
                <State ok={["idle", "running"].includes(s.library.state)} warn={["needs_login", "rate_limited", "unavailable"].includes(s.library.state)}>
                  {s.library.state}
                </State>
                {s.library.last_error && <div className="muted small">{s.library.last_error}</div>}
              </dd>
              <dt>Last sync</dt>
              <dd>{fmtRelative(s.library.last_sync_at)}</dd>
              <dt>Next sync</dt>
              <dd>{fmtRelative(s.library.next_sync_at)}</dd>
            </dl>
          </Card>
        </>
      )}
    </>
  );
}
