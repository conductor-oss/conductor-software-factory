# Fluid

Native, calm and tactile: the theme for mobile apps (Flutter on iOS and Android) and touch-first web apps. It follows
Apple's Human Interface Guidelines and borrows ideas from Things 3 (sources in `theme.json`).

## Principles

- **The system font at HIG sizes**: large title 34, title 28/22/20, body 17, subhead 15, footnote 13, caption 12.
- **Touch first.** Every target is at least 44×44px; rows are 48px; side margins 16px (20 on large screens).
- **Grouped content.** Settings and lists are inset grouped lists (`ui-list`): white cells on the grouped background,
  separators inset from the leading edge.
- **Materials only for chrome.** Bars, sheets, menus and toasts are translucent (`--material-blur`); content never is.
- **Capsules and continuous corners.** Buttons are capsules; cards 16px; sheets 26px with a grabber.

## Motion

Springs everywhere (`--ease-spring` for overshoot, `--ease-standard` = cubic-bezier(.32,.72,0,1) at 350–500ms for
sheets and pushes); press scales to 0.97 in 60ms; completing something plays `ui-complete`. Reduced motion turns it
off.

## Components to reach for

Large-title top bar, tab bar, segmented control, bottom sheet with a grabber (`ui-sheet`), swipe actions on rows,
context menu on long press, switches, a floating add button, toasts as capsules.
