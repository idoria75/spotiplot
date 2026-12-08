import type { Status } from "./api";
import { useApi, useRoute } from "./hooks";
import "./loginError";
import { OverTimePage } from "./pages/OverTime";
import { OverviewPage } from "./pages/Overview";
import { PlaylistDetailPage, PlaylistsPage } from "./pages/Playlists";
import { PodcastsPage } from "./pages/Podcasts";
import { ShufflePage } from "./pages/Shuffle";
import { SkippedPage } from "./pages/Skipped";
import { StatusPage } from "./pages/StatusPage";

const NAV = [
  { path: "/", label: "Overview", icon: "◎" },
  { path: "/time", label: "Over time", icon: "▤" },
  { path: "/playlists", label: "Playlists", icon: "☰" },
  { path: "/podcasts", label: "Podcasts", icon: "🎙" },
  { path: "/shuffle", label: "Shuffle", icon: "⤨" },
  { path: "/skipped", label: "Skipped", icon: "⤼" },
  { path: "/status", label: "Status", icon: "⚙" },
];

function page(route: string) {
  if (route.startsWith("/playlists/")) {
    return <PlaylistDetailPage uri={decodeURIComponent(route.slice("/playlists/".length))} />;
  }
  switch (route) {
    case "/time":
      return <OverTimePage />;
    case "/playlists":
      return <PlaylistsPage />;
    case "/podcasts":
      return <PodcastsPage />;
    case "/shuffle":
      return <ShufflePage />;
    case "/skipped":
      return <SkippedPage />;
    case "/status":
      return <StatusPage />;
    default:
      return <OverviewPage />;
  }
}

export function App() {
  const effective = useRoute();
  const status = useApi<Status>("/api/status", {}, 60_000);
  const needsLogin = status.data && status.data.auth.state !== "ok";
  const active = (path: string) => (path === "/" ? effective === "/" : effective.startsWith(path));

  return (
    <div className="app">
      <header className="topbar">
        <a className="brand" href="#/" aria-label="Spotiplot, overview">
          Spotiplot
          <img className="brand-mark" src="/vu.svg" alt="" />
        </a>
        <nav className="nav" aria-label="Pages">
          {NAV.map((n) => (
            <a key={n.path} href={`#${n.path}`} aria-current={active(n.path) ? "page" : undefined}>
              <span className="nav-icon" aria-hidden="true">
                {n.icon}
              </span>
              <span className="nav-label">{n.label}</span>
            </a>
          ))}
        </nav>
      </header>
      <main className="content">
        {needsLogin && effective !== "/status" && (
          <p className="notice">
            Spotify is not connected, so nothing is being recorded. <a href="#/status">Open Status to log in</a>.
          </p>
        )}
        {page(effective)}
      </main>
    </div>
  );
}
