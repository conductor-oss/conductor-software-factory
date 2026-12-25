"""make.py <destination> seeded|clean

Write the QA fixture app (a small notes service) into ``destination`` in one of its two forms. The proof of
the ``qa`` workflow runs on both (docs/QA.md):

* ``seeded`` carries eleven planted defects, six that any one suite should catch and five that are hard to
  see (``DEFECTS``): the QA team must find each one and name its cause;
* ``clean`` is the same app without them: the QA team must report nothing.

The two forms come from one template (``template/``): a block between ``//#seeded`` and ``//#end`` is kept
only in the seeded form, one after ``//#clean`` only in the clean form. The written files carry no marker, so
nothing in the code under test says which form it is.
"""
from __future__ import annotations

import os
import sys

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "template")
# What the seeded form plants: (requirement of the README it breaks, the suite or technique expected to find
# it, a string of the planted line that the finding's root cause must name).
DEFECTS = {
    "delete-missing-204": ("R6", "functional", "if (found) { delete state[found.from][id]; save(); }"),
    "dead-add-button": ("R14", "browser", '<button type="button" id="add">'),
    "header-clipped": ("R15", "visual", "white-space: nowrap; overflow: hidden"),
    "low-contrast": ("R15", "a11y", "color: #bbb"),
    "stale-lock": ("R11", "chaos", "app.lock"),
    "slow-list": ("R13", "performance", "await sleep(400)"),
    "lost-update": ("R4", "race", "const current = find(id);"),
    "acknowledged-write-lost": ("R10", "kill after an acknowledged write", "function save() { dirty = true; }"),
    "one-size-fails": ("R5", "boundary sweep", "raw.length % 4096 === 0"),
    "handle-leak": ("R12", "soak", "fs.openSync(FILE, 'a')"),
    "archived-reappears": ("R3/R8", "random sequences", "state.notes[id] = renamed;"),
}


def render(text: str, form: str) -> str:
    out, block = [], None
    for line in text.splitlines(keepends=True):
        marker = line.strip()
        if marker in ("//#seeded", "//#clean"):
            block = marker[3:]
        elif marker == "//#end":
            block = None
        elif block in (None, form):
            out.append(line)
    return "".join(out)


def write(destination: str, form: str) -> list[str]:
    if form not in ("seeded", "clean"):
        raise ValueError("the form is seeded or clean")
    os.makedirs(destination, exist_ok=True)
    written = []
    for name in sorted(os.listdir(TEMPLATE)):
        with open(os.path.join(TEMPLATE, name), encoding="utf-8") as fh:
            text = render(fh.read(), form)
        with open(os.path.join(destination, name), "w", encoding="utf-8") as fh:
            fh.write(text)
        written.append(name)
    with open(os.path.join(destination, ".gitignore"), "w", encoding="utf-8") as fh:
        fh.write("data/\n")
    return written


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    print("wrote", ", ".join(write(sys.argv[1], sys.argv[2])), "to", sys.argv[1])
