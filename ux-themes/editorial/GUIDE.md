# Editorial

Light, airy and confident: a theme for websites, content, documentation and calm dashboards. It borrows ideas from
Stripe, Notion and Medium (sources in `theme.json`).

## Principles

- **Type leads.** Headlines are light (`--weight-display`, 400) and tightly tracked (`--tracking-display`); body text is
  15px on 1.6; long reading (`ui-prose`) is a serif at 19px with a 680px measure.
- **Whitespace is the layout.** 8px grid, generous section padding (96–128px on desktop, 64px on mobile), cards with
  20–24px of padding.
- **Soft, tinted depth.** Shadows are blue-grey (`--shadow-card`), never pure black; inside dense dashboards, hairlines
  replace them.
- **One saturated accent** for actions and links, on a calm, near-white page.

## Motion

Everything eases out on `cubic-bezier(.25,1,.5,1)`: hover 180ms, cards lift 2px, content reveals 260–420ms rising
12px. Links underline from left to right on hover. Reduced motion turns it off.

## Components to reach for

Sticky translucent top bar, hero with a soft gradient (`ui-hero`), article layout (`ui-prose`, pull quotes), cards with
a lift on hover, pill badges and filter chips, pricing tables, toasts, skeletons.
