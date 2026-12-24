"""Point-form description for every block: Takeaway (rewritten from the data at each refresh) · What we ran · How to read.

`apply(sections)` sets b["story"] = {take: [...], ran: [...], read: [...], why: str} on every block except notes.
Each take_* rule reads only the finished block, so it always describes exactly what the chart shows. Every rule covers
positive, negative and near-zero readings; with missing data it says so instead of leaving old wording behind.
"""
import datetime as dt
import math
import re
import sys

NODATA = "Not enough data at this refresh for a reading"
TAKE, SPEC = {}, {}


class NoData(Exception):
    pass


# ----------------------------------------------------------------------------- helpers
def ok(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def need(v):
    if not ok(v):
        raise NoData
    return v


def sg(v, d=1, u=""):
    """Signed number; a value that rounds to zero carries no sign."""
    r = round(need(v), d)
    return f"{'+' if r > 0 else '−' if r < 0 else ''}{abs(r):,.{d}f}{u}"


def ab(v, d=1, u=""):
    return f"{abs(need(v)):,.{d}f}{u}"


def lv(v, d=2, u=""):
    return f"{round(need(v), d) + 0.0:,.{d}f}{u}".replace("-", "−")


def moved(v, d=1, u="%", eps=None, up="up", down="down", flat="little changed"):
    eps = 0.5 * 10 ** -d if eps is None else eps
    return flat if abs(need(v)) < eps else f"{up if v > 0 else down} {ab(v, d, u)}"


def pick(v, eps, pos, neg, zero):
    return zero if abs(need(v)) < eps else pos if v > 0 else neg


def series(b, pane, name):
    for s in b["panes"][pane]["series"]:
        if s["type"] not in ("band", "stack") and s.get("name", "").strip() == name:
            v = [x[1] for x in s.get("data") or [] if ok(x[1])]
            if v:
                return v
    raise NoData


def first(b, pane):
    for s in b["panes"][pane]["series"]:
        if s["type"] not in ("band", "stack"):
            v = [x[1] for x in s.get("data") or [] if ok(x[1])]
            if v:
                return v
    raise NoData


def at(d, n=0):
    if len(d) <= n:
        raise NoData
    return d[-1 - n]


def stack(b, pane):
    for s in b["panes"][pane]["series"]:
        if s["type"] == "stack":
            out = {c["name"]: c["data"][-1][1] for c in s["components"] if c.get("data") and ok(c["data"][-1][1])}
            if len(out) == len(s["components"]):
                return out
    raise NoData


def band(b, pane):
    """(label, run length in bars, previous label) of a regime strip."""
    for s in b["panes"][pane]["series"]:
        if s["type"] == "band" and s.get("data"):
            v = [x[1] for x in s["data"]]
            n = 1
            while n < len(v) and v[-1 - n] == v[-1]:
                n += 1
            return s["labels"][v[-1]], n, (s["labels"][v[-1 - n]] if n < len(v) else None)
    raise NoData


def cell(b, row, col=0):
    for r in b["rows"]:
        if r["name"].startswith(row):
            return r["cells"][col].get("text") or ""
    raise NoData


def fnum(t):
    m = re.search(r"[-+−]?\d[\d,]*\.?\d*", t or "")
    if not m:
        raise NoData
    return float(m.group().replace("−", "-").replace(",", ""))


def day(n):
    return f"day {n}"


def low(s):
    return s[:1].lower() + s[1:]


def join(xs):
    xs = list(xs)
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def some(xs, n=4):
    return join(xs) if len(xs) <= n else ", ".join(xs[:n]) + f" and {len(xs) - n} more"


def fit(r2, weak=0.2, good=0.5):
    r2 = need(r2)
    if r2 < weak:
        return f"The fit is weak (R² {lv(r2)}), so treat this split as low confidence"
    if r2 < good:
        return f"The fit is partial (R² {lv(r2)}), so other forces matter too"
    return f"The fit is good (R² {lv(r2)}), so the split is reasonably reliable"


def linkage(a):
    return ("moving as one: a single macro factor is in charge" if a > 0.6 else
            "partly linked" if a > 0.3 else "trading their own stories")


def corr_word(r):
    a = abs(need(r))
    if a < 0.2:
        return "barely related"
    return ("closely " if a > 0.6 else "loosely ") + ("linked" if r > 0 else "opposed")


def spec(ids, ran, read=None, why=None):
    for i in ids.split():
        SPEC[i] = dict(ran=ran, read=read, why=why)

    def deco(fn):
        for i in ids.split():
            TAKE[i] = fn
        return fn
    return deco


# ----------------------------------------------------------------------------- 01 rates regime · 07 gold dials
def _angles(items):
    d = {i["title"]: i for i in items}
    return d["Volatility"], d["Positioning pressure"], d["Direction"]


def _agree(exp, ris):
    if exp and ris:
        return "All three gauges support the move: the setup behind the strongest trends"
    if exp:
        return "Volatility is rising while positioning pressure falls: a shake-out, so expect sharp counter-moves"
    if ris:
        return "Volatility is not confirming the move, so it is easier to reverse"
    return "Neither volatility nor positioning backs the move: a quiet range"


@spec("r10-dials gold-dials",
      ["Three regime gauges: implied volatility impulse, hedging premium impulse, and 10-day move ÷ volatility",
       "Each reading is ranked against its own past year (strength)"],
      ["Strength near 100: unusually strong for the past year. Near 0: barely there",
       "All three pointing the same way: strongest trends. Mixed: less conviction"],
      "The biggest moves come when all three gauges agree")
def take_dials(b):
    v, p, d = _angles(b["items"])
    l = b["level"]
    val = f"${need(l['value']):,.0f}" if l["fmt"] == "$" else f"{need(l['value']):.2f}%"
    return [f"{l['name']} is at {val} and the short-term direction is {d['state'].split()[-1].lower()} ({day(d['days'])})",
            f"Volatility is {v['state'].lower()} ({day(v['days'])}) and positioning pressure is {p['state'].lower()} "
            f"({day(p['days'])})",
            _agree(v["state"] == "Expanding", p["state"] == "Rising")]


def _z(z, adj, who):
    z = need(z)
    return (f"{who} {'is' if who.endswith('money') else 'are'} heavily long versus history (z {sg(z)}): crowded, so exposed to selling" if z > 1.5 else
            f"{who} {'is' if who.endswith('money') else 'are'} heavily short versus history (z {sg(z)}): crowded, so exposed to a squeeze" if z < -1.5 else
            f"{adj} positioning is not stretched (z {sg(z)})")


@spec("r10-chart",
      ["10Y yield, with three gauges under it: MOVE-index volatility impulse, hedging premium (implied minus realized "
       "volatility), and 10-day move ÷ volatility", "Leveraged-fund net position in 10Y futures, as a z-score"],
      ["Gauge above 0: expanding, rising or up. Below 0: contracting, falling or down",
       "Positioning z-score beyond ±1.5: crowded"],
      "Rates set the discount rate for every asset, so a regime change here spreads everywhere")
def take_r10(b):
    y = first(b, 0)
    w, m = (at(y) - at(y, 5)) * 100, (at(y) - at(y, 21)) * 100
    out = [f"The 10Y yield is {lv(at(y))}%: {moved(w, 0, 'bp')} over 5 sessions and {moved(m, 0, 'bp')} over 21",
           _agree(at(first(b, 1)) > 0, at(series(b, 2, 'Hedging-premium impulse')) > 0)]
    try:
        out.append(_z(at(series(b, 2, "Leveraged funds net 10Y futures (z)")), "Leveraged-fund", "Leveraged funds"))
    except NoData:
        pass
    return out


@spec("gold-chart",
      ["Gold futures, with three gauges under it: GVZ volatility impulse, hedging premium, and 10-day move ÷ volatility",
       "Managed-money net position in gold futures, as a z-score"],
      ["Gauge above 0: expanding, rising or up. Below 0: contracting, falling or down",
       "Positioning z-score beyond ±1.5: crowded"],
      "Gold is the market's hedge against the dollar and real rates")
def take_gold(b):
    y = first(b, 0)
    w, m = (at(y) / at(y, 5) - 1) * 100, (at(y) / at(y, 21) - 1) * 100
    out = [f"Gold is at ${at(y):,.0f}: {moved(w)} over 5 sessions and {moved(m)} over 21",
           _agree(at(first(b, 1)) > 0, at(series(b, 2, 'Hedging-premium impulse')) > 0)]
    try:
        out.append(_z(at(series(b, 2, "Managed money net gold (z)")), "Managed-money", "Managed money"))
    except NoData:
        pass
    return out


# ----------------------------------------------------------------------------- 02 policy
@spec("fedwatch",
      ["Fed funds futures prices turned into the probability of each rate range after each FOMC meeting"],
      ["Weight on higher ranges: hikes priced. On lower ranges: cuts priced",
       "Weight split across rows: an uncertain meeting, so expect volatility around it"],
      "Shows how many hikes or cuts are priced, and how sure the market is")
def take_fedwatch(b):
    r = b["rows"]
    if not r:
        raise NoData
    lab = {str(x["step"]): x["label"] for x in b["buckets"]}
    now = next(x["step"] for x in b["buckets"] if x["now"])
    k, p = max(r[0]["dist"].items(), key=lambda t: t[1])
    act = "a hike" if int(k) > now else "a cut" if int(k) < now else "no change"
    path = (r[-1]["rate_after"] - r[0]["rate_after"]) * 100
    peak = max(r, key=lambda x: x["rate_after"])
    out = [f"Next meeting ({r[0]['meeting']}): {act} is the most likely outcome, at {need(p):.0f}% ({lab.get(k, k)}bp range)",
           f"By {r[-1]['meeting']} the implied rate is {lv(r[-1]['rate_after'])}%, "
           + pick(path, 5, f"{ab(path, 0, 'bp')} higher than after the next meeting",
                  f"{ab(path, 0, 'bp')} lower than after the next meeting", "about the same as after the next meeting")]
    if peak is not r[0] and peak is not r[-1] and (peak["rate_after"] - r[-1]["rate_after"]) * 100 >= 3:
        out.append(f"Pricing peaks at {lv(peak['rate_after'])}% around {peak['meeting']}, then eases")
    if p < 60:
        out.append("The odds are split, so this meeting can move markets")
    return out


@spec("ff-strip",
      ["Policy rate implied by fed funds futures for each month, today against 1 day, 1 week, 1 month and 3 months ago"],
      ["Today's line above an earlier one: a higher path priced. Below: a lower path"],
      "The change in the path is what moves short-dated yields and the dollar")
def take_strip(b):
    n = b["now"]
    i = min(12, len(n) - 1)
    w, m = ((need(n[i]) - need(b["before"][k][i])) * 100 for k in ("1w", "1m"))
    need(n[0])
    tot = (n[i] - n[0]) * 100
    return [f"Futures imply {lv(n[i])}% for {b['categories'][i]}, "
            + pick(tot, 5, f"{ab(tot, 0, 'bp')} above {b['categories'][0]}", f"{ab(tot, 0, 'bp')} below {b['categories'][0]}",
                   f"about level with {b['categories'][0]}"),
            f"That is {moved(w, 0, 'bp', 2)} from a week ago and {moved(m, 0, 'bp', 2)} from a month ago",
            pick(m, 5, "Over the month the market has moved towards tighter policy",
                 "Over the month the market has moved towards easier policy",
                 "The expected path has barely changed over the month")]


@spec("cf-fed",
      ["Cyclical gap = effective fed funds minus core CPI (year on year)",
       "Structural gap = effective fed funds minus nominal GDP growth (year on year)"], None,
      "Tight on inflation but loose on growth means stress in weak borrowers while the economy holds up")
def take_fed(b):
    m = re.findall(r"[-+]\d+\.\d+", b["current"]["name"])      # latest daily gaps, as in the header and the table
    first(b, 1)                 # nothing to describe if the chart itself is empty
    c, s = float(m[0]), float(m[1])
    return [f"Policy is {ab(c)} pts {'above' if c > 0 else 'below'} core inflation, "
            + ("so it is tight on inflation" if c >= 1 else "so it is not clearly tight on inflation"),
            f"Policy is {ab(s)} pts {'above' if s > 0 else 'below'} nominal growth, "
            + ("so it is loose for the economy" if s <= -1.5 else "so it is not clearly loose for the economy"),
            "The rare mix of both is in place" if c >= 1 and s <= -1.5 else "The mix of both is not in place"]


@spec("cf-fed-t", ["The latest inputs, checked against two fixed tests"],
      ["Both tests YES: the regime is on. Otherwise it is off"], "A quick check of how close the regime is to flipping")
def take_fed_t(b):
    a, c = cell(b, "Is policy at least 1.0"), cell(b, "Is policy at least 1.5")
    ya, yc = "YES" in a, "YES" in c
    ma, mc = fnum(a) - 1, -1.5 - fnum(c)
    near = min((abs(ma), "inflation"), (abs(mc), "growth"))
    return [("Both tests pass, so the regime is on" if ya and yc else
             f"Only the {'inflation' if ya else 'growth'} test passes, so the regime is off" if ya or yc else
             "Neither test passes, so the regime is off"),
            f"The closest to flipping is the {near[1]} test, {near[0]:.2f} pts from its line"]


@spec("g-core", ["Core CPI: 3-month annualised and year-on-year rates",
                 "5-year breakeven: the inflation rate priced by Treasuries against TIPS"])
def take_core(b):
    q, y, k = (at(series(b, 0, n)) for n in ("Core CPI 3m annualised %", "Core CPI YoY %", "5Y breakeven %"))
    g = q - k
    return [f"Core inflation is running at {lv(q, 1)}% over 3 months, against {lv(y, 1)}% over the year: "
            + pick(q - y, 0.15, "speeding up", "slowing", "steady"),
            f"The market prices {lv(k)}% a year for the next 5 years, "
            + pick(g, 0.2, f"{ab(g)} pts below the recent pace", f"{ab(g)} pts above the recent pace",
                   "in line with the recent pace"),
            pick(g, 0.2, "If this pace holds, inflation pricing looks too low",
                 "If this pace holds, inflation pricing looks too high", "Pricing and data agree")]


@spec("g-crude", ["WTI crude against the 5-year breakeven inflation rate", "120-day correlation between the two"])
def take_crude(b):
    o, k, r = first(b, 0), at(series(b, 0, "5Y breakeven %")), at(first(b, 1))
    m = (at(o) / at(o, 21) - 1) * 100
    return [f"Crude is at ${at(o):,.0f}, {moved(m)} over 21 sessions; 5-year breakeven inflation is {lv(k)}%",
            f"The two are {corr_word(r)} (correlation {sg(r, 2)})",
            "Inflation pricing is largely following oil, so watch crude first" if r > 0.6 else
            "Oil explains part of inflation pricing, not all of it" if r > 0.3 else
            "Inflation pricing is not following oil right now"]


@spec("g-ngdp", ["Nominal GDP growth, year on year, against the Fed's policy rate (upper bound)"])
def take_ngdp(b):
    g, p = first(b, 0), at(series(b, 0, "Policy rate %"))
    d = at(g) - p
    return [f"Nominal growth is {lv(at(g), 1)}% against a {lv(p)}% policy rate",
            pick(d, 0.25, f"Policy sits {ab(d)} pts below growth: loose for the economy as a whole",
                 f"Policy sits {ab(d)} pts above growth: restrictive for the economy as a whole",
                 "Policy is about level with growth: roughly neutral"),
            "Growth is " + pick(at(g) - at(g, 1), 0.15, "faster than", "slower than", "about the same as") + " a quarter earlier"]


@spec("g-deficit", ["Federal deficit over 12 months as a share of GDP, against the unemployment rate"])
def take_deficit(b):
    d, u = first(b, 0), series(b, 0, "Unemployment %")
    dd, du = at(d) - at(d, 12), at(u) - at(u, 12)
    end = ("The deficit is widening without rising unemployment: fiscal policy is adding demand" if dd > 0.2 and du < 0.2 else
           "Both are rising: the usual slowdown pattern" if dd > 0.2 else
           "The deficit is narrowing, so fiscal support is fading" if dd < -0.2 else "The fiscal stance is little changed")
    return [f"The deficit is {lv(at(d), 1)}% of GDP, {moved(dd, 1, ' pts', 0.1)} from a year ago",
            f"Unemployment is {lv(at(u), 1)}%, {moved(du, 1, ' pts', 0.1)} from a year ago", end]


@spec("g-claims", ["Weekly initial jobless claims and their 4-week average, in thousands"])
def take_claims(b):
    a = series(b, 0, "4-week average (k)")
    lo = min(a[-52:])
    y, o = (at(a) / at(a, 52) - 1) * 100, (at(a) / lo - 1) * 100
    return [f"New claims average {at(a):,.0f}k a week, {moved(y, 0, '%', 1)} from a year ago",
            ("At its 12-month low" if o < 0.5 else f"{o:.0f}% above its 12-month low"),
            "Layoffs are picking up: past the 20% warning line" if o >= 20 else
            "Rising off the low, but short of the 20% warning line" if o >= 10 else "Few layoffs: the labour market is still tight"]


@spec("g-payrolls", ["Monthly change in nonfarm payrolls and its 3-month average, in thousands"])
def take_payrolls(b):
    m, a = first(b, 0), series(b, 0, "3-month average (k)")
    return [f"The latest month was {sg(at(m), 0)}k and the 3-month average is {sg(at(a), 0)}k",
            "Hiring is " + pick(at(a) - at(a, 3), 15, "stronger than", "weaker than", "about the same as") + " three months earlier",
            "The economy is still adding jobs at a solid pace" if at(a) >= 100 else
            "Still adding jobs, but slowly" if at(a) > 0 else "The average is no longer positive: a contraction risk"]


@spec("g-spend", ["Consumer spending, year on year, in dollars (nominal) and after inflation (real)"])
def take_spend(b):
    n, r = first(b, 0), series(b, 0, "Real spending YoY %")
    g = at(n) - at(r)
    return [f"Spending is up {lv(at(n), 1)}% in dollars and {lv(at(r), 1)}% after inflation" if at(n) >= 0 and at(r) >= 0 else
            f"Spending growth is {sg(at(n))}% in dollars and {sg(at(r))}% after inflation",
            f"Prices account for {lv(g, 1)} pts of the dollar growth",
            "Real growth is " + pick(at(r) - at(r, 3), 0.2, "faster than", "slower than", "about the same as")
            + " three months earlier" + ("; volumes are close to stalling" if at(r) < 0.5 else "")]


# ----------------------------------------------------------------------------- 03 rate decomposition
def _split(nom, real, be, what, span):
    big = "real yields" if abs(real) >= abs(be) else "inflation pricing"
    line = f"{what} is {moved(nom, 0, 'bp')} over {span}: real yields {sg(real, 0, 'bp')}, inflation pricing {sg(be, 0, 'bp')}"
    if max(abs(real), abs(be)) < 2:
        return [line, "Neither piece has moved enough to matter"]
    if real * be < 0 and min(abs(real), abs(be)) >= 2:
        return [line, f"The two pieces are pulling against each other, and {big} moved more"]
    return [line, f"{big[0].upper() + big[1:]} did most of the work"
            + (": a growth and Fed story" if big == "real yields" else ": an inflation story")]


@spec("curve-complex", ["Nominal, real (TIPS) and breakeven yield curves, today (solid) against 1 month ago (dashed)"],
      ["Real curve moved most: a growth or Fed story. Breakeven curve moved most: an inflation story",
       "Nominal yield = real yield + breakeven inflation"], "Shows which part of the curve has moved")
def take_complex(b):
    L, c = {l["name"]: l["values"] for l in b["lines"]}, b["categories"]
    i, a, z = c.index("10Y"), c.index("5Y"), c.index("30Y")
    d = [(need(L[x][i]) - need(L[y][i])) * 100 for x, y in
         (("Nominal", "Nominal 1m ago"), ("Real (TIPS)", "Real 1m ago"), ("Breakeven", "Breakeven 1m ago"))]
    s = (L["Nominal"][z] - L["Nominal"][a]) * 100
    s0 = (L["Nominal 1m ago"][z] - L["Nominal 1m ago"][a]) * 100
    return _split(*d, "The 10Y yield", "1 month") + [
        f"30Y yields are {ab(s, 0, 'bp')} {'above' if s >= 0 else 'below'} 5Y, "
        + pick(s - s0, 2, "a steeper curve than", "a flatter curve than", "about the same slope as") + " a month ago"]


@spec("curve-decomp", ["Each maturity's yield change split into its real-yield part and its breakeven (inflation) part"],
      ["Mostly blue (real): policy or growth driven. Mostly orange (inflation): inflation driven",
       "The buttons change the window; the takeaway describes 1 month"],
      "Real-led rises tighten financial conditions; inflation-led rises are an inflation scare")
def take_cdecomp(b):
    w, c = b["windows"]["1m"], b["categories"]
    real = sum(abs(need(x)) for x in w["real"])
    be = sum(abs(need(x)) for x in w["be"])
    i = max(range(len(c)), key=lambda k: abs(need(w["nom"][k])))
    same = all(x > 0 for x in w["nom"]) or all(x < 0 for x in w["nom"])
    out = [f"Over 1 month the biggest move is in the {c[i]}: {sg(w['nom'][i], 0, 'bp')}",
           "Every maturity moved the same way" if same else "Maturities did not all move the same way"]
    if real + be < 2 * len(c):
        return out + ["The moves are too small to name a driver"]
    sh = real / (real + be) * 100
    return out + [f"Real yields made up {sh:.0f}% of the movement and inflation pricing {100 - sh:.0f}%: "
                  + ("growth and policy driven" if sh > 60 else "inflation driven" if sh < 40 else "an even mix")]


@spec("ratedecomp10 ratedecomp5", ["Yield change over 63 trading days = real-yield change + breakeven inflation change"],
      ["Bars above 0 pushed the yield up; bars below pulled it down",
       "Real share above 50%: growth or Fed driven. Below 50%: inflation driven"],
      "Tells you whether yields are moving on growth and the Fed or on inflation")
def take_rdecomp(b):
    s = stack(b, 0)
    t = "10Y" if b["id"].endswith("10") else "5Y"
    out = _split(at(series(b, 0, "Δ nominal (bp)")), s["Real contribution"], s["Inflation contribution"],
                 f"The {t} yield", "3 months")
    sh = first(b, 1)
    if (at(sh) > 50) != (at(sh, 21) > 50):
        out.append(f"The main driver has switched to {'real yields' if at(sh) > 50 else 'inflation pricing'} in the past month")
    return out


@spec("ratedecomp10-t ratedecomp5-t", ["The same split measured over 1, 5, 10, 21 and 63 trading days"],
      ["REAL or INF names the bigger piece, with its share of the movement",
       "A different driver on short and long windows: the story is changing"],
      "Shows whether a new driver is taking over")
def take_rdecomp_t(b):
    def drv(r):
        t = cell(b, r, 3)
        if not t:
            raise NoData
        return "real yields" if t.startswith("REAL") else "inflation pricing"
    s, l = drv("Δ 5d"), drv("Δ 63d")
    return [f"Over 5 days the yield is {moved(fnum(cell(b, 'Δ 5d')), 0, 'bp')}, driven more by {s}",
            f"Over 63 days it is {moved(fnum(cell(b, 'Δ 63d')), 0, 'bp')}, driven more by {l}",
            "Same driver on both windows: the story is intact" if s == l else "The driver differs, so the story is changing"]


@spec("tp-split", ["Daily regression splits 10Y and 30Y moves into the part explained by the 2Y (short-end piece) and the rest "
                   "(term-premium piece)", "Both pieces summed over one year"])
def take_tp(b):
    out = []
    for p, t in ((1, "10Y"), (2, "30Y")):
        s, v = stack(b, p), at(first(b, p))
        out.append(f"The {t} is {moved(v, 0, 'bp')} over a year: short end {sg(s[t + ' short-end piece'], 0, 'bp')}, "
                   f"term premium {sg(s[t + ' term-premia piece'], 0, 'bp')}")
    s = stack(b, 1)
    a, c = s["10Y short-end piece"], s["10Y term-premia piece"]
    return out + ["Both pieces are small, so nothing is driving the long end" if max(abs(a), abs(c)) < 5 else
                  "The Fed path is driving the long end" if abs(a) >= abs(c) else
                  "Term premium (growth, inflation and supply risk) is driving the long end"]


@spec("tp-since", ["10Y and 30Y yield change since the last hike of the previous Fed cycle, split into short-end and "
                   "term-premium pieces"])
def take_since(b):
    t, s, p = (series(b, 0, n) for n in ("10Y yield change", "Short-end piece", "Term-premia piece"))
    d = at(p) - at(p, 21)
    return [f"The 10Y is {moved(at(t), 0, 'bp')} since then: short end {sg(at(s), 0, 'bp')}, term premium {sg(at(p), 0, 'bp')}",
            "Term premium " + pick(d, 3, f"has built by {ab(d, 0, 'bp')}", f"has unwound by {ab(d, 0, 'bp')}", "is little changed")
            + " over the past month",
            "Most of the change is still term premium, so long yields can stay high even if the Fed eases"
            if at(p) > 20 and at(p) > abs(at(s)) else "Term premium is not what is holding long yields up"]


# ----------------------------------------------------------------------------- 04 curve
MEAN = {"Bull steepener": "short yields falling faster, as cuts get priced",
        "Bull flattener": "long yields falling faster, as the growth or inflation outlook fades",
        "Bear steepener": "long yields rising faster, on term premium, inflation or supply",
        "Bear flattener": "short yields rising faster, as hikes get priced",
        "Twist steepener": "short yields down and long yields up",
        "Twist flattener": "short yields up and long yields down"}


@spec("curve-matrix", ["Regime of every spread pair on the nominal, real and breakeven curves, from 10-day yield changes"], None,
      "Agreement across cells means one story is moving the whole curve")
def take_matrix(b):
    reg = [c["regime"] for r in b["rows"] for c in r["cells"].values() if c and c.get("regime")]
    if not reg:
        raise NoData
    top = max(sorted(set(reg)), key=reg.count)
    n, k = reg.count(top), len(reg)
    st = sum("steepener" in x for x in reg)
    ms = next(r for r in b["rows"] if r["name"] == "Nominal")["cells"]["2s10s"]
    return [f"{top} is the most common regime ({n} of {k} cells): {MEAN[top]}",
            f"{st} of {k} cells are steepening and {k - st} are flattening",
            f"2s10s is a {low(ms['regime'])} ({day(ms['days'])}) at {sg(ms['spread'], 0, 'bp')}",
            "One story is moving the whole curve" if n / k >= 0.7 else "The curves disagree, so no single story is in control"]


@spec("curve-trans", ["Every past day with today's 2s10s regime, and the regime 20 trading days later"],
      ["A taller bar: that outcome was more common in the past", "This is history, not a forecast"],
      "Gives base rates for what tends to come next")
def take_trans(b):
    p = max(b["probs"], key=lambda x: need(x["p"]))
    a = need(b["avg_fwd"])
    same = p["name"] == b["current"]
    return [f"2s10s is in a {low(b['current'])}, {day(b['days'])}; these runs typically last {b['median_run']} days",
            ("The most common regime 20 days later was the same one" if same else
             f"The most common regime 20 days later was a {low(p['name'])}") + f" ({p['p']:.0f}% of {b['samples']:,} past days)",
            "The curve " + pick(a, 1, f"steepened by {ab(a, 1, 'bp')}", f"flattened by {ab(a, 1, 'bp')}", "barely moved")
            + " on average over those 20 days"]


@spec("curve-ribbons", ["2s10s nominal, 5s30s real and 5s30s breakeven spreads, with each one's 10-day regime underneath"], None,
      "Long single-colour runs mean a persistent trend; fast flips mean a range-bound curve")
def take_ribbons(b):
    out = []
    for p, n in ((0, "Nominal 2s10s"), (1, "Real 5s30s"), (2, "Breakeven 5s30s")):
        s, (lab, d, _) = first(b, p), band(b, p)
        c = at(s) - at(s, 10)     # same window as the regime
        out.append(f"{n}: {sg(at(s), 0, 'bp')}, {moved(c, 0, 'bp', 1, 'steeper by', 'flatter by', 'little changed')} "
                   f"over 10 sessions ({low(lab)}, {day(d)})")
    return out


@spec("curve-1y", ["2s10s and 2s30s spreads, shaded by the regime of each leg's one-year change"])
def take_c1y(b):
    s, l, (lab, d, _) = first(b, 0), first(b, 1), band(b, 0)
    lab2, _, _ = band(b, 1)
    return [f"2s10s is {sg(at(s), 0, 'bp')} and 2s30s is {sg(at(l), 0, 'bp')}"
            + (": the curve is inverted" if at(s) < 0 else ""),
            f"The one-year regime is a {low(lab)} ({day(d)}): {MEAN[lab]}",
            "Both spreads tell the same story" if lab == lab2 else f"2s30s differs: it is in a {low(lab2)}"]


@spec("curve-realbe", ["5s30s nominal spread = 5s30s real-yield spread + 5s30s breakeven spread"])
def take_realbe(b):
    n, r, k = (series(b, 0, x) for x in ("5s30s nominal (bp)", "Real-yield curve", "Breakeven curve"))
    dn, dr, dk = (at(x) - at(x, 63) for x in (n, r, k))
    return [f"5s30s is {sg(at(n), 0, 'bp')}: real {sg(at(r), 0, 'bp')} and breakeven {sg(at(k), 0, 'bp')}",
            f"Over 63 sessions the curve is {moved(dn, 0, 'bp', 2, 'steeper by', 'flatter by')}: "
            f"real {sg(dr, 0, 'bp')}, breakeven {sg(dk, 0, 'bp')}",
            "Neither piece moved much" if max(abs(dr), abs(dk)) < 3 else
            "Real rates (growth and policy) moved the curve more" if abs(dr) >= abs(dk) else
            "Inflation expectations moved the curve more"]


# ----------------------------------------------------------------------------- 05 cross-asset
@spec("xasset-timeline", ["20-day move ÷ volatility for the S&P 500, the 10Y yield and the dollar",
                          "The three signs together give one of 8 regimes"], None, "Names the macro trade the market is in today")
def take_xasset(b):
    lab, d, prev = band(b, 0)
    s = {n: at(series(b, 1, x)) for n, x in (("stocks", "S&P 500 trend"), ("yields", "10Y yield trend"),
                                             ("the dollar", "Dollar trend"))}
    up, dn = [n for n, v in s.items() if v > 0], [n for n, v in s.items() if v <= 0]
    parts = ([f"{join(up)} rising"] if up else []) + ([f"{join(dn)} falling"] if dn else [])
    text = " and ".join(parts) if len(up) != 2 and len(dn) != 2 else ", ".join(parts)
    weak = min(s, key=lambda k: abs(s[k]))
    mean = next((x["meaning"] for x in b.get("states") or [] if x["label"] == lab), "")
    return [f"{text[0].upper() + text[1:]} over 20 days ({day(d)} of this mix)"] + \
        ([mean.replace(" — ", ": ", 1)] if mean else []) + \
        [f"The closest to flipping is {weak} (trend score {sg(s[weak], 2)})"]


def _cov(b, names):
    v = {n: at(series(b, 0, k)) for k, n in names.items()}
    a = first(b, 1)
    hi = max(v, key=lambda k: abs(v[k]))
    return [f"The strongest trend is {hi}: {pick(v[hi], 0.05, 'up', 'down', 'flat')}, {ab(v[hi])} times its daily volatility",
            "The rest: " + ", ".join(f"{n} {sg(x)}" for n, x in v.items() if n != hi),
            f"The three are {linkage(at(a))} (average correlation {lv(at(a))}, "
            + pick(at(a) - at(a, 20), 0.05, "higher than", "lower than", "similar to") + " 20 sessions ago)"]


COV_READ = ["Above 0: up over 20 days. Below 0: down. Further from 0 means a stronger trend",
            "Average correlation above 0.6: one macro factor in charge. Below 0.3: separate stories"]
spec("cfr-cov", ["20-day move ÷ daily volatility for S&P futures, the 10Y yield and the dollar",
                 "Average size of the 20-day correlations between them"], COV_READ,
     "When everything is linked, holding several assets diversifies less")(
    lambda b: _cov(b, {"ES": "S&P futures", "US10Y": "the 10Y yield", "DXY": "the dollar"}))
spec("storm-cov", ["20-day move ÷ daily volatility for long-bond, S&P and crude futures",
                   "Average size of the 20-day correlations between them"], COV_READ,
     "Shows which of the three is trending hardest, on a comparable scale")(
    lambda b: _cov(b, {"UB": "long bonds", "ES": "S&P futures", "CL": "crude"}))

ASSET = {"ES": "S&P futures", "US10Y": "the 10Y yield", "DXY": "the dollar", "UB": "long bonds", "CL": "crude"}


@spec("cfr-cov-t storm-cov-mx", ["20-day correlation of daily moves for each pair, plus each asset's vol-adjusted move"],
      ["Near +1 (green): moving together. Near −1 (red): moving opposite. Near 0: unrelated"],
      "Shows which pairs still offset each other")
def take_corr_t(b):
    k = [c for c in b["head"][1:] if c in ASSET]
    prs = [(x, y, fnum(cell(b, x, k.index(y)))) for i, x in enumerate(k) for y in k[i + 1:]]
    s = max(prs, key=lambda t: abs(t[2]))
    w = min(prs, key=lambda t: abs(t[2]))
    f = lambda t: f"{ASSET[t[0]]} and {ASSET[t[1]]}"  # noqa: E731
    return [f"Tightest link: {f(s)}, {corr_word(s[2])} ({sg(s[2], 2)})",
            f"Weakest link: {f(w)}, {corr_word(w[2])} ({sg(w[2], 2)})"]


@spec("cf-credit", ["Share of 7 rating tiers (AAA to CCC) with wider spreads than 5, 20, 60 and 120 days ago, averaged",
                    "High-yield spread, and the gap between CCC and BB"], None,
      "Shows whether credit stress has moved beyond the weakest borrowers")
def take_credit(b):
    d, h, g = at(first(b, 1)), first(b, 2), series(b, 2, "CCC − BB (bp)")
    return [f"{d:.0f}% of the readings show wider spreads: "
            + ("stress is spreading across ratings" if d >= 75 else "credit is improving broadly" if d <= 25 else
               "a mixed picture, not broad stress"),
            f"The high-yield spread is {at(h):,.0f}bp, {moved(at(h) - at(h, 21), 0, 'bp', 3)} over 21 sessions",
            f"The CCC-to-BB gap is {at(g):,.0f}bp, {moved(at(g) - at(g, 21), 0, 'bp', 5)}: the weakest borrowers are "
            + pick(at(g) - at(g, 21), 5, "falling further behind", "catching up", "holding steady")]


@spec("cf-credit-t", ["Counts how many of 7 rating tiers are wider than 5, 20, 60 and 120 days ago"],
      ["Wide breadth with a low high-yield spread: early stage. Both high: late stage"],
      "Separates a fresh wobble from a lasting change")
def take_credit_t(b):
    n = {k: int(fnum(cell(b, f"Are all 7 tiers wider than {k} days"))) for k in (5, 20, 60, 120)}
    s, l = (n[5] + n[20]) / 2, (n[60] + n[120]) / 2
    return [f"Wider than 5 days ago: {n[5]} of 7 tiers. Than 20 days ago: {n[20]} of 7",
            f"Wider than 60 days ago: {n[60]} of 7 tiers. Than 120 days ago: {n[120]} of 7",
            "Recent easing inside a longer widening" if s <= 2 and l >= 5 else
            "Fresh widening after a calm stretch" if s >= 5 and l <= 2 else
            "Widening on every horizon" if s >= 5 and l >= 5 else
            "Tighter on every horizon" if s <= 2 and l <= 2 else "No clear direction across horizons"]


@spec("x-dollar-risk", ["Percentage change over the last 6 months: dollar index, tech (XLK), gold and bitcoin"])
def take_drisk(b):
    d = at(series(b, 0, "Dollar index %"))
    o = {n: at(series(b, 0, k)) for n, k in (("tech", "Tech (XLK) %"), ("gold", "Gold %"), ("bitcoin", "Bitcoin %"))}
    dn = [k for k, v in o.items() if v < 0]
    if abs(d) < 1:
        end = "The dollar is flat, so these assets are moving on their own drivers"
    elif d > 0:
        end = ("A stronger dollar with everything else falling: a broad move out of risk" if len(dn) == 3 else
               "The dollar is up and the others are split: not a broad move out of risk" if dn else
               "Everything is up with the dollar: not a dollar squeeze")
    else:
        end = ("A weaker dollar with everything else rising: easier dollar liquidity" if not dn else
               "A weaker dollar is not lifting everything")
    return [f"Over 6 months the dollar is {moved(d)}",
            "Tech " + ", ".join([f"{sg(o['tech'])}%", f"gold {sg(o['gold'])}%", f"bitcoin {sg(o['bitcoin'])}%"]), end]


# ----------------------------------------------------------------------------- 06 equities
FAC = {"US10Y": "US 10Y", "DE10Y": "German 10Y", "JP10Y": "Japanese 10Y", "GB10Y": "UK 10Y", "DXY": "dollar index"}


def last_day(b, pane):
    for s in b["panes"][pane]["series"]:
        if s["type"] not in ("band", "stack") and s.get("data"):
            d = dt.date(1970, 1, 1) + dt.timedelta(days=int(s["data"][-1][0]))
            return f"{d.day} {d:%b}"
    raise NoData


def _attr(b, what, group):
    s, t, r2 = stack(b, 0), at(first(b, 0)), at(first(b, 1))
    res = s.pop("Residual")
    tot, k = sum(s.values()), max(s, key=lambda x: abs(s[x]))
    return [f"{what} are {moved(t, 1, '%', 0.1)} over the 20 sessions to {last_day(b, 0)}",
            f"{group} account for {sg(tot)} pts, led by {'the ' if k in FAC else ''}{FAC.get(k, k)} ({sg(s[k])}); "
            f"everything else is {sg(res)} pts", fit(r2)]


spec("eq-attr", ["OLS regression of S&P futures' daily returns over a rolling 60 days",
                 "Against daily % changes in US, German, Japanese and UK 10Y yields; betas × 20-day changes give each bar"],
     ["Big coloured bars with a high R²: a rates-driven market", "Big grey (residual) bar: earnings, flows or other news",
      "R² below 0.20 is weak; above 0.50 is good"],
     "Shows whether stocks are trading on global rates or on their own news")(
    lambda b: _attr(b, "S&P futures", "Global yields"))
spec("fx-carry-attr", ["Regression of S&P futures' daily returns over a rolling 60 days, on the top 3 principal components",
                       "Built from AUDJPY, MXNJPY, AUDUSD, the dollar index and USDJPY; betas × 20-day changes give each bar"],
     ["Big coloured bars: stocks are trading on risk appetite and funding", "Big grey (residual) bar: currencies are not driving stocks",
      "R² below 0.20 is weak; above 0.50 is good"],
     "Large currency bars mean stocks are trading as a risk-appetite story")(
    lambda b: _attr(b, "S&P futures", "Currencies"))


@spec("eq-attr-t fx-carry-attr-t", ["60-day beta to each factor, and beta × the factor's 20-day change"],
      ["Beta above 1: a 1% factor move has gone with more than 1% in S&P futures. Below 1: less. Negative: opposite",
       "Contribution is what that factor added to or took from the 20-day return"], "Shows which factor matters most right now")
def take_attr_t(b):
    r = [(x["name"], fnum(x["cells"][0]["text"]), fnum(x["cells"][1]["text"])) for x in b["rows"]
         if x["name"] not in ("Residual", "Actual 20d")]
    be, co = max(r, key=lambda x: abs(x[1])), max(r, key=lambda x: abs(x[2]))
    return [f"Highest sensitivity: {FAC.get(be[0], be[0])}, beta {sg(be[1], 2)}",
            f"Biggest contribution: {FAC.get(co[0], co[0])}, {sg(co[2], 2)} pts", fit(fnum(cell(b, "Actual 20d").replace("R²", "")))]


@spec("eq-stockbond", ["20-day direction of S&P futures and 10Y note futures, each scaled by volatility",
                       "The gap between them, plus the 2s10s curve regime"], None,
      "Says whether bonds are hedging stocks or falling with them")
def take_sb(b):
    lab, d, _ = band(b, 0)
    e, n = at(first(b, 3)), at(series(b, 3, "10Y note future (vol-adjusted)"))
    c, _, _ = band(b, 2)
    return [{"Stocks ↑ · Bonds ↑": "Stocks and bonds are both rising: liquidity is helping everything",
             "Stocks ↑ · Bonds ↓": "Stocks are rising while bonds fall: a risk-on market",
             "Stocks ↓ · Bonds ↑": "Stocks are falling while bonds rise: bonds are cushioning the fall",
             "Stocks ↓ · Bonds ↓": "Stocks and bonds are both falling: bonds are not hedging"}[lab] + f" ({day(d)})",
            pick(e - n, 0.1, "Stocks lead bonds", "Bonds lead stocks", "Stocks and bonds are about level")
            + f" on a volatility-adjusted basis ({sg(e, 2)} against {sg(n, 2)})",
            f"The curve backdrop is a {low(c)}: {MEAN[c]}"]


@spec("eq-sectors", ["Each sector ETF's 1-month return × its S&P 500 weight"],
      ["One tall colour: a narrow, more fragile move", "Many bars on the same side: a broad move"],
      "Shows whether the index is moving on many sectors or one or two")
def take_sectors(b):
    s, t = stack(b, 1), at(first(b, 1))
    s.pop("Residual", None)
    up = sum(v > 0.005 for v in s.values())
    sgnv = 1 if t >= 0 else -1
    k = max(s, key=lambda x: s[x] * sgnv)
    o = min(s, key=lambda x: s[x] * sgnv)
    out = [f"The S&P 500 is {moved(t, 1, '%', 0.1)} over 1 month, and {up} of {len(s)} sectors added to it",
           f"Biggest {'lift' if t >= 0 else 'drag'}: {k} ({sg(s[k], 2)} pts). Biggest offset: {o} ({sg(s[o], 2)} pts)"
           if s[o] * sgnv < 0 else f"Biggest {'lift' if t >= 0 else 'drag'}: {k} ({sg(s[k], 2)} pts); no sector pulled the other way"]
    if abs(t) >= 0.5:
        out.append(f"{k} alone is {s[k] / t * 100:.0f}% of the move: "
                   + ("narrow leadership" if s[k] / t > 0.5 else "leadership is reasonably spread"))
    return out


@spec("eq-breadth", ["Share of 11 sector ETFs above their 50-day average", "Dispersion: how far apart sector returns are"],
      ["Breadth above 70%: a broad advance. Below 30%: broad weakness",
       "High dispersion: sectors trade separate stories. Low: one macro driver"],
      "Breadth confirms or contradicts what the index is doing")
def take_breadth(b):
    x, d = first(b, 0), first(b, 1)
    yr = d[-252:]
    pct = sum(v <= at(d) for v in yr) / len(yr) * 100
    return [f"{at(x):.0f}% of sectors are above their 50-day average: "
            + ("a broad advance" if at(x) >= 70 else "broad weakness" if at(x) <= 30 else "a split market"),
            "Breadth is " + pick(at(x) - at(x, 5), 5, "better than", "worse than", "about the same as") + f" 5 sessions ago ({at(x, 5):.0f}%)",
            f"Dispersion is {lv(at(d), 1)} pts, "
            + ("high" if pct >= 70 else "low" if pct <= 30 else "around normal") + " for the past year: "
            + ("sector choice matters more than usual" if pct >= 70 else "one macro driver is in charge" if pct <= 30 else
               "no extreme either way")]


@spec("eq-rrg", ["Each sector's strength against the S&P 500 (across) and the momentum of that strength (up)"],
      ["Top right: leading. Bottom right: weakening. Bottom left: lagging. Top left: improving"],
      "Shows where each sector is in the leadership cycle")
def take_rrg(b):
    q = {"Leading": [], "Weakening": [], "Lagging": [], "Improving": []}
    mv = []
    f = lambda p: ("Leading" if p[1] >= 100 else "Weakening") if p[0] >= 100 else ("Improving" if p[1] >= 100 else "Lagging")  # noqa: E731
    for t in b["trails"]:
        p = t["trail"]
        if not p:
            continue
        q[f(p[-1])].append(t["name"])
        if len(p) > 1 and f(p[-2]) != f(p[-1]):
            mv.append(f"{t['name']} ({f(p[-2]).lower()} to {f(p[-1]).lower()})")
    if not any(q.values()):
        raise NoData
    return [("Leading: " + join(q["Leading"])) if q["Leading"] else "No sector is in the leading corner",
            ("Improving: " + join(q["Improving"])) if q["Improving"] else "No sector is in the improving corner",
            f"{len(q['Lagging'])} sectors are lagging and {len(q['Weakening'])} are weakening",
            ("Just changed corner: " + ", ".join(mv[:3])) if mv else "No sector changed corner at the last step"]


def _versus(v, p, eps, a, b_, n=5):
    """'A is lagging B, but the gap is smaller than n sessions ago' for a momentum gap v that was p."""
    if abs(v) < eps:
        return f"{a} and {b_} are about level ({sg(v, 2)})"
    side = "ahead of" if v > 0 else "behind"
    if abs(p) >= eps and p * v < 0:
        return f"{a} has moved {side} {b_} ({sg(v, 2)}), a flip from {n} sessions ago ({sg(p, 2)})"
    d = abs(v) - abs(p)
    tail = ("by about the same as" if abs(d) < eps else "by more than" if d > 0 else "by less than")
    return f"{a} is {side} {b_} ({sg(v, 2)}), {tail} {n} sessions ago ({sg(p, 2)})"


MOM_READ = ["Above 0: the first name has stronger momentum. Below 0: the other one does",
            "Scores are volatility-adjusted, so a gap of 1 is meaningful and 0.1 is noise"]


@spec("eq-csm", ["20-day return ÷ its own volatility, for tech (XLK) and for SPY, RSP and each sector",
                 "Tech's score minus the other's score"], MOM_READ, "Tech is the market's biggest weight, so its lead or lag sets the tone")
def take_csm(b):
    g = {s["name"][3:]: [x[1] for x in s["data"] if ok(x[1])] for s in b["panes"][0]["series"] if s["type"] == "line"}
    g = {k: v for k, v in g.items() if len(v) > 5}
    if "SPY" not in g:
        raise NoData
    n, n0 = sum(at(v) > 0 for v in g.values()), sum(at(v, 5) > 0 for v in g.values())
    lo = min(g, key=lambda k: at(g[k]))
    return [_versus(at(g["SPY"]), at(g["SPY"], 5), 0.1, "Tech", "the S&P 500"),
            f"Tech beats {n} of {len(g)} comparisons, against {n0} five sessions ago",
            f"The strongest rival is {lo} ({sg(at(g[lo]), 2)})" if at(g[lo]) < 0 else "Nothing in the group is ahead of tech"]


@spec("eq-ranks", ["Tech's volatility-adjusted 20-day momentum minus each sector's, ranked"],
      ["Green bar: tech is ahead of that sector. Red bar: tech is behind"], "Shows exactly who tech is beating")
def take_ranks(b):
    i = sorted(((x["name"].replace("XLK vs ", ""), need(x["value"])) for x in b["items"]), key=lambda t: -t[1])
    if not i:
        raise NoData
    be = [n for n, v in i if v < 0]
    return [f"Tech is ahead of {len(i) - len(be)} of {len(i)}",
            f"Widest lead: over {i[0][0]} ({sg(i[0][1], 2)})" if i[0][1] > 0 else "Tech leads nothing here",
            "Behind: " + (some(be[::-1]) if be else "none")]


@spec("cf-rotation", ["Average 20-day correlation between every pair of the 11 S&P sectors", "The S&P 500's 20-day return"], None,
      "Separates money changing seats inside the market from money leaving it")
def take_rot(b):
    lab, d, _ = band(b, 0)
    r, s = first(b, 1), at(series(b, 1, "S&P 500 20d return %"))
    return [{"ROTATION": "Rotation: sectors are moving independently, so money is changing seats",
             "RISK-OFF": "Risk-off: sectors are selling together",
             "MELT-UP": "Melt-up: sectors are rallying together"}.get(lab, "In between: no clear regime") + f" ({day(d)})",
            f"Average sector correlation is {lv(at(r))}, "
            + pick(at(r) - at(r, 20), 0.03, "up from", "down from", "about level with") + f" {lv(at(r, 20))} 20 sessions ago",
            f"The S&P 500 is {moved(s, 1, '%', 0.1)} over 20 sessions"]


@spec("cf-rotation-t", ["The tests behind the regime, with today's answers"],
      ["Together + index lower: risk-off. Together + index higher: melt-up. Against each other: rotation"],
      "Shows which test would have to change for the regime to flip")
def take_rot_t(b):
    t, a = "YES" in cell(b, "Are sectors moving together"), "YES" in cell(b, "Are sectors moving against")
    c, l = "YES" in cell(b, "Is correlation higher"), "YES" in cell(b, "Is the index lower")
    return ["Sectors are moving " + ("together" if t else "against each other" if a else "neither clearly together nor apart"),
            f"Correlation is {'higher' if c else 'no higher'} than 20 days ago, and the index is {'lower' if l else 'not lower'}",
            "A fall in the index would turn this into risk-off" if t and not l else
            "A recovery in the index would end the risk-off reading" if t else "The regime needs sectors to move together before it can turn risk-off"]


@spec("eq-foreign", ["S&P 500 return over 12 months, converted into euros, yen and sterling without hedging"])
def take_foreign(b):
    v = {n: at(series(b, 0, f"{k} investor %")) for n, k in (("US", "US dollar"), ("euro", "Euro"), ("yen", "Yen"), ("sterling", "Sterling"))}
    f = {k: x for k, x in v.items() if k != "US"}
    hi, lo = max(f, key=f.get), min(f, key=f.get)
    n = sum(x > v["US"] for x in f.values())
    return [f"US investors made {sg(v['US'])}% over 12 months; {hi} investors made the most abroad ({sg(f[hi])}%) and {lo} investors the least ({sg(f[lo])}%)",
            "A stronger dollar added to every foreign return" if n == 3 else
            "A weaker dollar cut every foreign return" if n == 0 else "The dollar helped some foreign holders and hurt others"]


# ----------------------------------------------------------------------------- 07 gold
@spec("gold-attr", ["Regression of gold's daily returns over a rolling 120 days", "Against the dollar index and the 10Y real yield"],
      ["Dollar and real-yield bars dominate: macro driven", "Residual dominates: driven by flows (central banks, ETFs, geopolitics)",
       "R² below 0.20 is weak; above 0.50 is good"], "A growing residual means gold is trading on flows, not macro")
def take_gattr(b):
    s, t, r2 = stack(b, 1), at(first(b, 1)), at(first(b, 2))
    m = s["Real yield"] + s["Dollar"]
    return [f"Gold is {moved(t, 1, '%', 0.1)} over 20 sessions",
            f"The dollar explains {sg(s['Dollar'])} pts, real yields {sg(s['Real yield'])}, and everything else {sg(s['Residual'])}",
            "Flows and other news outweigh the macro drivers" if abs(s["Residual"]) > abs(m) else "Macro drivers outweigh flows", fit(r2)]


@spec("gold-btc-dollar", ["Gold and bitcoin prices, each against the dollar index turned upside down"])
def take_gbd(b):
    g, k, d = first(b, 0), first(b, 1), series(b, 0, "Dollar index")
    c = [(at(x) / at(x, 21) - 1) * 100 for x in (g, k, d)]
    if abs(c[2]) < 0.3:
        end = "The dollar is flat, so it is not driving either one"
    else:
        f = [n for n, x in (("gold", c[0]), ("bitcoin", c[1])) if x * c[2] < 0]
        end = (f"{join(f).capitalize()} moved opposite to the dollar, the usual pattern" if f else
               "Both moved with the dollar, which is unusual: something else is driving them")
    return [f"Over 21 sessions gold is {moved(c[0])}, bitcoin is {moved(c[1])} and the dollar is {moved(c[2])}", end]


@spec("gold-btc-corr", ["52-week correlation of weekly moves in gold and bitcoin with the dollar and the 10Y real yield"])
def take_gbc(b):
    out = []
    for p, n in ((0, "Gold"), (1, "Bitcoin")):
        d, r = at(series(b, p, f"{n} vs dollar")), at(series(b, p, f"{n} vs 10Y real"))
        if max(abs(d), abs(r)) < 0.2:
            out.append(f"{n} follows neither closely (dollar {sg(d, 2)}, real yields {sg(r, 2)})")
        else:
            w = "about equally with both" if abs(abs(d) - abs(r)) < 0.05 else "more with the dollar" if abs(d) > abs(r) else "more with real yields"
            out.append(f"{n} moves {w} (dollar {sg(d, 2)}, real yields {sg(r, 2)})")
    m = max(abs(at(series(b, p, f"{n} vs {x}"))) for p, n in ((0, "Gold"), (1, "Bitcoin")) for x in ("dollar", "10Y real"))
    return out + ["All of these links are weak, so asset-specific flows matter more" if m < 0.35 else
                  "At least one link is strong enough to watch" if m < 0.6 else "The strongest link is tight: watch that driver first"]


# ----------------------------------------------------------------------------- 08 FX
@spec("fx-breadth", ["How many of 6 major currencies the dollar beat over 21 days, minus how many beat it",
                     "The dollar's own share of the total currency movement"], None,
      "Separates a genuine dollar trend from moves in other currencies")
def take_fxb(b):
    lab, d, _ = band(b, 0)
    n, s = at(first(b, 1)), first(b, 2)
    return [f"The dollar is {pick(n, 0.5, 'stronger', 'weaker', 'mixed')} against most majors (net {sg(n, 0)} of 6)" if abs(n) >= 2 else
            f"The dollar has no broad direction (net {sg(n, 0)} of 6)",
            f"It accounts for {at(s):.0f}% of currency movement, "
            + pick(at(s) - at(s, 21), 5, "up from", "down from", "about level with") + f" {at(s, 21):.0f}% 21 sessions ago",
            {"BASE-DRIVEN": "This is a genuine dollar move", "BASE + STRESS": "A broad dollar move, with other currencies also swinging hard",
             "OTHERS MOVING": "Other currencies are driving the moves, not the dollar"}.get(lab, "Moves are small and mixed: no theme")
            + f" ({day(d)})"]


@spec("fx-breadth-t", ["Each cross's 21-day move split into dollar strength and the other currency's own move"],
      ["USD share above 70%: the dollar explains most of that cross. Below 50%: the other currency does"],
      "High dollar shares across the board confirm a broad dollar move")
def take_fxbt(b):
    r = [(x["name"].split("/")[1], fnum(x["cells"][0]["text"]), fnum(x["cells"][3]["text"])) for x in b["rows"]]
    up = sum(m > 0 for _, m, _ in r)
    k, o = max(r, key=lambda x: abs(x[1])), min(r, key=lambda x: x[2])
    return [f"The dollar is up against {up} of {len(r)} currencies", f"Biggest move: {sg(k[1], 1, '%')} against {k[0]}",
            f"{o[0]} has the most of its own story (dollar share {o[2]:.0f}%)" if o[2] < 70 else "The dollar explains most of every cross"]


def _pair(b, name, top):
    p, s, t = first(b, 0), stack(b, 2 if top else 1), at(first(b, 2 if top else 1))
    r = s.pop("Residual")
    m = sum(s.values())
    dp = 2 if at(p) > 20 else 4
    big = abs(r) > abs(m)
    return p, s, r, m, [f"{name} is at {at(p):,.{dp}f}, {moved(t, 1, '%', 0.1)} over 20 sessions"], big


def take_pair(b):
    n = b["id"][3:].upper()
    _, _, r, m, out, big = _pair(b, n, True)
    d = first(b, 1)
    c = (at(d) - at(d, 20)) * 100
    rate = fnum(re.sub(r"60d corr with 5Y diff", "", b["current"]["name"]))
    if big:
        e = f"Rates explain only {sg(m)} pts; {sg(r)} pts come from other drivers"
    else:
        e = f"Rates explain {sg(m)} pts, more than other drivers ({sg(r)})"
    return out + [f"The 5Y rate gap moved {sg(c, 0, 'bp')}, " + pick(c, 2, f"which should favour a higher {n}", f"which should favour a lower {n}",
                                                                    "too little to matter"), e,
                  f"{n} and the rate gap are {corr_word(rate)} (60-day correlation {sg(rate, 2)})"]


for _i, _l, _w in (("fx-eurusd", "German minus US", "Rates anchor currencies over time, so gaps between the two tend to close"),
                   ("fx-usdjpy", "US minus Japanese", "The yen leg of the global rate story"),
                   ("fx-gbpusd", "UK minus US", "Tests sterling against its rate backdrop")):
    spec(_i, [f"Rolling 120-day regression of daily returns on changes in {_l} yield gaps (5Y, and 10Y minus 5Y)"],
         ["Spot moving with the rate gap: rate driven", "Large grey (residual) bar: risk flows or local news are driving",
          "A rising gap should lift the pair"], _w)(take_pair)


@spec("fx-audusd", ["Rolling 120-day regression of AUDUSD's daily returns on US 5Y yields, copper and the S&P 500"],
      ["Small residual: explained by commodities and stocks", "Large residual: Australia-specific news or flows"],
      "The commodity currency, so a gauge of global growth")
def take_aud(b):
    _, s, r, m, out, big = _pair(b, "AUDUSD", False)
    k = max(s, key=lambda x: abs(s[x]))
    return out + [f"The model explains {sg(m)} pts, led by {k} ({sg(s[k])}); {sg(r)} pts are left over",
                  "Most of the move is specific to the Australian dollar" if big else "Global drivers explain most of the move",
                  fit(fnum(b["current"]["name"].replace("R²", "")))]


@spec("fx-vspeers", ["3-month move of each major currency against the equal-weight average of its six peers"])
def take_peers(b):
    v = {s["name"]: at([x[1] for x in s["data"] if ok(x[1])]) for s in b["panes"][0]["series"] if s["type"] == "line"}
    hi, lo = max(v, key=v.get), min(v, key=v.get)
    sp = v[hi] - v[lo]
    return [f"Strongest: {hi} ({sg(v[hi])}%). Weakest: {lo} ({sg(v[lo])}%)",
            f"The gap between them is {ab(sp)} pts: " + ("clear winners and losers" if sp >= 6 else "a moderate spread" if sp >= 3 else "no dominant theme")]


@spec("fx-wdiff", ["US 2Y yield minus a DXY-weighted foreign 2Y (Germany, Japan, Canada), against the dollar index",
                   "60-day correlation between the two"])
def take_wdiff(b):
    g, d, r = first(b, 0), series(b, 0, "Dollar index"), at(first(b, 1))
    dg, dd = at(g) - at(g, 63), (at(d) / at(d, 63) - 1) * 100
    if abs(dd) < 0.5 and abs(dg) < 5:
        e = "Neither has moved much"
    elif dg * dd > 0 and abs(dg) >= 5:
        e = "The dollar and the rate gap moved the same way over 3 months"
    else:
        e = "The dollar moved without support from the rate gap, so something else is driving it" if abs(dd) >= 0.5 else \
            "The dollar has not followed the rate gap"
    return [f"The rate gap is {at(g):,.0f}bp, {moved(dg, 0, 'bp', 2)} over 3 months".replace("-", "−"),
            f"The dollar index is {lv(at(d), 1)}, {moved(dd)} over 3 months", e,
            f"Day to day the two are {corr_word(r)} (correlation {sg(r, 2)})"]


# ----------------------------------------------------------------------------- 09 bonds · stocks · oil
@spec("storm-covr", ["Average size of the 10-day correlations between long-bond, S&P and crude futures, lightly smoothed"], None,
      "When one factor drives all three, bonds stop diversifying a portfolio")
def take_covr(b):
    lab, d, _ = band(b, 0)
    a, e = first(b, 1), at(series(b, 1, "ρ UB·ES"))
    return [("One macro factor is moving all three" if lab.startswith("HIGH") else "Each asset is trading its own story"
             if lab.startswith("LOW") else "The three are partly linked") + f" (average correlation {lv(at(a))}, {day(d)})",
            "The link is " + pick(at(a) - at(a, 5), 0.05, "tighter than", "looser than", "about the same as") + f" 5 sessions ago ({lv(at(a, 5))})",
            f"Bonds and stocks are {corr_word(e)} ({sg(e, 2)}): "
            + ("bonds are hedging stocks" if e < -0.2 else "bonds are not hedging stocks" if e > 0.2 else "bonds offer a partial hedge")]


VOLR = {"LOW & CONTRACTING": "Bond volatility is low and still falling: calm conditions",
        "LOW & EXPANDING": "Bond volatility is low but turning up: an early warning that calm is ending",
        "HIGH & CONTRACTING": "Bond volatility is high but fading: the stress may be past its peak",
        "HIGH & EXPANDING": "Bond volatility is high and still rising: stress in progress"}


@spec("storm-natr", ["Long-bond average true range (20 days), rescaled from −1 (its low) to +1 (its high), and its slope"], None,
      "Bond volatility often moves ahead of volatility elsewhere")
def take_natr(b):
    lab, d, _ = band(b, 0)
    n, f = first(b, 1), series(b, 1, "N-ATR (5)")
    x = at(f) - at(f, 5)
    return [f"{VOLR[lab]} ({day(d)})",
            f"The 20-day reading is {sg(at(n), 2)} on a scale of −1 to +1, against {sg(at(n, 5), 2)} five sessions ago",
            "The faster 5-day reading is " + pick(x, 0.1, "rising: watch for a turn up", "falling", "flat: no turn yet")]


@spec("storm-natr-ladder", ["The same volatility reading on 5, 10, 20, 30, 40 and 50-day horizons"],
      ["Near −1: low for that horizon. Near +1: high", "Short horizons usually turn first"],
      "A volatility change starts on the short horizons and works up")
def take_ladder(b):
    r = [(x["name"], x["cells"][0]["text"]) for x in b["rows"] if x["cells"][0].get("text")]
    if not r:
        raise NoData
    e, h = [n for n, s in r if s.endswith("EXPANDING")], sum(s.startswith("HIGH") for _, s in r)
    return [f"Volatility is high on {h} of {len(r)} horizons and rising on {len(e)}",
            "No horizon is turning up, so there is no sign of a change" if not e else
            "Every horizon is rising: the change is well under way" if len(e) == len(r) else
            f"Rising on the {join(e)}-day horizon{'s' if len(e) > 1 else ''}: "
            + ("the short end is turning first, an early sign" if r[0][0] in e else "the short end has already stopped rising")]


@spec("storm-cso", ["Long-bond momentum minus S&P momentum, and minus crude momentum, all volatility-adjusted"], None,
      "Bonds beating both is defensive; lagging both is a risk-on or inflation tone")
def take_cso(b):
    lab, d, _ = band(b, 0)
    s, c = first(b, 1), series(b, 1, "UB vs CL")
    return [_versus(at(s), at(s, 5), 0.1, "Long-bond momentum", "stocks"), _versus(at(c), at(c, 5), 0.1, "Long-bond momentum", "crude"),
            ("A risk-on or inflation tone" if "lagging" in lab else "A defensive tone" if "beating" in lab else "No clear leadership")
            + f" ({day(d)})"]


@spec("storm-pema", ["Price minus its 20-day trend, scaled by how far it usually strays",
                     "The price that would flip each market's state at the next close"], None,
      "The closer the flip level, the more fragile the trend")
def take_pema(b):
    r = []
    for x in b["rows"]:
        m = re.search(r"\(([-+−]?\d+\.?\d*)%\)", x["cells"][4].get("text") or "")
        r.append((x["name"].split(" (")[0], x["cells"][0]["text"], float(m.group(1).replace("−", "-")) if m else None, x["cells"][2]["text"]))
    nm = {"UB": "Long bonds", "ES": "S&P futures", "NQ": "Nasdaq futures", "RTY": "Russell futures", "US 10Y yield": "10Y yield"}
    g = [nm.get(n, n) for n, s, *_ in r if s == "GREEN"]
    d = [nm.get(n, n) for n, s, *_ in r if s == "RED"]
    if not g and not d:
        raise NoData
    out = [f"{len(g)} of {len(r)} markets are above trend" + (f"; below trend: {join(d)}" if d else "")]
    c = [x for x in r if x[2] is not None]
    if c:
        k = min(c, key=lambda x: abs(x[2]))
        out.append(f"Most fragile: {nm.get(k[0], k[0])}, where a {sg(k[2], 2)}% move would flip the trend {'down' if k[2] < 0 else 'up'}")
    f = [nm.get(n, n) for n, _, _, run in r if run == "1d"]
    return out + ([f"New today: {join(f)}"] if f else [])


@spec("storm-csmom", ["20-day return ÷ its own volatility, for SPY and each future; SPY's score minus the future's",
                      "20-day correlation of SPY's price with each future (lower panel)"],
      ["Above 0: the S&P has stronger momentum. Below 0: the other future does",
       "Correlation near 1: moving together. Falling: leadership is splitting"],
      "Falling correlation with the Nasdaq or Russell means leadership is splitting inside the market")
def take_csmom(b):
    q, r = series(b, 0, "SPY vs NQ"), series(b, 0, "SPY vs RTY")
    c = series(b, 1, "ρ NQ")
    return [_versus(at(q), at(q, 5), 0.1, "S&P momentum", "the Nasdaq"), _versus(at(r), at(r, 20), 0.1, "S&P momentum", "small caps", 20),
            f"Correlation with the Nasdaq is {lv(at(c))}, "
            + pick(at(c) - at(c, 20), 0.05, "up from", "down from", "about level with") + f" {lv(at(c, 20))} 20 sessions ago"
            + (": the two are less in step" if at(c) - at(c, 20) <= -0.05 else "")]


# ----------------------------------------------------------------------------- 10 factor flows
FLOW = {"Market": "the broad market", "Sector": "its sector", "Sub-sector": "its industry group", "Idiosyncratic": "company-specific moves"}


@spec("factor-overview", ["OLS regression of each stock's daily returns over a rolling 21 days",
                          "Against the market, its sector and its industry group; what is left is company-specific"],
      ["Large company-specific part: the stock moves on its own news", "Biggest flow 'Market': it is riding the index",
       "R² above 0.70 is a good fit. Below 0.40 is weak (marked * on phones)"],
      "Shows who is moving on their own story, not the AI trade")
def take_fover(b):
    r = []
    for x in b["rows"]:
        try:
            r.append((x["name"].split(" (")[0], fnum(x["cells"][0]["text"]), fnum(x["cells"][1]["text"]), x["cells"][3]["text"]))
        except NoData:
            continue
    if not r:
        raise NoData
    up, hi, lo, k = sum(x[1] > 0 for x in r), max(r, key=lambda x: x[1]), min(r, key=lambda x: x[1]), max(r, key=lambda x: abs(x[2]))
    weak = [x[0] for x in r if "weak" in x[3].lower()]
    return [f"{up} of {len(r)} names are up over 21 days",
            f"Best: {hi[0]} ({sg(hi[1])}%). Worst: {lo[0]} ({sg(lo[1])}%)",
            f"Biggest company-specific move: {k[0]} ({sg(k[2])} pts)"] + \
        ([f"Weak fit, so low confidence: {some(weak)}"] if weak else [])


def _tick(b):
    m = re.search(r"\(([^)]*)\)", b.get("source") or "")
    return [x.strip() for x in m.group(1).split(",")] if m else []


def mfra_spec(b):
    t = _tick(b)      # stock, [sector, [sub-industry]], SPY
    f = "the market (SPY)"
    if len(t) == 4:
        f = f"the market (SPY), sector ({t[1]} minus SPY) and industry group ({t[2]} minus {t[1]})"
    elif len(t) == 3:
        f = f"the market (SPY) and {t[1]} minus SPY"
    return dict(ran=["OLS regression of the stock's daily returns over a rolling 21 days", f"Against {f}"],
                read=["Beta above 1: moves more than that factor. Below 1: moves less. Below 0: moves against it",
                      "Large company-specific (idiosyncratic) bars: the stock is moving on its own news",
                      "R² above 0.70 is a good fit. Below 0.40 is weak"],
                why="Tells you whether the stock is moving with the AI trade or on its own")


def take_mfra(b):
    s, t, r2 = stack(b, 0), at(first(b, 0)), at(first(b, 2))
    n = b["title"].split(" (")[0]
    k = max(s, key=lambda x: abs(s[x]))
    out = [f"{n} is {moved(t, 1, '%', 0.1)} over 5 days; the biggest piece is {FLOW.get(k, k)} ({sg(s[k])} pts)"]
    i = s.get("Idiosyncratic")
    if k != "Idiosyncratic" and ok(i):
        out.append(f"Company-specific moves {pick(i, 0.1, 'added ' + ab(i), 'took off ' + ab(i), 'made almost no difference')}"
                   + (" pts" if abs(i) >= 0.1 else ""))
    be = {x["name"].replace("β ", ""): at([y[1] for y in x["data"] if ok(y[1])]) for x in b["panes"][1]["series"] if x["type"] == "line"}
    if ok(be.get("market")):
        m = be["market"]
        out.append(f"Market beta is {lv(m)}: " + ("it moves against the market" if m < -0.1 else "almost no link to the market" if m < 0.3 else
                   "it moves less than the market" if m < 0.9 else "it moves about in line with the market" if m <= 1.1 else
                   "it moves more than the market"))
    return out + [fit(r2, 0.40, 0.70)]


MFRA_T = dict(ran=["Each flow's contribution over 5 days, 21 days and the year to date, plus today's betas"],
              read=["Same biggest flow on 5 and 21 days: the driver is established. Different: it is new",
                    "Compounding is the small gap between adding up daily pieces and the actual return"],
              why="Shows whether the current driver is new")


def take_mfra_t(b):
    def top(c):
        r = [(x["name"], fnum(x["cells"][c]["text"])) for x in b["rows"] if x["name"] in FLOW and x["cells"][c].get("text")]
        if not r:
            raise NoData
        return max(r, key=lambda x: abs(x[1]))
    a, m = top(0), top(1)
    return [f"Over 5 days the biggest flow is {FLOW[a[0]]} ({sg(a[1])} pts)", f"Over 21 days it is {FLOW[m[0]]} ({sg(m[1])} pts)",
            "The driver has changed recently" if a[0] != m[0] else
            "The same driver on both windows: it is established" if a[1] * m[1] >= 0 else "The same driver, but it has turned around recently"]


# ----------------------------------------------------------------------------- apply
def story(b):
    i = b.get("id") or ""
    if i.startswith("mfra-"):
        sp, fn = (MFRA_T, take_mfra_t) if b["type"] == "table" else (mfra_spec(b), take_mfra)
    else:
        sp, fn = SPEC.get(i), TAKE.get(i)
    if not sp:
        return None
    old = dict(b.get("brief") or [])
    read = sp["read"] or [": ".join(p.replace(": ", ", ") for p in x.split(" → ", 1)) for x in old.get("Outcomes", "").split(" · ") if x]
    try:
        take = [x for x in fn(b) if x]
    except (NoData, KeyError, IndexError, StopIteration, ValueError, TypeError, ZeroDivisionError, AttributeError) as e:
        if not isinstance(e, NoData):
            print(f"  ! takeaway {i}: {type(e).__name__}: {e}", file=sys.stderr)
        take = [NODATA]
    return dict(take=take, ran=sp["ran"], read=read, why=sp["why"] or old.get("Why it matters"))


def apply(sections):
    for s in sections:
        for b in s["blocks"]:
            for x in ([y for o in b["options"] for y in o["blocks"]] if b.get("type") == "switch" else [b]):
                st = story(x)
                x.pop("brief", None)
                x.pop("read", None)
                if st:
                    x["story"] = st
                elif x.get("type") != "note":
                    print(f"  ! no description for {x.get('id')}", file=sys.stderr)
    return sections
