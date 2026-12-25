# Atelier

Quiet luxury for hospitality, restaurants, hotels, wineries, fashion and craft brands: warm paper and ink, a
high-contrast serif for display, small spaced capitals, fine hairlines and unhurried motion. It borrows ideas from
Aesop, Kinfolk and Squarespace's hospitality templates (sources in `theme.json`).

## Principles

- **Paper and ink.** Ivory pages (`--color-bg` #F7F3EC), warm near-black text, one deep accent (bronze by default; the
  `olive`, `bordeaux` and `slate` variations for other brands).
- **The serif speaks, the sans informs.** Display and headings in the serif at light weights; labels, navigation and
  buttons in small capitals spaced 0.14–0.24em.
- **Space is the luxury.** Sections are 72–152px tall; one image at a time, framed by margins, not crammed into grids.
- Prices and menus are lists (`ui-menu-list`), never tables; reservations are one short form.

## Motion

Soft and slow: 380–700ms on `cubic-bezier(.22,.61,.36,1)`, reveals that rise a few pixels; no scale, no bounce.

## Start from

`site-restaurant`, `site-services` (a hotel, a spa), `site-store` and `site-store-product` (a craft brand).
