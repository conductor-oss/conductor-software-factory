import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// The UX theme first (its tokens, then its components), the app's own styles after: app.css may add tokens and
// layout, never a colour that is not a token.
import "./styles/tokens.css";
import "./styles/components.css";
import "./styles/app.css";
import { App } from "./App";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
