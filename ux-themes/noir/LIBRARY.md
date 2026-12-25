# The UX library

Every theme ships the same library: **components** (the controls), **sections** (the blocks a website is made of),
**patterns** (the pages a web app is made of), **section tones**, **brand variations** and **page blueprints** that put
them together. Class names are identical in every theme, so a page changes theme without changing its markup.

- `web/tokens.css`: every colour, size, curve and duration. `web/components.css`: components, sections and patterns.
- `pages/*.html`: the blueprints, in this theme. Open `pages/index.html` to see them all.
- Start every page from the closest blueprint: copy its structure, landmarks and classes, replace the copy and the
  placeholder media. Add a new block only when none here fits, and build it from the tokens with a `ui-` name.

## How a good page is put together

What the builders (WordPress, Squarespace, Wix, Webflow, Framer) and the sites cited for craft (Stripe, Linear,
Vercel, Notion, Raycast) converge on:

- **One idea per section, one primary action per page.** The hero says what it is, for whom, and the one next step.
- **Show the thing.** A product page leads with the product (`ui-mock`, a screenshot, a photo), not an abstraction.
- **Alternate tones** to pace a long page: default → `ui-tone-alt` → default → `ui-tone-inverse` for a metrics band
  → ... → `ui-tone-accent` for the final call to action. Never two accent sections in a row.
- **Proof early:** a logo cloud or a rating right after the hero; testimonials before pricing.
- **Order for a product home:** announcement · header · hero · logos · features (bento or grid) · alternating rows ·
  metrics · testimonials · pricing teaser · FAQ · final CTA · mega footer (`pages/site-saas-home.html`).
- Measure: content `--wide-width` (1240px), reading `--prose-width` (680px), sections `--section-pad`
  (64–128px fluid), display type `--hero-size` (40–76px fluid). Sizes are fluid; nothing needs a breakpoint to scale.

## Section tones

Put one on a `ui-section` (or any block): it re-colours everything inside, components included, at WCAG AA.

| Class | Use |
|---|---|
| (none) | The page's own background. |
| `ui-tone-alt` | A quieter band to separate sections. |
| `ui-tone-inverse` | The other mode's colours: a dark band on a light page (metrics, a statement, a hero over a photo). |
| `ui-tone-accent` | The brand colour as the page: the final call to action, an auth side panel. |

## Brand variations

`<html data-variation="<id>">` swaps the brand colour family (primary, links, focus, selection, accent tone) for one of
the theme's `variations` in `theme.json`, each derived from one brand colour and held to WCAG AA in light and dark.
A project whose brand colour is not among them adds a variation (`"primary": "#..."`) and rebuilds; it never
overrides `--color-primary` by hand.

## Website sections (`ui-*` in `web/components.css`)

| Block | Classes | Variants | Blueprint |
|---|---|---|---|
| Page frame | `ui-site` > header, `main`, footer; `ui-container` (`--prose`) | | all `site-*` |
| Section | `ui-section` (`--tight`, `--flush-top`), `ui-section__head` (`--center`), `ui-section__title`, `ui-eyebrow`, `ui-lead`, `ui-actions` | tones | all |
| Announcement bar | `ui-announce` | | saas-home, store |
| Site header | `ui-site-header` > `ui-site-header__bar` > `ui-brand`, `ui-site-nav`, `ui-site-header__actions`, `ui-menu-toggle` (`data-menu-toggle`) | `--transparent` (over a hero), `--center` | all |
| Hero | `ui-hero`, `ui-hero__title`, `ui-lead`, `ui-hero__media`, `ui-hero__note`, `ui-pill-link` | `--center`, `--split`, `--bleed` (full-bleed media), `--poster` (huge type) | saas-home, store, restaurant, portfolio |
| Media | `ui-media` (`--square`, `--portrait`, `--wide`, `--shot`), `ui-mock` (a product window drawn in the theme) | | all |
| Logo cloud | `ui-logos__title`, `ui-logos` > `ui-logo` | | saas-home, portfolio, event |
| Features | `ui-features` (`--2`, `--4`) > `ui-feature__icon`, `ui-feature__title`, `ui-feature__text` | grid | about, store |
| Bento | `ui-bento` > `ui-bento__cell` (`--wide`, `--half`, `--tall`) | | saas-home |
| Alternating rows | `ui-split` (`--reverse`), `ui-checklist` | | saas-home, restaurant |
| Steps | `ui-steps` > `ui-step` | | services, portfolio |
| Metrics band | `ui-stats` (`--divided`) > `ui-stat__value`, `ui-stat__label` | | saas-home, about |
| Testimonials | `ui-quotes` > `ui-quote` (`blockquote`, `figcaption`); `ui-quote-large`; `ui-stars` | grid, single | saas-home, services |
| Pricing | `ui-pricing` (`--2`) > `ui-plan` (`--featured`, `ui-plan__flag`, `ui-plan__price` with `data-monthly`/`data-yearly`); `ui-compare` | toggle with `data-period` | pricing, event |
| FAQ | `ui-faq` > `details` > `summary` + `div` | | pricing, saas-home |
| Call to action | `ui-cta` (on a toned section), `ui-cta-card` | | most |
| Cards | `ui-cards` (`--2`, `--4`) of `ui-post` (`--featured`), `ui-product`, `ui-person`, `ui-work`, `ui-tile` | | blog, store, about, portfolio |
| Gallery | `ui-gallery` (`--masonry`) | | restaurant, store-product |
| Lists | `ui-menu-list` > `ui-menu-item`; `ui-events` > `ui-event`; `ui-timeline`; `ui-jobs` | | restaurant, event, changelog, about, personal |
| Contact | `ui-contact` (details `dl` beside a `ui-form`), `ui-form__row`, `ui-newsletter` | | contact, services, restaurant |
| Article | `ui-article__head`, `ui-article__title`, `ui-article__body`, `ui-byline` | | article |
| Footer | `ui-footer` > `ui-footer__grid` (`ui-footer__brand` + columns), `ui-footer__legal`, `ui-social` | | all |
| Status page | `ui-status`, `ui-status__code` | | 404, coming-soon |
| Reveal on scroll | `ui-reveal` (the blueprint's script adds `is-visible`; no script, no motion: it shows at once) | | saas-home |

## Web app patterns

| Pattern | Classes | Blueprint |
|---|---|---|
| App shell | `ui-app` > `ui-topbar`, `ui-sidebar` > `ui-nav__link`, `ui-main` | all `app-*` |
| Page header | `ui-breadcrumbs`, `ui-page-header` > `ui-page-header__text`, `ui-page-header__actions`; `ui-tabs` under it | all |
| Alerts | `ui-alert` (`--info`, `--success`, `--warning`, `--danger`) > `ui-alert__icon`, `ui-alert__title`, `ui-alert__actions`; `ui-banner` | dashboard, detail |
| Dashboard | `ui-metrics` > `ui-metric` (`__label`, `__value`, `__trend--up/down`, `ui-spark`); `ui-chart` (`__plot`, `__bar`, `__axis`), `ui-legend`, `ui-gauge` (`style="--gauge-value: 34"`) | dashboard |
| Index (table) | `ui-toolbar` (`__search`, `__end`), `ui-filter` (`aria-pressed`), `ui-bulkbar`, `ui-table-card` > `ui-table` (`ui-num`, `tr[aria-selected]`), `ui-pagination`, `ui-status-dot` | index |
| Detail | `ui-detail` (main + `ui-aside`), `ui-dl`, `ui-feed` | detail |
| Settings | `ui-settings` > `ui-settings__section`, `ui-card__footer`, `ui-savebar`, `ui-danger-zone` | settings |
| Forms | `ui-form`, `ui-fieldset`, `ui-field` (`__hint`, `__error`, `aria-invalid`), `ui-radio-cards` > `ui-radio-card`, `ui-dropzone`, `ui-stepper` (wizard) | sign-up, contact |
| Auth | `ui-auth` (`--split`) > `ui-auth__panel` > `ui-auth__card`, `ui-divider` | sign-in, sign-up |
| Onboarding and states | `ui-setup` > `ui-setup__item` (`data-done`, `aria-current="step"`); `ui-empty`; `ui-error-card`; `ui-skeleton` | onboarding |
| Board | `ui-board` > `ui-board__col` > `ui-board__card` (`aria-grabbed`) | board |
| List-detail | `ui-split-view` > `__list` > `__item` (`aria-selected`, `data-unread`), `__detail` | inbox |
| Billing | `ui-usage`, `ui-progress` (`--warning`, `--danger`), invoices in `ui-table` | billing |
| Overlays | `ui-dialog`, `ui-sheet`, `ui-menu`, `ui-tooltip`, `ui-toast`, `ui-command` (components) | — |

## Blueprints

Websites: `site-saas-home`, `site-pricing`, `site-about`, `site-contact`, `site-blog`, `site-article`, `site-changelog`,
`site-portfolio` (agency), `site-restaurant`, `site-store`, `site-store-product`, `site-event`, `site-services`
(local business), `site-personal` (CV), `site-404`, `site-coming-soon`.

Web apps: `app-dashboard`, `app-index`, `app-detail`, `app-settings`, `app-sign-in`, `app-sign-up` (wizard),
`app-onboarding` (setup guide, empty, error, loading), `app-board`, `app-inbox`, `app-billing`.

Which to start from, by kind of site: a software product → saas-home, pricing, about, blog, changelog, contact; an
agency or portfolio → portfolio, about, contact; a shop → store, store-product; a restaurant or venue → restaurant; a
conference → event; a clinic, studio or trade → services; a person → personal; a publication → blog, article.
