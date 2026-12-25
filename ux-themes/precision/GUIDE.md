# Precision

Dark-first, crisp and fast: a theme for tools people live in all day (trackers, consoles, admin, developer tools).
It borrows ideas, not identity, from Linear, Vercel's Geist and Raycast (sources in `theme.json`).

## Principles

- **Layers, not decoration.** Neutral surfaces step from `--color-bg` to `--color-surface-3`; layers are separated by
  1px hairlines (`--color-border`), and only floating things (menus, dialogs, the command palette) cast a shadow.
- **One accent, used sparingly.** `--color-primary` marks the one primary action on a screen, the selection and the
  focus ring. Everything else is neutral.
- **Dense and aligned.** 4px grid, 32px controls, 36px rows; numbers in tables use tabular figures.
- **Keyboard first.** Every action has a shortcut shown beside it (`ui-kbd`); ⌘K opens the command palette
  (`CommandPalette`); `?` opens the shortcut sheet; lists move with ↑↓ and act with Enter.
- **Instant.** Optimistic updates instead of spinners; skeleton rows (`ui-skeleton`) only for a first load.

## Motion

Hover 120ms; menus and the palette enter in 180ms from scale 0.96 on `--ease-spring` (a hint of overshoot); exits
are faster than entries; reduced motion turns it all off.

## Components to reach for

Command palette, dense table with row hover, sidebar with an active bar, segmented control for views, menus with
shortcuts, toasts bottom-right with an Undo action, one-line empty states that name the shortcut.
