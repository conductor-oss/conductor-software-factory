// Which side-nav link is the current page.
export function isCurrent(pathname: string, href: string): boolean {
  if (href === "/notes") return pathname === "/notes" || (pathname.startsWith("/notes/") && pathname !== "/notes/new");
  return pathname === href;
}
