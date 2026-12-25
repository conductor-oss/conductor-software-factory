"""Does the app wear the product team's design? (``design-matches-product``, a harness check of every measurement of a
build whose tree holds a product hand-over.)

crm-shape's two builds of the same roadmap step both ignored the mocks in ``product/ux/``: the mocks are teal
(``--teal:#006b63``, ``--nav:#112a2e``), one build came out grey and red and the other blue (``#1a4fd6``). Every check
was functional, so nothing held the build to the experience. The product's design is a contract the harness can read:
the mocks' ``:root`` tokens and the colours they use. The app must define those tokens with the same values, and every
colour it uses must be one of the mocks' or a token it declares itself (a new colour is allowed, but explicit).

Layout is not checked here: matching each screen to its mock screenshot is the item reviewer's job.
"""
from __future__ import annotations

import os
import re

MOCKS = os.path.join("product", "ux")
SKIP_DIRS = {"product", "node_modules", "dist", "build", "out", "coverage", "fixture", "fixtures", "test", "tests",
             "__tests__", "checks", "vendor", ".git"}
CSS_EXT = (".css", ".scss", ".less")
HTML_EXT = (".html", ".htm")
CODE_EXT = (".js", ".mjs", ".jsx", ".ts", ".tsx", ".vue", ".svelte")
# Front-end code is read only under these folders: a colour in a server or a test is not the app's look.
UI_DIRS = ("web", "public", "app", "client", "frontend", "ui", "static", "src/ui", "src/web", "src/client",
           "src/components", "src/pages", "src/views", "src/styles")
NAMED = {"white": "#ffffff", "black": "#000000"}
MIN_COMPONENT_CLASSES = 5  # a screen composed from the theme uses its shell, headings, buttons, tables and fields
IGNORED = {"transparent", "currentcolor", "inherit", "initial", "unset", "none"}

# Not after `&`: `&#123;` is a character reference (a `{` in JSX text), not the colour #123 (run 9ba7a2cf's migration
# screen quotes a workflow file with `$&#123;...&#125;` in it, 2026-12-03).
_HEX = re.compile(r"(?<!&)#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{4}|[0-9a-fA-F]{3})\b")
_RGB = re.compile(r"rgba?\(\s*(\d{1,3})\s*[, ]\s*(\d{1,3})\s*[, ]\s*(\d{1,3})\s*(?:[,/]\s*([\d.]+%?)\s*)?\)", re.I)
_NAMED = re.compile(r"(?<![\w-])(white|black)(?![\w-])", re.I)
_ROOT = re.compile(r":root\s*\{([^}]*)\}", re.S)
_TOKEN = re.compile(r"(--[\w-]+)\s*:\s*([^;}]+)")


def norm(colour: str) -> str:
    """A colour as lowercase 6- or 8-digit hex ("" when it is not one): ``#fff`` → ``#ffffff``, ``rgb(0,107,99)`` →
    ``#006b63``, ``rgba(…, .5)`` keeps its alpha."""
    c = str(colour or "").strip().lower()
    if c in NAMED:
        return NAMED[c]
    m = _RGB.fullmatch(c)
    if m:
        r, g, b = (max(0, min(255, int(x))) for x in m.groups()[:3])
        out = f"#{r:02x}{g:02x}{b:02x}"
        if m.group(4) is not None:
            a = m.group(4)
            alpha = float(a[:-1]) / 100 if a.endswith("%") else float(a)
            if alpha < 1:
                out += f"{round(max(0.0, min(1.0, alpha)) * 255):02x}"
        return out
    if _HEX.fullmatch(c):
        h = c[1:]
        if len(h) in (3, 4):
            h = "".join(ch * 2 for ch in h)
        return "#" + (h[:6] if h[6:] == "ff" else h)
    return ""


def colours(text: str) -> list[tuple[int, str, str]]:
    """Every colour literal in CSS ``text``: ``(line, as written, normalised)``."""
    out = []
    for n, line in enumerate(str(text).splitlines(), 1):
        for pattern in (_HEX, _RGB, _NAMED):
            for m in pattern.finditer(line):
                n_ = norm(m.group(0))
                if n_:
                    out.append((n, m.group(0), n_))
    return out


_STYLE_BLOCK = re.compile(r"<style[^>]*>(.*?)</style>", re.S | re.I)
_STYLE_ATTR = re.compile(r"""style\s*=\s*(["'])(.*?)\1""", re.S | re.I)
# In code, a colour is a quoted literal that is exactly a colour ('#1a4fd6', "rgb(0 0 0)"), or a CSS declaration in a
# string or template (`color: #fff`). A bare `#add` is a link fragment, not a colour.
_QUOTED = re.compile(r"""(['"`])\s*(#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?|rgba?\([^)]*\))\s*\1""")
# A short hex in code is a colour only after a colour key (`color: '#fff'`, `background: "#eee"`): a bare '#add' is a
# link fragment.
_KEYED = re.compile(r"""(?:colou?r|background|border|fill|stroke|shadow|outline)[\w-]*['"]?\s*:\s*(['"`])(#[0-9a-fA-F]{3,4})\1""",
                    re.I)
_DECL = re.compile(r"[a-z-]+\s*:\s*([^;{}'\"`]*)", re.I)


def colours_in(rel: str, text: str) -> list[tuple[int, str, str]]:
    """The colours a file uses, read in the contexts where they are colours: everywhere in a stylesheet, inside
    ``<style>`` and ``style=""`` in HTML, and quoted colour literals or CSS declarations in code."""
    if rel.endswith(CSS_EXT):
        return colours(text)
    out = []

    def add(chunk: str, start: int) -> None:
        line0 = text.count("\n", 0, start)
        out.extend((line0 + n, w, c) for n, w, c in colours(chunk))
    if rel.endswith(HTML_EXT):
        for m in _STYLE_BLOCK.finditer(text):
            add(m.group(1), m.start(1))
        for m in _STYLE_ATTR.finditer(text):
            add(m.group(2), m.start(2))
        return out
    for m in list(_QUOTED.finditer(text)) + list(_KEYED.finditer(text)):
        c = norm(m.group(2))
        if c:
            out.append((text.count("\n", 0, m.start()) + 1, m.group(2), c))
    for m in _DECL.finditer(text):
        for h in list(_HEX.finditer(m.group(1))) + list(_RGB.finditer(m.group(1))):
            c = norm(h.group(0))
            if c:
                out.append((text.count("\n", 0, m.start()) + 1, h.group(0), c))
    return sorted(set(out))


def tokens(css: str) -> dict[str, str]:
    """The custom properties declared in ``:root`` blocks, name → value as written (trimmed)."""
    out = {}
    for block in _ROOT.findall(css):
        for name, value in _TOKEN.findall(block):
            out[name] = value.strip()
    return out


def _same(a: str, b: str) -> bool:
    """Two token values agree: equal as colours when both are colours, else equal as text (spaces ignored)."""
    ca, cb = norm(a), norm(b)
    if ca and cb:
        return ca == cb
    na, nb = re.fullmatch(r"\s*([\d.]+)(?:px)?\s*", a), re.fullmatch(r"\s*([\d.]+)(?:px)?\s*", b)
    if na and nb:  # 12px in the mocks is 12 (or 12.0) in a Dart theme
        return float(na.group(1)) == float(nb.group(1))
    return re.sub(r"\s+", "", a.lower()) == re.sub(r"\s+", "", b.lower())


def mock_contract(work: str, root: str = MOCKS) -> dict:
    """What the product's mocks define: ``{"tokens": {name: value}, "palette": {hex}, "files": [...]}``; empty when the
    tree holds no product hand-over. ``root``: another design to hold the app to, such as the design system of its app
    template (common/app_templates.py), read the same way."""
    root = os.path.join(work, root)
    toks, palette, files = {}, set(), []
    for base, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in ("data", "screens", "node_modules")]
        for name in sorted(names):
            if not name.endswith(CSS_EXT + HTML_EXT):
                continue
            path = os.path.join(base, name)
            text = _read(path)
            files.append(os.path.relpath(path, work))
            if name.endswith(CSS_EXT):
                toks.update(tokens(text))
            palette.update(c for _, _, c in colours_in(os.path.relpath(path, work), text))
    return {"tokens": toks, "palette": palette, "files": files} if any(f.endswith(CSS_EXT) for f in files) else {}


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


# A Flutter app keeps its look in Dart: tokens as named constants (`static const tealWeak = Color(0xFFDEF2ED)`), colours
# as `Color(0xAARRGGBB)`, `Color.fromARGB`/`fromRGBO` and `Colors.*`. A Material palette colour (`Colors.blue`) is a colour
# of the framework's, not the product's.
_DART_HEX = re.compile(r"Color\(\s*0x([0-9a-fA-F]{8})\s*\)")
_DART_ARGB = re.compile(r"Color\.fromARGB\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)")
_DART_RGBO = re.compile(r"Color\.fromRGBO\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([\d.]+)\s*\)")
_DART_NAMED = re.compile(r"\bColors\.(\w+)\b")
_DART_TOKEN = re.compile(r"(?:static\s+)?(?:const|final)\s+(?:Color\s+|double\s+|int\s+)?([a-z]\w*)\s*=\s*([^;]+);")


def _dart_colour(expr: str) -> str:
    m = _DART_HEX.search(expr)
    if m:
        h = m.group(1).lower()
        return "#" + h[2:] + ("" if h[:2] == "ff" else h[:2])
    m = _DART_ARGB.search(expr)
    if m:
        a, r, g, b = (int(x) for x in m.groups())
        return f"#{r:02x}{g:02x}{b:02x}" + ("" if a == 255 else f"{a:02x}")
    m = _DART_RGBO.search(expr)
    if m:
        r, g, b, o = int(m.group(1)), int(m.group(2)), int(m.group(3)), float(m.group(4))
        return f"#{r:02x}{g:02x}{b:02x}" + ("" if o >= 1 else f"{round(o * 255):02x}")
    m = _DART_NAMED.search(expr)
    if m:
        return {"white": "#ffffff", "black": "#000000", "transparent": ""}.get(m.group(1), f"Colors.{m.group(1)}")
    return ""


def _kebab(name: str) -> str:
    return "--" + re.sub(r"(?<!^)([A-Z])", r"-\1", name).lower()


def dart_tokens(text: str) -> dict[str, str]:
    """A Dart tokens file's constants, as the mocks name them: ``tealWeak`` → ``--teal-weak``; a colour as hex, a number
    as written."""
    out = {}
    for name, expr in _DART_TOKEN.findall(text):
        colour = _dart_colour(expr)
        value = colour if colour and not colour.startswith("Colors.") else (
            expr.strip() if re.fullmatch(r"\s*[\d.]+\s*", expr) else "")
        if value:
            # `space1` is the CSS `--space-1` as well as `--space1`: a digit after a letter is a word of its own.
            for key in {_kebab(name), re.sub(r"(?<=[a-z])(\d)", r"-\1", _kebab(name))}:
                out[key] = value
    return out


def dart_colours(text: str) -> list[tuple[int, str, str]]:
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        for pattern in (_DART_HEX, _DART_ARGB, _DART_RGBO, _DART_NAMED):
            for m in pattern.finditer(line):
                c = _dart_colour(m.group(0))
                if c:
                    out.append((n, m.group(0), c))
    return out


def _is_flutter(work: str) -> bool:
    return "flutter:" in _read(os.path.join(work, "pubspec.yaml"))


# Code that is the app's look by its type, wherever the project keeps it.
UI_BY_TYPE = (".jsx", ".tsx", ".vue", ".svelte")
_FRONT_END_DEP = re.compile(r'"(?:react|react-dom|preact|vue|svelte|solid-js|next|nuxt|@angular/core|lit|vite)"\s*:')


def _front_end_package(folder: str) -> bool:
    """Whether a folder is a front-end package of its own: an ``index.html``, or a ``package.json`` that names a
    front-end framework or bundler."""
    if os.path.isfile(os.path.join(folder, "index.html")):
        return True
    return bool(_FRONT_END_DEP.search(_read(os.path.join(folder, "package.json"))))


def _app_files(work: str) -> list[str]:
    """The files that are the app's look: every stylesheet and page; component code by its type (``UI_BY_TYPE``); and
    plain script code under a front-end folder (``UI_DIRS`` at the root, or anywhere inside a front-end package below
    it). Code was read only under the root's ``UI_DIRS``: run 9ba7a2cf keeps its console in ``console/src``, none of its
    46 component files was read, and ``design-matches-product`` said "0 of its classes are used" for five rounds of
    repair items that could not change that (2026-12-03)."""
    out = []
    packages: list[str] = []   # front-end packages below the root, as found on the way down
    if _is_flutter(work):
        for base, dirs, names in os.walk(os.path.join(work, "lib")):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            out += [os.path.relpath(os.path.join(base, n), work).replace(os.sep, "/") for n in names
                    if n.endswith(".dart") and not n.endswith((".g.dart", ".freezed.dart"))]
    for base, dirs, names in os.walk(work):
        rel_base = os.path.relpath(base, work).replace(os.sep, "/")
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        if rel_base != "." and not any(rel_base.startswith(p + "/") for p in packages) and _front_end_package(base):
            packages.append(rel_base)
        in_package = any(rel_base == p or rel_base.startswith(p + "/") for p in packages)
        for name in names:
            rel = (name if rel_base == "." else f"{rel_base}/{name}")
            if name.endswith(CSS_EXT + HTML_EXT):
                out.append(rel)
            elif name.endswith(UI_BY_TYPE) or (name.endswith(CODE_EXT) and (
                    in_package or any(rel == d or rel.startswith(d + "/") for d in UI_DIRS))):
                out.append(rel)
    return sorted(out)


def check(work: str, root: str = MOCKS) -> dict:
    """``{"applies", "ok", "missing", "different", "stray", "summary"}``. ``missing``/``different``: mock tokens the app
    lacks or redefines; ``stray``: colours the app uses that are neither the mocks' nor its own declared tokens, each
    with its file and line."""
    contract = mock_contract(work, root)
    if not contract:
        return {"applies": False, "ok": True, "summary": "no product mocks in this tree"}
    files = _app_files(work)
    app_tokens: dict[str, str] = {}
    texts = {}
    for rel in files:
        texts[rel] = _read(os.path.join(work, rel))
        if rel.endswith(".dart"):
            app_tokens.update(dart_tokens(texts[rel]))
        elif rel.endswith(CSS_EXT):
            app_tokens.update(tokens(texts[rel]))
        elif rel.endswith(HTML_EXT):
            app_tokens.update(tokens("\n".join(m.group(1) for m in _STYLE_BLOCK.finditer(texts[rel]))))
    flutter = any(f.endswith(".dart") for f in files)
    required = {t: v for t, v in contract["tokens"].items()
                # A composite value (a shadow, a font stack) has no single Dart constant: a Flutter app is held to the
                # colours and the plain numbers.
                if not flutter or norm(v) or re.fullmatch(r"\s*[\d.]+(px)?\s*", v)}
    missing = sorted(t for t in required if t not in app_tokens)
    different = sorted(f"{t}: the mocks say {contract['tokens'][t]}, the app says {app_tokens[t]}"
                       for t in required if t in app_tokens and not _same(contract["tokens"][t], app_tokens[t]))
    allowed = set(contract["palette"]) | {norm(v) for v in app_tokens.values() if norm(v)}
    stray = []
    for rel, text in texts.items():
        for line, written, colour in (dart_colours(text) if rel.endswith(".dart") else colours_in(rel, text)):
            if colour not in allowed:
                stray.append(f"{rel}:{line}: {written}")
    # The theme's components: the mocks are drawn with `.ux-theme/web/components.css`, so the app loads that stylesheet
    # and composes its screens from its classes. Tokens and colours alone passed a bare page: build de72e191 met them
    # with 15 lines of its own CSS and matched no mock (UI template RCA, 2026-11-30).
    theme_css = os.path.join(work, ".ux-theme", "web", "components.css")
    components: dict = {}
    if root == MOCKS and os.path.isfile(theme_css) and not flutter:
        classes = set(re.findall(r"^\.(ui-[a-z0-9-]+)", _read(theme_css), re.M))
        loaded = any(re.search(r"components\.css", text) for rel, text in texts.items() if not rel.endswith(CSS_EXT))
        used = sorted(c for c in classes if any(re.search(r"(?<![\w-])" + re.escape(c) + r"(?![\w-])", text)
                                                for rel, text in texts.items() if rel.endswith(CODE_EXT + HTML_EXT)))
        components = {"loaded": loaded, "used": len(used), "ok": loaded and len(used) >= MIN_COMPONENT_CLASSES}
    elif root == MOCKS and not flutter:
        # The product was drawn in a theme the tree does not carry: its starter project was never laid down.
        head = _read(os.path.join(work, root, "tokens.css"))[:400]
        named = re.search(r"/\*\s*([\w][\w -]*?)\s+\S\s+UX theme tokens", head)
        if named:
            components = {"loaded": False, "used": 0, "ok": False, "absent": named.group(1)}
    ok = not missing and not different and not stray and components.get("ok", True)
    summary = ("the app wears the product's design: every mock token is defined with its value, every colour "
               "is the mocks' or a declared token" + (", and its screens use the theme's components" if components else "")
               if ok else
               "; ".join(p for p in (
                   (f"the product was designed in the {components['absent']} theme, which is not in this tree "
                    "(.ux-theme/ missing: the project's starter was never laid down)" if components.get("absent") else
                    "the app does not use the theme's components (" + ("components.css is not loaded" if not
                    components.get("loaded") else f"only {components.get('used')} of its classes are used") + ")")
                   if components and not components.get("ok") else "",
                   f"{len(missing)} mock token(s) not defined in the app's :root" if missing else "",
                   f"{len(different)} token(s) with another value" if different else "",
                   f"{len(stray)} colour(s) that are neither the mocks' nor a declared token" if stray else "") if p))
    return {"applies": True, "ok": ok, "missing": missing, "different": different, "stray": stray[:200],
            "components": components,
            "appFiles": len(files), "mockFiles": contract["files"], "summary": summary}


def report(result: dict) -> str:
    """The check's output, as an agent reads it."""
    if result.get("ok"):
        return result.get("summary", "")
    # The hand-over's own tokens file: `product/ux/tokens.css` now, `app.css` in hand-overs made before mocks were images.
    tokens_file = next((f for f in result.get("mockFiles") or [] if f.endswith(CSS_EXT)), "product/ux/tokens.css")
    lines = [result["summary"], "",
             "The product's design is in product/ux/ (its tokens are the :root block of " + tokens_file + ", its screens "
             "product/ux/**/*.png). Define every mock token in the app's :root with the same value, and use only "
             "the mocks' colours or tokens you declare in :root. A Flutter app keeps them as Dart constants instead "
             "(`--teal-weak: #def2ed` is `static const tealWeak = Color(0xFFDEF2ED)`, `--radius: 12px` is "
             "`static const radius = 12.0`) and uses no Material palette colour (`Colors.blue`)."]
    if result.get("components") and not result["components"].get("ok"):
        lines += ["", "Compose the screens from the UX theme: load `.ux-theme/web/components.css` (the template keeps a "
                  "copy at its styles folder, imported by the root layout) and build each screen from its `ui-` classes "
                  "and the closest blueprint in `.ux-theme/pages/`, as the mocks are."]
    if result.get("missing"):
        lines += ["", "Tokens not defined: " + ", ".join(result["missing"])]
    if result.get("different"):
        lines += ["", "Tokens with another value:"] + [f"- {d}" for d in result["different"][:40]]
    if result.get("stray"):
        lines += ["", "Colours outside the design:"] + [f"- {s}" for s in result["stray"][:60]]
    return "\n".join(lines)
