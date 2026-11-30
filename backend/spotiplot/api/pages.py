"""Stage 1 status page. Replaced by the React frontend in Stage 2."""

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(include_in_schema=False)

STATUS_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>spotiplot</title>
<style>
  :root { color-scheme: light dark; --accent: #1db954; }
  body { font: 16px/1.5 system-ui, sans-serif; max-width: 36rem; margin: 2rem auto; padding: 0 1rem; }
  h1 { font-size: 1.4rem; margin-bottom: .25rem; }
  dl { display: grid; grid-template-columns: max-content 1fr; gap: .25rem 1rem; }
  dt { opacity: .7; }
  dd { margin: 0; overflow-wrap: anywhere; }
  .btn { display: inline-block; background: var(--accent); color: #000; padding: .6rem 1.2rem;
         border-radius: 999px; text-decoration: none; font-weight: 600; }
  .warn { color: #d97706; }
  .err { color: #dc2626; }
  code { font-size: .9em; }
</style>
</head>
<body>
<h1>spotiplot</h1>
<p id="msg"></p>
<p id="action"></p>
<dl id="info"></dl>
<script>
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const loginError = new URLSearchParams(location.search).get("login_error");

async function refresh() {
  let s;
  try { s = await (await fetch("/api/status")).json(); }
  catch { $("msg").innerHTML = '<span class="err">Cannot reach the spotiplot server.</span>'; return; }

  const a = s.auth, m = s.monitor, rows = [];
  if (a.state === "not_configured") {
    $("msg").innerHTML = '<span class="err">Not configured.</span> Set SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET and PUBLIC_URL in <code>.env</code>, then restart.';
    $("action").innerHTML = "";
  } else if (a.state === "needs_login") {
    $("msg").innerHTML = (loginError ? `<span class="err">Login failed: ${esc(loginError)}.</span> ` : "")
      + "Log in with Spotify to start recording.";
    $("action").innerHTML = '<a class="btn" href="/auth/login">Log in with Spotify</a>';
  } else {
    const warn = a.days_until_expiry <= 14 ? ' class="warn"' : "";
    $("msg").innerHTML = `Logged in${a.user ? " as <b>" + esc(a.user) + "</b>" : ""}.`
      + ` <span${warn}>Login expires in ${a.days_until_expiry} days.</span>`;
    $("action").innerHTML = a.days_until_expiry <= 14 ? '<a class="btn" href="/auth/login">Renew login</a>' : "";
  }

  rows.push(["Monitor", esc(m.state) + (m.last_error ? ` <span class="err">${esc(m.last_error)}</span>` : "")]);
  if (m.now_playing) {
    const n = m.now_playing, pct = n.duration_ms ? Math.round(100 * n.played_ms / n.duration_ms) : 0;
    rows.push([n.is_playing ? "Playing" : "Paused", `${esc(n.title)} — ${esc(n.artists)} (heard ${pct}%)`]);
  }
  rows.push(["Plays / skips", `${s.stats.plays} / ${s.stats.skips}`]);
  rows.push(["Distinct tracks", s.stats.tracks]);
  if (s.stats.first_play_at) rows.push(["Recording since", new Date(s.stats.first_play_at).toLocaleString()]);
  if (s.redirect_uri) rows.push(["Redirect URI", `<code>${esc(s.redirect_uri)}</code>`]);
  $("info").innerHTML = rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
}
refresh();
setInterval(refresh, 5000);
</script>
</body>
</html>
"""


@router.get("/", response_class=HTMLResponse)
async def index() -> str:
    return STATUS_PAGE
