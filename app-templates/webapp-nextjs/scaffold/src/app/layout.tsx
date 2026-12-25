import type { Metadata } from "next";
import type { ReactNode } from "react";
import "@/styles/tokens.css";
import "@/styles/components.css";
import "@/styles/app.css";
import { Nav } from "@/components/Nav";
import { TopBar } from "@/components/ui";

// The app shell: top bar, side nav, content. Light and dark come from the theme's tokens (the system setting, or
// data-theme="dark" on <html>).
export const metadata: Metadata = {
  title: { default: "Notes", template: "%s · Notes" },
  description: "Write notes and have them summarised.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <a className="app-skip-link" href="#main">Skip to content</a>
        <div className="ui-app ui-app--no-sidebar">
          <TopBar brand="Field Notes"><Nav /></TopBar>
          <main id="main" className="ui-main" tabIndex={-1}>{children}</main>
        </div>
      </body>
    </html>
  );
}
