# UX themes

A UX theme is the design system an app is designed and built in: not only colours, but type, spacing, radii, depth,
motion curves and durations, and a full set of components with their hover, pressed, focus, loading, empty and error
states. Themes live in their own folder, `ux-themes/`, apart from the app templates that use them.

## The themes

| Theme | Personality | Borrows ideas from |
|---|---|---|
| `precision` | Dark-first, crisp and fast: dense, keyboard-first work tools, hairlines over shadows, a command palette | Linear, Vercel Geist, Raycast |
| `editorial` | Light, airy and confident: light display type, generous whitespace, tinted soft shadows, a serif for reading | Stripe, Notion, Medium |
| `fluid` | Native, calm and tactile: the system font at HIG sizes, 44px targets, translucent bars, capsules, springs | Apple Human Interface Guidelines, Things 3 |
| `warm` | Friendly and rounded: cream and coral, chunky tactile buttons, image-first cards, bouncy feedback | Airbnb, Headspace, Duolingo |
| `material-3` | Material Design 3 as specified: colour roles, type and shape scales, tonal elevation, state layers | Material Design 3 |
| `factory-ui` | Neutral and dependable business software | Vercel Geist, Stripe dashboard |
| `noir` | Monochrome and image-first: photography, portfolios, architecture, fashion; square, hairlines, huge grotesque | Swiss International Style, Pentagram, WordPress Twenty Twenty-Five |
| `atelier` | Quiet luxury: hospitality, restaurants, hotels, craft; ivory and ink, a display serif, small spaced capitals | Aesop, Kinfolk, Squarespace's hospitality templates |
| `bold` | Neo-brutalist: creators, agencies, launches; 2px outlines, flat colour, hard shadows that press flat | Gumroad, Nielsen Norman Group on neobrutalism |
| `civic` | Plain and trustworthy: public services, health, finance; 19px text, yellow focus, square buttons with a base | GOV.UK Design System, USWDS, NHS service manual |
| `ops` | Dense, status-led data console: monitoring, incidents, trading, logistics, back offices; 28px rows, tabular mono figures, 2px corners, status shapes | IBM Carbon, Grafana, Bloomberg Terminal |
| `serene` | Soft and reassuring consumer health and wellbeing: sleep, fitness, care; lavender and mint, pills, borderless floating cards, slow motion | Calm, Oura, One Medical |
| `legible` | AAA accessibility for every reader: older people, low vision, kiosks; every text pair 7:1, Atkinson Hyperlegible at 18px, 48px targets, a double focus ring | Atkinson Hyperlegible (Braille Institute), WCAG 2.2 AAA, BBC GEL |

Each borrows ideas and measured values (sources in its `theme.json`), never a product's brand colours, logo or name.
`ux-themes/<id>/preview/light.png` and `dark.png` show each theme on the same app screen; `site-light.png` and
`site-dark.png` show it on the same website home page.

## What a theme holds

`ux-themes/<id>/`:

- `theme.json`: its personality, what it borrows from which products (with sources), and its tokens: shared ones
  (fonts, type scale, weights, tracking, spacing, radii, control sizes, motion durations and easings, blur, z-index)
  and the colours and shadows for light and dark.
- `theme.css` (optional): its own flourishes on top of the shared components (Precision's glowing command palette,
  Fluid's capsules and grouped lists, Warm's tactile buttons, Material's pill indicators and state layers). It uses only
  tokens: a colour it needs is a token in `theme.json` (Fluid's `color-field` fill, Material's `color-state-*` layers).
- Optional keys in `theme.json`: `minContrast` (the ratio every text pair holds, 4.5 by default, Legible's 7), `focus`
  (`highlight` for a GOV.UK-style focus whose pair is `color-on-focus` on `color-focus`; `fixed` when variations keep
  the theme's focus colours), `textSurfaces` and `textPairs` (surfaces and pairs the theme's own CSS paints text on,
  added to the contrast check: Material's `md-sys-color-surface-container-low` cards).
- `GUIDE.md`: how to design with it: principles, motion, which components to reach for.
- Built by `python3 scripts/build_ux_themes.py` from those (edit the sources, then build):
  - `web/tokens.css`: the tokens, dark under `prefers-color-scheme` and `[data-theme="dark"]`, with `color-scheme`
    set to the mode the page wears (so native controls match), and the `@font-face` rules for the theme's fonts;
  - `web/fonts/`: the web fonts the theme names, from the library in `_shared/fonts/` (Fontsource packages, pinned in
    `fonts.json`, latin subsets, SIL Open Font License, licences beside them). Keep the folder beside tokens.css (a
    template copies the theme's whole `web/` folder); `font-display: swap` shows the next font in the stack until a
    file arrives, and a missing file leaves that fallback, never invisible text. Before this, no theme loaded a font,
    so Atelier wore Georgia and Bold wore Helvetica on any machine without them installed;
  - `web/components.css`: the shared components (`ux-themes/_shared/components.css`) and `theme.css`;
  - `react/index.tsx`: the React components (`Button`, `TextField`, `Switch`, `Segmented`, `Tabs`, `Card`, `List`,
    `Badge`, `Avatar`, `Kbd`, `Progress`, `Skeleton`, `Empty`, `TopBar`, `Sidebar`, `Dialog`, `Sheet`, `Toast`,
    `CommandPalette`);
  - `flutter/tokens.dart`: the same tokens as `UxTokens` and a `uxTheme(Brightness)`, the same names in every theme,
    with the font families as names (`fontSans`, `fontSansFallback`): an app that declares the font in `pubspec.yaml`
    gets it, one that does not gets the platform font. A stack that starts with the platform font (Fluid) is the
    platform font in Flutter too;
  - `preview/`: the showcase page and its screenshots.

Class names (`ui-<name>`, `ui-<name>--<variant>`) and token names are the same in every theme, so an app changes
theme without changing its markup or its code.

## The library: sections, patterns, tones, variations and blueprints

Every theme ships the same library on top of its components, listed in `ux-themes/_shared/LIBRARY.md` (copied into
each theme as `LIBRARY.md`):

- **Website sections** (`_shared/sections.css`): announcement bar, site header with a mobile menu, heroes (centred,
  split, full-bleed, poster), media frames and a product-window mock, logo cloud, feature grids, bento, alternating rows,
  steps, a metrics band, testimonials, pricing with a period toggle and a comparison table, FAQ, calls to action, cards
  of posts, products, people and work, galleries, menus, events, timelines, jobs, contact, newsletter, article, footer
  and status pages. They are the blocks WordPress Twenty Twenty-Five's patterns, Squarespace's sections and the home pages
  of Stripe, Linear, Vercel and Notion are made of.
- **Web-app patterns** (`_shared/patterns.css`): page header with breadcrumbs, alerts, metric cards with sparklines,
  charts, a gauge, the index toolbar with filters, bulk actions and pagination, detail with an aside, settings with a
  save bar and a danger zone, forms, a wizard stepper, a drop zone, radio cards, auth, a setup guide, a board, a
  list-detail inbox, billing usage, error cards; the app shell folds to a phone layout under 860px. They follow the
  documented patterns of Shopify Polaris, GitHub Primer, IBM Carbon, Atlassian and Vercel Geist.
- **Site sizes**: `--wide-width`, `--prose-width`, `--gutter`, `--section-pad`, `--hero-size`, `--heading-size` and
  `--lead-size`, fluid between phone and desktop (defaults in `scripts/build_ux_themes.py`, `SITE_TOKENS`, measured from
  Stripe, Linear and WordPress Twenty Twenty-Five; a theme overrides any in its `tokens`).
- **Section tones**, as Squarespace's section colour themes and WordPress's section styles: `ui-tone-alt` (a quieter
  band), `ui-tone-inverse` (the other mode's colours), `ui-tone-accent` (the brand colour as the page). The build derives
  every tone from the theme's own colours.
- **Brand variations**: `variations` in `theme.json`, each one brand colour (`"primary": "#..."`) from which the build
  derives the primary family, links, focus, selection and the accent tone in light and dark;
  `<html data-variation="<id>">` wears one. Every theme has three.
- **Page blueprints** (`_shared/pages/`, built into `<theme>/pages/` and the theme's `pages/index.html`): 16 website
  pages (product home, pricing, about, contact, blog, article, changelog, portfolio, restaurant, store, product,
  event, local services, personal, 404, coming soon) and 10 web-app screens (dashboard, index, detail, settings, sign
  in, sign-up wizard, onboarding and states, board, inbox, billing), built only from the library. Agents start every
  page from the closest one. The console's theme chooser links to them (`/api/theme-file/<id>/pages/index.html`).

**Every text pair is held to WCAG AA by the build** (or the theme's `minContrast`): `color-text`, `-text-muted`,
`-text-subtle`, `-link` and `-primary-text` on every surface token (`bg`, `surface`, `surface-2`, `surface-3`, `field`,
`sidebar`, `overlay-surface`, `topbar`, `hover-solid`, translucent ones composited over the page and over a quieter
band), text on a selected row, the status colours on the page and on their own tints, the primary as text on its tint,
the on-colours of buttons, toasts, tooltips and the secondary container, and the focus ring at 3:1, in light, dark,
every section tone and every variation. A theme below it does not build, and neither does one whose components use a
`var()` its tokens do not define or paint a colour literal instead of a token (`css_problems`). The build held eight
pairs before the audit of 2026-12-04, so themes shipped hint text at 1.9:1 and badges at 2.2:1.

`color-primary-text` is the primary as text (a primary badge, a pressed chip, an avatar, a step number): the build
derives it, the primary itself where that reads, else the nearest colour that does. A bright brand (Bold's pink, a
yellow variation) stays the fill, with dark text on it. In a section tone, status colours and tints follow the tone's
text colour, so a badge in an accent band reads.

## How a run uses one

- **Chosen when a project starts.** The build and product forms have a **UX theme** field (the `theme` input of the
  `swarm_coder` and `product` workflows), for new projects only, like the template: code that exists keeps the theme it
  was built in, and the console and setup refuse another.
- **Otherwise:** the theme the tree already wears (a product hand-over's), else the app template's (web apps
  `factory-ui`, websites `editorial`, mobile apps `fluid`), else, for a product run, `material-3`.
- **In the tree:** setup writes it as `.ux-theme/` (everything but the previews). A fresh scaffold also gets its files
  where the template says (`web/src/styles`, `lib/theme`, ...).
- **In the prompts:** the plan, the product team and QA are told the theme, to read `.ux-theme/GUIDE.md` and
  `.ux-theme/LIBRARY.md`, and to start each page or screen from the closest blueprint in `.ux-theme/pages/`. A
  product's mocks start their `product/ux/tokens.css` from the theme's tokens and are drawn with its components.
- **Checked:** with a template, `template-conforms` holds the app to the theme's tokens; without one,
  `design-matches-theme` does: every theme token defined with its value, no colour outside the theme.

## An enterprise's own themes

`UX_THEMES_DIRS` in `.env` names folders of themes (several, separated by `:`), read before the bundled ones; a
theme with the same id replaces the bundled one. A new theme is a folder with a `theme.json` (and optionally
`theme.css` and `GUIDE.md`); build it with `scripts/build_ux_themes.py` from a checkout that holds it under
`ux-themes/`, or copy the built files.
