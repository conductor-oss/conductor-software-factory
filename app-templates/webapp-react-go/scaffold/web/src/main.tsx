import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// The UX theme first, exactly as it is (tokens, then components), then the app's own CSS.
import "./styles/tokens.css";
import "./styles/components.css";
import "./styles/app.css";
import { App } from "./App";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
