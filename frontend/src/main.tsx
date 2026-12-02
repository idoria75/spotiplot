import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { RangeProvider } from "./range";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <RangeProvider>
      <App />
    </RangeProvider>
  </StrictMode>,
);
