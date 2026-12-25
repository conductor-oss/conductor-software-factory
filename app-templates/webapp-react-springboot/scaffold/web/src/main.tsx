import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// The UX theme first (its tokens, then its components), then the app's own tokens and styles.
import "./styles/tokens.css";
import "./styles/components.css";
import "./styles/app.css";
import { App } from "./App";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
