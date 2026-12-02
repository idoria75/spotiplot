import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// `npm run dev` serves the UI on :5173 and forwards API and login calls to the
// backend on :8000 (uvicorn spotiplot.main:app). `npm run build` writes dist/,
// which the Docker image copies into the backend's static folder.
const backend = process.env.SPOTIPLOT_BACKEND ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  // ECharts is most of the bundle (~260 kB gzipped); fine for a self-hosted LAN app.
  build: { chunkSizeWarningLimit: 1000 },
  server: {
    proxy: { "/api": backend, "/auth": backend },
  },
});
