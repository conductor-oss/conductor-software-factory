# Factory UI

Neutral, clear and dependable: the factory's theme for business software (CRMs, admin, internal tools, dashboards).
Sources in `theme.json`.

## Principles

- **Tokens are the only source** of colour, type, spacing, radius, shadow and motion: `web/tokens.css` on the web,
  `flutter/tokens.dart` in Flutter. A colour the theme lacks becomes a new token in the app's own `:root`, named for
  its role.
- **Light and dark both work.** Dark follows the system, or `data-theme="dark"` on `<html>`.
- **Comfortable density.** 36px controls, 44px rows, 8px radii; forms one field per row, label above.
- **One accent** (`--color-primary`) for the primary action, links, selection and focus.
- **Accessible (WCAG 2.1 AA).** Every control has a label, focus is visible, text contrast is at least 4.5:1 in both
  themes, nothing depends on colour alone, everything works from the keyboard.

## Components to reach for

Top bar and sidebar, tables with sticky headers and row hover, cards, forms with hints and errors, segmented controls
and tabs for views, menus, dialogs, toasts with Undo, empty states with one action, skeletons for first loads.
