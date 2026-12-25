# Ops

Dense, status-led and calm under load: for monitoring and observability, incident response, trading and market
data, logistics and fleet tracking, network and security operations, and the admin back office of any product. People
keep it open all day on a large screen and glance at it; a colour on it means something has changed. It borrows from
IBM Carbon, Grafana and the Bloomberg Terminal (sources in `theme.json`). Dark is the designed mode; light is for
daylight offices and printouts.

## Principles

- **Density is the feature.** 13px IBM Plex Sans, 28px rows and controls, 2-20px spacing steps, a 1600px content
  width. Show the next twenty rows instead of a hero.
- **Numbers line up.** Tabular figures everywhere; values, IDs, timestamps and table numbers in IBM Plex Mono
  (`ui-num` on a cell, `ui-mono` on anything else); right-align numeric columns.
- **Colour is spent on status only.** The chrome is neutral; green, amber and red appear only for state. Every status
  badge carries a shape (circle ok, diamond warning, triangle danger) and a word, so it reads without colour.
- **Hairlines, not depth.** 1px borders and a 2px rule over each metric; no shadows, no lift, square 2px corners.
- **Fast and still.** 80-180ms state changes, nothing that bounces; the page never moves while someone reads it.
- **Keyboard first.** Every action has a shortcut (`ui-kbd`), the command palette is the way to everything.
- Variations: `amber` (a terminal), `green` (a network operations centre), `magenta`.

## Start from

`app-dashboard` (metrics, chart, feed), `app-index` (a dense table with filters and bulk actions), `app-detail`
(an incident or an order), `app-inbox` (alerts), `app-settings`. For a status page, `site-changelog` and the `ui-status`
section.
