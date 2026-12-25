"""UX themes: the design systems apps are built in (docs/UX_THEMES.md).

A theme is a folder `ux-themes/<id>/`: `theme.json` (its tokens, personality and what it borrows from which
products), `GUIDE.md` (how to design with it), and what scripts/build_ux_themes.py builds from them: `web/tokens.css`
and `web/components.css`, `react/index.tsx`, `flutter/tokens.dart`, and `preview/*.png`. Enterprises add their own in
folders named by ``UX_THEMES_DIRS``; a theme of the same id there replaces the bundled one.

A run's theme is the one the person chose when the project started (the launch form's Theme), else its app template's
theme, else the one the tree already carries; a product run with none of these designs in ``DEFAULT``. It is written
into the tree as `.ux-theme/`, which the agents read (AGENTS.md says so through the template, the prompts say so
always) and the design check holds the app to. Like a template, a theme is chosen when a project starts: code that
exists keeps the theme it was built in.
"""
from __future__ import annotations

import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
BUNDLED = os.path.normpath(os.path.join(HERE, "..", "..", "ux-themes"))
IN_TREE = ".ux-theme"
MANIFEST = "theme.json"
# The operator's rule (2026-11-25): a product's experience is Material Design 3 when nothing names a design system.
DEFAULT = "material-3"
_NOT_COPIED = ("preview",)


def roots() -> list[str]:
    extra = [p for p in str(os.environ.get("UX_THEMES_DIRS") or "").split(os.pathsep) if p.strip()]
    return [os.path.abspath(os.path.expanduser(p.strip())) for p in extra] + [BUNDLED]


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def catalog() -> dict[str, dict]:
    """Every theme by id, the enterprise's first: its manifest plus ``_dir``."""
    found: dict[str, dict] = {}
    for root in roots():
        if not os.path.isdir(root):
            continue
        for name in sorted(os.listdir(root)):
            manifest = _read_json(os.path.join(root, name, MANIFEST))
            tid = str(manifest.get("id") or "")
            if tid and tid not in found and not name.startswith("_"):
                found[tid] = {**manifest, "_dir": os.path.join(root, name)}
    return found


def listing() -> list[dict]:
    return [{"id": t["id"], "name": t.get("name") or t["id"], "description": t.get("description") or "",
             "personality": t.get("personality") or ""} for t in sorted(catalog().values(), key=lambda t: t["id"])]


def in_tree(work: str) -> dict:
    return _read_json(os.path.join(work, IN_TREE, MANIFEST))


def resolve(work: str, requested: str | None, *, template: dict | None = None, default: str = "") -> dict | None:
    """The theme a run designs and builds in: the one asked for, else the template's, else the tree's, else
    ``default``. An id nobody has is an error, never a run that quietly wears nothing."""
    wanted = str(requested or "").strip()
    if wanted.lower() in ("", "none", "auto"):
        wanted = (str(((template or {}).get("ux") or {}).get("design") or "")
                  or str(in_tree(work).get("id") or "") or default)
    if not wanted:
        return None
    themes = catalog()
    if wanted not in themes:
        raise ValueError(f"no UX theme {wanted!r} (themes: {', '.join(sorted(themes)) or 'none'})")
    return themes[wanted]


def refusal(work: str, theme_id: str) -> str:
    """Why this tree cannot be given the theme, or "". A theme is chosen when a project starts (the operator's rule,
    2026-11-25): code that exists keeps the theme it was built in, or none."""
    from common import app_templates
    carried = str(in_tree(work).get("id") or "")
    if not theme_id or carried == theme_id or not app_templates.has_code(work):
        return ""
    return (f"a UX theme is chosen only when a project starts: this code already exists"
            + (f" and wears the theme `{carried}`" if carried else " and wears no theme")
            + f", so `{theme_id}` cannot be given to it")


def apply(work: str, theme: dict) -> dict:
    """Write the theme into the tree as `.ux-theme/` (everything but its previews), refreshed on every run."""
    refused = refusal(work, theme["id"])
    if refused:
        raise ValueError(refused)
    dest = os.path.join(work, IN_TREE)
    if os.path.isdir(dest):
        shutil.rmtree(dest)
    shutil.copytree(theme["_dir"], dest, ignore=shutil.ignore_patterns(*_NOT_COPIED))
    return {"theme": theme["id"], "name": theme.get("name") or theme["id"]}


def guide(theme: dict | None) -> str:
    """The theme in a run's prompts (the plan, the product team, QA)."""
    if not theme:
        return ""
    return (f"\n\nTHE UX THEME is `{theme['id']}` ({theme.get('name')}): {theme.get('description') or ''} It is in "
            f"`{IN_TREE}/`: read `{IN_TREE}/GUIDE.md` first. Its tokens (`{IN_TREE}/web/tokens.css`, light and dark) are the "
            f"only colours, type, spacing, radii, shadows, curves and durations the experience uses; its components "
            f"(`{IN_TREE}/web/components.css`, `{IN_TREE}/react/index.tsx`, `{IN_TREE}/flutter/tokens.dart`) come before "
            "any new one, with their hover, press, focus and motion; the harness checks the app against it. "
            f"`{IN_TREE}/LIBRARY.md` lists the whole library: the website sections (hero, logo cloud, features and bento, "
            "metrics, testimonials, pricing, FAQ, call to action, footer, ...), the web-app patterns (dashboard, index "
            "table with filters and bulk actions, detail, settings with a danger zone, auth, onboarding, board, inbox, "
            f"billing), the section tones (`ui-tone-alt`, `ui-tone-inverse`, `ui-tone-accent`) and the brand variations "
            f"(`<html data-variation>`). `{IN_TREE}/pages/` holds a page blueprint for each kind of site and app screen, "
            "built only from the theme: start every page or screen from the closest blueprint, keep its structure and "
            "classes, and write its real content.")
