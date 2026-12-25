"use client";
// The UX theme's components (src/styles/components/index.tsx, copied from the theme: do not edit it) behind one
// Client boundary, so Server Components can render them: the theme's module imports React's client hooks, which a
// Server Component may not import itself. Named re-exports only (`export *` cannot cross a Client boundary).
export { Badge, Button, Card, Empty, Skeleton, TextField, TopBar } from "@/styles/components";
