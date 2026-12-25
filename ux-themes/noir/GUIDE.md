# Noir

Monochrome and image-first: a theme for photographers, architects, fashion labels, galleries and design studios. The
work is the only colour on the page. It borrows ideas from the Swiss International Style, Pentagram and WordPress Twenty
Twenty-Five's portfolio patterns (sources in `theme.json`).

## Principles

- **The work is the colour.** Black, white and four greys; images run large and edge to edge (`ui-hero--bleed`,
  `ui-gallery--masonry`, `ui-cards--2` of `ui-work`). Images show in greyscale and come to colour on hover.
- **Type carries the hierarchy.** A tight grotesque at very large sizes (`--hero-size` up to 104px, -0.04em), small
  uppercase labels and buttons spaced at 0.08em.
- **Square and flat.** Every radius is 0; hairlines instead of shadows; the featured plan is outlined, not filled.
- A brand colour, when the project has one, is a variation (`gallery-red`, `cobalt`, `chartreuse`) used for actions only.

## Motion

Slow, precise fades (520ms on `cubic-bezier(.2,0,0,1)`); nothing bounces, nothing lifts.

## Start from

`site-portfolio`, `site-personal`, `site-blog` (as a photo journal), `site-store` (for a label).
