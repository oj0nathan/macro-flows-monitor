"""Rates, growth, dollar and cross-border charts, each placed in the section it belongs to.

`blocks(R, H)` returns {section_id: [block, ...]}. H is the build module (helpers: ser, cat, bday_align, C, ...).
Everything here is built from free data: US Treasury / FRED, Bundesbank, Japan MoF, Bank of Canada, Yahoo Finance.
"""
import math

import numpy as np
import pandas as pd

# extra series this module needs (build.fetch_all adds them to its job list)
FRED_LONG = ["UNRATE", "ICSA", "PAYEMS", "PCE", "PCEC96", "MTSDS133FMS", "DFEDTARU"]   # from 1999
YAHOO = ["BTC-USD"]

RED, GREEN, GRAY, BLUE, ORANGE, YELLOW, PURPLE, WHITE, PINK, CYAN = (
    "#ff5c5c", "#2ecc71", "#6b7785", "#4c9aff", "#ff9f43", "#f5c542", "#b18cff", "#e6edf3", "#f472b6", "#22d3ee")


def boc(start="2013-01-01"):
    """Bank of Canada Valet: benchmark 2Y and 5Y Government of Canada bond yields."""
    import requests
    r = requests.get("https://www.bankofcanada.ca/valet/observations/BD.CDN.2YR.DQ.YLD,BD.CDN.5YR.DQ.YLD/json",
                     params={"start_date": start}, timeout=60,
                     headers={"User-Agent": "Mozilla/5.0 (compatible; macro-flows-monitor/1.0)"})
    r.raise_for_status()
    rows = {}
    for o in r.json()["observations"]:
        try:
            rows[pd.Timestamp(o["d"])] = (float(o["BD.CDN.2YR.DQ.YLD"]["v"]), float(o["BD.CDN.5YR.DQ.YLD"]["v"]))
        except (KeyError, ValueError, TypeError):
            pass
    return pd.DataFrame.from_dict(rows, orient="index", columns=["2Y", "5Y"]).sort_index()


def bf(ind, now, why, out=None):
    b = [["Indicator", ind]]
    if now:
        b.append(["Now", now])
    b.append(["Why it matters", why])
    if out:
        b.append(["Outcomes", " · ".join(out)])
    return b


def sgn(v, d=0, u=""):
    return f"{v:+.{d}f}{u}".replace("-", "−")


# ----------------------------------------------------------------------------- Fed phases
def fed_phases(tgt, start="2015-01-01", gap_days=400, tail_days=120):
    """Split the policy-rate history into hiking, cutting and hold phases."""
    tgt = tgt.dropna()
    ch = tgt.diff()
    ev = ch[(ch != 0) & ch.notna() & (ch.index >= start)]
    eps = []
    for d, v in ev.items():
        s = 1 if v > 0 else -1
        if eps and eps[-1][0] == s and (d - eps[-1][2]).days <= gap_days:
            eps[-1][2] = d
        else:
            eps.append([s, d, d])
    end = tgt.index[-1]
    phases, cur = [], pd.Timestamp(start)
    for i, (s, a, b) in enumerate(eps):
        if (a - cur).days > 20:
            phases.append(["hold", cur, a])
        last = i == len(eps) - 1
        b2 = end if last and (end - b).days <= tail_days else b
        phases.append(["hikes" if s > 0 else "cuts", a, b2])
        cur = b2
    if (end - cur).days > 20:
        phases.append(["hold", cur, end])
    out = []
    for k, a, b in phases:
        lvl = tgt[(tgt.index >= a) & (tgt.index <= b)].mean()
        kind = "zero rate" if k == "hold" and lvl < 0.5 else k
        yrs = f"{a.year}" if a.year == b.year else f"{a.year}–{b.year % 100:02d}"
        out.append(dict(kind=kind, start=a, end=b, label=f"{yrs} {kind}"))
    return out


PHASE_COL = {"hikes": RED, "cuts": GREEN, "hold": GRAY, "zero rate": "#3a4450"}
PHASE_KEYS = ["hikes", "cuts", "hold", "zero rate"]


def phase_band(phases, index, H):
    code = pd.Series(np.nan, index=index)
    for p in phases:
        code[(index >= p["start"]) & (index <= p["end"])] = PHASE_KEYS.index(p["kind"])
    return dict(type="band", data=H.cat(code.dropna()), colors=[PHASE_COL[k] for k in PHASE_KEYS],
                labels=["Fed hiking", "Fed cutting", "Fed on hold", "Zero rates"])


# ----------------------------------------------------------------------------- term premia (decomp section)
def term_premia(R, H):
    y = H.bday_align(R["fred:DGS2"].rename("y2"), R["fred:DGS10"].rename("y10"), R["fred:DGS30"].rename("y30")).dropna()
    d = y.diff() * 100
    tgt = R["fred:DFEDTARU"]
    phases = fed_phases(tgt)
    pieces = {}
    for t in (10, 30):
        beta = (d[f"y{t}"].rolling(250, min_periods=120).cov(d["y2"]) /
                d["y2"].rolling(250, min_periods=120).var()).shift(1).bfill()
        sp = beta * d["y2"]
        pieces[t] = dict(sp=sp, tp=d[f"y{t}"] - sp, beta=beta)
    out = []

    # 1. one-year change split, 10Y and 30Y, with Fed phases
    panes = [dict(height=30, title="Fed", series=[phase_band(phases, y.index[y.index >= "2016-01-01"], H)])]
    for t in (10, 30):
        sp, tp = pieces[t]["sp"].rolling(250).sum(), pieces[t]["tp"].rolling(250).sum()
        tot = (y[f"y{t}"] - y[f"y{t}"].shift(250)) * 100
        panes.append(dict(height=190, title=f"{t}Y · 1-year change", series=[
            dict(type="stack", components=[dict(name=f"{t}Y short-end piece", color=ORANGE, data=H.ser(sp, 0, "2016-01-01")),
                                           dict(name=f"{t}Y term-premia piece", color=BLUE, data=H.ser(tp, 0, "2016-01-01"))]),
            dict(type="line", name=f"{t}Y 1-year change (bp)", color=WHITE, data=H.ser(tot, 0, "2016-01-01"), zero=True)]))
    s10, t10 = pieces[10]["sp"].iloc[-250:].sum(), pieces[10]["tp"].iloc[-250:].sum()
    s30, t30 = pieces[30]["sp"].iloc[-250:].sum(), pieces[30]["tp"].iloc[-250:].sum()
    lead = "short end leading" if abs(s10) > abs(t10) else "term premia leading"
    out.append(dict(
        type="chart", id="tp-split", title="Long end · short-end piece vs term-premia piece", window=3650, wide=True,
        current=dict(name=f"10Y: short end {sgn(s10)}bp · term premia {sgn(t10)}bp ({lead})",
                     color=ORANGE if abs(s10) > abs(t10) else BLUE),
        source="US Treasury / FRED (DGS2, DGS10, DGS30, DFEDTARU) · rolling 1-year beta of daily moves to the 2Y",
        info="Each day's move in the 10Y (or 30Y) is split in two: the part explained by the 2Y yield (its rolling "
             "one-year sensitivity × the 2Y move), and everything else. The first is the policy path, the second "
             "is the extra compensation for holding a long bond (term premia). Shaded strip: what the Fed was doing.",
        brief=bf("Daily 10Y / 30Y moves split into the 2Y-driven part (short-end piece) and the rest (term-premia "
                 "piece), summed over one year · Fed hiking / cutting / hold strip",
                 f"10Y one-year change {sgn(s10 + t10)}bp = short end {sgn(s10)} + term premia {sgn(t10)}; "
                 f"30Y = {sgn(s30)} + {sgn(t30)}",
                 "Hikes push the long end up through the short end; when the Fed pauses or cuts while growth is "
                 "still strong, term premia takes over and stops the long end from rallying",
                 ["Orange dominant → the policy path is driving the long end",
                  "Blue dominant → term premia driving: long yields set by growth, inflation and supply risk",
                  "Blue rising while the Fed cuts → long end refusing to rally"]),
        panes=panes))

    # 2. cumulative since the last hike of the previous cycle
    cuts = [i for i, p in enumerate(phases) if p["kind"] == "cuts"]
    hik = [i for i in range(cuts[-1]) if phases[i]["kind"] == "hikes"] if cuts else []
    if hik:
        anchor = phases[hik[-1]]["end"]
        sub = y.index > anchor
        panes = []
        now = []
        for t in (10, 30):
            sp, tp = pieces[t]["sp"][sub].cumsum(), pieces[t]["tp"][sub].cumsum()
            tot = (y[f"y{t}"][sub] - y[f"y{t}"][y.index <= anchor].iloc[-1]) * 100
            st = str(anchor.date())
            panes.append(dict(height=200, title=f"{t}Y since {anchor:%b %Y}", series=[
                dict(type="line", name=f"{t}Y yield change", color=WHITE, data=H.ser(tot, 0, st), zero=True),
                dict(type="line", name="Short-end piece", color=ORANGE, data=H.ser(sp, 0, st)),
                dict(type="line", name="Term-premia piece", color=BLUE, data=H.ser(tp, 0, st))]))
            now.append(f"{t}Y {sgn(tot.iloc[-1])}bp = short end {sgn(sp.iloc[-1])} + term premia {sgn(tp.iloc[-1])}")
        out.append(dict(
            type="chart", id="tp-since", title=f"Since the last hike of the previous cycle ({anchor:%d %b %Y})",
            window=(y.index[-1] - anchor).days + 10, wide=True,
            source="US Treasury / FRED · same split, summed day by day from the last hike",
            info="Cumulative change in the 10Y and 30Y since the Fed's last hike before its most recent cutting "
                 "cycle, split into the short-end and term-premia pieces. The pieces add up to the white line.",
            brief=bf("Cumulative 10Y / 30Y change since the previous cycle's last hike, split into short-end and "
                     "term-premia pieces", " · ".join(now),
                     "Shows how much of the long end is still compensation built up during the pause and cuts, "
                     "which comes back if the Fed tries to stop early",
                     ["Blue line high and flat → term premia still embedded in the long end",
                      "Blue falling → that premium unwinding (long-end rallies can last)",
                      "White never makes a lower low while orange falls → term premia capping the rally"]),
            panes=panes))

    # 3. term premia by Fed phase + real policy rate
    core = R["fred:CPILFESL"].pct_change(12) * 100
    core_d = core.reindex(core.index.union(tgt.index)).ffill().reindex(tgt.index)
    real = tgt - core_d
    cats, v10, v30, foot = [], [], [], []
    for p in phases:
        m = (y.index > p["start"]) & (y.index <= p["end"])
        if m.sum() < 15:
            continue
        cats.append(p["label"])
        v10.append(round(float(pieces[10]["tp"][m].sum()), 0))
        v30.append(round(float(pieces[30]["tp"][m].sum()), 0))
        rr = real[(real.index >= p["start"]) & (real.index <= p["end"])].mean()
        foot.append(f"real {rr:+.1f}%")
    last = phases[-1]
    out.append(dict(
        type="bars", id="tp-phases", title="Term premia by Fed phase", unit="bp",
        categories=cats, foot=foot, foot_label="Policy rate − core CPI",
        series=[dict(name="10Y term-premia piece", color=BLUE, values=v10),
                dict(name="30Y term-premia piece", color=PURPLE, values=v30)],
        source="US Treasury / FRED (DGS2/10/30, DFEDTARU, CPILFESL) · phases from changes in the Fed's target",
        info="Sum of the daily term-premia piece over each phase of Fed policy. The figure under each phase is the "
             "average policy rate minus core CPI inflation (positive = restrictive against inflation).",
        brief=bf("Term-premia piece of the 10Y and 30Y summed over each hiking, cutting and hold phase · "
                 "average real policy rate per phase",
                 f"Current phase ({last['label']}): 10Y {sgn(v10[-1])}bp · 30Y {sgn(v30[-1])}bp",
                 "Term premia compresses while the Fed hikes and expands when it pauses or cuts into a strong "
                 "economy, which is why long yields can rise during cuts",
                 ["Negative bars in hikes → normal: tightening caps long-term growth and inflation",
                  "Positive bars in pause / cuts → the long end pricing more growth and inflation later"])))
    return out, phases


# ----------------------------------------------------------------------------- curve section
def curve_extra(R, H, phases):
    y = H.bday_align(*[R[f"fred:DGS{t}"].rename(f"n{t}") for t in (2, 5, 10, 30)],
                     *[R[f"fred:DFII{t}"].rename(f"r{t}") for t in (5, 10, 30)]).dropna()
    for t in (5, 10, 30):
        y[f"b{t}"] = y[f"n{t}"] - y[f"r{t}"]
    out = []
    # 1. one-year regimes on 2s10s and 2s30s
    panes, now = [], []
    for a, b in ((2, 10), (2, 30)):
        code = H.classify_curve(y[f"n{a}"], y[f"n{b}"], w=250)
        sp = (y[f"n{b}"] - y[f"n{a}"]) * 100
        c = int(code.dropna().iloc[-1])
        now.append(f"{a}s{b}s {sp.iloc[-1]:.0f}bp, {H.CURVE_REG[c].lower()} {H.run_length(code)}d")
        panes.append(dict(height=170, title=f"{a}s{b}s", series=[
            dict(type="band", data=H.cat(code), colors=H.CURVE_COL, labels=H.CURVE_REG),
            dict(type="line", name=f"{a}s{b}s (bp)", color=WHITE, data=H.ser(sp, 1), zero=True)]))
    out.append(dict(
        type="chart", id="curve-1y", title="2s10s and 2s30s · one-year regime", window=3650, wide=True,
        source="US Treasury / FRED · regime from each leg's 250-day change",
        info="Same regime rules as the matrix above, but on one-year changes instead of two weeks, so the colour "
             "shows the cycle rather than the noise. Bear flattener = yields up, short end up more (a hiking Fed).",
        brief=bf("2s10s and 2s30s spreads, shaded by the regime of each leg's one-year change",
                 " · ".join(now),
                 "The one-year regime tells you which end of the curve is in control over the cycle",
                 ["Bear flattener → Fed hiking, short end leads", "Bull steepener → cuts priced, short end falls faster",
                  "Bear steepener → term premia / inflation risk lifting the long end"]),
        panes=panes))

    # 2. this year vs 2022
    yr = y.index[-1].year

    def chg(col, a, b):
        s = y[col]
        s0 = s[s.index <= a]
        s1 = s[s.index <= b]
        return float((s1.iloc[-1] - s0.iloc[-1]) * 100) if len(s0) and len(s1) else float("nan")
    p22 = (pd.Timestamp("2021-12-31"), pd.Timestamp("2022-12-31"))
    pyt = (pd.Timestamp(f"{yr - 1}-12-31"), y.index[-1])
    cats = ["2Y yield", "10Y yield", "30Y yield", "2s10s", "2s30s"]

    def row(a, b):
        v2, v10, v30 = chg("n2", a, b), chg("n10", a, b), chg("n30", a, b)
        return [round(v2), round(v10), round(v30), round(v10 - v2), round(v30 - v2)]
    r22, ryt = row(*p22), row(*pyt)
    out.append(dict(
        type="bars", id="curve-vs2022", title=f"{yr} so far vs 2022", unit="bp", categories=cats,
        series=[dict(name="2022", color=RED, values=r22), dict(name=f"{yr} to date", color=YELLOW, values=ryt)],
        source="US Treasury / FRED · calendar-year changes",
        info="Calendar-year change in each yield and spread. 2022 is the reference hiking year: the 2Y rose much "
             "more than the 10Y and the curve flattened hard.",
        brief=bf("Calendar-year change in the 2Y, 10Y, 30Y and the 2s10s / 2s30s spreads: 2022 vs this year",
                 f"{yr}: 2Y {sgn(ryt[0])}bp, 2s10s {sgn(ryt[3])}bp · 2022: 2Y {sgn(r22[0])}bp, 2s10s {sgn(r22[3])}bp",
                 "Scales the current cycle against the last big hiking year",
                 ["Same signs as 2022 → same regime (bear flattening)", "Ratio of the bars → size of this cycle vs 2022"])))

    # 3. real vs breakeven part of the flattening
    def split(a, b):
        res = []
        for lo, hi in ((5, 30), (10, 30)):
            res += [round(chg(f"n{hi}", a, b) - chg(f"n{lo}", a, b)),
                    round(chg(f"r{hi}", a, b) - chg(f"r{lo}", a, b)),
                    round(chg(f"b{hi}", a, b) - chg(f"b{lo}", a, b))]
        return res
    s22, syt = split(*p22), split(*pyt)
    cats = ["5s30s 2022", f"5s30s {yr}", "10s30s 2022", f"10s30s {yr}"]
    vals = [s22[0:3], syt[0:3], s22[3:6], syt[3:6]]
    out.append(dict(
        type="bars", id="curve-realbe", title="Is the curve move real rates or inflation?", unit="bp", categories=cats,
        series=[dict(name="Nominal curve", color=WHITE, values=[v[0] for v in vals]),
                dict(name="Real-yield curve", color=BLUE, values=[v[1] for v in vals]),
                dict(name="Breakeven curve", color=ORANGE, values=[v[2] for v in vals])],
        source="US Treasury / FRED (DGS, DFII) · breakeven = nominal − TIPS real",
        info="Change in each curve over the calendar year, split into the real-yield curve and the breakeven "
             "(inflation) curve; the two add up to the nominal. TIPS start at 5 years, so 2s10s cannot be split "
             "with free data; 5s30s and 10s30s are used instead.",
        brief=bf("Calendar-year change in the 5s30s and 10s30s curves, split into real-yield and breakeven curves",
                 f"{yr} 5s30s {sgn(syt[0])}bp = real {sgn(syt[1])} + breakeven {sgn(syt[2])}",
                 "A real-rate flattening is a Fed tightening into growth; a breakeven flattening is the market "
                 "pricing inflation lower further out",
                 ["Blue drives the bar → real-rate (policy / growth) move",
                  "Orange drives the bar → inflation-expectations move"])))

    # 4. yields by Fed phase (last six phases)
    recent = [p for p in phases if (y.index > p["start"]).any()][-6:]
    cats, v2, v10, v30, foot = [], [], [], [], []
    for p in recent:
        a = y[y.index <= p["start"]]
        b = y[y.index <= p["end"]]
        if not len(a):
            continue
        cats.append(p["label"])
        v2.append(round(float((b.n2.iloc[-1] - a.n2.iloc[-1]) * 100)))
        v10.append(round(float((b.n10.iloc[-1] - a.n10.iloc[-1]) * 100)))
        v30.append(round(float((b.n30.iloc[-1] - a.n30.iloc[-1]) * 100)))
        foot.append(f"2s30s {sgn(v30[-1] - v2[-1])}")
    out.append(dict(
        type="bars", id="curve-phases", title="What each Fed phase did to the curve", unit="bp", categories=cats,
        foot=foot, foot_label="Change in 2s30s",
        series=[dict(name="2Y", color=ORANGE, values=v2), dict(name="10Y", color=WHITE, values=v10),
                dict(name="30Y", color=PURPLE, values=v30)],
        source="US Treasury / FRED · phases from changes in the Fed's target",
        info="Change in the 2Y, 10Y and 30Y over each of the last six phases of Fed policy.",
        brief=bf("2Y, 10Y and 30Y change over each recent hiking, cutting and hold phase",
                 f"{cats[-1]}: 2Y {sgn(v2[-1])}, 10Y {sgn(v10[-1])}, 30Y {sgn(v30[-1])}bp",
                 "The record of what the long end did the last time the Fed paused and cut",
                 ["Long end up while the Fed cuts → term premia expanding: long-end rallies do not last",
                  "Long end down with the 2Y → a normal easing cycle"])))
    return out


# ----------------------------------------------------------------------------- growth & inflation (policy section)
def growth(R, H):
    out = []
    core = R["fred:CPILFESL"]
    a3 = ((core / core.shift(3)) ** 4 - 1) * 100
    yoy = core.pct_change(12) * 100
    be5 = (R["fred:DGS5"] - R["fred:DFII5"]).dropna()
    out.append(dict(
        type="chart", id="g-core", title="Core inflation vs inflation priced by the market", window=1100, wide=True,
        source="FRED (CPILFESL) · US Treasury (5Y nominal − 5Y TIPS)",
        info="Core CPI (ex food and energy): annualised pace over the last three months, and the change over a "
             "year. Orange: the 5-year breakeven, the average inflation the bond market prices for five years. "
             "Short-dated inflation swaps are not free, so the breakeven stands in.",
        brief=bf("Core CPI 3-month annualised and year on year · 5-year breakeven inflation",
                 f"Core 3m ann. {a3.dropna().iloc[-1]:.1f}% · YoY {yoy.dropna().iloc[-1]:.1f}% · "
                 f"5Y breakeven {be5.iloc[-1]:.2f}% ({core.dropna().index[-1]:%b %Y} CPI)",
                 "If core inflation runs well above what the market prices, inflation pricing has to move up "
                 "and more hikes get priced",
                 ["Core 3m above breakeven and rising → inflation pricing too low",
                  "Core 3m falling toward breakeven → priced hikes start to look like too many"]),
        panes=[dict(height=230, series=[
            dict(type="line", name="Core CPI 3m annualised %", color=PINK, data=H.ser(a3, 2, "2017-01-01"), step=True),
            dict(type="line", name="Core CPI YoY %", color=BLUE, data=H.ser(yoy, 2, "2017-01-01"), step=True),
            dict(type="line", name="5Y breakeven %", color=ORANGE, data=H.ser(be5, 2, "2017-01-01"))])]))

    oil = R["yf:CL=F"]
    df = H.bday_align(oil.rename("o"), be5.rename("b")).dropna()
    df = df[df.o > 0]
    corr = np.log(df.o).diff().rolling(120).corr(df.b.diff())
    out.append(dict(
        type="chart", id="g-crude", title="Crude oil vs inflation pricing", window=730, wide=True,
        source="Yahoo Finance (CL=F) · US Treasury (5Y breakeven)",
        info="Front-month WTI crude (left scale) against the 5-year breakeven (right). Short-dated inflation pricing "
             "follows headline CPI, which follows energy. Bottom: 120-day correlation of daily changes.",
        brief=bf("WTI crude · 5-year breakeven inflation · their 120-day correlation",
                 f"Crude ${df.o.iloc[-1]:.0f} · 5Y breakeven {df.b.iloc[-1]:.2f}% · correlation {corr.iloc[-1]:.2f}",
                 "When inflation pricing is just following oil, a bounce in crude lifts it straight back",
                 ["High correlation → inflation pricing is an oil trade",
                  "Low correlation → inflation pricing moving on core data or the Fed"]),
        panes=[dict(height=210, series=[
            dict(type="line", name="WTI crude ($)", color=GREEN, data=H.ser(df.o, 2, "2017-01-01"), scale="left"),
            dict(type="line", name="5Y breakeven %", color=ORANGE, data=H.ser(df.b, 2, "2017-01-01"))]),
            dict(height=80, series=[dict(type="line", name="Correlation (120d)", color=PURPLE,
                                         data=H.ser(corr, 2, "2017-01-01"), zero=True)])]))

    gdp = R["fred:GDP"]
    ng = gdp.pct_change(4) * 100
    tgt = R["fred:DFEDTARU"]
    gap = ng.dropna().iloc[-1] - tgt.iloc[-1]
    q = ng.dropna()
    wk = pd.date_range(q.index[0], q.index[-1] + pd.offsets.QuarterEnd(0), freq="W-FRI")
    ng_blocks = q.reindex(q.index.union(wk)).ffill().reindex(wk)     # quarterly bars drawn as solid blocks
    out.append(dict(
        type="chart", id="g-ngdp", title="Nominal GDP growth vs the policy rate", window=3000, wide=True,
        source="FRED (GDP, DFEDTARU)",
        info="Bars: nominal GDP growth over a year, by quarter. Line: the top of the Fed's target range. Policy below "
             "nominal growth is loose against the pace of the economy, even if it is tight against inflation.",
        brief=bf("Nominal GDP, % change from a year earlier, quarterly · fed funds target (upper bound)",
                 f"Nominal GDP {ng.dropna().iloc[-1]:.1f}% (Q{gdp.dropna().index[-1].quarter} {gdp.dropna().index[-1].year}) vs policy "
                 f"{tgt.iloc[-1]:.2f}% → policy {abs(gap):.1f} pts {'below' if gap > 0 else 'above'} growth",
                 "Policy below nominal growth keeps incomes and spending growing, so rates stay up and term "
                 "premia builds when the Fed eases",
                 ["Bars above the line → policy loose against growth",
                  "Bars falling below the line → policy biting: slowdown risk"]),
        panes=[dict(height=220, series=[
            dict(type="hist", name="Nominal GDP YoY %", color=PURPLE, neg=RED, data=H.ser(ng_blocks, 1, "2015-01-01")),
            dict(type="line", name="Policy rate %", color=RED, data=H.ser(tgt, 2, "2015-01-01"), step=True)])]))

    dfc = R["fred:MTSDS133FMS"]
    gdpm = gdp.reindex(gdp.index.union(dfc.index)).ffill().reindex(dfc.index)
    defi = (-dfc.rolling(12).sum() / 1000 / gdpm * 100).dropna()
    un = R["fred:UNRATE"]
    d_now, d_yr = defi.iloc[-1], defi.iloc[-13] if len(defi) > 13 else np.nan
    out.append(dict(
        type="chart", id="g-deficit", title="Federal deficit vs unemployment", window=9000, wide=True,
        source="FRED (MTSDS133FMS monthly Treasury statement, GDP, UNRATE)",
        info="12-month federal deficit as a share of GDP, and the unemployment rate. Normally the two rise and fall "
             "together: deficits widen in recessions. A widening deficit with falling unemployment is the "
             "government adding demand to a tight economy.",
        brief=bf("12-month federal deficit, % of GDP · unemployment rate",
                 f"Deficit {d_now:.1f}% of GDP (a year ago {d_yr:.1f}%) · unemployment {un.iloc[-1]:.1f}% "
                 f"({defi.index[-1]:%b %Y})",
                 "Deficit spending into low unemployment makes a durable fall in inflation hard, and keeps the "
                 "long end under pressure",
                 ["Deficit up, unemployment down → fiscal adding demand: inflation and term-premia risk",
                  "Both up → normal recession pattern"]),
        panes=[dict(height=230, series=[
            dict(type="line", name="Deficit % of GDP", color=RED, data=H.ser(defi, 2, "2000-01-01"), step=True),
            dict(type="line", name="Unemployment %", color=BLUE, data=H.ser(un, 1, "2000-01-01"), step=True)])]))

    ic = R["fred:ICSA"] / 1000
    ic4 = ic.rolling(4).mean()
    lo = ic[ic.index >= ic.index[-1] - pd.Timedelta(days=365 * 3)].min()
    out.append(dict(
        type="chart", id="g-claims", title="Initial jobless claims", window=1100, wide=True,
        source="FRED (ICSA)",
        info="New claims for unemployment insurance each week (thousands), and the four-week average. The fastest "
             "hard data on layoffs.",
        brief=bf("Weekly initial jobless claims and 4-week average, thousands",
                 f"{ic.iloc[-1]:.0f}k · 4-week avg {ic4.iloc[-1]:.0f}k (a year ago {ic4.iloc[-53]:.0f}k) · "
                 f"3-year low {lo:.0f}k", "Few layoffs keep incomes, spending and real rates up",
                 ["Falling or flat near lows → labour market tight", "4-week avg rising 20%+ off its low → layoffs starting"]),
        panes=[dict(height=200, series=[
            dict(type="line", name="Weekly (k)", color=PURPLE, data=H.ser(ic, 0, "2019-01-01"), width=1.2),
            dict(type="line", name="4-week average (k)", color=GREEN, data=H.ser(ic4, 0, "2019-01-01"))])]))

    pay = R["fred:PAYEMS"].diff()
    pay3 = pay.rolling(3).mean()
    out.append(dict(
        type="chart", id="g-payrolls", title="Nonfarm payrolls", window=1100, wide=True, source="FRED (PAYEMS)",
        info="Monthly change in nonfarm payrolls (thousands) and its three-month average.",
        brief=bf("Monthly change in nonfarm payrolls and 3-month average, thousands",
                 f"{pay.index[-1]:%b %Y}: {sgn(pay.iloc[-1])}k · 3-month avg {sgn(pay3.iloc[-1])}k",
                 "Hiring sets income growth; slow hiring with few layoffs is a cooling, not a contraction",
                 ["3-month average positive → still adding jobs", "3-month average negative → contraction risk"]),
        panes=[dict(height=200, series=[
            dict(type="hist", name="Monthly change (k)", color=GREEN, neg=RED, data=H.ser(pay, 0, "2022-01-01")),
            dict(type="line", name="3-month average (k)", color=YELLOW, data=H.ser(pay3, 0, "2022-01-01"), zero=True)])]))

    pn = R["fred:PCE"].pct_change(12) * 100
    pr = R["fred:PCEC96"].pct_change(12) * 100
    out.append(dict(
        type="chart", id="g-spend", title="Consumer spending · dollars vs volume", window=1460, wide=True,
        source="FRED (PCE, PCEC96)",
        info="Personal consumption expenditure, change from a year earlier: in dollars (nominal) and after "
             "inflation (real). The gap between them is consumer inflation.",
        brief=bf("Consumer spending, % change from a year earlier, nominal and real",
                 f"Nominal {pn.dropna().iloc[-1]:.1f}% · real {pr.dropna().iloc[-1]:.1f}% ({pn.dropna().index[-1]:%b %Y})",
                 "Nominal spending is the income that firms earn; while it grows fast, nominal GDP and yields stay up",
                 ["Nominal above ~5% → strong nominal growth", "Real falling toward 0 → volume stalling"]),
        panes=[dict(height=200, series=[
            dict(type="line", name="Nominal spending YoY %", color=ORANGE, data=H.ser(pn, 2, "2019-01-01"), step=True),
            dict(type="line", name="Real spending YoY %", color=GREEN, data=H.ser(pr, 2, "2019-01-01"), step=True,
                 zero=True)])]))
    return out


# ----------------------------------------------------------------------------- FX section
CCY_NAME = {"USD": "US dollar", "EUR": "Euro", "GBP": "Sterling", "JPY": "Yen", "AUD": "Australian $",
            "CHF": "Swiss franc", "CAD": "Canadian $"}


def fx_extra(R, H):
    usd = {"EUR": -np.log(R["yf:EURUSD=X"]), "GBP": -np.log(R["yf:GBPUSD=X"]), "AUD": -np.log(R["yf:AUDUSD=X"]),
           "JPY": np.log(R["yf:JPY=X"]), "CHF": np.log(R["yf:CHF=X"]), "CAD": np.log(R["yf:CAD=X"])}
    L = pd.concat(usd, axis=1)
    L = L[L.index.dayofweek < 5].ffill(limit=3).dropna()
    L["USD"] = 0.0
    ccys = ["USD", "CAD", "JPY", "GBP", "CHF", "EUR", "AUD"]

    def lp(a, b):
        return L[b] - L[a]          # log price of a in b: up = a stronger

    def mv(a, b, n):
        s = lp(a, b)
        return float((s.iloc[-1] - s.iloc[-1 - n]) * 100)
    out = []
    N = 63
    avg = {a: np.mean([mv(a, b, N) for b in ccys if b != a]) for a in ccys}
    order = sorted(ccys, key=lambda a: -avg[a])

    def bg(v):
        a = min(abs(v) / 6, 1) * 0.75
        return f"rgba(46,204,113,{a:.2f})" if v >= 0 else f"rgba(255,92,92,{a:.2f})"
    rows = []
    for a in order:
        cells, up = [], 0
        for b in order:
            if a == b:
                cells.append(dict(text="—", dim=True))
                continue
            v = mv(a, b, N)
            up += v > 0
            cells.append(dict(text=f"{v:+.1f}", bg=bg(v)))
        cells.append(dict(text=f"{avg[a]:+.1f}", color=GREEN if avg[a] >= 0 else RED))
        cells.append(dict(text=f"{up} of 6", color=GREEN if up == 6 else RED if up == 0 else None))
        rows.append(dict(name=CCY_NAME[a], short=a, cells=cells))
    top, bot = order[0], order[-1]
    out.append(dict(
        type="table", id="fx-matrix", title="Every currency against every other · last 3 months",
        head=["vs →"] + order + ["Avg", "Up vs"], rows=rows, mhide=[7, 8],
        source="Yahoo Finance (majors; crosses derived) · % change over 63 trading days",
        info="Each row is a currency, each column what it is measured against; the number is the % move over the "
             "last three months (63 trading days). A row that is all green is a currency rising against everything.",
        brief=bf("% move of each major currency against each of the other six over 3 months",
                 f"Strongest {CCY_NAME[top]} (avg {avg[top]:+.1f}%), weakest {CCY_NAME[bot]} (avg {avg[bot]:+.1f}%)",
                 "A move that shows up across a whole row is that currency's own story; mixed rows are cross noise",
                 ["Row all green → that currency is the driver (look at its rates and flows first)",
                  "Row all red → that currency is the weak link", "Mixed rows → no single-currency story"])))

    wins = {"20 days": 20, "3 months": 63, "6 months": 126}
    breadth = {k: [sum(mv(a, b, n) > 0 for b in ccys if b != a) for a in order] for k, n in wins.items()}
    out.append(dict(
        type="bars", id="fx-nof6", title="Breadth · how many of the other six each currency beat", unit="",
        categories=[CCY_NAME[a] for a in order], ymax=6, decimals=0,
        series=[dict(name=k, color=c, values=breadth[k]) for k, c in zip(wins, (CYAN, PURPLE, GRAY))],
        source="Yahoo Finance · count of the six crosses each currency rose against",
        info="For each currency, how many of the other six it has risen against over 20 days, 3 months and "
             "6 months. 6 of 6 or 0 of 6 on every window marks a clean, broad move.",
        brief=bf("Number of the six other majors each currency is up against, over 20d / 3m / 6m",
                 f"{CCY_NAME[top]} {breadth['3 months'][0]} of 6 · {CCY_NAME[bot]} {breadth['3 months'][-1]} of 6 "
                 "(3 months)",
                 "Breadth separates a currency-driven move from a few pairs moving",
                 ["6 of 6 on all windows → broad, persistent strength", "0 of 6 → broad weakness",
                  "2–4 → mixed, no clear story"])))

    cols = {"USD": GREEN, "EUR": BLUE, "GBP": PINK, "JPY": YELLOW, "AUD": RED, "CHF": PURPLE, "CAD": ORANGE}
    series = []
    for a in ccys:
        s = sum(lp(a, b) for b in ccys if b != a) / 6
        series.append(dict(type="line", name=CCY_NAME[a], color=cols[a], width=2.6 if a in (top, bot) else 1.3,
                           data=H.ser((s - s.shift(N)) * 100, 2, "2018-01-01")))
    series[0]["zero"] = True
    out.append(dict(
        type="chart", id="fx-vspeers", title="Each currency vs the average of its six peers · rolling 3 months",
        window=730, wide=True, source="Yahoo Finance · equal-weight average move vs the other six",
        info="Each line is a currency's 3-month % move against the equal-weight average of the other six. Two lines "
             "pulling apart while the rest sit near zero means two currencies are doing all the work.",
        brief=bf("3-month move of each major against the equal-weight average of its six peers",
                 " · ".join(f"{a} {avg[a]:+.1f}%" for a in order),
                 "Shows which currencies carry the FX market at any time",
                 ["One line far from zero → that currency is the story", "All bunched near zero → no dominant theme"]),
        panes=[dict(height=260, series=series)]))

    # rate differentials split by leg (2Y), and 2s5s durability
    us2, us5 = R["fred:DGS2"], R["fred:DGS5"]
    legs = {"EUR": (R["bbk:2"], R["bbk:5"], "Germany"), "JPY": (R["jgb"]["2Y"], R["jgb"]["5Y"], "Japan"),
            "CAD": (R["boc"]["2Y"], R["boc"]["5Y"], "Canada")}
    df = H.bday_align(us2.rename("us2"), us5.rename("us5"),
                      *[x[0].rename(f"{k}2") for k, x in legs.items()], *[x[1].rename(f"{k}5") for k, x in legs.items()]).dropna()

    def dd(col, n):
        return float((df[col].iloc[-1] - df[col].iloc[-1 - n]) * 100)
    lw = {"3 months": 63, "1 year": 252}
    windows = {}
    for k, n in lw.items():
        windows[k] = dict(series=[
            dict(name="US 2Y move", color=YELLOW, values=[round(dd("us2", n)) for _ in legs]),
            dict(name="Foreign 2Y move (sign flipped)", color=BLUE, values=[round(-dd(f"{c}2", n)) for c in legs]),
            dict(name="Net change in US − foreign", color=WHITE, values=[round(dd("us2", n) - dd(f"{c}2", n)) for c in legs])])
    w3 = windows["3 months"]["series"]
    out.append(dict(
        type="bars", id="fx-legs", title="2-year rate differentials · which leg moved", unit="bp",
        categories=[f"vs {legs[c][2]}" for c in legs], windows=windows, default="3 months",
        source="FRED (DGS2) · Bundesbank (Bund 2Y) · Japan MoF (JGB 2Y) · Bank of Canada (2Y benchmark)",
        info="Change in the US 2-year minus foreign 2-year gap, split into the US leg (yellow) and the foreign leg "
             "(blue, sign flipped so that a foreign fall shows as positive for the dollar). Free daily 2-year "
             "yields exist for Germany, Japan and Canada; the UK, Australia and Switzerland do not publish them "
             "daily for free.",
        brief=bf("US 2Y minus foreign 2Y change, split into US leg and foreign leg · 3 months / 1 year",
                 "3 months: " + " · ".join(f"{legs[c][2]} {sgn(w3[2]['values'][i])}bp (US {sgn(w3[0]['values'][i])}, "
                                           f"foreign {sgn(w3[1]['values'][i])})" for i, c in enumerate(legs)),
                 "A differential widening because the US is repricing up is durable dollar support; widening "
                 "because others are falling depends on them",
                 ["Yellow drives the white bar → US leg driving the dollar",
                  "Blue drives it → foreign central banks driving: watch them",
                  "White negative → differential moving against the dollar"])))

    windows = {}
    for k, n in lw.items():
        c2 = [dd("us2", n)] + [dd(f"{c}2", n) for c in legs]
        sl = [dd("us5", n) - dd("us2", n)] + [dd(f"{c}5", n) - dd(f"{c}2", n) for c in legs]
        windows[k] = dict(series=[dict(name="2Y change", color=YELLOW, values=[round(v) for v in c2]),
                                  dict(name="2s5s slope change", color=PURPLE, values=[round(v) for v in sl])],
                          foot=[f"{(s / c * 100):+.0f} per 100" if abs(c) >= 10 else "–" for c, s in zip(c2, sl)])
    w = windows["1 year"]
    out.append(dict(
        type="bars", id="fx-durable", title="Is the repricing durable? 2Y change vs the 2s5s slope", unit="bp",
        categories=["US", "Germany", "Japan", "Canada"], windows=windows, default="1 year",
        foot_label="Slope change per 100bp of 2Y",
        source="FRED · Bundesbank · Japan MoF · Bank of Canada",
        info="How much each country's 2-year yield moved, and what happened to the gap between its 5-year and "
             "2-year. If the 2Y rises and the slope holds, the market expects the higher rates to last; if the "
             "slope collapses, it expects the hikes to be taken back later.",
        brief=bf("Change in each country's 2Y yield and in its 5Y − 2Y slope · 3 months / 1 year",
                 "1 year: " + " · ".join(f"{n} 2Y {sgn(w['series'][0]['values'][i])}, slope "
                                         f"{sgn(w['series'][1]['values'][i])}" for i, n in
                                         enumerate(["US", "Germany", "Japan", "Canada"])),
                 "Currencies respond more to rate rises the market expects to last",
                 ["2Y up, slope flat → durable repricing: supports the currency",
                  "2Y up, slope falling hard → hikes expected to reverse"])))

    wts = {"EUR": 57.6, "JPY": 13.6, "CAD": 9.1}
    tot = sum(wts.values())
    wd = sum(wts[c] / tot * (df["us2"] - df[f"{c}2"]) for c in wts) * 100
    dxy = R["yf:DX-Y.NYB"]
    al = H.bday_align(wd.rename("w"), dxy.rename("d")).dropna()
    corr = al.w.diff().rolling(60).corr(np.log(al.d).diff())
    out.append(dict(
        type="chart", id="fx-wdiff", title="Dollar index vs the weighted 2-year rate gap", window=730, wide=True,
        source="FRED · Bundesbank · Japan MoF · Bank of Canada · Yahoo (DX-Y.NYB)",
        info="US 2-year yield minus a weighted average of the German, Japanese and Canadian 2-year (weights from "
             "the dollar index, rescaled to the three), against the dollar index. Bottom: 60-day correlation of "
             "daily changes.",
        brief=bf("US 2Y minus DXY-weighted foreign 2Y (Germany, Japan, Canada) · dollar index · 60-day correlation",
                 f"Gap {al.w.iloc[-1]:.0f}bp ({sgn(al.w.iloc[-1] - al.w.iloc[-64])}bp in 3 months) · DXY "
                 f"{al.d.iloc[-1]:.1f} ({(al.d.iloc[-1] / al.d.iloc[-64] - 1) * 100:+.1f}%) · corr {corr.iloc[-1]:.2f}",
                 "Rate gaps are the main anchor for the dollar; when the dollar runs ahead of them, something "
                 "else (risk, flows, oil) is driving",
                 ["Moving together → rates explain the dollar",
                  "Dollar above the gap's path → risk-off or flow demand on top",
                  "Dollar lagging a widening gap → room to catch up"]),
        panes=[dict(height=230, series=[
            dict(type="line", name="Weighted 2Y gap (bp)", color=YELLOW, data=H.ser(al.w, 1, "2017-01-01"), scale="left"),
            dict(type="line", name="Dollar index", color=WHITE, data=H.ser(al.d, 2, "2017-01-01"))]),
            dict(height=80, series=[dict(type="line", name="Correlation (60d)", color=PURPLE,
                                         data=H.ser(corr, 2, "2017-01-01"), zero=True)])]))
    return out


# ----------------------------------------------------------------------------- cross-asset, gold, equities
def risk_extra(R, H):
    dxy, xlk, gold, btc = R["yf:DX-Y.NYB"], R["yf:XLK"], R["yf:GC=F"], R["yf:BTC-USD"]
    df = H.bday_align(dxy.rename("d"), xlk.rename("t"), gold.rename("g"), btc.rename("b")).dropna()
    cross, gold_b, eq = [], [], []
    a = df.index[-1] - pd.Timedelta(days=183)
    sub = df[df.index >= a]
    rb = (sub / sub.iloc[0] - 1) * 100
    st = str(sub.index[0].date())
    cross.append(dict(
        type="chart", id="x-dollar-risk", title="Dollar vs tech, gold and bitcoin · last 6 months", window=190, wide=True,
        source="Yahoo Finance (DX-Y.NYB, XLK, GC=F, BTC-USD)",
        info="% change since six months ago. The dollar is on the right scale; the risk assets on the left. "
             "Lines falling together while the dollar rises is global risk reduction running through the dollar.",
        brief=bf("% change over the last 6 months: dollar index, tech sector (XLK), gold, bitcoin",
                 f"Dollar {rb.d.iloc[-1]:+.1f}% · tech {rb.t.iloc[-1]:+.1f}% · gold {rb.g.iloc[-1]:+.1f}% · "
                 f"bitcoin {rb.b.iloc[-1]:+.1f}%",
                 "When the dollar rises with everything else falling, the dollar is part of the risk-off; a turn in "
                 "the dollar shows up in these assets first",
                 ["Dollar up, others down → global de-risking", "Dollar down, others up → dollar liquidity easing",
                  "Tech falling with a flat dollar → selling on its own fundamentals"]),
        panes=[dict(height=260, series=[
            dict(type="line", name="Dollar index %", color=WHITE, data=H.ser(rb.d, 2, st), zero=True),
            dict(type="line", name="Tech (XLK) %", color=BLUE, data=H.ser(rb.t, 2, st), scale="left"),
            dict(type="line", name="Gold %", color=YELLOW, data=H.ser(rb.g, 2, st), scale="left"),
            dict(type="line", name="Bitcoin %", color=ORANGE, data=H.ser(rb.b, 2, st), scale="left")])]))

    gold_b.append(dict(
        type="chart", id="gold-btc-dollar", title="Gold and bitcoin vs the inverted dollar", window=730, wide=True,
        source="Yahoo Finance (GC=F, BTC-USD, DX-Y.NYB)",
        info="Dollar index drawn upside down (right scale), so a rising line is a falling dollar. Gold and bitcoin "
             "on the left.",
        brief=bf("Gold and bitcoin prices against the dollar index, inverted",
                 f"Gold ${df.g.iloc[-1]:,.0f} · bitcoin ${df.b.iloc[-1]:,.0f} · DXY {df.d.iloc[-1]:.1f}",
                 "Gold and bitcoin trade off dollar liquidity: a weaker dollar usually lifts both",
                 ["Price tracking the inverted dollar → dollar liquidity is the driver",
                  "Price falling below it → asset-specific selling (funding, positioning)"]),
        panes=[dict(height=200, title="Gold", series=[
            dict(type="line", name="Gold ($)", color=YELLOW, data=H.ser(df.g, 1, "2018-01-01"), scale="left"),
            dict(type="line", name="Dollar index", color=GREEN, data=H.ser(df.d, 2, "2018-01-01"), invert=True)]),
            dict(height=200, title="Bitcoin", series=[
                dict(type="line", name="Bitcoin ($)", color=ORANGE, data=H.ser(df.b, 0, "2018-01-01"), scale="left"),
                dict(type="line", name="Dollar index ", color=GREEN, data=H.ser(df.d, 2, "2018-01-01"), invert=True)])]))

    wk = H.bday_align(gold.rename("g"), btc.rename("b"), dxy.rename("d"), R["fred:DFII5"].rename("r5"),
                      R["fred:DFII10"].rename("r10")).dropna().resample("W-FRI").last()
    ch = pd.DataFrame({"g": np.log(wk.g).diff(), "b": np.log(wk.b).diff(), "d": np.log(wk.d).diff(),
                       "r5": wk.r5.diff(), "r10": wk.r10.diff()}).dropna().iloc[-104:]
    drv = [("d", "Dollar index"), ("r5", "5Y real yield"), ("r10", "10Y real yield")]
    vg = [round(float(ch.g.corr(ch[k])), 2) for k, _ in drv]
    vb = [round(float(ch.b.corr(ch[k])), 2) for k, _ in drv]
    gold_b.append(dict(
        type="bars", id="gold-btc-corr", title="What gold and bitcoin follow · dollar vs real yields", unit="",
        categories=[n for _, n in drv], decimals=2,
        series=[dict(name="Gold", color=YELLOW, values=vg), dict(name="Bitcoin", color=ORANGE, values=vb)],
        source="Yahoo Finance · US Treasury (TIPS) · weekly changes, last 2 years",
        info="Correlation of weekly changes over the last two years. A negative bar means the asset falls when the "
             "driver rises. The longer bar is the better explanation.",
        brief=bf("2-year correlation of weekly gold and bitcoin moves with the dollar and 5Y / 10Y real yields",
                 f"Gold: dollar {vg[0]:+.2f}, 10Y real {vg[2]:+.2f} · bitcoin: dollar {vb[0]:+.2f}, 10Y real {vb[2]:+.2f}",
                 "Tells you which macro driver to watch for each asset",
                 ["Dollar bar most negative → watch the dollar first",
                  "Real-yield bar most negative → the classic real-rate model is working"])))

    spx = R["yf:^GSPC"]
    fx = {"US dollar investor": None, "Euro investor": 1 / R["yf:EURUSD=X"], "Yen investor": R["yf:JPY=X"],
          "Sterling investor": 1 / R["yf:GBPUSD=X"]}
    al = H.bday_align(spx.rename("s"), *[v.rename(k) for k, v in fx.items() if v is not None]).dropna()
    yr0 = al[al.index <= pd.Timestamp(f"{al.index[-1].year - 1}-12-31")]
    windows = {}
    for k, n in {"1 month": 21, "3 months": 63, "YTD": None, "1 year": 252}.items():
        base = yr0.iloc[-1] if n is None else al.iloc[-1 - n]
        rs = al.s.iloc[-1] / base.s - 1
        loc, cur = [], []
        for name in fx:
            f = 0.0 if fx[name] is None else al[name].iloc[-1] / base[name] - 1
            loc.append(round(((1 + rs) * (1 + f) - 1) * 100, 1))
            cur.append(round(f * 100, 1))
        windows[k] = dict(series=[dict(name="S&P 500 return in home currency", color=PINK, values=loc),
                                  dict(name="Currency effect (dollar vs home)", color=CYAN, values=cur)])
    w = windows["3 months"]["series"]
    eq.append(dict(
        type="bars", id="eq-foreign", title="S&P 500 for foreign investors · unhedged", unit="%",
        categories=list(fx), windows=windows, default="3 months", decimals=1,
        source="Yahoo Finance (^GSPC, EURUSD, USDJPY, GBPUSD)",
        info="S&P 500 price return measured in each investor's home currency without a currency hedge. The cyan "
             "bar is the dollar's move against that currency: a rising dollar cushions a fall for foreign holders.",
        brief=bf("S&P 500 price return for a US, euro, yen and sterling investor (unhedged), and the currency effect",
                 f"3 months: USD {w[0]['values'][0]:+.1f}% · EUR {w[0]['values'][1]:+.1f}% · JPY {w[0]['values'][2]:+.1f}% "
                 f"· GBP {w[0]['values'][3]:+.1f}%",
                 "Foreign money funds a large share of US equity flows; a falling dollar during an equity sell-off is "
                 "the combination that hurts them most",
                 ["Cyan positive → stronger dollar cushioning foreign losses",
                  "Cyan negative with S&P falling → double loss: risk of foreign selling"])))
    return cross, gold_b, eq


def blocks(R, H):
    out = {}
    try:
        tp, phases = term_premia(R, H)
        out["decomp"] = tp
        out["curve"] = curve_extra(R, H, phases)
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
    for sec, fn in (("policy", growth), ("fx", fx_extra)):
        try:
            out[sec] = fn(R, H)
        except Exception:  # noqa: BLE001
            import traceback
            traceback.print_exc()
    try:
        out["cross"], out["gold"], out["equities"] = risk_extra(R, H)
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
    return out
