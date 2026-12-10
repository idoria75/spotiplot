import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { RangeProvider } from "./range";
// Lobster (OFL): the logo's script face, latin subset only, bundled into the build.
import "@fontsource/lobster/latin-400.css";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <RangeProvider>
      <App />
    </RangeProvider>
  </StrictMode>,
);
