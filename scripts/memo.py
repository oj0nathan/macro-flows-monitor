"""Two-page investment memo for the front of the PDF pack.

Written by rules from the same data as the dashboard, so it refreshes with every build:
the bottom line, a table of key readings, what each part of the market is saying,
what changed in the last week and what to watch next. Plain language, no advice.
Each item can carry `ref`, the id of the dashboard block it comes from; the pack turns
that into a page link.
"""
import math

import numpy as np
import pandas as pd

WEEK, MONTH = 5, 21


# ----------------------------------------------------------------------------- helpers
def _clean(s):
    if s is None:
        return None
    s = pd.Series(s).dropna()
    return s if len(s) > MONTH + 2 else None


def _chg(s, n, mult=1.0, pct=False):
    if s is None or len(s) <= n:
        return None
    a, b = float(s.iloc[-1 - n]), float(s.iloc[-1])
    if pct:
        return (b / a - 1) * 100 if a else None
    return (b - a) * mult


def _z(s, n, pct=False):
    """Last n-day move relative to the past year's n-day moves."""
    if s is None or len(s) < 260:
        return 0.0
    m = (np.log(s).diff(n) if pct else s.diff(n)).dropna().iloc[-252:]
    sd = float(m.std())
    return float(m.iloc[-1] / sd) if sd > 0 else 0.0


def _sg(v, d=0, unit=""):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "–"
    return f"{v:+,.{d}f}{unit}".replace("+-", "−").replace("-", "−")


def _f(v, d=2):
    return "–" if v is None else f"{v:,.{d}f}"


def _blocks(sections):
    out = {}
    for s in sections:
        for b in s.get("blocks", []):
            out[b.get("id")] = b
            for o in b.get("options", []) if b.get("type") == "switch" else []:
                for x in o.get("blocks", []):
                    out.setdefault(x.get("id"), x)
    return out


def _dial(B, bid, title):
    for it in (B.get(bid) or {}).get("items", []):
        if it.get("title") == title:
            return it
    return None


def _cell(B, row, col):
    for r in (B.get("curve-matrix") or {}).get("rows", []):
        if r.get("name") == row:
            return r.get("cells", {}).get(col)
    return None


_NAMES = {"UB": "ultra-bond", "ES": "S&P futures", "NQ": "Nasdaq futures", "RTY": "Russell 2000", "CL": "crude oil",
          "GC": "gold", "SI": "silver", "HG": "copper", "DXY": "dollar", "ZN": "10Y note"}


def _nm(raw):
    code = raw.split(" (")[0].strip()
    inner = raw.split("(")[1].rstrip(")").strip() if "(" in raw else ""
    for k in (code, inner):
        if k in _NAMES:
            return _NAMES[k]
    return inner if inner and code.isupper() and len(code) <= 4 else code


def _days(d):
    return f"{d} day" + ("" if d == 1 else "s")


# ----------------------------------------------------------------------------- memo
def build(R, sections, data_to, prev=None):
    B = _blocks(sections)
    S = {k: _clean(R.get(k)) for k in (
        "fred:DGS2", "fred:DGS10", "fred:DGS30", "fred:DFII10", "fred:DFEDTARU", "fred:DFEDTARL",
        "fred:BAMLH0A0HYM2", "fred:ICSA", "fred:PAYEMS", "yf:^GSPC", "yf:^VIX", "yf:^MOVE", "yf:DX-Y.NYB",
        "yf:EURUSD=X", "yf:JPY=X", "yf:GC=F", "yf:CL=F", "yf:BTC-USD", "yf:NQ=F")}
    y2, y10, y30, r10 = S["fred:DGS2"], S["fred:DGS10"], S["fred:DGS30"], S["fred:DFII10"]
    be = (y10 - r10).dropna() if y10 is not None and r10 is not None else None
    s2s10 = ((y10 - y2) * 100).dropna() if y10 is not None and y2 is not None else None
    spx, vix, dxy, gold, oil = S["yf:^GSPC"], S["yf:^VIX"], S["yf:DX-Y.NYB"], S["yf:GC=F"], S["yf:CL=F"]
    hy = S["fred:BAMLH0A0HYM2"]

    # ---- key readings table
    def row(name, s, fmt, unit, kind, ref):
        if s is None:
            return None
        lvl = float(s.iloc[-1])
        if kind == "bp":
            w, m = _chg(s, WEEK, 100), _chg(s, MONTH, 100)
            ws, ms = _sg(w, 0, "bp"), _sg(m, 0, "bp")
        elif kind == "bpx":     # already in bp
            w, m = _chg(s, WEEK), _chg(s, MONTH)
            ws, ms = _sg(w, 0, "bp"), _sg(m, 0, "bp")
        elif kind == "pt":
            w, m = _chg(s, WEEK), _chg(s, MONTH)
            ws, ms = _sg(w, 1), _sg(m, 1)
        else:
            w, m = _chg(s, WEEK, pct=True), _chg(s, MONTH, pct=True)
            ws, ms = _sg(w, 1, "%"), _sg(m, 1, "%")
        return dict(name=name, level=fmt.format(lvl) + unit, w=ws, m=ms, up=None if w is None else w > 0, ref=ref)

    table = [r for r in [
        row("US 2Y yield", y2, "{:.2f}", "%", "bp", "fedwatch"),
        row("US 10Y yield", y10, "{:.2f}", "%", "bp", "r10-chart"),
        row("US 30Y yield", y30, "{:.2f}", "%", "bp", "tp-split"),
        row("10Y real yield", r10, "{:.2f}", "%", "bp", "ratedecomp10"),
        row("10Y breakeven", be, "{:.2f}", "%", "bp", "ratedecomp10"),
        row("2s10s curve", s2s10, "{:.0f}", "bp", "bpx", "curve-ribbons"),
        row("S&P 500", spx, "{:,.0f}", "", "pct", "eq-stockbond"),
        row("VIX", vix, "{:.1f}", "", "pt", "eq-stockbond"),
        row("Dollar index", dxy, "{:.1f}", "", "pct", "fx-breadth"),
        row("Gold", gold, "${:,.0f}", "", "pct", "gold-chart"),
        row("WTI crude", oil, "${:.1f}", "", "pct", "g-crude"),
        row("High-yield spread", None if hy is None else hy * 100, "{:.0f}", "bp", "bpx", "cf-credit"),
    ] if r]

    # ---- Fed pricing
    tgt_hi = float(S["fred:DFEDTARU"].iloc[-1]) if S["fred:DFEDTARU"] is not None else None
    tgt_lo = float(S["fred:DFEDTARL"].iloc[-1]) if S["fred:DFEDTARL"] is not None else (tgt_hi - 0.25 if tgt_hi else None)
    fw = (B.get("fedwatch") or {}).get("rows", [])
    strip = B.get("ff-strip") or {}
    fed = {}
    if fw and tgt_hi is not None:
        nxt = fw[0]
        dist = {int(k): v for k, v in nxt.get("dist", {}).items()}
        fed = dict(meeting=nxt["meeting"], hike=sum(v for k, v in dist.items() if k > 0),
                   cut=sum(v for k, v in dist.items() if k < 0), hold=dist.get(0, 0.0))
        mid = (tgt_hi + tgt_lo) / 2
        path = strip.get("now") or []
        if path:
            peak = max(path) if max(path) - mid >= mid - min(path) else min(path)
            fed["peak"], fed["peak_at"] = peak, strip["categories"][path.index(peak)]
            fed["moves"] = (peak - mid) / 0.25
            wk = (strip.get("before") or {}).get("1w")
            if wk:
                fed["path_wk"] = (max(path) - max(wk)) * 100
        fed["range"] = f"{tgt_lo:.2f}–{tgt_hi:.2f}%"

    # ---- regimes
    d_dir, d_vol = _dial(B, "r10-dials", "Direction"), _dial(B, "r10-dials", "Volatility")
    g_dir, g_vol = _dial(B, "gold-dials", "Direction"), _dial(B, "gold-dials", "Volatility")
    c210, c530 = _cell(B, "Nominal", "2s10s"), _cell(B, "Nominal", "5s30s")
    trans = B.get("curve-trans") or {}
    rd = (B.get("ratedecomp10") or {}).get("current", {}).get("name", "")
    tp = (B.get("tp-split") or {}).get("current", {}).get("name", "")
    sb = (B.get("eq-stockbond") or {}).get("current", {}).get("name", "")
    xa = B.get("xasset-timeline", {}).get("current", {})
    cred = (B.get("cf-credit") or {}).get("current", {}).get("name", "")
    rot = (B.get("cf-rotation") or {}).get("current", {}).get("name", "")
    brd = (B.get("eq-breadth") or {}).get("current", {}).get("name", "")
    fxb = (B.get("fx-breadth") or {}).get("current", {}).get("name", "")
    stance = (B.get("cf-fed") or {}).get("current", {}).get("name", "")

    w10 = _chg(y10, WEEK, 100)
    m10 = _chg(y10, MONTH, 100)
    wspx, mspx = _chg(spx, WEEK, pct=True), _chg(spx, MONTH, pct=True)
    wdxy, mdxy = _chg(dxy, WEEK, pct=True), _chg(dxy, MONTH, pct=True)
    wg, mg = _chg(gold, WEEK, pct=True), _chg(gold, MONTH, pct=True)
    whi = _chg(hy, WEEK, 100) if hy is not None else None
    mhi = _chg(hy, MONTH, 100) if hy is not None else None

    # ---- themes: what the data is telling you
    themes = []
    if fed:
        verb = "hike" if fed["hike"] >= fed["cut"] else "cut"
        p = fed["hike"] if verb == "hike" else fed["cut"]
        t = (f"The policy rate is {fed['range']}. Futures put a {p:.0f}% chance on a {verb} at the {fed['meeting']} meeting")
        if "moves" in fed and abs(fed["moves"]) >= 0.5:
            t += (f", and price about {abs(fed['moves']):.1f} more {'hikes' if fed['moves'] > 0 else 'cuts'} "
                  f"by {fed['peak_at']} (peak {fed['peak']:.2f}%)")
        t += "."
        if fed.get("path_wk") is not None and abs(fed["path_wk"]) >= 2:
            t += f" That path moved {_sg(fed['path_wk'], 0, 'bp')} over the week."
        if "TIGHT" in stance or "LOOSE" in stance:
            t += (" Against core inflation policy looks tight, but against nominal growth it looks loose."
                  if "TIGHT on inflation" in stance and "LOOSE on growth" in stance else "")
        themes.append(dict(title="Fed and the front end", text=t, ref="fedwatch"))

    if y10 is not None:
        t = f"The 10-year yield is {y10.iloc[-1]:.2f}% ({_sg(w10, 0, 'bp')} on the week, {_sg(m10, 0, 'bp')} on the month)."
        if "driver REAL" in rd:
            t += " Real yields are doing the work, which points to growth and policy rather than inflation fears."
        elif "driver INF" in rd or "driver BREAKEVEN" in rd:
            t += " Inflation expectations are doing the work, so this is an inflation story more than a growth one."
        if d_dir and d_vol:
            against = (w10 or 0) > 0 and "down" in d_dir["state"].lower() or (w10 or 0) < 0 and "up" in d_dir["state"].lower()
            t += (f" {'Despite that, the' if against else 'The'} trend signal reads {d_dir['state'].lower()} "
                  f"({_days(d_dir['days'])}) with volatility {d_vol['state'].lower()}")
            t += ": a calm market where moves tend to grind rather than jump." if d_vol["state"] == "Contracting" else \
                 ": moves are getting larger, so the direction carries more weight."
        if "short end leading" in tp:
            t += " Over the year the rise in long yields is mostly the expected Fed path, not extra term premia."
        elif "term premia" in tp and "leading" in tp:
            t += " Over the year term premia, the extra pay for holding long bonds, is driving long yields."
        themes.append(dict(title="Long-term rates", text=t, ref="r10-chart"))

    if c210:
        t = f"The 2s10s curve is {c210['spread']:.0f}bp in a {c210['regime'].lower()} regime ({_days(c210['days'])})."
        if c530:
            t += f" Further out, 5s30s is a {c530['regime'].lower()}."
        probs = sorted(trans.get("probs", []), key=lambda x: -x["p"])
        if probs and trans.get("samples"):
            t += (f" Historically this regime has most often turned into a {probs[0]['name'].lower()} "
                  f"({probs[0]['p']:.0f}% of {trans['samples']} cases) within 20 trading days.")
        themes.append(dict(title="Yield curve", text=t, ref="curve-matrix"))

    if spx is not None:
        t = f"The S&P 500 is {_sg(wspx, 1, '%')} on the week and {_sg(mspx, 1, '%')} on the month"
        t += f", with the VIX at {vix.iloc[-1]:.1f}." if vix is not None else "."
        if sb:
            st, bd = "↑" in sb.split("·")[0], "Bonds ↑" in sb
            t += {(True, True): " Stocks and bonds are rising together.",
                  (True, False): " Stocks are rising while bonds sell off.",
                  (False, True): " Bonds are rallying while stocks fall: a defensive tilt.",
                  (False, False): " Stocks and bonds are falling together, so bonds are not hedging."}[(st, bd)]
        if "breadth" in brd:
            try:
                b_pct = int(brd.split("breadth ")[1].split("%")[0])
                t += (f" Only {b_pct}% of sectors are above their 50-day average, so gains rest on a few areas."
                      if b_pct < 40 else f" {b_pct}% of sectors are above their 50-day average: a broad advance."
                      if b_pct > 65 else f" {b_pct}% of sectors are above their 50-day average.")
            except (IndexError, ValueError):
                pass
        if "MELT-UP" in rot:
            t += " Sectors are moving together while the index rises, a melt-up pattern that tends to be crowded."
        themes.append(dict(title="Equities and risk appetite", text=t, ref="eq-stockbond"))

    if hy is not None:
        t = f"The high-yield spread is {hy.iloc[-1] * 100:.0f}bp ({_sg(whi, 0, 'bp')} on the week, {_sg(mhi, 0, 'bp')} on the month)."
        if "Broad widening" in cred:
            t += " Widening is spreading across rating buckets, an early sign of stress that equities often price late."
        elif "Broad tightening" in cred:
            t += " Spreads are tightening across ratings: credit is supportive."
        themes.append(dict(title="Credit", text=t, ref="cf-credit"))

    if dxy is not None:
        t = f"The dollar index is {dxy.iloc[-1]:.1f} ({_sg(wdxy, 1, '%')} on the week, {_sg(mdxy, 1, '%')} on the month)."
        if "BASE-DRIVEN" in fxb:
            t += " The move is the dollar's own: it is up against nearly every major currency."
        elif "OTHERS" in fxb:
            t += " Other currencies are driving FX more than the dollar itself."
        themes.append(dict(title="Dollar and FX", text=t, ref="fx-breadth"))

    if gold is not None:
        t = f"Gold is ${gold.iloc[-1]:,.0f} ({_sg(wg, 1, '%')} week, {_sg(mg, 1, '%')} month)"
        t += f" and WTI crude ${oil.iloc[-1]:.1f} ({_sg(_chg(oil, WEEK, pct=True), 1, '%')} week)." if oil is not None else "."
        if g_dir and g_vol:
            gd = g_dir["state"].lower().replace("gold ", "")
            t += f" Gold's trend signal points {gd} ({_days(g_dir['days'])}) with volatility {g_vol['state'].lower()}."
        themes.append(dict(title="Gold and commodities", text=t, ref="gold-chart"))

    covr = (B.get("storm-covr") or {}).get("current", {}).get("name", "")
    xcov = (B.get("cfr-cov") or {}).get("current", {}).get("name", "")
    natr = (B.get("storm-natr") or {}).get("current", {}).get("name", "")
    if covr or xcov:
        t = ""
        if covr:
            st = covr.split(" ·")[0]
            t += {"HIGH": "Bonds, stocks and oil are moving together, so one macro factor is driving all three and "
                          "diversification across them is weak.",
                  "LOW": "Bonds, stocks and oil are each trading on their own story, so spreading risk across them works well.",
                  }.get(st.split()[0], "Bonds, stocks and oil are only partly linked: no single macro factor dominates.")
            try:
                rho = float(covr.split("UB·ES ")[1].split(" ")[0].replace("−", "-"))
                t += (" Bonds and stocks are moving in opposite directions, so bonds are hedging equity risk." if rho < -0.3 else
                      " Bonds and stocks are moving in the same direction, so bonds are not hedging equity risk." if rho > 0.3 else "")
            except (IndexError, ValueError):
                pass
        if "WEAK" in xcov:
            t += " Stocks, yields and the dollar are only loosely linked, which leaves room for each to move on its own news."
        elif "STRONG" in xcov:
            t += " Stocks, yields and the dollar are tightly linked, so a shock in one tends to spread to the others."
        if natr.startswith("LOW"):
            t += " Bond volatility is low and still falling."
        elif natr.startswith("HIGH"):
            t += " Bond volatility is high, which tends to unsettle every other asset."
        themes.append(dict(title="Cross-asset links", text=t.strip(), ref="storm-covr"))

    # ---- what changed (regime flips in the last week, then outsized moves)
    changed = []

    def flip(label, state, days, ref):
        if state and days is not None and days <= WEEK:
            changed.append(dict(text=f"{label} turned {state.lower()} {('today' if days <= 1 else f'{days} trading days ago')}.",
                                ref=ref, days=days))
    for bid, nm in (("r10-dials", "10Y"), ("gold-dials", "Gold")):
        for it in (B.get(bid) or {}).get("items", []):
            flip(f"{nm} {it['title'].lower()}", it["state"], it.get("days"), bid.replace("-dials", "-chart"))
    for col in ("2s10s", "5s30s"):
        c = _cell(B, "Nominal", col)
        if c:
            flip(f"The {col} curve", c["regime"], c.get("days"), "curve-matrix")
    if xa.get("name"):
        flip("The cross-asset mix", xa["name"].replace("▲", "up").replace("▼", "down"), xa.get("days"), "xasset-timeline")
    for r in (B.get("storm-pema") or {}).get("rows", []):
        try:
            run = int(r["cells"][2]["text"].rstrip("d"))
        except (KeyError, IndexError, ValueError):
            continue
        flip(f"The {_nm(r['name'])} trend", "up" if r["cells"][0]["text"] == "GREEN" else "down", run, "storm-pema")
    changed.sort(key=lambda x: x["days"])
    moves = []
    for name, s, pct, unit in (("US 10Y", y10, False, "bp"), ("US 2Y", y2, False, "bp"), ("S&P 500", spx, True, "%"),
                               ("Dollar index", dxy, True, "%"), ("Gold", gold, True, "%"), ("WTI crude", oil, True, "%"),
                               ("VIX", vix, False, " pts"), ("High-yield spread", hy, False, "bp")):
        z = _z(s, WEEK, pct)
        if abs(z) >= 1.25:
            v = _chg(s, WEEK, pct=pct) if pct else _chg(s, WEEK, 100 if unit == "bp" else 1)
            moves.append((abs(z), dict(text=f"{name} moved {_sg(v, 1 if unit != 'bp' else 0, unit)} this week, "
                                            f"a larger-than-usual move ({abs(z):.1f}× a typical week).", ref=None)))
    changed = [dict(text=c["text"], ref=c["ref"]) for c in changed[:6]] + [m for _, m in sorted(moves, key=lambda x: -x[0])[:3]]
    if not changed:
        changed = [dict(text="No regime changed in the past week: the readings above have held.", ref=None)]

    # ---- what to watch
    watch = []
    if fed:
        watch.append(dict(text=f"The {fed['meeting']} Fed meeting: {fed['hike']:.0f}% hike / {fed['hold']:.0f}% hold / "
                                f"{fed['cut']:.0f}% cut priced. A surprise either way would reset the front end.", ref="fedwatch"))
    near = []
    for r in (B.get("storm-pema") or {}).get("rows", []):
        txt = r["cells"][-1]["text"] if r.get("cells") else ""
        try:
            pctd = float(txt.split("(")[1].split("%")[0])
        except (IndexError, ValueError):
            continue
        near.append((abs(pctd), _nm(r["name"]), txt.replace("→ ", "")))
    for dist, nm, txt in sorted(near)[:3]:
        if dist <= 2.0:
            way = "up" if txt.startswith("GREEN") else "down"
            lvl = txt.split(" @ ")[1].split(" (")[0]
            watch.append(dict(text=f"The {nm} trend turns {way} at {lvl}, only {dist:.2f}% away.", ref="storm-pema"))
    if hy is not None and spx is not None and "widening" in cred.lower() and (mspx or 0) > 0:
        watch.append(dict(text="Credit and stocks disagree: spreads are widening while the S&P rises. "
                               "Historically one of them gives way; watch whether high-yield keeps widening.", ref="cf-credit"))
    if dxy is not None and y10 is not None and (wdxy or 0) > 0.5 and (w10 or 0) < 0:
        watch.append(dict(text="The dollar is rising while yields fall, which usually signals demand for safety "
                               "rather than rate differentials.", ref="fx-wdiff"))
    if c210 and c210.get("days", 99) <= 2:
        watch.append(dict(text=f"The new {c210['regime'].lower()} in 2s10s is only {_days(c210['days'])} old; "
                               f"young regimes often reverse (median run {_days(trans.get('median_run', 0))}).", ref="curve-trans"))
    if d_vol and d_vol["state"] == "Contracting" and d_vol.get("days", 0) >= 10:
        watch.append(dict(text=f"Rate volatility has contracted for {_days(d_vol['days'])}. Long quiet spells tend to end "
                               "with a sharp move; an expansion would make the 10Y direction matter more.", ref="r10-chart"))
    if S["fred:ICSA"] is not None:
        ic = S["fred:ICSA"]
        avg4 = float(ic.iloc[-4:].mean()) / 1000
        watch.append(dict(text=f"Weekly jobless claims ({avg4:.0f}k four-week average). A sustained rise would "
                               "challenge the hikes priced into futures.", ref="g-claims"))

    # ---- bottom line (three bullets) and headline
    bl = []
    if fed:
        bl.append(f"Markets price a {('tighter' if fed.get('moves', 0) > 0 else 'looser')} Fed: "
                  f"{max(fed['hike'], fed['cut']):.0f}% odds of a {('hike' if fed['hike'] >= fed['cut'] else 'cut')} "
                  f"at the {fed['meeting'].split(',')[0]} meeting.")
    if y10 is not None:
        bl.append(f"Long yields {'eased' if (w10 or 0) < 0 else 'rose'} this week (10Y {y10.iloc[-1]:.2f}%, "
                  f"{_sg(w10, 0, 'bp')}){', in a calm, low-volatility regime' if d_vol and d_vol['state'] == 'Contracting' else ''}.")
    risk = []
    if spx is not None:
        risk.append(f"stocks {'up' if (wspx or 0) >= 0 else 'down'} {abs(wspx or 0):.1f}%")
    if dxy is not None:
        risk.append(f"dollar {'up' if (wdxy or 0) >= 0 else 'down'} {abs(wdxy or 0):.1f}%")
    if hy is not None:
        pass
    if risk:
        t = "Risk assets: " + " and ".join(risk) + " on the week."
        if hy is not None and "widening" in cred.lower() and (mhi or 0) > 0:
            t += f" Credit is the weak spot: high-yield spreads are {mhi:.0f}bp wider over the month."
        elif hy is not None:
            t += f" High-yield spreads {'widened' if (whi or 0) > 0 else 'tightened'} {abs(whi or 0):.0f}bp."
        bl.append(t)

    parts = []
    if fed:
        parts.append("hikes priced" if fed.get("moves", 0) > 0.5 else "cuts priced" if fed.get("moves", 0) < -0.5 else "Fed on hold")
    if w10 is not None:
        parts.append("yields easing" if w10 < -3 else "yields rising" if w10 > 3 else "yields steady")
    if wdxy is not None:
        parts.append("dollar firm" if wdxy > 0.3 else "dollar soft" if wdxy < -0.3 else "dollar flat")
    if "widening" in cred.lower():
        parts.append("credit widening")
    headline = (", ".join(parts[:-1]) + " and " + parts[-1]) if len(parts) > 1 else (parts[0] if parts else "Macro update")
    headline = headline[0].upper() + headline[1:]

    views = _positioning(B, S, fed, cred, brd, fxb, d_dir, g_dir, c210, c530, prev, data_to)
    return dict(headline=headline, data_to=data_to, bottom_line=bl, table=table, themes=themes,
                changed=changed, watch=watch[:6], views=views)


# ----------------------------------------------------------------------------- signal tilt
def _trend(B, key):
    """Trend board row -> (state +1/-1, run days, flip level text, distance %)."""
    for r in (B.get("storm-pema") or {}).get("rows", []):
        if r["name"].split(" (")[0] == key or key in r["name"]:
            c = [x.get("text", "") for x in r["cells"]]
            try:
                lvl = c[4].split(" @ ")[1].split(" (")[0]
                dist = abs(float(c[4].split("(")[1].split("%")[0]))
            except (IndexError, ValueError):
                lvl, dist = None, None
            return (1 if c[0] == "GREEN" else -1), c[2], lvl, dist
    return None


def _positioning(B, S, fed, cred, brd, fxb, d_dir, g_dir, c210, c530, prev, data_to):
    """Each asset: a handful of signals scored +1 / -1, summed into a Positive / Neutral / Negative signal tilt.
    Horizon is the next few weeks; every signal is one the dashboard shows."""
    y10, r10, spx, vix, dxy, hy = (S["fred:DGS10"], S["fred:DFII10"], S["yf:^GSPC"], S["yf:^VIX"],
                                   S["yf:DX-Y.NYB"], S["fred:BAMLH0A0HYM2"])
    rows = []

    def add(asset, sigs, trig, ref, labels=("Positive", "Neutral", "Negative")):
        sigs = [x for x in sigs if x and x[0]]
        score = sum(v for v, _ in sigs)
        n = max(len(sigs), 1)
        view = labels[0] if score >= 2 else labels[2] if score <= -2 else labels[1]
        side = 1 if view == labels[0] else -1 if view == labels[2] else 0
        if side:
            why = [t for v, t in sigs if v == side][:3]
        else:
            pos, neg = [t for v, t in sigs if v > 0][:2], [t for v, t in sigs if v < 0][:2]
            why = ([("for: " + ", ".join(pos))] if pos else []) + ([("against: " + ", ".join(neg))] if neg else [])
        rows.append(dict(asset=asset, view=view, side=side, score=score, n=n,
                         why="; ".join(why) if why else "signals mixed", trigger=trig, ref=ref))

    def tr(key, up_txt, dn_txt):
        t = _trend(B, key)
        return (t[0], up_txt if t[0] > 0 else dn_txt) if t else None

    def lvl_trigger(key, what):
        t = _trend(B, key)
        if not t or not t[2]:
            return None
        away = "under 0.1% away" if t[3] < 0.1 else f"{t[3]:.1f}% away"
        return f"{what} trend turns {'down' if t[0] > 0 else 'up'} at {t[2]} ({away})"

    w10 = _chg(y10, WEEK, 100)
    # Duration: long Treasuries
    sig = [tr("UB", "bond futures trending up", "bond futures trending down")]
    if d_dir:
        sig.append((1 if "down" in d_dir["state"].lower() else -1 if "up" in d_dir["state"].lower() else 0,
                    f"10Y regime: {d_dir['state'].lower()}"))
    if w10 is not None and abs(w10) >= 5:
        sig.append((-1 if w10 > 0 else 1, f"10Y {_sg(w10, 0, 'bp')} on the week"))
    if fed.get("path_wk") is not None and abs(fed["path_wk"]) >= 5:
        sig.append((-1 if fed["path_wk"] > 0 else 1, f"Fed path repriced {_sg(fed['path_wk'], 0, 'bp')}"))
    if fed.get("moves") is not None and abs(fed["moves"]) >= 1:
        sig.append((-1 if fed["moves"] > 0 else 1, f"{abs(fed['moves']):.1f} {'hikes' if fed['moves'] > 0 else 'cuts'} priced"))
    add("US Treasuries (duration)", sig, lvl_trigger("UB", "Bond-futures"), "storm-pema")

    # Curve
    def cv(c):
        if not c:
            return 0
        r = c["regime"].lower()
        return 1 if "steepener" in r else -1 if "flattener" in r else 0
    a, b = cv(c210), cv(c530)
    sig = []
    if c210:
        sig.append((a * (1 if c210.get("days", 0) >= 3 else 0.5), f"2s10s {c210['regime'].lower()}"))
    if c530:
        sig.append((b * (1 if c530.get("days", 0) >= 3 else 0.5), f"5s30s {c530['regime'].lower()}"))
    sc = sum(v for v, _ in sig)
    side = 1 if sc >= 1.5 else -1 if sc <= -1.5 else 0
    rows.append(dict(asset="Yield curve", view={1: "Steepener", -1: "Flattener", 0: "Neutral"}[side], side=side,
                     score=sc, n=2, why="; ".join(t for _, t in sig) + ("" if side else " (segments disagree)"),
                     trigger="2s10s and 5s30s settle in the same steepener or flattener regime" if not side else
                     f"2s10s leaves its {c210['regime'].lower()} regime" if c210 else "", ref="curve-matrix"))

    # US equities
    sig = [tr("ES", "S&P futures trending up", "S&P futures trending down"),
           tr("NQ", "Nasdaq trending up", "Nasdaq trending down")]
    wv = _chg(vix, WEEK)
    if wv is not None and abs(wv) >= 1.5:
        sig.append((-1 if wv > 0 else 1, f"VIX {_sg(wv, 1)} on the week"))
    if "widening" in cred.lower():
        sig.append((-1, "credit spreads widening across ratings"))
    elif "tightening" in cred.lower():
        sig.append((1, "credit spreads tightening"))
    try:
        bp = int(brd.split("breadth ")[1].split("%")[0])
        if bp < 30:
            sig.append((-1, f"narrow breadth ({bp}% of sectors above 50d)"))
        elif bp > 65:
            sig.append((1, f"broad breadth ({bp}% of sectors above 50d)"))
    except (IndexError, ValueError):
        pass
    add("US equities", sig, lvl_trigger("ES", "S&P futures"), "eq-stockbond")

    # Credit
    sig = []
    if "widening" in cred.lower():
        sig.append((-1, "widening spreading across ratings"))
    elif "tightening" in cred.lower():
        sig.append((1, "tightening across ratings"))
    mh, wh = _chg(hy, MONTH, 100), _chg(hy, WEEK, 100)
    if mh is not None and abs(mh) >= 15:
        sig.append((-1 if mh > 0 else 1, f"HY spread {_sg(mh, 0, 'bp')} over the month"))
    if wh is not None and abs(wh) >= 10:
        sig.append((-1 if wh > 0 else 1, f"HY spread {_sg(wh, 0, 'bp')} on the week"))
    trig = None
    if hy is not None and len(hy) > MONTH:
        ref_lvl = float(hy.iloc[-1 - MONTH]) * 100
        trig = f"High-yield spread back {'below' if mh and mh > 0 else 'above'} {ref_lvl:.0f}bp (its level a month ago)"
    add("High-yield credit", sig, trig, "cf-credit")

    # Dollar
    sig = [tr("Dollar", "dollar trending up", "dollar trending down")]
    if "BASE-DRIVEN" in fxb:
        try:
            net = int(fxb.split("net ")[1].split(" ")[0])
            sig.append((1 if net > 0 else -1, f"dollar {'up' if net > 0 else 'down'} against {abs(net)} of 6 majors"))
        except (IndexError, ValueError):
            pass
    md = _chg(dxy, MONTH, pct=True)
    if md is not None and abs(md) >= 1:
        sig.append((1 if md > 0 else -1, f"{_sg(md, 1, '%')} over the month"))
    add("US dollar", sig, lvl_trigger("Dollar", "Dollar"), "fx-breadth")

    # Gold
    sig = [tr("Gold", "gold futures trending up", "gold futures trending down")]
    if g_dir:
        sig.append((1 if "up" in g_dir["state"].lower() else -1 if "down" in g_dir["state"].lower() else 0,
                    f"gold regime: {g_dir['state'].lower().replace('gold ', '')}"))
    mr = _chg(r10, MONTH, 100)
    if mr is not None and abs(mr) >= 15:
        sig.append((-1 if mr > 0 else 1, f"real yields {_sg(mr, 0, 'bp')} over the month"))
    if md is not None and abs(md) >= 1:
        sig.append((-1 if md > 0 else 1, f"dollar {_sg(md, 1, '%')} over the month"))
    add("Gold", sig, lvl_trigger("Gold", "Gold"), "gold-chart")

    # Oil
    oil = S["yf:CL=F"]
    sig = [tr("Crude", "crude trending up", "crude trending down")]
    wo, mo = _chg(oil, WEEK, pct=True), _chg(oil, MONTH, pct=True)
    if wo is not None and abs(wo) >= 3:
        sig.append((1 if wo > 0 else -1, f"{_sg(wo, 1, '%')} on the week"))
    if mo is not None and abs(mo) >= 5:
        sig.append((1 if mo > 0 else -1, f"{_sg(mo, 1, '%')} over the month"))
    add("Crude oil", sig, lvl_trigger("Crude", "Crude"), "g-crude")

    # carry forward when each view last changed
    renamed = {"Overweight": "Positive", "Underweight": "Negative"}
    old = {v["asset"]: dict(v, view=renamed.get(v.get("view"), v.get("view")), prev=renamed.get(v.get("prev"), v.get("prev")))
           for v in (prev or {}).get("views", [])}
    for v in rows:
        o = old.get(v["asset"])
        if o and o.get("view") == v["view"]:
            v["since"], v["prev"] = o.get("since", data_to), o.get("prev")
        else:
            v["since"], v["prev"] = data_to, (o or {}).get("view")
        v["score"] = round(float(v["score"]), 1)
    return rows
