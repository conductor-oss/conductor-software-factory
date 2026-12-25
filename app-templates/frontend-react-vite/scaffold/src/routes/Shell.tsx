import { Link, Outlet, useLocation } from "react-router";
import { isCurrent } from "../domain/nav";
import { TopBar } from "../styles/components";

// The app shell: top bar, side nav, content. Light and dark come from the theme's tokens (the system setting, or
// data-theme="dark" on <html>). The side nav is the theme's `ui-sidebar` with the router's links.
const LINKS = [
  { href: "/notes", label: "Notes" },
];

export function Shell() {
  const { pathname } = useLocation();
  return (
    <>
      <a className="app-skip-link" href="#main">Skip to content</a>
      <div className="ui-app ui-app--no-sidebar">
        <TopBar brand="Field Notes">
        <nav className="ui-row" aria-label="Main">
          {LINKS.map((l) => (
            <Link key={l.href} to={l.href} className="ui-nav__link" aria-current={isCurrent(pathname, l.href) ? "page" : undefined}>
              {l.label}
            </Link>
          ))}
        </nav></TopBar>
        <main id="main" className="ui-main" tabIndex={-1}>
          <Outlet />
        </main>
      </div>
    </>
  );
}
