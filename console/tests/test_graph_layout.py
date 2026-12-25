"""The Board tab's dependency graph (console.html ``graphLayout``): lines that do not cross, and none behind a box.

Each column once listed its items in plan order, whatever they were joined to: run 7661327d's round 1 drew eight lines
up to ``server-wiring`` across the six coming down from ``console-foundation`` (48 crossings), and run 9ba7a2cf's
lines that skipped a column ran behind the boxes of the column between (2026-12-04). The page's own function is run
here with node, on those shapes.
"""
import json
import os
import shutil
import subprocess

import pytest

PAGE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "console.html")

# Runs the page's graphLayout on each case read from stdin and prints, per case, what a person would see wrong.
SCRIPT = r"""
const fs = require("fs");
const s = fs.readFileSync(process.argv[1], "utf8"), at = s.indexOf("function graphLayout(");
let depth = 0, i = s.indexOf("{", at);
for(;; i++){ const ch = s[i];
  if(ch === "`" || ch === '"' || ch === "'"){ const q = ch; i++; while(s[i] !== q){ if(s[i] === "\\") i++; i++; } continue; }
  if(ch === "/" && s[i+1] === "/"){ i = s.indexOf("\n", i); continue; }
  if(ch === "{") depth++; else if(ch === "}"){ depth--; if(!depth) break; } }
const graphLayout = new Function(s.slice(at, i+1) + "; return graphLayout;")();
const o = (p, q, r)=>Math.sign((q[0]-p[0])*(r[1]-p[1]) - (q[1]-p[1])*(r[0]-p[0]));
const same = (p, q)=>Math.abs(p[0]-q[0]) < 0.01 && Math.abs(p[1]-q[1]) < 0.01;
const cross = (a, b)=>!(same(a[0], b[0]) || same(a[1], b[1]) || same(a[0], b[1]) || same(a[1], b[0]))
  && o(a[0],a[1],b[0]) !== o(a[0],a[1],b[1]) && o(b[0],b[1],a[0]) !== o(b[0],b[1],a[1]);
const out = {};
for(const [name, c] of Object.entries(JSON.parse(fs.readFileSync(0, "utf8")))){
  const g = graphLayout(c.items, c.waves), ids = c.items.map(x=>x.id), placed = ids.filter(id=>g.pos[id]);
  const segs = []; g.edges.forEach(e=>{ for(let k = 1; k < e.pts.length; k++) segs.push([e.pts[k-1], e.pts[k]]); });
  let crossings = 0, overlaps = 0, behind = 0;
  for(let a = 0; a < segs.length; a++) for(let b = a+1; b < segs.length; b++) if(cross(segs[a], segs[b])) crossings++;
  for(let a = 0; a < placed.length; a++) for(let b = a+1; b < placed.length; b++){ const p = g.pos[placed[a]], q = g.pos[placed[b]];
    if(Math.abs(p.x-q.x) < g.W && Math.abs(p.y-q.y) < g.H) overlaps++; }
  segs.forEach(sg=>{ if(Math.abs(sg[0][1]-sg[1][1]) < 0.01) placed.forEach(id=>{ const b = g.pos[id];
    if(sg[0][1] > b.y && sg[0][1] < b.y + g.H && Math.min(sg[0][0], sg[1][0]) < b.x + g.W - 1 && Math.max(sg[0][0], sg[1][0]) > b.x + 1) behind++; }); });
  out[name] = {placed: placed.length, crossings, overlaps, behind, lines: g.edges.length, arrows: g.edges.filter(e=>e.arrow).length,
               junctions: g.dots.length, implied: g.implied, pos: g.pos, loose: !!g.caption};
}
console.log(JSON.stringify(out));
"""


def _item(iid, *deps):
    return {"id": iid, "dependsOn": list(deps), "state": "done"}


def _waves(items):
    level = {}

    def lv(i):
        if i["id"] not in level:
            level[i["id"]] = 1 + max((lv(next(x for x in items if x["id"] == d)) for d in i["dependsOn"]), default=0)
        return level[i["id"]]
    for i in items:
        lv(i)
    return [[i["id"] for i in items if level[i["id"]] == n] for n in range(1, max(level.values()) + 1)]


def _layouts(cases: dict) -> dict:
    asked = {name: {"items": items, "waves": _waves(items)} for name, items in cases.items()}
    res = subprocess.run(["node", "-e", SCRIPT, PAGE], input=json.dumps(asked), capture_output=True, text=True)  # noqa: S603,S607
    assert res.returncode == 0, res.stderr[-2000:]
    return json.loads(res.stdout)


# Run 7661327d's round 1, in plan order: one item six wait for, eight items one waits for, one joined to nothing.
APIS = ["fix-connect-github", "runs-repos-api", "migration-report-api", "proof-cutover-undo-api", "job-actions-api",
        "fleet-default-pools", "agent-dist", "gitlab-connect-api"]
ROUND = ([_item("console-foundation"), *[_item(a) for a in APIS[:1]], *[_item(a) for a in APIS[1:]],
          _item("server-wiring", *APIS[1:], APIS[0]), _item("console-sample-seed")]
         + [_item(f"console-{p}", "console-foundation") for p in ("overview", "runners", "runs", "repositories", "migrate", "gitlab")])
# Run 9ba7a2cf's round 4: three items that each wait for the same four.
FOUR = ["health-budget", "orphan-diagnostic", "lease-envelope", "delivery-reconnect"]
ALL_TO_ALL = [*[_item(a) for a in FOUR], _item("network-preflight", *FOUR), _item("theme-delivery", *FOUR), _item("observability", *FOUR)]
# Run 9ba7a2cf's round 1: the last item waits for four of the first column, one of them through the middle item.
SKIPS = [_item("tree-intake"), _item("j6"), _item("j7"), _item("load"), _item("j5", "tree-intake"),
         _item("theme", "tree-intake", "j6", "j7", "load", "j5")]


@pytest.mark.skipif(not shutil.which("node"), reason="needs node to run the page's function")
def test_the_boards_graph_draws_no_crossing_lines_and_none_behind_a_box():
    got = _layouts({"round": ROUND, "all": ALL_TO_ALL, "skips": SKIPS})
    for name, items in (("round", ROUND), ("all", ALL_TO_ALL), ("skips", SKIPS)):
        g = got[name]
        assert (g["placed"], g["crossings"], g["overlaps"], g["behind"]) == (len(items), 0, 0, 0), (name, g)
    # Each group of items joined to one another has a band of its own: the six that wait for console-foundation end
    # above the eight that server-wiring waits for, and the item joined to nothing is under both, in its own block.
    pos = got["round"]["pos"]
    console_bottom = max(pos[f"console-{p}"]["y"] for p in ("overview", "runners", "runs", "repositories", "migrate", "gitlab"))
    assert console_bottom < min(pos[a]["y"] for a in APIS) and pos["console-sample-seed"]["y"] > max(pos[a]["y"] for a in APIS)
    assert got["round"]["loose"] and got["round"]["lines"] == 14
    # An item sits level with the middle of what it is joined to.
    mid = lambda ids: sum(pos[i]["y"] for i in ids) / len(ids)  # noqa: E731
    assert abs(pos["server-wiring"]["y"] - mid(APIS)) < 1


@pytest.mark.skipif(not shutil.which("node"), reason="needs node to run the page's function")
def test_items_that_wait_for_the_same_items_share_one_junction_and_an_implied_line_is_not_drawn():
    got = _layouts({"all": ALL_TO_ALL, "skips": SKIPS})
    # Three items waiting for the same four: four lines in, three out (twelve direct lines must cross 18 times).
    assert (got["all"]["junctions"], got["all"]["lines"], got["all"]["arrows"]) == (1, 7, 3)
    # theme waits for j5, which waits for tree-intake: no line of its own from tree-intake to theme.
    assert (got["skips"]["implied"], got["skips"]["lines"]) == (1, 5)
