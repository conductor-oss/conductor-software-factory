"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";

// The side nav, built from the theme's `ui-sidebar` and `ui-nav__link` classes with Next's Link (client-side
// navigation); the current page is marked with aria-current, which the theme styles.
const LINKS = [
  { href: "/notes", label: "Notes" },
];

export function isCurrent(pathname: string, href: string): boolean {
  if (href === "/notes") return pathname === "/notes" || (pathname.startsWith("/notes/") && pathname !== "/notes/new");
  return pathname === href;
}

export function Nav() {
  const pathname = usePathname() ?? "";
  return (
    <nav className="ui-row" aria-label="Main">
      {LINKS.map((l) => (
        <Link key={l.href} href={l.href} className="ui-nav__link" aria-current={isCurrent(pathname, l.href) ? "page" : undefined}>
          {l.label}
        </Link>
      ))}
    </nav>
  );
}
