"""Checks the takeaway wording on a built data.json: every chart covered, and safe when the data flips, flattens or goes
missing.  Run: python scripts/check_takeaways.py"""
import contextlib
import copy
import io
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import takeaways as T  # noqa: E402

D = json.loads((Path(__file__).resolve().parent.parent / "public" / "data.json").read_text(encoding="utf-8"))
BL = [x for s in D["sections"] for b in s["blocks"]
      for x in ([y for o in b["options"] for y in o["blocks"]] if b["type"] == "switch" else [b]) if x["type"] != "note"]
BAD = re.compile(r"\bnan\b|\binf\b|None|\{|\}|[+−]0(\.0+)?(?![\d.])|--|  |undefined|\d−")


def num(f):
    return lambda v: f(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v


def walk(b, f):
    """Apply f to every plotted value and every number shown in a table."""
    b = copy.deepcopy(b)
    for p in b.get("panes", []):
        for s in p["series"]:
            if s["type"] == "band":
                continue
            for d in ([c["data"] for c in s["components"]] if s["type"] == "stack" else [s.get("data") or []]):
                d[:] = [[x[0], f(x[1])] for x in d]
    for r in b.get("rows", []) if b["type"] == "table" else []:
        for c in r["cells"]:
            if isinstance(c.get("text"), str):
                c["text"] = re.sub(r"[-+−]?\d[\d,]*\.\d+", lambda m: f"{f(float(m[0].replace(',', '').replace('−', '-'))) or 0:+.2f}", c["text"])
    for k in ("now",):
        if isinstance(b.get(k), list):
            b[k] = [f(x) for x in b[k]]
    for w in (b.get("windows") or {}).values() if b["type"] == "decomp" else []:
        for k in w:
            w[k] = [f(x) for x in w[k]]
    for i in b.get("items", []):
        i["value"] = num(f)(i["value"])
    for t in b.get("trails", []):
        t["trail"] = [[100 + (f(x - 100) or 0) for x in p] for p in t["trail"]]
    if isinstance(b.get("current"), dict):
        b["current"]["name"] = re.sub(r"[-+]\d+\.\d+", lambda m: f"{f(float(m[0])) or 0:+.2f}", b["current"]["name"])
    return b


def flip_bands(b, k):
    b = copy.deepcopy(b)
    for p in b.get("panes", []):
        for s in p["series"]:
            if s["type"] == "band" and s["data"]:
                s["data"][-1][1] = k % len(s["labels"])
    return b


TURN = {"Expanding": "Contracting", "Contracting": "Expanding", "Rising": "Falling", "Falling": "Rising"}


def opposite(b):
    """The opposite market for blocks whose story is not a signed series (regime names, YES/NO tests, probabilities)."""
    b, t = copy.deepcopy(b), b["type"]
    turn = lambda x: re.sub("steepener|flattener", lambda m: "flattener" if m[0] == "steepener" else "steepener", x)  # noqa: E731
    if t == "dials":
        for i in b["items"]:
            i["state"] = TURN.get(i["state"]) or re.sub(r"up$|down$", lambda m: "down" if m[0] == "up" else "up", i["state"])
    elif t == "fedwatch":
        now = next(x["step"] for x in b["buckets"] if x["now"])
        b["buckets"] = [{**x, "step": 2 * now - x["step"]} for x in b["buckets"]]
        for r in b["rows"]:
            r["dist"] = {str(2 * now - int(k)): v for k, v in r["dist"].items()}
            r["rate_after"] = 8 - r["rate_after"]
    elif t == "xlines":
        L = {x["name"]: x for x in b["lines"]}
        for a, c in (("Nominal", "Nominal 1m ago"), ("Real (TIPS)", "Real 1m ago"), ("Breakeven", "Breakeven 1m ago")):
            L[a]["values"], L[c]["values"] = L[c]["values"], L[a]["values"]
    elif t == "matrix":
        for r in b["rows"]:
            for c in r["cells"].values():
                c["regime"], c["spread"] = turn(c["regime"]), -c["spread"]
    elif t == "transitions":
        b["current"], b["avg_fwd"] = turn(b["current"]), -b["avg_fwd"]
        for x in b["probs"]:
            x["name"] = turn(x["name"])
    elif t == "table":
        for r in b["rows"]:
            for c in r["cells"]:
                x = c.get("text") or ""
                x = re.sub("YES|NO", lambda m: "NO" if m[0] == "YES" else "YES", x)
                x = re.sub(r"(\d) of 7", lambda m: f"{7 - int(m[1])} of 7", x)
                x = re.sub("EXPANDING|CONTRACTING", lambda m: "EXPANDING" if m[0] == "CONTRACTING" else "CONTRACTING", x)
                c["text"] = re.sub("GREEN|RED", lambda m: "RED" if m[0] == "GREEN" else "GREEN", x)
    elif t == "chart":          # price levels: run the last month backwards
        for p in b["panes"]:
            for s in p["series"]:
                if s["type"] not in ("band", "stack") and len(s["data"]) > 22:
                    v = [x[1] for x in s["data"][-22:]][::-1]
                    s["data"] = s["data"][:-22] + [[x[0], y] for x, y in zip(s["data"][-22:], v)]
    return b


def run(b):
    e = io.StringIO()
    with contextlib.redirect_stderr(e):
        st = T.story(b)
    return st, e.getvalue()


errs, n = [], 0
for b in BL:
    base = b.get("story")
    if not base or base["take"] == [T.NODATA] or not base["ran"] or not (base["read"] or b.get("states")):
        errs.append(f"{b.get('id')}: missing takeaway, method or reading guide")
        continue
    b = {**b, "brief": None}
    cases = {"as is": b, "flipped": walk(b, lambda v: None if v is None else -v), "all zero": walk(b, lambda v: 0.0),
             "opposite": opposite(b), "no data": walk(b, lambda v: None), "tiny": walk(b, lambda v: None if v is None else v * 1e-4)}
    if b.get("panes"):
        cases["empty"] = {**b, "panes": [{**p, "series": [{**s, "components": [{**c, "data": []} for c in s["components"]]}
                          if s["type"] == "stack" else {**s, "data": []} for s in p["series"]]} for p in b["panes"]]}
        for k in range(8):
            cases[f"regime {k}"] = flip_bands(b, k)
    out = {}
    for name, x in cases.items():
        n += 1
        st, log = run(x)
        if log and "ZeroDivisionError" not in log:     # a price of exactly zero falls back to the no-data line
            errs.append(f"{b['id']} [{name}] {log.strip()}")
        out[name] = st["take"]
        for t in st["take"]:
            if BAD.search(t):
                errs.append(f"{b['id']} [{name}] odd text: {t}")
    if out["as is"] == out["flipped"] and out["as is"] == out["opposite"]:
        errs.append(f"{b['id']}: wording does not change when the data reverses")
    if "empty" in out and out["empty"] != [T.NODATA]:
        errs.append(f"{b['id']}: still talks with no data: {out['empty']}")
if "-v" in sys.argv:
    for b in BL:
        if not b["id"].startswith("mfra-") or b["id"].startswith("mfra-MU"):
            print(b["id"], *("  = " + x for x in b["story"]["take"]), *("  ~ " + x for x in run(walk(opposite(b), lambda v: None if v is None else -v)
                  if b["type"] == "chart" and "corr" not in b["id"] else opposite(b))[0]["take"]), sep="\n")
print(f"{len(BL)} descriptions, {n} cases, {len(errs)} problems")
for e in errs[:60]:
    print(" ", e)
sys.exit(bool(errs))
