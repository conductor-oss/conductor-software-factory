# Material 3

Material Design 3 as specified: the default design language when neither the request nor an app template names one.
Sources in `theme.json`.

## Principles

- **Colour roles, not colours.** Use `--md-sys-color-*` roles (primary, primary-container, secondary-container, the
  five surface containers, outline, error) and the shared `--color-*` names that map onto them. The baseline palette
  comes from one seed; a brand changes the seed, not the roles.
- **Type scale.** Display 57/45/36, headline 32/28/24, title 22/16/14 (medium), body 16/14/12, label 14/12/11.
- **Shape scale.** Extra-small 4 (menus, snackbars, text fields), small 8 (chips), medium 12 (cards), large 16 (FAB),
  extra-large 28 (dialogs, sheets), full (buttons).
- **Elevation is tonal.** Higher surfaces use higher surface containers; shadows only on raised components (FAB,
  elevated cards, menus).
- **State layers.** Hover 8%, focus and press 10% of the content colour over the container.

## Motion

Entering uses emphasized decelerate `cubic-bezier(.05,.7,.1,1)` at 300–500ms; standard `cubic-bezier(.2,0,0,1)` at
150–300ms for small changes; exits are shorter. Reduced motion turns it off.

## Components to reach for

Top app bar, navigation rail or bar with a pill active indicator, filled / tonal / outlined / text buttons, FAB
(`ui-fab`), filter and assist chips, cards, outlined text fields, dialogs at 28px, bottom sheets, snackbars.
