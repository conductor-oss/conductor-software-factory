"""The product-design check (common/design_check.py): small trees shaped like sample CRM's, whose two builds of one
roadmap step came out grey and blue against teal mocks."""
import os

from common import design_check as d

MOCK_CSS = ":root{--ink:#172028;--teal:#006b63;--radius:12px}body{color:var(--ink)}.tag{background:#def2ed;color:#fff}"


def _tree(tmp_path, files):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return str(tmp_path)


def test_colours_are_compared_as_colours_not_as_text():
    assert d.norm("#FFF") == "#ffffff" == d.norm("white") == d.norm("rgb(255, 255, 255)")
    assert d.norm("rgba(0,107,99,.5)") == "#006b6380" and d.norm("#006b63ff") == "#006b63"
    assert d.norm("var(--teal)") == "" and d.norm("transparent") == ""


def test_a_link_fragment_or_a_word_is_not_a_colour():
    html = '<a href="#add">add</a><p>black friday</p><div style="border:1px solid #1a4fd6"></div>'
    assert [c for _, _, c in d.colours_in("web/index.html", html)] == ["#1a4fd6"]
    js = "location.hash = '#add'; const s = {color: '#fff'}; const brand = '#1a4fd6';"
    assert sorted(c for _, _, c in d.colours_in("web/app.mjs", js)) == ["#1a4fd6", "#ffffff"]


def test_a_tree_without_product_mocks_is_not_checked(tmp_path):
    assert d.check(_tree(tmp_path, {"web/app.css": "body{color:#123456}"})) == {
        "applies": False, "ok": True, "summary": "no product mocks in this tree"}


def test_an_app_with_its_own_colours_fails_and_says_where(tmp_path):
    work = _tree(tmp_path, {"product/ux/app.css": MOCK_CSS,
                            "web/css/app.css": ":root{--ink:#1b1f27}\nbody{color:var(--ink)}\n.btn{background:#1a4fd6}"})
    r = d.check(work)
    assert r["applies"] and not r["ok"]
    assert r["missing"] == ["--radius", "--teal"] and "--ink" in r["different"][0]
    assert r["stray"] == ["web/css/app.css:3: #1a4fd6"]
    assert "product/ux/app.css" in d.report(r)


def test_an_app_wearing_the_mocks_tokens_passes_and_may_declare_a_new_colour(tmp_path):
    work = _tree(tmp_path, {"product/ux/app.css": MOCK_CSS,
                            "web/css/app.css": ":root{--ink:#172028;--teal:#006B63;--radius:12px;--warn:#9a6200}\n"
                                               ".tag{background:#def2ed;color:white}.alert{color:var(--warn)}",
                            "web/tests/visual.mjs": "const c = '#ff00ff';",  # tests are not the app's look
                            "server/colors.js": "const c = '#ff00ff';"})  # nor is server code
    r = d.check(work)
    assert r["ok"], r


def test_a_flutter_app_wears_the_design_through_dart_constants(tmp_path):
    dart_ok = ("class Tokens {\n  static const ink = Color(0xFF172028);\n  static const teal = Color(0xff006b63);\n"
               "  static const double radius = 12.0;\n}\nfinal tag = BoxDecoration(color: Color(0xFFDEF2ED));\n"
               "final txt = TextStyle(color: Colors.white);\n")
    work = _tree(tmp_path, {"product/ux/app.css": MOCK_CSS, "pubspec.yaml": "name: relay\ndependencies:\n  flutter:\n    sdk: flutter\n",
                            "lib/theme/tokens.dart": dart_ok})
    assert d.check(work)["ok"], d.check(work)


def test_a_flutter_app_on_the_material_palette_fails(tmp_path):
    work = _tree(tmp_path, {"product/ux/app.css": MOCK_CSS, "pubspec.yaml": "dependencies:\n  flutter:\n    sdk: flutter\n",
                            "lib/main.dart": "final c = Colors.blue;\nconst ink = Color(0xFF14181F);\n"})
    r = d.check(work)
    assert not r["ok"] and r["missing"] == ["--radius", "--teal"] and "--ink" in r["different"][0]
    assert r["stray"] == ["lib/main.dart:1: Colors.blue"]
