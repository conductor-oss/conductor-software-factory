# Warm

Friendly, rounded and encouraging: the theme for consumer apps (habits, learning, travel, wellbeing, shopping). It
borrows ideas from Airbnb, Headspace and Duolingo (sources in `theme.json`).

## Principles

- **Rounded everything.** A rounded typeface; 14px controls, 20px cards, 24px sheets, pill chips and badges. No sharp
  corner anywhere.
- **Warm colour, used for joy.** Cream background, coral for the one primary action, sunny yellow for highlights,
  green for success; pastel tints (12%) behind icons and empty states.
- **Tactile.** Buttons have a solid lip (`--shadow-primary`) and press down into it; cards lift 3px on hover.
- **Image first.** Cards lead with an image or illustration (`ui-card__media`); empty and success states use one too.

## Motion

Bouncy: `--ease-spring` at 280–420ms; press 0.96; achievements (a streak, a completed lesson) play `ui-celebrate`
once. Celebrations are rare and earned. Reduced motion turns them off.

## Components to reach for

Image-first cards, a pill search bar, progress bars and streak counters, a bottom tab bar, friendly illustrated empty
states, an onboarding stepper, chunky primary buttons, toasts with an icon.
