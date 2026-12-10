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

/* Phone tab bar icons: one stroke set at one size. Text glyphs and emoji came out at
   different sizes and colours per phone (the microphone as a colour emoji). */
const ICONS: Record<string, string> = {
  "/": "M4 4h6v6H4z M14 4h6v6h-6z M4 14h6v6H4z M14 14h6v6h-6z",
  "/time": "M3 20h18 M7 16v-5 M12 16V6 M17 16v-8",
  "/playlists": "M4 6h16 M4 12h16 M4 18h10",
  "/podcasts": "M9 6a3 3 0 0 1 6 0v5a3 3 0 0 1-6 0z M5 11a7 7 0 0 0 14 0 M12 18v3 M9 21h6",
  "/shuffle": "M16 4h4v4 M4 20 20 4 M20 16v4h-4 M14 14l6 6 M4 4l5 5",
  "/skipped": "M6 5l9 7-9 7z M18 5v14",
  "/status": "M3 12h4l3-7 4 14 3-7h4",
};

const NAV = [
  { path: "/", label: "Overview" },
  { path: "/time", label: "Over time" },
  { path: "/playlists", label: "Playlists" },
  { path: "/podcasts", label: "Podcasts" },
  { path: "/shuffle", label: "Shuffle" },
  { path: "/skipped", label: "Skipped" },
  { path: "/status", label: "Status" },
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
              <svg className="nav-icon" viewBox="0 0 24 24" aria-hidden="true">
                <path d={ICONS[n.path]} />
              </svg>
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
