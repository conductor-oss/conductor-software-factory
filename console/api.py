"""Reading Conductor's workflow input and output, which its search index returns as strings."""

from __future__ import annotations

import json


def coerce_map(v) -> dict:
    """Conductor's `/workflow/search` serializes input/output as a Java Map
    `toString()` (e.g. `{repo=acme/app, prNumber=7}`), while `/workflow/{id}` returns
    real JSON. Accept either: dict → as-is; JSON string → parsed; Java-map string →
    best-effort flat parse (enough for scalar fields like repo/prNumber/totalTokens)."""
    if isinstance(v, dict):
        return v
    if not isinstance(v, str) or not v.strip():
        return {}
    s = v.strip()
    try:
        parsed = json.loads(s)
        return parsed if isinstance(parsed, dict) else {}
    except ValueError:
        pass
    if not (s.startswith("{") and s.endswith("}")):
        return {}
    body, out, depth, buf = s[1:-1], {}, 0, ""
    entries = []
    for ch in body:                     # split on top-level ", " (respect nesting)
        if ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
        if ch == "," and depth == 0:
            entries.append(buf)
            buf = ""
        else:
            buf += ch
    if buf.strip():
        entries.append(buf)
    for e in entries:
        if "=" not in e:
            continue
        k, val = e.split("=", 1)
        k, val = k.strip(), val.strip()
        if not k:
            continue
        if val.lstrip("-").isdigit():
            out[k] = int(val)
        else:
            try:
                out[k] = float(val)
            except ValueError:
                out[k] = val
    return out
