#!/usr/bin/env python3
"""Build every UX theme in ux-themes/ from its theme.json (docs/UX_THEMES.md).

One source per theme, so the web and the mobile implementations never drift apart:

  ux-themes/<id>/theme.json   tokens (shared, light, dark), personality, what it borrows and from where
  ux-themes/<id>/theme.css    the theme's own flourishes, after the shared components (optional)
  ux-themes/<id>/GUIDE.md     how to design with it (written by hand)

are turned into

  web/tokens.css        :root tokens, dark under prefers-color-scheme and [data-theme="dark"]
  web/components.css    ux-themes/_shared/components.css, then theme.css
  react/index.tsx       ux-themes/_shared/react/index.tsx
  flutter/tokens.dart   the same tokens as Dart constants, and a ThemeData for light and dark
  preview/light.html, preview/dark.html, preview/light.png, preview/dark.png   the showcase, rendered

Usage: python3 scripts/build_ux_themes.py [theme-id ...] [--no-preview]
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
THEMES = ROOT / "ux-themes"
SHARED = THEMES / "_shared"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
HEX = re.compile(r"^#([0-9a-fA-F]{6})([0-9a-fA-F]{2})?$")
RGBA = re.compile(r"^rgba?\(\s*(\d+)\s*[, ]\s*(\d+)\s*[, ]\s*(\d+)\s*(?:[,/]\s*([\d.]+%?))?\s*\)$")
PLAIN = re.compile(r"^\s*([\d.]+)(px)?\s*$")


def css_block(selector: str, tokens: dict) -> str:
    return selector + " {\n" + "".join(f"  --{k}: {v};\n" for k, v in tokens.items()) + "}\n"


# The sizes a website lays out with (sections, widths, fluid display type), measured from the sites people cite for
# craft: Stripe's content is 1264px wide with 80px sections, Linear's 1344px with a 624px prose column, WordPress
# Twenty Twenty-Five's 645/1340px with fluid steps up to clamp(70px, 10vw, 140px) (docs/UX_THEMES.md, "Sites").
# A theme overrides any of them in its "tokens".
SITE_TOKENS = {
    "wide-width": "1240px",
    "prose-width": "680px",
    "gutter": "clamp(16px, 4vw, 32px)",
    "section-pad": "clamp(64px, 9vw, 128px)",
    "section-pad-sm": "clamp(40px, 6vw, 72px)",
    "hero-size": "clamp(40px, 6.2vw, 76px)",
    "heading-size": "clamp(28px, 3.6vw, 46px)",
    "lead-size": "clamp(17px, 1.5vw, 21px)",
    "radius-media": "16px",
    "gauge-value": "50",  # a gauge's default; each gauge sets its own inline (style="--gauge-value: 34")
}

# --- Colour arithmetic: the build derives every colour a section tone or a brand variation needs from the theme's
# own values, and holds each to WCAG AA (4.5:1), so a tone or a brand colour can never ship unreadable text. ---

def _rgb(c: str) -> tuple[int, int, int] | None:
    m = HEX.match(c.strip())
    if m:
        h = m.group(1)
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    m = RGBA.match(c.strip())
    if m and (m.group(4) in (None, "1")):
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    return None


def _hex(rgb) -> str:
    return "#" + "".join(f"{max(0, min(255, round(v))):02X}" for v in rgb)


def _alpha(c: str, a: float) -> str:
    r, g, b = _rgb(c) or (0, 0, 0)
    return f"rgba({r}, {g}, {b}, {a:g})"


def _mix(a: str, b: str, t: float) -> str:
    """``a`` moved toward ``b`` by ``t`` (0..1)."""
    x, y = _rgb(a), _rgb(b)
    return _hex(tuple(x[i] + (y[i] - x[i]) * t for i in range(3)))


def luminance(c: str) -> float:
    def f(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = _rgb(c)
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _readable(c: str, on: str, ratio: float = 4.5) -> str:
    """``c``, darkened or lightened toward the side away from ``on`` until it reads on ``on`` at ``ratio``."""
    toward = "#000000" if luminance(on) > 0.18 else "#FFFFFF"
    out = c
    for step in range(0, 21):
        out = _mix(c, toward, step / 20)
        if contrast(out, on) >= ratio:
            return out
    return toward


def _on(c: str) -> str:
    """White or near-black, whichever reads better on ``c``."""
    return "#FFFFFF" if contrast("#FFFFFF", c) >= contrast("#111111", c) else "#111111"


def _solid(c: str, under: str) -> str | None:
    """``c`` as the opaque colour it paints over ``under`` (a translucent token composited), or None."""
    v = c.strip()
    m = HEX.match(v)
    if m:
        h = m.group(1)
        rgb, a = (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)), (int(m.group(2), 16) / 255 if m.group(2) else 1.0)
    else:
        m = RGBA.match(v)
        if not m:
            return None
        rgb = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        x = m.group(4)
        a = 1.0 if x is None else (float(x[:-1]) / 100 if x.endswith("%") else float(x))
    if a >= 1:
        return _hex(rgb)
    base = _rgb(_solid(under, "#FFFFFF") or "#FFFFFF")
    return _hex(tuple(rgb[i] * a + base[i] * (1 - a) for i in range(3)))


def _readable_on_all(c: str, surfaces: list[str], ratio: float = 4.5) -> str:
    """``c``, moved the least toward black (light surfaces) or white (dark ones) until it reads on every surface."""
    if not surfaces:
        return c
    toward = "#000000" if sum(luminance(s) for s in surfaces) / len(surfaces) > 0.18 else "#FFFFFF"
    for step in range(0, 101):
        out = _mix(c, toward, step / 100)
        if min(contrast(out, s) for s in surfaces) >= ratio:
            return out
    return toward


def primary_text(c: dict, ratio: float = 4.5) -> str:
    """The primary as text (a primary badge, a pressed chip, an avatar, a step number, a feature icon): the primary
    itself where it reads at AA on the page, the surfaces and its own soft tint, else the nearest colour that does. A
    bright brand (Bold's pink, a yellow variation) is a fill with dark text on it, never text on the page: Bold's
    primary badge read 2.5:1 on its page until this token (UX theme audit, 2026-12-04)."""
    return _readable_on_all(_solid(c["color-primary"], c["color-bg"]), _text_grounds(c, "color-primary-soft"), ratio)


def _text_grounds(c: dict, tint: str | None = None) -> list[str]:
    """Every opaque colour text sits on in a palette: each surface (translucent ones over the page) and, given a tint,
    that tint over the page, the surface and the quieter surface (a badge in a card, in a quieter band)."""
    bg = c["color-bg"]
    # a translucent surface (a field, a bar) over the page and over a quieter band
    unders = [bg] + ([_solid(c["color-surface-2"], bg)] if "color-surface-2" in c else [])
    grounds = [_solid(c[k], u) for k in SURFACES if k in c for u in unders]
    if tint and c.get(tint):
        grounds += [_solid(c[tint], _solid(c[k], bg)) for k in ("color-bg", "color-surface", "color-surface-2") if k in c]
    return [g for g in grounds if g]


def brand(primary: str, base: dict, dark: bool, ratio: float = 4.5) -> dict:
    """The primary family from one brand colour (a variation's ``primary``). In light mode the brand colour stays the
    fill wherever white or near-black reads on it at AA (a yellow brand is a yellow button with dark text, as Bold's own
    pink is), else it is darkened until it does; in dark mode it is lightened until it reads on the page. Text in the
    brand colour is ``color-primary-text`` and ``color-link``, each held to AA on the page; the focus ring to 3:1."""
    bg, surface = base["color-bg"], base["color-surface"]
    p = primary
    if dark:
        p = _readable(primary, bg, ratio)
    elif max(contrast("#FFFFFF", p), contrast("#111111", p)) < ratio:
        p = _readable(primary, bg, ratio)
    on = _on(p)
    if contrast(on, p) < ratio:  # a mid-tone brand: darken (light mode) or lighten (dark mode) until a button reads
        p = _readable(p, on, ratio)
    hover = _mix(p, "#000000" if not dark else "#FFFFFF", 0.12)
    if contrast(on, hover) < ratio:
        hover = _readable(hover, on, ratio)
    out = {
        "color-primary": p, "color-primary-hover": hover, "color-on-primary": on,
        "color-link": _readable_on_all(p, _text_grounds(base), ratio),
        "color-focus": _readable(p, bg, 3.0), "color-focus-soft": _alpha(p, 0.22), "color-primary-soft": _alpha(p, 0.16 if dark else 0.1),
        "color-selected": _alpha(p, 0.14 if dark else 0.08), "color-selection": _alpha(p, 0.3 if dark else 0.18),
        "color-secondary-container": _mix(surface, p, 0.22 if dark else 0.1),
        "color-on-secondary-container": _readable(p, _mix(surface, p, 0.22 if dark else 0.1), ratio),
    }
    out["color-primary-text"] = primary_text({**base, **out}, ratio)
    return out


def min_contrast(theme: dict) -> float:
    """The contrast every text pair holds: WCAG AA (4.5:1), or the theme's own "minContrast" (Legible's AAA, 7:1)."""
    return float(theme.get("minContrast") or 4.5)


def derive(theme: dict) -> dict:
    """The theme with the colours the build derives added to light and dark where theme.json does not set them."""
    light = dict(theme["light"])
    dark = dict(theme["dark"])
    ratio = min_contrast(theme)
    if "color-primary-text" not in light:
        light["color-primary-text"] = primary_text(light, ratio)
    if "color-primary-text" not in dark:
        dark["color-primary-text"] = primary_text({**light, **dark}, ratio)
    return {**theme, "light": light, "dark": dark}


def variation_colours(theme: dict, var: dict, mode: str) -> dict:
    base = {**theme["light"], **(theme["dark"] if mode == "dark" else {})}
    out = {}
    if var.get("primary"):
        out.update(brand(var["primary"], base, mode == "dark", min_contrast(theme)))
        if theme.get("focus") in ("highlight", "fixed"):  # the theme's own focus (Civic's yellow, Legible's ring) stays
            out.pop("color-focus", None)
            out.pop("color-focus-soft", None)
    out.update(var.get(mode) or {})
    return out


def tone_colours(theme: dict, mode: str) -> dict[str, dict]:
    """The section tones (a site's sections alternate between them, as Squarespace's ten section themes and WordPress's
    section styles do): ``alt`` a quieter band, ``inverse`` the other mode's colours, ``accent`` the brand colour as
    the page. Each holds the theme's text pairs at AA."""
    light, dark = theme["light"], {**theme["light"], **theme["dark"]}
    here, other = (light, dark) if mode == "light" else (dark, light)
    alt = {"color-bg": here["color-surface-2"], "color-surface": here["color-surface"]}
    # Every colour the other mode sets, the theme's own included (Material's surface-container cards drew light cards
    # with dark-mode text in an inverse band when only color-* keys were copied).
    inverse = {k: other[k] for k in light if k in other and (k.startswith("color-") or _rgb(str(other[k])) is not None
                                                             or RGBA.match(str(other[k]).strip()))}
    p, on = here["color-primary"], here["color-on-primary"]
    p_rgb = _rgb(p)
    accent = {}
    if p_rgb and _rgb(on):
        # Cards and fields inside the accent tone step away from the text colour, so text on them reads better
        # than on the band itself, never worse.
        away = "#000000" if luminance(on) > luminance(p) else "#FFFFFF"
        accent = {
            "color-bg": p, "color-surface": _mix(p, away, 0.12), "color-surface-2": _mix(p, away, 0.18),
            # a menu, a dialog, a sticky bar or a sidebar inside the band keeps its text readable too
            "color-surface-3": _mix(p, away, 0.24), "color-overlay-surface": _mix(p, away, 0.12),
            "color-sidebar": _mix(p, away, 0.06), "color-topbar": p,
            "color-text": on,
            "color-border": _alpha(on, 0.22), "color-border-strong": _alpha(on, 0.4), "color-card-border": _alpha(on, 0.18),
            "color-link": on, "color-primary": on, "color-primary-hover": _soften(on, p, 0.12, [p], min_contrast(theme)), "color-on-primary": p,
            "color-primary-text": on, "color-secondary-container": _mix(p, away, 0.18), "color-on-secondary-container": on,
            # tints step away from the text colour, as the surfaces do, so a badge in the band reads better, not worse
            "color-primary-soft": _alpha(away, 0.16), "color-focus": on, "color-hover": _alpha(away, 0.1),
            "color-hover-solid": _mix(p, away, 0.1), "color-field": _mix(p, away, 0.08), "color-selected": _alpha(away, 0.14),
            "shadow-primary": "none",
        }
        # Quieter text is the text colour softened toward the band only as far as it still reads on every surface of
        # the band; status colours in the band are the text colour (green on a coral band read 1.9:1), the soft tints
        # its tint. Fixed alphas (0.86, 0.74) left muted text at 3.9:1 on a mid-tone brand.
        grounds = [accent[k] for k in ("color-bg", "color-surface", "color-surface-2", "color-surface-3", "color-sidebar",
                                       "color-overlay-surface", "color-hover-solid", "color-field")]
        accent["color-text-muted"] = _soften(on, p, 0.16, grounds, min_contrast(theme))
        accent["color-text-subtle"] = _soften(on, p, 0.3, grounds, min_contrast(theme))
        for k in ("color-success", "color-warning", "color-danger"):
            accent[k], accent[f"{k}-soft"] = on, _alpha(away, 0.16)
        accent["color-on-danger"] = p
        if "color-on-focus" in here:
            accent["color-on-focus"] = p
        for k in theme.get("textSurfaces") or []:  # a theme's own card surface is the band's card surface
            accent[k] = accent["color-surface"]
    return {"alt": alt, "inverse": inverse, "accent": accent}


def _soften(c: str, toward: str, most: float, grounds: list[str], ratio: float = 4.5) -> str:
    """``c`` moved toward ``toward`` by up to ``most``, as far as it still reads at AA on every ground."""
    best = c
    for step in range(1, int(most * 100) + 1):
        out = _mix(c, toward, step / 100)
        if min(contrast(out, g) for g in grounds) < ratio:
            break
        best = out
    return best


def _scoped(selector: str, tokens: dict, indent: str = "") -> str:
    return "\n".join(indent + line for line in css_block(selector, tokens).splitlines()) + "\n"


FONTS = SHARED / "fonts"


def _families(stack: str) -> list[str]:
    return [f.strip().strip("'\"") for f in str(stack or "").split(",") if f.strip()]


def theme_fonts(theme: dict) -> list[str]:
    """The web fonts the theme names that the library ships (``_shared/fonts/fonts.json``), in the order named. A theme
    named Inter, Cormorant Garamond or Archivo Black and loaded none of them, so every app wore whatever the machine had:
    the same theme looked like itself on one laptop and like Times or Helvetica on the next (UX theme audit, 2026-12-04)."""
    library = json.loads((FONTS / "fonts.json").read_text(encoding="utf-8"))
    named: list[str] = []
    for key, value in theme["tokens"].items():
        if key.startswith("font-"):
            named += [f for f in _families(value) if f in library and f not in named]
    return named


def font_faces(theme: dict) -> str:
    """``@font-face`` rules for the theme's fonts, served from ``fonts/`` beside tokens.css (the build copies the files
    there, and a template copies the theme's whole ``web/`` folder). ``font-display: swap`` shows the fallback named
    next in the stack until the file arrives; a file that is missing leaves the fallback, never invisible text."""
    library = json.loads((FONTS / "fonts.json").read_text(encoding="utf-8"))
    out = []
    for family in theme_fonts(theme):
        spec = library[family]
        for face in spec["faces"]:
            out.append("@font-face {\n"
                       f"  font-family: \"{family}\";\n  font-style: normal;\n  font-weight: {face['weight']};\n"
                       "  font-display: swap;\n"
                       f"  src: url(\"fonts/{face['file']}\") format(\"woff2\");\n"
                       f"  unicode-range: {spec['unicodeRange']};\n}}\n")
    return "".join(out)


def copy_fonts(theme_dir: Path, theme: dict) -> list[str]:
    library = json.loads((FONTS / "fonts.json").read_text(encoding="utf-8"))
    dest = theme_dir / "web" / "fonts"
    if dest.exists():
        shutil.rmtree(dest)
    families = theme_fonts(theme)
    if not families:
        return []
    (dest / "licenses").mkdir(parents=True)
    made = []
    for family in families:
        spec = library[family]
        for face in spec["faces"]:
            if not (dest / face["file"]).exists():
                shutil.copy(FONTS / face["file"], dest / face["file"])
                made.append(face["file"])
        shutil.copy(FONTS / spec["licenseFile"], dest / spec["licenseFile"])
    (dest / "README.md").write_text(
        "# Fonts\n\nThe web fonts this theme names, loaded by `../tokens.css` (`@font-face`, `font-display: swap`). Keep this\n"
        "folder beside tokens.css. Each is under the SIL Open Font License 1.1 (`licenses/`); from Fontsource:\n\n"
        + "".join(f"- {f}: `{library[f]['package']}`\n" for f in families), encoding="utf-8")
    return made


def tokens_css(theme: dict) -> str:
    light = {**SITE_TOKENS, **theme["tokens"], **theme["light"]}
    head = (f"/* {theme['name']} — UX theme tokens, built by scripts/build_ux_themes.py from theme.json: edit that file,\n"
            "   not this one. Every colour, size, curve and duration an app uses comes from here.\n"
            "   Fonts: the @font-face rules below load fonts/ beside this file (keep the folder with it).\n"
            "   Section tones: class ui-tone-alt | ui-tone-inverse | ui-tone-accent on a section.\n"
            "   Brand variations: <html data-variation=\"<id>\"> (theme.json \"variations\"). */\n")
    # color-scheme follows the mode the page wears, not the machine's: a page forced dark on a light machine drew light
    # native controls (select menus, checkboxes, scrollbars, autofill) on its dark surfaces.
    out = head + font_faces(theme) + css_block(":root", light).replace(" {\n", " {\n  color-scheme: light;\n", 1)
    out += "\n@media (prefers-color-scheme: dark) {\n"
    out += _scoped(':root:not([data-theme="light"])', theme["dark"], "  ").replace(" {\n", " {\n    color-scheme: dark;\n", 1) + "}\n\n"
    out += css_block(':root[data-theme="dark"]', theme["dark"]).replace(" {\n", " {\n  color-scheme: dark;\n", 1)
    # Brand variations: light under :root[data-variation], dark the same way as the theme's own dark.
    for vid, var in (theme.get("variations") or {}).items():
        sel = f'[data-variation="{vid}"]'
        out += f"\n/* Variation: {var.get('name') or vid} */\n" + css_block(f":root{sel}", {**(var.get("tokens") or {}),
                                                                               **variation_colours(theme, var, "light")})
        dark = variation_colours(theme, var, "dark")
        out += "@media (prefers-color-scheme: dark) {\n" + _scoped(f':root{sel}:not([data-theme="light"])', dark, "  ") + "}\n"
        out += css_block(f':root{sel}[data-theme="dark"]', dark)
    # Section tones, for each mode. Variations change the primary, so accent follows the theme's own primary only
    # where no variation is set; a variation's accent tone is emitted with it.
    for tone, tokens in tone_colours(theme, "light").items():
        if not tokens:
            continue
        body = {**tokens}
        out += f"\n/* Section tone: {tone} */\n" + css_block(f".ui-tone-{tone}", body)
    dark_tones = tone_colours(theme, "dark")
    out += "@media (prefers-color-scheme: dark) {\n"
    for tone, tokens in dark_tones.items():
        if tokens:
            out += _scoped(f':root:not([data-theme="light"]) .ui-tone-{tone}', tokens, "  ")
    out += "}\n"
    for tone, tokens in dark_tones.items():
        if tokens:
            out += css_block(f':root[data-theme="dark"] .ui-tone-{tone}', tokens)
    # A variation's inverse and accent tones carry its brand colour, not the theme's.
    for vid, var in (theme.get("variations") or {}).items():
        vt = {**theme, "light": {**theme["light"], **variation_colours(theme, var, "light")},
              "dark": {**theme["dark"], **variation_colours(theme, var, "dark")}}
        root = f':root[data-variation="{vid}"]'
        for tone in ("inverse", "accent"):
            out += css_block(f"{root} .ui-tone-{tone}", tone_colours(vt, "light")[tone])
            dark = tone_colours(vt, "dark")[tone]
            out += ("@media (prefers-color-scheme: dark) {\n"
                    + _scoped(f'{root}:not([data-theme="light"]) .ui-tone-{tone}', dark, "  ") + "}\n")
            out += css_block(f'{root}[data-theme="dark"] .ui-tone-{tone}', dark)
    return out


# What text sits on, and which text: every text token on every surface token, in both modes, each variation and each
# section tone. The build held only eight pairs before, so a theme could ship hint text at 1.9:1 (Fluid), eyebrows and
# table headings at 2.9:1 (Factory UI, Precision) and badges at 2.2:1 (Fluid's warning) while "every pair is AA" was
# documented (UX theme audit, 2026-12-04).
SURFACES = ("color-bg", "color-surface", "color-surface-2", "color-surface-3", "color-field", "color-sidebar",
            "color-overlay-surface", "color-topbar", "color-hover-solid")
TEXT = ("color-text", "color-text-muted", "color-text-subtle", "color-link", "color-primary-text")
STATUS = ("color-success", "color-warning", "color-danger")
PAIRS = (("color-on-primary", "color-primary"), ("color-on-primary", "color-primary-hover"),
         ("color-on-danger", "color-danger"), ("color-on-toast", "color-toast"), ("color-toast-action", "color-toast"),
         ("color-on-tooltip", "color-tooltip"), ("color-on-secondary-container", "color-secondary-container"),
         # the success and warning alert icons draw the page colour on the status colour
         ("color-bg", "color-success"), ("color-bg", "color-warning"))


def text_pairs(c: dict, theme: dict | None = None) -> list[tuple[str, str, float, float]]:
    """``(foreground, background, ratio, required)`` for every pair a palette paints: text at 4.5:1, a focus ring at 3:1
    (WCAG 2.4.13 and 1.4.11). Translucent colours are composited over what they sit on (a surface over the page, a tint
    over a surface)."""
    bg = c["color-bg"]
    out = []

    ratio = min_contrast(theme or {})

    def add(fg_name: str, bg_name: str, fg: str | None, under: str | None, required: float | None = None):
        required = required or ratio
        if fg and under and _solid(fg, under):
            out.append((fg_name, bg_name, contrast(_solid(fg, under), under), required))

    # A theme's own surfaces and pairs (theme.json "textSurfaces", "textPairs"): Material's cards are its
    # surface-container-low, not color-surface.
    extra = list((theme or {}).get("textSurfaces") or [])
    solid = {s: _solid(c[s], bg) for s in list(SURFACES) + extra if s in c}
    for t in TEXT:
        for s, under in solid.items():
            add(t, s, c.get(t), under)
    for t in ("color-text", "color-text-muted"):  # a selected row or item: the selection tint over a surface
        for s in ("color-surface", "color-bg"):
            if c.get("color-selected") and solid.get(s):
                add(t, f"color-selected over {s}", c.get(t), _solid(c["color-selected"], solid[s]))
    for t, tint in [(x, f"{x}-soft") for x in STATUS] + [("color-primary-text", "color-primary-soft")]:
        for s in ("color-bg", "color-surface", "color-surface-2"):
            if t in STATUS:
                add(t, s, c.get(t), solid.get(s))
            if c.get(tint) and solid.get(s):
                add(t, f"{tint} over {s}", c.get(t), _solid(c[tint], solid[s]))
    for t, s in list(PAIRS) + [tuple(p) for p in (theme or {}).get("textPairs") or []]:
        if s in c:
            add(t, s, c.get(t), _solid(c[s], solid.get("color-surface") or bg))
    if (theme or {}).get("focus") == "highlight":
        # GOV.UK's focus: the focused thing turns the focus colour with text on it and a bar under it in the text colour
        pass  # its pair, color-on-focus on color-focus, is in the theme's textPairs
    else:
        for s in ("color-bg", "color-surface"):
            add("color-focus", s, c.get("color-focus"), solid.get(s), 3.0)
    return out


def contrast_report(theme: dict) -> list[str]:
    """Every text pair a page, a surface, a badge, a button, a toast, each section tone and each variation shows, below
    WCAG AA (a focus ring below 3:1). A theme with any does not build."""
    theme = derive(theme)
    low = []

    def scan(name: str, c: dict):
        low.extend(f"{name}: {f} on {b} {r:.2f}" for f, b, r, need in text_pairs(c, theme) if r < need)

    for mode in ("light", "dark"):
        base = {**theme["light"], **(theme["dark"] if mode == "dark" else {})}
        scan(mode, base)
        for tone, t in tone_colours(theme, mode).items():
            if t:
                scan(f"{mode} tone {tone}", {**base, **t})
        for vid, var in (theme.get("variations") or {}).items():
            vc = {**base, **variation_colours(theme, var, mode)}
            scan(f"{mode} variation {vid}", vc)
            vt = {**theme, "light": {**theme["light"], **variation_colours(theme, var, "light")},
                  "dark": {**theme["dark"], **variation_colours(theme, var, "dark")}}
            scan(f"{mode} variation {vid} tone accent", {**vc, **tone_colours(vt, mode)["accent"]})
    return sorted(set(low))


def argb(value: str) -> str | None:
    """A CSS colour as a Dart ARGB literal, or None when it is not a plain colour."""
    v = value.strip()
    m = HEX.match(v)
    if m:
        alpha = m.group(2) or "FF"
        return f"0x{alpha.upper()}{m.group(1).upper()}"
    m = RGBA.match(v)
    if m:
        r, g, b = (int(m.group(i)) for i in (1, 2, 3))
        a = m.group(4)
        alpha = 1.0 if a is None else (float(a[:-1]) / 100 if a.endswith("%") else float(a))
        return f"0x{round(alpha * 255):02X}{r:02X}{g:02X}{b:02X}"
    return None


def camel(name: str) -> str:
    parts = re.split(r"[-_]", name)
    return parts[0] + "".join(p[:1].upper() + p[1:] for p in parts[1:])


def tokens_dart(theme: dict) -> str:
    # The same class and function names in every theme: an app changes theme without changing its code.
    cls = "UxTokens"
    light = {**SITE_TOKENS, **theme["tokens"], **theme["light"]}
    lines = [f"// {theme['name']} — UX theme tokens for Flutter, built by scripts/build_ux_themes.py from theme.json.",
             "// The same values as web/tokens.css. Widgets use these constants and the theme below, never a raw Color",
             "// or a Material palette colour.",
             "import 'package:material_ui/material_ui.dart';", "", f"class {cls} {{"]
    library = json.loads((FONTS / "fonts.json").read_text(encoding="utf-8"))
    for k in ("font-sans", "font-display", "font-mono", "font-serif"):
        if k in theme["tokens"]:
            families = _families(theme["tokens"][k])
            # Flutter takes one family and a fallback list; the first family the library ships, else the first named.
            # A stack that starts with the platform's font (-apple-system, system-ui) is the platform font in Flutter too.
            system = lambda f: f.startswith(("-", "ui-")) or f in ("system-ui", "BlinkMacSystemFont", "sans-serif", "serif", "monospace")  # noqa: E731
            first = "" if (families and system(families[0])) else next((f for f in families if f in library), families[0] if families else "")
            fallback = [f for f in families if f != first and not system(f)]
            lines.append(f"  static const {camel(k)} = '{first}';")
            lines.append(f"  static const {camel(k)}Fallback = <String>[{', '.join(repr(f) for f in fallback)}];")
    for k, v in light.items():
        c = argb(v)
        if c:
            lines.append(f"  static const {camel(k)} = Color({c});")
        elif PLAIN.match(v):
            lines.append(f"  static const {camel(k)} = {float(PLAIN.match(v).group(1))};")
    for k, v in theme["dark"].items():
        c = argb(v)
        if c:
            lines.append(f"  static const {camel('dark-' + k)} = Color({c});")
    lines += ["}", ""]
    t = lambda key, dark: f"{cls}.{camel(('dark-' if dark else '') + key)}"  # noqa: E731
    lines += [
        "ThemeData uxTheme(Brightness brightness) {",
        "  final dark = brightness == Brightness.dark;",
        "  final scheme = ColorScheme(",
        "    brightness: brightness,",
        f"    primary: dark ? {t('color-primary', True)} : {t('color-primary', False)},",
        f"    onPrimary: dark ? {t('color-on-primary', True)} : {t('color-on-primary', False)},",
        f"    secondary: dark ? {t('color-primary', True)} : {t('color-primary', False)},",
        f"    onSecondary: dark ? {t('color-on-primary', True)} : {t('color-on-primary', False)},",
        f"    error: dark ? {t('color-danger', True)} : {t('color-danger', False)},",
        f"    onError: dark ? {t('color-on-danger', True)} : {t('color-on-danger', False)},",
        f"    surface: dark ? {t('color-surface', True)} : {t('color-surface', False)},",
        f"    onSurface: dark ? {t('color-text', True)} : {t('color-text', False)},",
        "  );",
        "  return ThemeData(",
        "    colorScheme: scheme,",
        # The family is a name: an app that declares the font in pubspec.yaml gets it, one that does not gets the
        # platform font (Flutter falls back silently), the same as the web's font-display: swap fallback.
        f"    fontFamily: {cls}.fontSans.isEmpty ? null : {cls}.fontSans,",
        f"    fontFamilyFallback: {cls}.fontSansFallback,",
        f"    scaffoldBackgroundColor: dark ? {t('color-bg', True)} : {t('color-bg', False)},",
        "    useMaterial3: true,",
        "    cardTheme: CardThemeData(",
        "      color: scheme.surface,",
        f"      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular({cls}.radiusCard)),",
        "    ),",
        "    filledButtonTheme: FilledButtonThemeData(",
        "      style: FilledButton.styleFrom(",
        f"        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular({cls}.radiusControl)),",
        f"        minimumSize: Size(64, {cls}.controlHeight),",
        "      ),",
        "    ),",
        "  );",
        "}",
        ""]
    return "\n".join(lines)


def render(theme_dir: Path, theme: dict) -> list[str]:
    # The browser runs through the repository's command runtime (Repository Command Runtime Policy).
    sys.path.insert(0, str(ROOT / "workers"))
    from common import exec as exec_mod
    made = []
    page = (SHARED / "showcase.html").read_text(encoding="utf-8")
    (theme_dir / "preview").mkdir(exist_ok=True)
    for mode in ("light", "dark"):
        html = theme_dir / "preview" / f"{mode}.html"
        html.write_text(page.replace("__NAME__", theme["name"]).replace("__MODE__", mode), encoding="utf-8")
        png = theme_dir / "preview" / f"{mode}.png"
        if Path(CHROME).exists():
            exec_mod.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
                          "--window-size=1440,1000", "--virtual-time-budget=4000", f"--screenshot={png}", html.as_uri()],
                         check=False)
            if png.exists():
                made.append(str(png.relative_to(ROOT)))
    return made


LIBRARY_CSS = ("components.css", "sections.css", "patterns.css")


def pages(theme_dir: Path, theme: dict) -> list[str]:
    """The page blueprints (``_shared/pages``), each wearing this theme: an app or a site starts from the closest one."""
    src, dest = SHARED / "pages", theme_dir / "pages"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir()
    made = []
    for page in sorted(src.glob("*.html")):
        (dest / page.name).write_text(page.read_text(encoding="utf-8").replace("__NAME__", theme["name"]), encoding="utf-8")
        made.append(page.name)
    for asset in ("media",):
        if (src / asset).is_dir():
            shutil.copytree(src / asset, dest / asset)
    return made


def shoot(html: Path, png: Path, width: int = 1440, height: int = 1000) -> bool:
    sys.path.insert(0, str(ROOT / "workers"))
    from common import exec as exec_mod
    if not Path(CHROME).exists():
        return False
    exec_mod.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
                  f"--window-size={width},{height}", "--virtual-time-budget=4000", "--force-prefers-reduced-motion", f"--screenshot={png}", html.as_uri()], check=False)
    return png.exists()


_VAR = re.compile(r"var\(\s*(--[\w-]+)\s*([,)])")
_LITERAL = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)|hsla?\([^)]*\)|(?<![\w-])(?:white|black)(?![\w-])")


def css_problems(tokens: str, components: str) -> list[str]:
    """What an app would get wrong from these two files alone: a ``var()`` the tokens do not define (the property then
    falls back to inherited or initial, which is how unstyled components ship), and a colour written as a literal in
    the components instead of a token (the design check and the render check both refuse a painted colour that is not a
    token; Fluid, Material, Editorial and Precision each had some, UX theme audit 2026-12-04)."""
    root = tokens.split("@media")[0]
    defined = set(re.findall(r"(--[\w-]+)\s*:", root)) | set(re.findall(r"(--[\w-]+)\s*:", components))
    problems = [f"var({name}) is not defined in tokens.css :root" for name, end in sorted(set(_VAR.findall(components)))
                if end == ")" and name not in defined]
    code = re.sub(r"/\*.*?\*/", "", components, flags=re.S)
    problems += [f"colour literal {m.group(0)} in components.css (make it a token)" for m in _LITERAL.finditer(code)]
    return problems


def build(theme_dir: Path, preview: bool) -> dict:
    theme = derive(json.loads((theme_dir / "theme.json").read_text(encoding="utf-8")))
    low = contrast_report(theme)
    if low:
        raise SystemExit(f"{theme['id']}: below WCAG AA: " + "; ".join(low))
    (theme_dir / "web").mkdir(exist_ok=True)
    (theme_dir / "react").mkdir(exist_ok=True)
    (theme_dir / "flutter").mkdir(exist_ok=True)
    (theme_dir / "web" / "tokens.css").write_text(tokens_css(theme), encoding="utf-8")
    own = theme_dir / "theme.css"
    components = "\n".join((SHARED / name).read_text(encoding="utf-8") for name in LIBRARY_CSS)
    if own.exists():
        components += f"\n/* ── {theme['name']}: the theme's own flourishes (theme.css) ── */\n" + own.read_text(encoding="utf-8")
    problems = css_problems((theme_dir / "web" / "tokens.css").read_text(encoding="utf-8"), components)
    if problems:
        raise SystemExit(f"{theme['id']}: " + "; ".join(problems))
    (theme_dir / "web" / "components.css").write_text(components, encoding="utf-8")
    copy_fonts(theme_dir, theme)
    shutil.copy(SHARED / "react" / "index.tsx", theme_dir / "react" / "index.tsx")
    shutil.copy(SHARED / "LIBRARY.md", theme_dir / "LIBRARY.md")
    (theme_dir / "flutter" / "tokens.dart").write_text(tokens_dart(theme), encoding="utf-8")
    made = pages(theme_dir, theme)
    shots = render(theme_dir, theme) if preview else []
    if preview:
        # The site preview: the landing blueprint, full height, in both modes.
        for mode in ("light", "dark"):
            page = theme_dir / "preview" / f"site-{mode}.html"
            html = (theme_dir / "pages" / "site-saas-home.html").read_text(encoding="utf-8")
            page.write_text(html.replace('href="../web/', 'href="../web/').replace('data-theme="light"', f'data-theme="{mode}"'),
                            encoding="utf-8")
            if shoot(page, theme_dir / "preview" / f"site-{mode}.png", 1440, 4200):
                shots.append(str((theme_dir / "preview" / f"site-{mode}.png").relative_to(ROOT)))
    return {"theme": theme["id"], "pages": len(made), "previews": shots}


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    preview = "--no-preview" not in sys.argv
    dirs = [THEMES / a for a in args] if args else sorted(p for p in THEMES.iterdir() if (p / "theme.json").exists())
    for d in dirs:
        print(json.dumps(build(d, preview)))


if __name__ == "__main__":
    main()
