"""UX themes (common/ux_themes.py, ux-themes/): every theme is complete, consistent across web and Flutter, chosen only
when a project starts, and worn by the app built in it."""
import json
import os
import re

import pytest

from common import app_templates, design_check, ux_themes

THEMES = sorted(ux_themes.catalog())


def _css_tokens(css: str) -> set[str]:
    return set(re.findall(r"(--[\w-]+)\s*:", css))


def test_the_bundled_themes_are_there_and_material_3_is_the_default():
    assert {"precision", "editorial", "fluid", "warm", "material-3", "factory-ui"} <= set(THEMES)
    assert ux_themes.DEFAULT in THEMES


@pytest.mark.parametrize("tid", THEMES)
def test_every_token_a_component_uses_is_defined_by_the_theme_in_light_and_dark(tid):
    folder = ux_themes.catalog()[tid]["_dir"]
    tokens = open(os.path.join(folder, "web", "tokens.css")).read()
    components = open(os.path.join(folder, "web", "components.css")).read()
    used = set(re.findall(r"var\((--[\w-]+)", components))
    root = tokens.split("@media")[0]
    assert not used - _css_tokens(root), f"{tid} lacks {sorted(used - _css_tokens(root))}"
    theme = json.load(open(os.path.join(folder, "theme.json")))
    assert set(theme["dark"]) <= set(theme["light"]), "dark redefines only what light defines"
    assert {k for k in theme["light"] if k.startswith("color-")} <= set(theme["dark"]), "every colour has a dark value"


@pytest.mark.parametrize("tid", THEMES)
def test_every_theme_ships_web_react_flutter_a_guide_previews_and_its_sources(tid):
    theme = ux_themes.catalog()[tid]
    folder = theme["_dir"]
    for rel in ("web/tokens.css", "web/components.css", "react/index.tsx", "flutter/tokens.dart", "GUIDE.md",
                "preview/light.png", "preview/dark.png"):
        assert os.path.isfile(os.path.join(folder, rel)), rel
    dart = open(os.path.join(folder, "flutter", "tokens.dart")).read()
    assert "class UxTokens" in dart and "ThemeData uxTheme(" in dart
    assert theme["inspiredBy"] and all(i.get("source", "").startswith("https://") for i in theme["inspiredBy"])


def test_a_product_with_nothing_chosen_designs_in_material_3_and_a_chosen_theme_wins(tmp_path):
    assert ux_themes.resolve(str(tmp_path), None, default=ux_themes.DEFAULT)["id"] == "material-3"
    assert ux_themes.resolve(str(tmp_path), "warm", default=ux_themes.DEFAULT)["id"] == "warm"
    with pytest.raises(ValueError, match="no UX theme 'neon'"):
        ux_themes.resolve(str(tmp_path), "neon")


def test_a_theme_is_written_into_the_tree_without_its_previews_and_stays_chosen(tmp_path):
    work = str(tmp_path)
    ux_themes.apply(work, ux_themes.catalog()["editorial"])
    assert os.path.isfile(os.path.join(work, ".ux-theme", "web", "tokens.css"))
    assert not os.path.exists(os.path.join(work, ".ux-theme", "preview"))
    assert ux_themes.resolve(work, None)["id"] == "editorial"


def test_a_theme_is_refused_for_code_that_already_exists(tmp_path):
    (tmp_path / "app.js").write_text("x()\n")
    with pytest.raises(ValueError, match="only when a project starts"):
        ux_themes.apply(str(tmp_path), ux_themes.catalog()["warm"])


def test_a_template_wears_the_theme_chosen_for_the_project_and_the_check_holds_the_app_to_it(tmp_path):
    work = str(tmp_path / "app")
    os.makedirs(work)
    template = {**app_templates.resolve(work, "webapp-react-fastify"), "generate": []}
    applied = app_templates.apply(work, template, scaffold=True, theme=ux_themes.catalog()["warm"])
    assert applied["theme"] == "warm"
    warm = open(os.path.join(ux_themes.catalog()["warm"]["_dir"], "web", "tokens.css")).read()
    assert open(os.path.join(work, "web", "src", "styles", "tokens.css")).read() == warm
    assert app_templates.in_tree(work)["ux"]["design"] == "warm"
    assert app_templates.check(work)["ok"]
    with open(os.path.join(work, "web", "src", "App.tsx"), "a") as fh:
        fh.write('\nexport const x = <b style={{ color: "#123456" }} />;\n')
    assert any("#123456" in p for p in app_templates.check(work)["problems"])


def test_an_app_without_a_template_is_held_to_its_theme(tmp_path):
    work = str(tmp_path)
    ux_themes.apply(work, ux_themes.catalog()["precision"])
    os.makedirs(os.path.join(work, "web"))
    tokens = open(os.path.join(work, ".ux-theme", "web", "tokens.css")).read()
    (tmp_path / "web" / "tokens.css").write_text(tokens)
    assert design_check.check(work, root=ux_themes.IN_TREE)["ok"]


def _contrast(a: str, b: str) -> float:
    def lum(h):
        r, g, b = (int(h.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4))
        f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4  # noqa: E731
        return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("tid", THEMES)
@pytest.mark.parametrize("mode", ["light", "dark"])
def test_every_theme_meets_wcag_aa_for_its_text_and_buttons(tid, mode):
    """Product review 9b1eb234 found the warm theme's primary button below WCAG AA (white on coral, 3.3:1)."""
    theme = json.load(open(os.path.join(ux_themes.catalog()[tid]["_dir"], "theme.json")))
    c = {**theme["light"], **(theme["dark"] if mode == "dark" else {})}
    pairs = [("color-on-primary", "color-primary"), ("color-on-primary", "color-primary-hover"), ("color-text", "color-bg"),
             ("color-text-muted", "color-bg"), ("color-text-muted", "color-surface"), ("color-on-danger", "color-danger"),
             ("color-danger", "color-surface"), ("color-link", "color-bg"), ("color-on-toast", "color-toast")]
    low = [f"{a} on {b}: {_contrast(c[a], c[b]):.2f}" for a, b in pairs
           if c[a].startswith("#") and c[b].startswith("#") and _contrast(c[a], c[b]) < 4.5]
    assert not low, low


def test_a_product_run_on_existing_code_wears_no_theme_and_a_new_product_wears_material_3(tmp_git_repo, tmp_path,
                                                                                            fake_task_input):
    """Product review 741a0d2f of blogs/cms: setup gave existing code the default theme, the new-project rule refused
    it, and setup failed on every retry."""
    from common import git
    from swarm.tasks import swarm_setup
    repo = str(tmp_git_repo)
    (tmp_git_repo / "app.js").write_text("x()\n")
    git.git(repo, "add", "-A")
    git.git(repo, "commit", "-q", "-m", "an app")
    out = swarm_setup(fake_task_input(repoPath=repo, description="Review it", runId="review-0001", flow="product",
                                      review=True)).output_data
    assert out["theme"] == "" and out["reviewGuide"] and not os.path.exists(os.path.join(out["workdir"], ".ux-theme"))
    fresh = str(tmp_path / "fresh")
    git.ensure_ready(fresh)
    out = swarm_setup(fake_task_input(repoPath=fresh, description="A CRM", runId="product-0001", flow="product")).output_data
    assert out["theme"] == "material-3"


# --- The theme audit's invariants (2026-12-04). Builds wore the themes "hit or miss": a chip drew the browser's black
# button text on dark surfaces, hint text shipped at 1.9:1, four themes painted colours that were not tokens, and no
# theme loaded the fonts it named. Each test reads the files an app receives (web/, flutter/), not theme.json. ---

_ROOT_BLOCK = re.compile(r"(^|\n)(:root(?:\[data-theme=\"dark\"\])?)\s*\{([^}]*)\}")


def _built(tid: str, rel: str) -> str:
    return open(os.path.join(ux_themes.catalog()[tid]["_dir"], rel), encoding="utf-8").read()


def _palette(tokens_css: str, mode: str) -> dict:
    """The colour tokens a page wears in ``mode``: :root, and for dark the :root[data-theme="dark"] block over it."""
    blocks = {sel: dict(re.findall(r"--([\w-]+)\s*:\s*([^;]+);", body)) for _, sel, body in _ROOT_BLOCK.findall(tokens_css)}
    out = dict(blocks[":root"])
    if mode == "dark":
        out.update(blocks[':root[data-theme="dark"]'])
    return out


def _rgba(c: str):
    c = c.strip()
    m = re.fullmatch(r"#([0-9a-fA-F]{6})([0-9a-fA-F]{2})?", c)
    if m:
        h = m.group(1)
        return [int(h[i:i + 2], 16) for i in (0, 2, 4)] + [int(m.group(2), 16) / 255 if m.group(2) else 1.0]
    m = re.fullmatch(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+))?\s*\)", c)
    if m:
        return [int(m.group(i)) for i in (1, 2, 3)] + [float(m.group(4)) if m.group(4) else 1.0]
    return None


def _over(fg: str, under: list) -> list:
    f = _rgba(fg)
    return [round(f[i] * f[3] + under[i] * (1 - f[3])) for i in range(3)]  # a browser composites to 8-bit channels


def _ratio(a: list, b: list) -> float:
    def lum(rgb):
        f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4  # noqa: E731
        r, g, b_ = (f(v / 255) for v in rgb)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b_
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


SURFACES = ("bg", "surface", "surface-2", "surface-3", "field", "sidebar", "overlay-surface", "topbar", "hover-solid")
TEXTS = ("text", "text-muted", "text-subtle", "link", "primary-text")


@pytest.mark.parametrize("tid", THEMES)
def test_every_var_a_theme_or_its_pages_use_is_defined_in_its_tokens(tid):
    root = _built(tid, "web/tokens.css").split("@media")[0]
    defined = _css_tokens(root)
    folder = ux_themes.catalog()[tid]["_dir"]
    pages = [os.path.join(folder, "pages", f) for f in os.listdir(os.path.join(folder, "pages")) if f.endswith(".html")]
    for rel, text in [("web/components.css", _built(tid, "web/components.css"))] + [(p, open(p).read()) for p in pages]:
        local = _css_tokens(text)  # a property a page or a rule sets itself (style="--gauge-value: 34")
        used = {name for name, end in re.findall(r"var\(\s*(--[\w-]+)\s*([,)])", text) if end == ")"}
        assert not used - defined - local, f"{tid} {os.path.basename(rel)} uses undefined {sorted(used - defined - local)}"


@pytest.mark.parametrize("tid", THEMES)
def test_the_components_paint_no_colour_that_is_not_a_token(tid):
    code = re.sub(r"/\*.*?\*/", "", _built(tid, "web/components.css"), flags=re.S)
    literals = re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)|hsla?\([^)]*\)|(?<![\w-])(?:white|black)(?![\w-])", code)
    assert not literals, f"{tid}: {literals}"


@pytest.mark.parametrize("tid", THEMES)
@pytest.mark.parametrize("mode", ["light", "dark"])
def test_every_text_token_reads_on_every_surface_token(tid, mode):
    """Text, muted, subtle, link and primary text on every surface; status colours on their tints; the focus ring at
    3:1. At the theme's own minimum (Legible: 7:1), else WCAG AA. Computed from the built tokens.css."""
    c = _palette(_built(tid, "web/tokens.css"), mode)
    need = float(ux_themes.catalog()[tid].get("minContrast") or 4.5)
    bg = _over(c["color-bg"], [255, 255, 255])
    grounds = {s: _over(c[f"color-{s}"], bg) for s in SURFACES}
    low = []
    for t in TEXTS:
        for s, under in grounds.items():
            r = _ratio(_over(c[f"color-{t}"], under), under)
            if r < need:
                low.append(f"{t} on {s} {r:.2f}")
    for t, tint in [("success", "success-soft"), ("warning", "warning-soft"), ("danger", "danger-soft"), ("primary-text", "primary-soft")]:
        for s in ("bg", "surface", "surface-2"):
            under = _over(c[f"color-{tint}"], grounds[s])
            r = _ratio(_over(c[f"color-{t}"], under), under)
            if r < need:
                low.append(f"{t} on {tint} over {s} {r:.2f}")
    for fg, bk in [("on-primary", "primary"), ("on-danger", "danger"), ("on-toast", "toast"), ("on-tooltip", "tooltip")]:
        under = _over(c[f"color-{bk}"], grounds["surface"])
        r = _ratio(_over(c[f"color-{fg}"], under), under)
        if r < need:
            low.append(f"{fg} on {bk} {r:.2f}")
    if ux_themes.catalog()[tid].get("focus") != "highlight":
        for s in ("bg", "surface"):
            r = _ratio(_over(c["color-focus"], grounds[s]), grounds[s])
            if r < 3:
                low.append(f"focus ring on {s} {r:.2f}")
    assert not low, low


@pytest.mark.parametrize("tid", THEMES)
def test_tokens_css_loads_every_web_font_it_names_from_the_folder_beside_it(tid):
    tokens = _built(tid, "web/tokens.css")
    folder = os.path.join(ux_themes.catalog()[tid]["_dir"], "web")
    library = json.load(open(os.path.join(ux_themes.BUNDLED, "_shared", "fonts", "fonts.json")))
    root = _palette(tokens, "light")
    named = {f.strip().strip("'\"") for k, v in root.items() if k.startswith("font-") for f in v.split(",")}
    faces = dict(re.findall(r'font-family:\s*"([^"]+)";[^}]*?src:\s*url\("([^"]+)"\)', tokens, re.S))
    for family in named & set(library):
        assert family in faces, f"{tid} names {family} and does not load it"
        assert os.path.isfile(os.path.join(folder, faces[family])), f"{tid}: {faces[family]} is missing"
    assert "color-scheme: light" in tokens and "color-scheme: dark" in tokens


@pytest.mark.parametrize("tid", THEMES)
def test_the_flutter_tokens_carry_the_same_colours_as_the_css(tid):
    def argb(v):
        rgba = _rgba(v)
        return None if rgba is None else f"0x{round(rgba[3] * 255):02X}{rgba[0]:02X}{rgba[1]:02X}{rgba[2]:02X}"

    def camel(n):
        p = n.split("-")
        return p[0] + "".join(x[:1].upper() + x[1:] for x in p[1:])
    dart = _built(tid, "flutter/tokens.dart")
    consts = dict(re.findall(r"static const (\w+) = Color\((0x[0-9A-F]{8})\)", dart))
    tokens = _built(tid, "web/tokens.css")
    for mode, prefix in (("light", ""), ("dark", "dark-")):
        blocks = {s: dict(re.findall(r"--([\w-]+)\s*:\s*([^;]+);", b)) for _, s, b in _ROOT_BLOCK.findall(tokens)}
        own = blocks[":root"] if mode == "light" else blocks[':root[data-theme="dark"]']
        for k, v in own.items():
            if k.startswith("color-") and argb(v):
                assert consts.get(camel(prefix + k)) == argb(v), f"{tid} {mode} {k}: css {v}, dart {consts.get(camel(prefix + k))}"


def test_the_new_themes_are_bundled_alongside_the_first_ten():
    assert {"ops", "serene", "legible", "atelier", "bold", "civic", "noir"} <= set(THEMES)
    assert ux_themes.catalog()["legible"]["minContrast"] == 7


def _build_module():
    import importlib.util
    path = os.path.join(os.path.dirname(ux_themes.BUNDLED), "scripts", "build_ux_themes.py")
    spec = importlib.util.spec_from_file_location("build_ux_themes", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_build_refuses_a_theme_whose_quiet_text_or_brand_text_is_unreadable():
    b = _build_module()
    theme = json.load(open(os.path.join(ux_themes.catalog()["precision"]["_dir"], "theme.json")))
    assert b.contrast_report(theme) == []
    faint = {**theme, "light": {**theme["light"], "color-text-subtle": "#B0B0B8"}}
    assert any("color-text-subtle on color-surface" in p for p in b.contrast_report(faint))
    # a bright brand is a fill with dark text, and its text colour is derived readable, not the brand itself
    bright = {**theme, "variations": {"sun": {"primary": "#FFD43B"}}}
    vc = b.variation_colours(bright, bright["variations"]["sun"], "light")
    assert vc["color-primary"] == "#FFD43B" and vc["color-on-primary"] == "#111111"
    assert b.contrast(vc["color-primary-text"], theme["light"]["color-bg"]) >= 4.5
    assert b.contrast_report(bright) == []


def test_the_build_refuses_components_that_use_an_undefined_token_or_a_literal_colour():
    b = _build_module()
    tokens = ":root {\n  --color-text: #111111;\n}\n"
    assert b.css_problems(tokens, ".a { color: var(--color-text); }") == []
    assert b.css_problems(tokens, ".a { color: var(--color-ink); }") == ["var(--color-ink) is not defined in tokens.css :root"]
    assert b.css_problems(tokens, ".a { color: var(--color-ink, #000000); }") == [
        "colour literal #000000 in components.css (make it a token)"]
    assert b.css_problems(tokens, "/* white */ .a { background: rgba(0, 0, 0, 0.1); }") == [
        "colour literal rgba(0, 0, 0, 0.1) in components.css (make it a token)"]
