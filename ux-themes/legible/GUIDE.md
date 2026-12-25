# Legible

Unmistakable: every word readable and every control findable by every reader — older people, people with low vision
or dyslexia, people on a kiosk in sunlight, people using a screen magnifier, a keyboard or a switch. For benefits and
healthcare portals, pharmacies, libraries, transport and ticketing, education, banking for older customers, and any
service that must work for everyone. It borrows from the Braille Institute's Atkinson Hyperlegible, WCAG 2.2 AAA and
the BBC's GEL accessibility guidance (sources in `theme.json`).

## Principles

- **AAA contrast, enforced.** `"minContrast": 7` in `theme.json`: the build refuses any text pair below 7:1 in light,
  dark, every section tone and every variation. Field and card borders are 2px at 4.5:1 or more.
- **Letters that cannot be confused.** Atkinson Hyperlegible Next at 18px on 1.6 (I, l and 1; O and 0; b, d, p and q
  are all distinct), headings at 700-800, the Mono cut for codes and reference numbers.
- **Big, obvious targets.** Controls are 48px (44px small), checkboxes 24px, rows 56px; buttons have borders, links
  are always underlined (thicker on hover), the current page and tab are underlined, not only coloured.
- **Focus you cannot miss.** A double ring on every focusable thing: a near-black ring with a yellow halo in light mode,
  a yellow ring with a black halo in dark, so it shows on any colour. Variations keep it.
- **Nothing moves, nothing is see-through.** Motion durations are 0-1ms, skeletons do not shimmer, bars and overlays
  are opaque, no blur. Forced colours (Windows contrast themes) keep borders and focus.
- **Never colour alone.** Status is a word with a bordered badge; errors are a message beside the field.
- Variations: `forest`, `plum`, `black`.

## Start from

`site-services` (a service start page), `site-contact`, `site-article` (guidance), `app-sign-in`, `app-sign-up`
(one question per step), `app-settings`.
