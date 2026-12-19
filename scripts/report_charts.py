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
    "#FF5A5F", "#3DDC84", "#6b7785", "#5B9DFF", "#FF9F4A", "#F2CF5B", "#B79CFF", "#e6edf3", "#FF7EB6", "#5FD3E8")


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

    # 2. real vs breakeven part of the 5s30s curve
    sp = {k: (y[f"{k}30"] - y[f"{k}5"]) * 100 for k in ("n", "r", "b")}
    yc = lambda s: float(s.iloc[-1] - s[s.index <= pd.Timestamp(f"{y.index[-1].year - 1}-12-31")].iloc[-1])
    out.append(dict(
        type="chart", id="curve-realbe", title="Is the curve move real rates or inflation? · 5s30s split",
        window=1460, wide=True, source="US Treasury / FRED (DGS, DFII) · breakeven = nominal − TIPS real",
        info="The 5s30s curve split into the real-yield curve (TIPS) and the breakeven (inflation) curve; the two add "
             "up to the nominal. TIPS start at 5 years, so 2s10s cannot be split with free data.",
        brief=bf("5s30s nominal curve, split into the real-yield curve and the breakeven curve",
                 f"5s30s {sp['n'].iloc[-1]:.0f}bp = real {sp['r'].iloc[-1]:.0f} + breakeven {sp['b'].iloc[-1]:.0f} · "
                 f"this year {sgn(yc(sp['n']))} = real {sgn(yc(sp['r']))} + breakeven {sgn(yc(sp['b']))}",
                 "A real-rate flattening is a Fed tightening into growth; a breakeven flattening is the market "
                 "pricing inflation lower further out",
                 ["Blue moving with white → real-rate (policy / growth) move",
                  "Orange moving with white → inflation-expectations move"]),
        panes=[dict(height=240, series=[
            dict(type="line", name="5s30s nominal (bp)", color=WHITE, data=H.ser(sp["n"], 1, "2018-01-01"), zero=True),
            dict(type="line", name="Real-yield curve", color=BLUE, data=H.ser(sp["r"], 1, "2018-01-01")),
            dict(type="line", name="Breakeven curve", color=ORANGE, data=H.ser(sp["b"], 1, "2018-01-01"))])]))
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
    top, bot = order[0], order[-1]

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

    # weighted 2Y rate gap (Germany, Japan, Canada) vs the dollar index
    us2, us5 = R["fred:DGS2"], R["fred:DGS5"]
    legs = {"EUR": (R["bbk:2"], R["bbk:5"], "Germany"), "JPY": (R["jgb"]["2Y"], R["jgb"]["5Y"], "Japan"),
            "CAD": (R["boc"]["2Y"], R["boc"]["5Y"], "Canada")}
    df = H.bday_align(us2.rename("us2"), us5.rename("us5"),
                      *[x[0].rename(f"{k}2") for k, x in legs.items()], *[x[1].rename(f"{k}5") for k, x in legs.items()]).dropna()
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

    wk = H.bday_align(gold.rename("g"), btc.rename("b"), dxy.rename("d"),
                      R["fred:DFII10"].rename("r10")).dropna().resample("W-FRI").last()
    ch = pd.DataFrame({"g": np.log(wk.g).diff(), "b": np.log(wk.b).diff(), "d": np.log(wk.d).diff(),
                       "r10": wk.r10.diff()}).dropna()
    cc = {f"{a}{k}": ch[a].rolling(52).corr(ch[k]) for a in ("g", "b") for k in ("d", "r10")}
    gold_b.append(dict(
        type="chart", id="gold-btc-corr", title="What gold and bitcoin follow · dollar vs real yields", window=2200,
        wide=True, source="Yahoo Finance · US Treasury (TIPS) · rolling 52-week correlation of weekly changes",
        info="Rolling one-year correlation of weekly moves with the dollar index and the 10Y real yield. Below zero "
             "means the asset falls when the driver rises; the line further below zero is the better explanation.",
        brief=bf("Rolling 52-week correlation of weekly gold and bitcoin moves with the dollar and the 10Y real yield",
                 f"Gold: dollar {cc['gd'].iloc[-1]:+.2f}, real yield {cc['gr10'].iloc[-1]:+.2f} · bitcoin: dollar "
                 f"{cc['bd'].iloc[-1]:+.2f}, real yield {cc['br10'].iloc[-1]:+.2f}",
                 "Tells you which macro driver to watch for each asset, and whether that is changing",
                 ["Dollar line lowest → watch the dollar first",
                  "Real-yield line lowest → the classic real-rate model is working",
                  "Both near zero → asset-specific flows are driving"]),
        panes=[dict(height=170, title="Gold", series=[
            dict(type="line", name="Gold vs dollar", color=GREEN, data=H.ser(cc["gd"], 2, "2018-01-01"), zero=True),
            dict(type="line", name="Gold vs 10Y real", color=BLUE, data=H.ser(cc["gr10"], 2, "2018-01-01"))]),
            dict(height=170, title="Bitcoin", series=[
            dict(type="line", name="Bitcoin vs dollar", color=GREEN, data=H.ser(cc["bd"], 2, "2018-01-01"), zero=True),
            dict(type="line", name="Bitcoin vs 10Y real", color=BLUE, data=H.ser(cc["br10"], 2, "2018-01-01"))])]))

    spx = R["yf:^GSPC"]
    fx = {"Euro": 1 / R["yf:EURUSD=X"], "Yen": R["yf:JPY=X"], "Sterling": 1 / R["yf:GBPUSD=X"]}
    al = H.bday_align(spx.rename("s"), *[v.rename(k) for k, v in fx.items()]).dropna()
    al = al[al.index >= al.index[-1] - pd.Timedelta(days=366)]
    rb = lambda s: (s / s.iloc[0] - 1) * 100
    st = str(al.index[0].date())
    usd = rb(al.s)
    loc = {k: rb(al.s * al[k]) for k in fx}
    eq.append(dict(
        type="chart", id="eq-foreign", title="S&P 500 for foreign investors · unhedged, last 12 months", window=370,
        wide=True, source="Yahoo Finance (^GSPC, EURUSD, USDJPY, GBPUSD)",
        info="S&P 500 price return over the last year measured in each investor's home currency without a currency "
             "hedge. A line above the white US-dollar line means the dollar's rise added to the foreign holder's return.",
        brief=bf("S&P 500 % return over the last 12 months for a US, euro, yen and sterling investor (unhedged)",
                 f"US {usd.iloc[-1]:+.1f}% · " + " · ".join(f"{k} {v.iloc[-1]:+.1f}%" for k, v in loc.items()),
                 "Foreign money funds a large share of US equity flows; a falling dollar during an equity sell-off is "
                 "the combination that hurts them most",
                 ["Foreign lines above white → stronger dollar cushioning foreign holders",
                  "Foreign lines below white while the S&P falls → double loss: risk of foreign selling"]),
        panes=[dict(height=260, series=[
            dict(type="line", name="US dollar investor %", color=WHITE, data=H.ser(usd, 2, st), zero=True),
            dict(type="line", name="Euro investor %", color=BLUE, data=H.ser(loc["Euro"], 2, st)),
            dict(type="line", name="Yen investor %", color=YELLOW, data=H.ser(loc["Yen"], 2, st)),
            dict(type="line", name="Sterling investor %", color=PINK, data=H.ser(loc["Sterling"], 2, st))])]))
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
