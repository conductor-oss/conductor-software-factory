# Serene

Soft, calm and reassuring: for consumer health and wellbeing — sleep, meditation, fitness, therapy, care and
appointments, period and pregnancy tracking, habit and money-wellbeing apps. People open it when they are tired,
anxious or unwell; it should lower their pulse, not raise it. It borrows from Calm, Oura and One Medical (sources in
`theme.json`).

## Principles

- **One calm thing at a time.** Few elements per screen, 24-64px between groups, a 1120px content width. One clear
  next step, as a pill button.
- **Soft, not vague.** Rounded everything (20px cards, 28px dialogs, pills for buttons, tabs and badges), cards that
  float on lavender-tinted shadows with no border, a soft wash behind the hero. Text stays at AA: soft colours never mean
  faint words.
- **Progress as reassurance.** A score is a ring with one number in it (`ui-gauge`), contributors are thick rounded bars
  (`ui-progress`), streaks and milestones are badges, never red unless something needs care.
- **Gentle motion.** 180-420ms with a slow ease-out, entrances that rise 12px; reduced motion turns it off.
- **Plain, kind words.** "Your sleep was shorter than usual", not "Sleep deficit detected". Errors say what to do next.
- Figtree at 16px on 1.6, headings in the same face at 600-700.
- Variations: `mint`, `peach`, `sky`.

## Start from

`app-onboarding` (a gentle setup), `app-dashboard` (today's score and trends), `app-sign-up`, `site-services`
(a clinic or a coach), `site-saas-home` (an app's landing page), `site-event` (a class or a retreat).
