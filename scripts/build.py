#!/usr/bin/env python3
"""Build public/data.json for the Macro Flows Monitor from free public sources.

Sources (all free; FRED optionally via a free API key in FRED_API_KEY): FRED, Yahoo Finance chart API, CFTC Socrata API,
Bank of England IADB, Deutsche Bundesbank, Japan Ministry of Finance.

Each section is built independently. If a source fails on a run, the section
from the previous data.json is kept and flagged as stale, so one broken feed
never takes the whole page down.
"""
from __future__ import annotations

import calendar
import datetime as dt
import io
import json
import math
import os
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import report_charts as RC
import memo as MEMO  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "public" / "data.json"
CONFIG = ROOT / "config"
FETCH_START = "2013-01-01"   # history fetched (includes model warm-up)
OUT_START = "2015-01-01"     # history written to the page

S = requests.Session()
S.headers.update({"User-Agent": "Mozilla/5.0 (compatible; macro-flows-monitor/1.0)"})


# ----------------------------------------------------------------------------
# Fetchers
# ----------------------------------------------------------------------------
def get(url, timeout=60, tries=3, **kw):
    last = None
    for i in range(tries):
        try:
            r = S.get(url, timeout=timeout, **kw)
            r.raise_for_status()
            return r
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise last


def fred(sid, start=FETCH_START):
    """FRED series. Uses the official API when FRED_API_KEY is set (works from cloud runners),
    otherwise the keyless fredgraph.csv download."""
    key = os.environ.get("FRED_API_KEY", "").strip()
    if key:
        try:
            r = get("https://api.stlouisfed.org/fred/series/observations",
                    params={"series_id": sid, "api_key": key, "file_type": "json",
                            "observation_start": start}, timeout=30, tries=2)
            obs = r.json()["observations"]
            s = pd.Series({pd.Timestamp(o["date"]): o["value"] for o in obs})
            s = pd.to_numeric(s, errors="coerce").dropna()
            return s[s.index <= pd.Timestamp.today().normalize()].rename(sid)
        except Exception as e:  # never let the key path break the build; fall through to CSV
            print(f"  FRED API failed for {sid}: {type(e).__name__}", flush=True)
    # FRED's CSV endpoint is often slow/blocked from cloud runners: short timeout, it is only a fallback
    r = get("https://fred.stlouisfed.org/graph/fredgraph.csv", params={"id": sid, "cosd": start},
            timeout=25, tries=2)
    df = pd.read_csv(io.StringIO(r.text), index_col=0, parse_dates=True, na_values=".")
    return pd.to_numeric(df.iloc[:, 0], errors="coerce").dropna().rename(sid)


TSY_NOM = {"1 Mo": "DGS1MO", "3 Mo": "DGS3MO", "6 Mo": "DGS6MO", "1 Yr": "DGS1", "2 Yr": "DGS2", "3 Yr": "DGS3",
           "5 Yr": "DGS5", "7 Yr": "DGS7", "10 Yr": "DGS10", "20 Yr": "DGS20", "30 Yr": "DGS30"}
TSY_REAL = {"5 YR": "DFII5", "7 YR": "DFII7", "10 YR": "DFII10", "20 YR": "DFII20", "30 YR": "DFII30"}


def treasury(kind):
    """US Treasury daily par yield curves (nominal or real), one CSV per year, mapped to FRED ids."""
    cols = TSY_NOM if kind == "daily_treasury_yield_curve" else TSY_REAL
    base = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv"

    def year(y):
        r = get(f"{base}/{y}/all", params={"type": kind, "field_tdr_date_value": y, "page": "", "_format": "csv"})
        df = pd.read_csv(io.StringIO(r.text))
        df.index = pd.to_datetime(df.pop("Date"), format="%m/%d/%Y")
        return df

    with ThreadPoolExecutor(max_workers=6) as ex:
        frames = list(ex.map(year, range(int(FETCH_START[:4]), dt.date.today().year + 1)))
    df = pd.concat(frames).sort_index()
    df = df[~df.index.duplicated(keep="last")]
    df = df.rename(columns={k.strip(): v for k, v in cols.items()})
    return {v: pd.to_numeric(df[v], errors="coerce").dropna().rename(v) for v in cols.values() if v in df}


def nyfed(path):
    r = get(f"https://markets.newyorkfed.org/api/rates/{path}/search.json",
            params={"startDate": FETCH_START, "endDate": dt.date.today().isoformat()})
    df = pd.DataFrame(r.json()["refRates"])
    df.index = pd.to_datetime(df.pop("effectiveDate"))
    return df.sort_index()


def yahoo(sym, rng="15y"):
    r = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{requests.utils.quote(sym)}",
            params={"range": rng, "interval": "1d"})
    res = r.json()["chart"]["result"][0]
    ts = res.get("timestamp") or []
    off = res["meta"].get("gmtoffset", 0) or 0
    close = res["indicators"]["quote"][0]["close"]
    idx = pd.to_datetime(np.array(ts, dtype="int64") + off, unit="s").normalize()
    s = pd.Series(close, index=idx, dtype=float).dropna()
    return s[~s.index.duplicated(keep="last")].rename(sym)


def yahoo_ohlc(sym, rng="15y"):
    r = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{requests.utils.quote(sym)}",
            params={"range": rng, "interval": "1d"})
    res = r.json()["chart"]["result"][0]
    off = res["meta"].get("gmtoffset", 0) or 0
    q = res["indicators"]["quote"][0]
    idx = pd.to_datetime(np.array(res.get("timestamp") or [], dtype="int64") + off, unit="s").normalize()
    df = pd.DataFrame({k: q[k] for k in ("open", "high", "low", "close")}, index=idx, dtype=float).dropna()
    return df[~df.index.duplicated(keep="last")]


def cftc(dataset, code, cols):
    p = {
        "cftc_contract_market_code": code,
        "$where": f"report_date_as_yyyy_mm_dd >= '{FETCH_START}'",
        "$order": "report_date_as_yyyy_mm_dd",
        "$limit": 5000,
        "$select": ",".join(["report_date_as_yyyy_mm_dd"] + cols),
    }
    df = pd.DataFrame(get(f"https://publicreporting.cftc.gov/resource/{dataset}.json", params=p).json())
    df.index = pd.to_datetime(df.pop("report_date_as_yyyy_mm_dd")) + pd.Timedelta(days=3)  # Tue as-of, Fri release
    return df.astype(float)


def boe(codes):
    p = {"csv.x": "yes", "Datefrom": "01/Jan/2013", "Dateto": "now", "SeriesCodes": ",".join(codes),
         "CSVF": "TN", "UsingCodes": "Y"}
    df = pd.read_csv(io.StringIO(get("https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp",
                                     params=p).text))
    df.index = pd.to_datetime(df.pop("DATE"), format="%d %b %Y")
    return df.apply(pd.to_numeric, errors="coerce").sort_index()


def bbk(mat):
    url = f"https://api.statistiken.bundesbank.de/rest/data/BBSIS/D.I.ZAR.ZI.EUR.S1311.B.A604.{mat}.R.A.A._Z._Z.A"
    txt = get(url, params={"format": "csv", "startPeriod": FETCH_START}).content.decode("utf-8-sig")
    data = {}
    for line in txt.splitlines():
        parts = line.split(";")
        if len(parts) >= 2 and len(parts[0]) == 10 and parts[0][4] == "-":
            try:
                data[pd.Timestamp(parts[0])] = float(parts[1].replace(",", "."))
            except ValueError:
                pass
    return pd.Series(data, dtype=float).sort_index()


def jgb():
    base = "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/"
    frames = []
    for u in (base + "historical/jgbcme_all.csv", base + "jgbcme.csv"):
        txt = get(u).content.decode("latin-1")
        df = pd.read_csv(io.StringIO(txt), skiprows=1, na_values=["-", ""])
        df = df.rename(columns={df.columns[0]: "Date"}).dropna(subset=["Date"])
        df.index = pd.to_datetime(df.pop("Date"), format="%Y/%m/%d", errors="coerce")
        frames.append(df[df.index.notna()].apply(pd.to_numeric, errors="coerce"))
    out = pd.concat(frames).sort_index()
    out = out[~out.index.duplicated(keep="last")]
    return out[out.index >= FETCH_START]


MONTH_CODES = "FGHJKMNQUVXZ"
# S&P 500 sector SPDR ETFs: name, colour, approximate index weight (%) on WEIGHT_ANCHOR. Free data has no daily
# index weights, so weights are drifted from this snapshot by each sector's relative price move.
SECTORS = {
    "XLK": ("Info Tech", "#5B9DFF", 32.0), "XLF": ("Financials", "#3DDC84", 13.5),
    "XLY": ("Consumer Disc", "#FF9F4A", 10.5), "XLC": ("Comm Services", "#B79CFF", 9.5),
    "XLV": ("Health Care", "#5FD3E8", 9.5), "XLI": ("Industrials", "#F2CF5B", 8.5),
    "XLP": ("Consumer Staples", "#FF7EB6", 5.5), "XLE": ("Energy", "#FF5A5F", 3.0),
    "XLU": ("Utilities", "#3FD0B5", 2.5), "XLRE": ("Real Estate", "#C98A4B", 2.0),
    "XLB": ("Materials", "#9aa4b2", 2.0),
}
WEIGHT_ANCHOR = "2025-06-30"


def fetch_all():
    jobs = {}
    jobs["tsy:nom"] = (treasury, ("daily_treasury_yield_curve",))
    jobs["tsy:real"] = (treasury, ("daily_treasury_real_yield_curve",))
    jobs["nyfed:effr"] = (nyfed, ("unsecured/effr",))
    jobs["nyfed:sofr"] = (nyfed, ("secured/sofr",))
    jobs["fred:IORB"] = (fred, ("IORB",))
    for y in ["^MOVE", "^GVZ", "^GSPC", "^VIX", "GC=F", "DX-Y.NYB", "CL=F", "HG=F",
              "EURUSD=X", "JPY=X", "GBPUSD=X", "AUDUSD=X", "ES=F", "ZN=F", "UB=F"] + list(SECTORS):
        jobs["yf:" + y] = (yahoo, (y,))
    jobs["ohlc:UB=F"] = (yahoo_ohlc, ("UB=F",))
    for y in sorted(set(PINE_EXTRA_YF) | set(FACTOR_EXTRA_YF)):
        jobs["yf:" + y] = (yahoo, (y,))
    for f in CF_FRED_LONG:
        jobs["fred:" + f] = (fred, (f, "1988-01-01"))
    for f in CF_FRED:
        jobs["fred:" + f] = (fred, (f,))
    today = dt.date.today()
    for k in range(16):
        y, m = today.year + (today.month - 1 + k) // 12, (today.month - 1 + k) % 12 + 1
        t = f"ZQ{MONTH_CODES[m - 1]}{y % 100:02d}.CBT"
        jobs[f"zq:{y}-{m:02d}"] = (yahoo, (t, "6mo"))
    tff = ["open_interest_all", "lev_money_positions_long", "lev_money_positions_short",
           "asset_mgr_positions_long", "asset_mgr_positions_short"]
    jobs["cftc:ust10"] = (cftc, ("gpe5-46if", "043602", tff))
    jobs["cftc:gold"] = (cftc, ("72hh-3qpy", "088691",
                                ["open_interest_all", "m_money_positions_long_all", "m_money_positions_short_all"]))
    jobs["boe"] = (boe, (["IUDSNZC", "IUDMNZC", "IUDSIZC", "IUDMIZC"],))
    jobs["bbk:5"] = (bbk, ("R05XX",))
    jobs["bbk:10"] = (bbk, ("R10XX",))
    jobs["jgb"] = (jgb, ())
    jobs["bbk:2"] = (bbk, ("R02XX",))
    jobs["boc"] = (RC.boc, ())
    for f in RC.FRED_LONG:
        jobs["fred:" + f] = (fred, (f, "1999-01-01"))
    for y in RC.YAHOO:
        jobs["yf:" + y] = (yahoo, (y,))

    raw, errors = {}, {}

    def run(item):
        key, (fn, args) = item
        try:
            return key, fn(*args), None
        except Exception as e:  # noqa: BLE001
            return key, None, f"{type(e).__name__}: {e}"

    def collect(job_items):
        with ThreadPoolExecutor(max_workers=10) as ex:
            for key, val, err in ex.map(run, job_items):
                if err:
                    errors[key] = err
                    if not key.startswith("zq:"):
                        print(f"  ! {key}: {err}", file=sys.stderr)
                else:
                    raw[key] = val

    collect(list(jobs.items()))

    # unpack primary sources into FRED-style keys the models use
    for k in ("tsy:nom", "tsy:real"):
        for sid, ser_ in raw.pop(k, {}).items():
            raw["fred:" + sid] = ser_
    if "nyfed:effr" in raw:
        e = raw.pop("nyfed:effr")
        raw["fred:EFFR"] = pd.to_numeric(e["percentRate"], errors="coerce").dropna().rename("EFFR")
        raw["fred:DFEDTARL"] = pd.to_numeric(e["targetRateFrom"], errors="coerce").dropna().rename("DFEDTARL")
        ny_u = pd.to_numeric(e["targetRateTo"], errors="coerce").dropna().rename("DFEDTARU")
        if "fred:DFEDTARU" in raw:   # long FRED history, topped up with the NY Fed's latest days
            f_u = raw["fred:DFEDTARU"]
            ny_u = pd.concat([f_u, ny_u[ny_u.index > f_u.index[-1]]])
        raw["fred:DFEDTARU"] = ny_u
    if "nyfed:sofr" in raw:
        raw["fred:SOFR"] = pd.to_numeric(raw.pop("nyfed:sofr")["percentRate"], errors="coerce").dropna().rename("SOFR")

    # fall back to FRED for anything the primary sources did not deliver
    wanted = list(TSY_NOM.values()) + list(TSY_REAL.values()) + ["EFFR", "SOFR", "DFEDTARL"]
    missing = [f for f in wanted if "fred:" + f not in raw]
    if missing:
        print(f"  falling back to FRED for {missing}", file=sys.stderr)
        collect([("fred:" + f, (fred, (f,))) for f in missing])
    for k in [k for k in errors if k.startswith(("tsy:", "nyfed:"))]:
        errors.pop(k)  # covered by fallback (or reported via fred:* if that failed too)
    return raw, errors


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------
EPOCH = pd.Timestamp("1970-01-01")


def ser(s, nd=3, start=OUT_START):
    """Series -> [[day_number, value], ...] (day_number = days since 1970-01-01)."""
    s = pd.to_numeric(s, errors="coerce").astype(float).replace([np.inf, -np.inf], np.nan).dropna()
    s = s[s.index >= start]
    days = ((s.index - EPOCH).days).astype(int)
    return [[int(d), round(float(v), nd)] for d, v in zip(days, s.values)]


def cat(s, start=OUT_START):
    """Categorical series -> [[day, int]]."""
    s = s.dropna()
    s = s[s.index >= start]
    days = ((s.index - EPOCH).days).astype(int)
    return [[int(d), int(v)] for d, v in zip(days, s.values)]


def norm_impulse(s, fast=5, slow=20, win=252):
    d = s.ewm(span=fast).mean() - s.ewm(span=slow).mean()
    return d / d.rolling(win, min_periods=60).std()


def zscore(s, win=252, minp=60):
    return (s - s.rolling(win, min_periods=minp).mean()) / s.rolling(win, min_periods=minp).std()


def strength(sig, win=252):
    return sig.abs().rolling(win, min_periods=60).rank(pct=True) * 100


def run_length(codes):
    codes = codes.dropna()
    if codes.empty:
        return 0
    last = codes.iloc[-1]
    n = 0
    for v in codes.values[::-1]:
        if v != last:
            break
        n += 1
    return n


def last_date(s):
    return s.dropna().index[-1].strftime("%Y-%m-%d")


def bday_align(*series):
    df = pd.concat(series, axis=1)
    df = df[df.index.dayofweek < 5]
    # never forward-fill past the last real observation of the slowest series
    end = min(s.dropna().index[-1] for s in series)
    return df.ffill(limit=3).loc[:end]


def chg_at(s, days_back):
    """Value change from the last observation on/before (last date - days_back)."""
    s = s.dropna()
    ref = s[s.index <= s.index[-1] - pd.Timedelta(days=days_back)]
    return None if ref.empty else float(s.iloc[-1] - ref.iloc[-1])


# Palette (kept in sync with public/style.css)
C = dict(blue="#5B9DFF", orange="#FF9F4A", green="#3DDC84", red="#FF5A5F", purple="#B79CFF",
         cyan="#5FD3E8", yellow="#F2CF5B", gray="#9aa4b2", white="#e6edf3", pink="#FF7EB6", teal="#3FD0B5")

# ----------------------------------------------------------------------------
# Regime engine (used for US 10Y and gold)
# ----------------------------------------------------------------------------
def regime_engine(level, implied, positioning, *, is_yield):
    """Three-angle regime model.

    volatility  : impulse of implied vol (fast vs slow EMA, normalised)  -> expanding / contracting
    positioning : impulse of the implied-minus-realized vol premium       -> rising / falling hedging demand
    direction   : 10d move scaled by 60d realized vol (a t-stat)         -> up / down
    positioning (cyan) : CFTC net positioning z-score, weekly
    """
    df = bday_align(level.rename("lvl"), implied.rename("iv"))
    lvl = df["lvl"].dropna()
    chg = lvl.diff() * 100 if is_yield else np.log(lvl).diff() * 100
    rv = chg.rolling(20).std() * math.sqrt(252)
    iv = df["iv"].reindex(lvl.index)
    vol_sig = norm_impulse(iv)
    prem = iv - rv
    pos_sig = norm_impulse(prem)
    dir_sig = chg.rolling(10).sum() / (chg.rolling(60).std() * math.sqrt(10))
    pos_idx = positioning.reindex(lvl.index, method="ffill") if positioning is not None else None
    return dict(level=lvl, chg=chg, rv=rv, iv=iv, prem=prem, vol=vol_sig, pos=pos_sig, dir=dir_sig, cftc=pos_idx)


def regime_blocks(prefix, name, m, *, up_label, down_label, up_color, down_color, level_fmt, sources, cftc_label,
                  iv_label):
    vol_state = (m["vol"] > 0).astype(float).where(m["vol"].notna())
    pos_state = (m["pos"] > 0).astype(float).where(m["pos"].notna())
    dir_state = (m["dir"] > 0).astype(float).where(m["dir"].notna())

    def dial(title, sig, on, off, on_c, off_c):
        v = sig.dropna()
        st = strength(sig).dropna()
        is_on = v.iloc[-1] > 0
        return dict(title=title, state=on if is_on else off, color=on_c if is_on else off_c,
                    strength=round(float(st.iloc[-1])), value=round(float(v.iloc[-1]), 2),
                    days=run_length((sig > 0).where(sig.notna())))

    dials = dict(type="dials", id=f"{prefix}-dials", items=[
        dial("Volatility", m["vol"], "Expanding", "Contracting", C["yellow"], C["blue"]),
        dial("Positioning pressure", m["pos"], "Rising", "Falling", C["purple"], C["orange"]),
        dial("Direction", m["dir"], up_label, down_label, up_color, down_color),
    ], level=dict(name=name, value=round(float(m["level"].iloc[-1]), 3), fmt=level_fmt,
                  asof=last_date(m["level"])),
        note="Strength = percentile of today's signal size within the past year. The biggest moves tend to come "
             "when all three regimes point the same way.")

    panes = [
        dict(height=170, series=[
            dict(type="band", data=cat(dir_state), colors=[down_color, up_color], labels=[down_label, up_label]),
            dict(type="line", name=name, color=C["white"], data=ser(m["level"], 3), fmt=level_fmt)]),
        dict(height=120, title="Volatility impulse", series=[
            dict(type="band", data=cat(vol_state), colors=[C["blue"], C["yellow"]], labels=["Contracting", "Expanding"]),
            dict(type="line", name=f"{iv_label} impulse", color=C["white"], data=ser(m["vol"], 2), zero=True)]),
        dict(height=120, title="Positioning pressure", series=[
            dict(type="band", data=cat(pos_state), colors=[C["orange"], C["purple"]], labels=["Falling", "Rising"]),
            dict(type="line", name="Hedging-premium impulse", color=C["white"], data=ser(m["pos"], 2), zero=True)]
             + ([dict(type="line", name=cftc_label, color=C["cyan"], data=ser(m["cftc"], 2), scale="left")]
                if m["cftc"] is not None else [])),
        dict(height=120, title="Direction", series=[
            dict(type="band", data=cat(dir_state), colors=[down_color, up_color], labels=[down_label, up_label]),
            dict(type="line", name="10d move ÷ vol", color=C["white"], data=ser(m["dir"], 2), zero=True)]),
    ]
    chart = dict(type="chart", id=f"{prefix}-chart", title=f"{name} · three-angle regime", window=183, wide=True,
                 panes=panes, source=sources,
                 info=(f"Top: {name} with the direction regime shaded. Volatility: is {iv_label} (options-implied vol) "
                       "accelerating (yellow) or fading (blue) — a fast-vs-slow average gap, scaled by its own 1y "
                       "history. Positioning pressure: the premium of implied over realized vol; when it is rising "
                       "(purple), traders are paying up for protection, when falling (orange), complacency. "
                       f"Cyan: {cftc_label}, from the weekly CFTC report — it often turns before the other two. "
                       "Direction: the 10-day move divided by recent volatility, so 2 means a two-sigma trend."))
    return dials, chart


# ----------------------------------------------------------------------------
# Section builders
# ----------------------------------------------------------------------------
def sec_rates_regime(R):
    y10 = R["fred:DGS10"]
    cf = R["cftc:ust10"]
    lev_net = (cf.lev_money_positions_long - cf.lev_money_positions_short) / cf.open_interest_all * 100
    m = regime_engine(y10, R["yf:^MOVE"], zscore(lev_net, 156, 52), is_yield=True)
    dials, chart = regime_blocks(
        "r10", "US 10Y yield", m, up_label="Yields up", down_label="Yields down", up_color=C["red"],
        down_color=C["green"], level_fmt="%", iv_label="MOVE",
        cftc_label="Leveraged funds net 10Y futures (z)",
        sources="FRED (DGS10) · Yahoo Finance (^MOVE) · CFTC Traders in Financial Futures")
    return dict(id="rates-regime", num="01", title="US 10Y · interest-rate regime",
                intro="Volatility, positioning pressure and direction around the 10-year: the three angles for "
                      "managing rate risk.", blocks=[dials, chart]), m


def load_fomc():
    cfg = json.loads((CONFIG / "fomc.json").read_text())
    return [pd.Timestamp(d) for d in cfg["meetings"]]


def sec_policy(R):
    effr = R["fred:EFFR"]
    lower, upper = R["fred:DFEDTARL"].iloc[-1], R["fred:DFEDTARU"].iloc[-1]
    today = pd.Timestamp(dt.date.today())
    strip_hist = {}
    for k, v in R.items():
        if k.startswith("zq:") and len(v):
            y, mth = map(int, k[3:].split("-"))
            strip_hist[(y, mth)] = 100 - v
    keys = sorted(strip_hist)
    if not keys:
        raise RuntimeError("no fed funds futures")

    def strip_at(days_back):
        out = {}
        for k in keys:
            s = strip_hist[k]
            ref = s[s.index <= s.index[-1] - pd.Timedelta(days=days_back)] if days_back else s
            out[k] = None if ref.empty else round(float(ref.iloc[-1]), 4)
        return out

    now = strip_at(0)
    windows = {"1d": 1, "1w": 7, "1m": 30, "3m": 91}
    strip_block = dict(
        type="strip", id="ff-strip", title="Implied policy path — now vs before",
        categories=[dt.date(y, m, 1).strftime("%b'%y") for y, m in keys],
        now=[now[k] for k in keys], before={w: [v for v in strip_at(d).values()] for w, d in windows.items()},
        default="1w", unit="%",
        source="Yahoo Finance — CME 30-day fed funds futures (ZQ); implied rate = 100 − price",
        info="Average effective fed funds rate priced for each contract month. Solid bar = today, pale bar = the "
             "chosen look-back. The bp label is the repricing: red = hawkish (higher), green = dovish (lower).")

    # FedWatch-style probabilities (CME published method, on last trades)
    meetings = [m for m in load_fomc() if m > today]
    meeting_months = {(m.year, m.month) for m in load_fomc()}
    start = float(effr.iloc[-1])
    dist = {0: 1.0}
    rows = []
    for mt in meetings:
        key = (mt.year, mt.month)
        avg = now.get(key)
        if avg is None:
            break
        n = calendar.monthrange(mt.year, mt.month)[1]
        d = mt.day
        nxt = (mt.year + mt.month // 12, mt.month % 12 + 1)
        if nxt not in meeting_months and now.get(nxt) is not None:
            end = now[nxt]
        else:
            end = (avg * n - start * (d - 1)) / (n - d + 1)
        steps = (end - start) / 0.25
        k = math.floor(steps)
        p = steps - k
        new = {}
        for s_, pr in dist.items():
            new[s_ + k] = new.get(s_ + k, 0) + pr * (1 - p)
            new[s_ + k + 1] = new.get(s_ + k + 1, 0) + pr * p
        dist = {s_: v for s_, v in new.items() if v > 1e-6}
        tick = f"ZQ{MONTH_CODES[mt.month - 1]}{mt.year % 100:02d}"
        rows.append(dict(meeting=mt.strftime("%b %d, %Y"), contract=tick, price=round(100 - avg, 4),
                         rate_after=round(end, 3), dist={str(s_): round(v * 100, 1) for s_, v in dist.items()}))
        start = end
    allsteps = sorted({int(s_) for r in rows for s_, v in r["dist"].items() if v >= 0.1} | {0})
    buckets = [dict(step=s_, label=f"{round((lower + 0.25 * s_) * 100)}–{round((lower + 0.25 * (s_ + 1)) * 100)}",
                    now=s_ == 0) for s_ in allsteps]
    fw = dict(type="fedwatch", id="fedwatch", title="What fed funds futures price for each meeting",
              buckets=buckets, rows=rows,
              note=f"Current target {lower:.2f}–{upper:.2f}%, EFFR {float(effr.iloc[-1]):.2f}%. CME FedWatch's "
                   "published method, run on Yahoo's last-trade ZQ prices rather than CME live mids, so expect "
                   "differences of a few points, mostly at the first meeting. Meeting dates: config/fomc.json.",
              source="Yahoo Finance (ZQ) · FRED (EFFR, target range)",
              info="Each meeting's move is read from the futures as a mix of the two nearest 25bp outcomes, then "
                   "chained meeting to meeting into a full probability distribution of the target range.")

    corridor = dict(type="chart", id="corridor", title="Policy corridor", window=365, source="New York Fed (EFFR, SOFR, target range) · FRED (IORB)",
                    info="Where overnight money trades inside the Fed's administered rates. SOFR pressing above IORB "
                         "is the classic sign reserves are getting scarce.",
                    panes=[dict(height=260, series=([
                        dict(type="line", name="IORB", color=C["purple"], data=ser(R["fred:IORB"], 2), step=True)]
                        if "fred:IORB" in R else []) + [
                        dict(type="line", name="Target upper", color=C["gray"], data=ser(R["fred:DFEDTARU"], 2),
                             step=True, dash=True),
                        dict(type="line", name="Target lower", color=C["gray"], data=ser(R["fred:DFEDTARL"], 2),
                             step=True, dash=True),
                        dict(type="line", name="SOFR", color=C["orange"], data=ser(R["fred:SOFR"], 2)),
                        dict(type="line", name="EFFR", color=C["blue"], data=ser(effr, 2))])])
    return dict(id="policy", num="02", title="Policy & short rates",
                intro="The priced meeting path and its probability distribution.", blocks=[fw, strip_block, corridor])


TENORS_REAL = [5, 7, 10, 20, 30]


def sec_decomp(R):
    nom = {t: R[f"fred:DGS{t}"] for t in TENORS_REAL}
    real = {t: R[f"fred:DFII{t}"] for t in TENORS_REAL}
    df = bday_align(*[nom[t].rename(f"n{t}") for t in TENORS_REAL], *[real[t].rename(f"r{t}") for t in TENORS_REAL])
    df = df.dropna()
    for t in TENORS_REAL:
        df[f"b{t}"] = df[f"n{t}"] - df[f"r{t}"]
    last = df.index[-1]

    def at(days):
        sub = df[df.index <= last - pd.Timedelta(days=days)]
        return sub.iloc[-1] if len(sub) else df.iloc[0]

    cats = [f"{t}Y" for t in TENORS_REAL]
    m1 = at(30)
    complex_block = dict(
        type="xlines", id="curve-complex", title="Curve complex — nominal, real and breakeven", unit="%",
        categories=cats, asof=last.strftime("%Y-%m-%d"),
        lines=[dict(name="Nominal", color=C["white"], values=[round(df[f"n{t}"].iloc[-1], 3) for t in TENORS_REAL]),
               dict(name="Real (TIPS)", color=C["blue"], values=[round(df[f"r{t}"].iloc[-1], 3) for t in TENORS_REAL]),
               dict(name="Breakeven", color=C["orange"], values=[round(df[f"b{t}"].iloc[-1], 3) for t in TENORS_REAL]),
               dict(name="Nominal 1m ago", color=C["white"], dash=True, values=[round(m1[f"n{t}"], 3) for t in TENORS_REAL]),
               dict(name="Real 1m ago", color=C["blue"], dash=True, values=[round(m1[f"r{t}"], 3) for t in TENORS_REAL]),
               dict(name="Breakeven 1m ago", color=C["orange"], dash=True, values=[round(m1[f"b{t}"], 3) for t in TENORS_REAL])],
        source="FRED (DGS, DFII) · breakeven = nominal − TIPS real",
        info="Nominal yield = real yield + breakeven inflation, at each tenor. Solid = latest, dashed = one month ago. "
             "Free-data build: breakevens from TIPS replace inflation swaps; the two usually differ by a few tens of bp "
             "(the swap–breakeven basis) but move together.")

    windows = {"1d": 1, "1w": 7, "1m": 30, "3m": 91, "1y": 365}
    decomp = dict(
        type="decomp", id="curve-decomp", title="Curve decomposition — what moved each tenor", unit="bp",
        categories=cats, default="1m",
        windows={w: dict(real=[round((df[f"r{t}"].iloc[-1] - at(d)[f"r{t}"]) * 100, 1) for t in TENORS_REAL],
                         be=[round((df[f"b{t}"].iloc[-1] - at(d)[f"b{t}"]) * 100, 1) for t in TENORS_REAL],
                         nom=[round((df[f"n{t}"].iloc[-1] - at(d)[f"n{t}"]) * 100, 1) for t in TENORS_REAL])
                 for w, d in windows.items()},
        source="FRED · exact identity Δnominal = Δreal + Δbreakeven",
        info="Each tenor's yield change over the window, split into the real-yield leg (growth / term premium / "
             "policy) and the breakeven leg (inflation compensation). A real-led selloff tightens financial "
             "conditions; a breakeven-led one is an inflation scare.")

    def attr_chart(t):
        n = (df[f"n{t}"].diff(20) * 100)
        r = (df[f"r{t}"].diff(20) * 100)
        b = (df[f"b{t}"].diff(20) * 100)
        share = (r.abs() / (r.abs() + b.abs())) * 100
        return dict(type="chart", id=f"attr{t}", title=f"US {t}Y · rolling 20-day attribution", window=365,
                    source="FRED · exact identity, not a model fit",
                    info=f"Rolling 20-day change in the {t}Y nominal yield (white line) stacked into its real (blue) "
                         "and breakeven (orange) legs. The lower pane is the share of the move explained by real "
                         "yields.",
                    panes=[dict(height=220, series=[
                        dict(type="stack", components=[
                            dict(name="Δ real", color=C["blue"], data=ser(r, 1)),
                            dict(name="Δ breakeven", color=C["orange"], data=ser(b, 1))]),
                        dict(type="line", name="Δ nominal (20d, bp)", color=C["white"], data=ser(n, 1), zero=True)]),
                        dict(height=90, series=[dict(type="line", name="Real share of move %", color=C["blue"],
                                                     data=ser(share, 0))])])

    made_of = dict(type="chart", id="made-of-10", title="What the 10Y is made of", window=730, wide=True,
                   source="FRED (DGS10, DFII10)",
                   info="The 10-year nominal yield and its two parts: the TIPS real yield and the breakeven "
                        "inflation rate.",
                   panes=[dict(height=260, series=[
                       dict(type="line", name="Nominal 10Y", color=C["white"], data=ser(df["n10"])),
                       dict(type="line", name="Real 10Y", color=C["blue"], data=ser(df["r10"])),
                       dict(type="line", name="Breakeven 10Y", color=C["orange"], data=ser(df["b10"]))])])
    return dict(id="decomp", num="03", title="Rate decomposition",
                intro="Every yield split into real and inflation legs — which one is driving tells you what kind of "
                      "move it is.", blocks=[complex_block, decomp] + rate_decomp_blocks(df, 10) + rate_decomp_blocks(df, 5))


CURVE_REG = ["Bull steepener", "Bull flattener", "Bear steepener", "Bear flattener", "Twist steepener",
             "Twist flattener"]
CURVE_COL = ["#3DDC84", "#9BE8B8", "#FF5A5F", "#FFA3A6", "#B79CFF", "#F2CF5B"]
TRIGGER = {
    0: "Stays while front-end yields fall faster than the long end (cuts being priced). Flips to bull flattener "
       "if the long end starts to rally harder (growth scare / duration bid).",
    1: "Stays while long yields fall faster (duration bid, growth fears). Flips to bull steepener once the front "
       "end leads lower, usually when cuts become imminent.",
    2: "Stays while long yields rise faster (term premium, supply, inflation risk). Flips to bear flattener if the "
       "front end takes over (hawkish repricing).",
    3: "Stays while front-end yields rise faster (hikes being priced). Flips to bear steepener if term premium "
       "takes over at the long end.",
    4: "Front end falling while the long end rises — easing priced with term premium building. Usually resolves "
       "into a bull or bear steepener.",
    5: "Front end rising while the long end falls — policy tightening into a growth scare. Usually resolves into "
       "a bear or bull flattener.",
}


def classify_curve(short, long, w=10):
    ds = short.diff(w) * 100
    dl = long.diff(w) * 100
    code = pd.Series(np.nan, index=short.index)
    steep = (dl - ds) > 0
    both_dn = (ds <= 0) & (dl <= 0)
    both_up = (ds >= 0) & (dl >= 0)
    code[both_dn & steep] = 0
    code[both_dn & ~steep] = 1
    code[both_up & steep] = 2
    code[both_up & ~steep] = 3
    code[(ds < 0) & (dl > 0)] = 4
    code[(ds > 0) & (dl < 0)] = 5
    return code.where(ds.notna() & dl.notna())


def sec_curve(R):
    n = {t: R[f"fred:DGS{t}"] for t in [2, 5, 10, 30]}
    r = {t: R[f"fred:DFII{t}"] for t in [5, 10, 30]}
    df = bday_align(*[n[t].rename(f"n{t}") for t in n], *[r[t].rename(f"r{t}") for t in r]).dropna()
    for t in [5, 10, 30]:
        df[f"b{t}"] = df[f"n{t}"] - df[f"r{t}"]
    curves = [("Nominal", "n", [(2, 5), (2, 10), (5, 10), (5, 30), (10, 30)]),
              ("Real", "r", [(5, 10), (5, 30), (10, 30)]),
              ("Breakeven", "b", [(5, 10), (5, 30), (10, 30)])]
    pairs = ["2s5s", "2s10s", "5s10s", "5s30s", "10s30s"]
    matrix_rows = []
    codes_store = {}
    for name, p, prs in curves:
        cells = {}
        for a, b in prs:
            code = classify_curve(df[f"{p}{a}"], df[f"{p}{b}"])
            codes_store[(p, a, b)] = code
            c = int(code.dropna().iloc[-1])
            spread = (df[f"{p}{b}"] - df[f"{p}{a}"]).iloc[-1] * 100
            cells[f"{a}s{b}s"] = dict(regime=CURVE_REG[c], color=CURVE_COL[c], days=run_length(code),
                                      spread=round(float(spread), 1))
        matrix_rows.append(dict(name=name, cells=cells))
    matrix = dict(type="matrix", id="curve-matrix", title="Regime matrix — every pair, every curve", cols=pairs,
                  rows=matrix_rows, legend=[dict(name=n_, color=c_) for n_, c_ in zip(CURVE_REG, CURVE_COL)],
                  source="FRED · 10-business-day changes of each leg",
                  info="Each cell classifies the last 10 business days of that spread: bull = yields falling, bear = "
                       "rising; steepener/flattener = which leg moved more; twist = legs moving in opposite "
                       "directions. Figures: spread level in bp and days in the current regime. Cells that break "
                       "from their row are where the curve disagrees with itself.")

    def ribbon(name, p, a, b):
        code = codes_store[(p, a, b)]
        spread = (df[f"{p}{b}"] - df[f"{p}{a}"]) * 100
        return dict(height=150, title=f"{name} {a}s{b}s", series=[
            dict(type="band", data=cat(code), colors=CURVE_COL, labels=CURVE_REG),
            dict(type="line", name=f"{name} {a}s{b}s (bp)", color=C["white"], data=ser(spread, 1))])

    ribbons = dict(type="chart", id="curve-ribbons", title="Regime history — nominal 2s10s, real & breakeven 5s30s",
                   window=183, wide=True, source="FRED",
                   info="Spread level with its rolling regime shaded underneath. Drag to scroll back through "
                        "history; scroll to zoom.",
                   panes=[ribbon("Nominal", "n", 2, 10), ribbon("Real", "r", 5, 30), ribbon("Breakeven", "b", 5, 30)])

    # Transitions: from today's nominal 2s10s regime, what was the regime 20 business days later?
    code = codes_store[("n", 2, 10)].dropna().astype(int)
    fwd = code.shift(-20)
    spread = (df["n10"] - df["n2"]) * 100
    fwd_spread = (spread.shift(-20) - spread).reindex(code.index)
    cur = int(code.iloc[-1])
    mask = (code == cur) & fwd.notna()
    probs = [round(float((fwd[mask] == k).mean() * 100), 1) for k in range(6)]
    runs = []
    cnt = 1
    vals = code.values
    for i in range(1, len(vals)):
        if vals[i] == vals[i - 1]:
            cnt += 1
        else:
            if vals[i - 1] == cur:
                runs.append(cnt)
            cnt = 1
    trans = dict(type="transitions", id="curve-trans", title="Nominal 2s10s — what has followed this regime",
                 current=CURVE_REG[cur], color=CURVE_COL[cur], days=run_length(code),
                 median_run=int(np.median(runs)) if runs else None,
                 samples=int(mask.sum()),
                 avg_fwd=round(float(fwd_spread[mask].mean()), 1),
                 probs=[dict(name=CURVE_REG[k], color=CURVE_COL[k], p=probs[k]) for k in range(6)],
                 trigger=TRIGGER[cur],
                 source="FRED · empirical, all days since 2013 in the same regime",
                 info="Of all past days in today's 2s10s regime, how often each regime was in place 20 business "
                      "days later, and the average 20-day change in the spread. History, not a forecast.")
    return dict(id="curve", num="04", title="Curve regimes",
                intro="Bull/bear, steepener/flattener — across every spread on the nominal, real and breakeven "
                      "curves, and what has historically followed.", blocks=[matrix, trans, ribbons]), codes_store


XREG = []
for i in range(8):
    s, y, d = (i >> 2) & 1, (i >> 1) & 1, i & 1
    XREG.append(f"Stocks {'▲' if s else '▼'} · Yields {'▲' if y else '▼'} · Dollar {'▲' if d else '▼'}")
XCOL = ["#FF5A5F", "#FF9F4A", "#B79CFF", "#FF7EB6", "#3DDC84", "#3FD0B5", "#5B9DFF", "#F2CF5B"]


def sec_cross(R, y10):
    spx, dxy, gold, oil = R["yf:^GSPC"], R["yf:DX-Y.NYB"], R["yf:GC=F"], R["yf:CL=F"]
    df = bday_align(spx.rename("spx"), y10.rename("y10"), dxy.rename("dxy"), gold.rename("gold"),
                    oil.rename("oil")).dropna()
    rets = pd.DataFrame({"S&P 500": np.log(df.spx).diff(), "UST 10Y": df.y10.diff(),
                         "Dollar (DXY)": np.log(df.dxy).diff(), "Gold": np.log(df.gold).diff(),
                         "Oil": np.log(df.oil).diff()}).dropna()

    def mom(x):
        return x.rolling(20).sum() / (x.rolling(60).std() * math.sqrt(20))

    ms, my, md = mom(rets["S&P 500"]), mom(rets["UST 10Y"]), mom(rets["Dollar (DXY)"])
    code = ((ms > 0).astype(int) * 4 + (my > 0).astype(int) * 2 + (md > 0).astype(int)).where(
        ms.notna() & my.notna() & md.notna())
    cur = int(code.dropna().iloc[-1])
    timeline = dict(type="chart", id="xasset-timeline", title="Cross-asset regime timeline", window=365, wide=True,
                    source="Yahoo Finance (^GSPC, DX-Y.NYB) · FRED (DGS10)",
                    current=dict(name=XREG[cur], color=XCOL[cur], days=run_length(code)),
                    info="Every day sorted into one of 8 regimes by the sign of the vol-scaled 20-day trend in the "
                         "S&P 500, the 10Y yield and the dollar. Stocks up with yields down and dollar down is the "
                         "classic easy-liquidity mix; stocks down, yields down, dollar up is risk-off.",
                    panes=[dict(height=90, series=[dict(type="band", data=cat(code), colors=XCOL, labels=XREG)]),
                           dict(height=200, series=[
                               dict(type="line", name="S&P 500 trend", color=C["green"], data=ser(ms, 2), zero=True),
                               dict(type="line", name="10Y yield trend", color=C["red"], data=ser(my, 2)),
                               dict(type="line", name="Dollar trend", color=C["blue"], data=ser(md, 2))])])

    win = 60
    cols = list(rets.columns)
    vals = rets.values
    link = np.full(len(rets), np.nan)
    for i in range(win, len(rets) + 1):
        c = np.corrcoef(vals[i - win:i].T)
        if np.isfinite(c).all():
            link[i - 1] = np.linalg.eigvalsh(c)[-1] / len(cols) * 100
    link = pd.Series(link, index=rets.index)
    pair_specs = [("S&P 500", "UST 10Y", "Stocks vs yields", C["green"]),
                  ("S&P 500", "Dollar (DXY)", "Stocks vs dollar", C["blue"]),
                  ("UST 10Y", "Dollar (DXY)", "Yields vs dollar", C["red"]),
                  ("Gold", "Dollar (DXY)", "Gold vs dollar", C["yellow"]),
                  ("Oil", "UST 10Y", "Oil vs yields", C["orange"])]
    pair_series = [dict(type="line", name=lbl, color=col, data=ser(rets[a].rolling(win).corr(rets[b]), 2))
                   for a, b, lbl, col in pair_specs]
    pair_series[0]["zero"] = True
    linkage = dict(type="chart", id="linkage", title="Market linkage & correlations", window=730, wide=True,
                   source="Yahoo Finance · FRED · 60-day rolling, daily changes",
                   current=dict(name=f"Linkage {link.dropna().iloc[-1]:.1f}% of variance", color=C["purple"]),
                   info="Top: share of the variance across stocks, 10Y yields, the dollar, gold and oil explained by "
                        "one common factor (first principal component of the 60-day correlation matrix). High = one "
                        "macro story is moving everything; low = assets trading on their own drivers. Bottom: the "
                        "pairwise correlations underneath. Stocks vs yields above zero = yields up with stocks up "
                        "(growth regime); below zero = rates are the risk.",
                   panes=[dict(height=150, series=[dict(type="area", name="Linkage % (PC1)", color=C["purple"],
                                                        data=ser(link, 1))]),
                          dict(height=220, series=pair_series)])
    cm = rets.iloc[-win:].corr()
    cm_y = rets.iloc[-win - 252:-252].corr() if len(rets) > win + 252 else cm
    heat = dict(type="heatmap", id="corr-matrix", title="Correlation matrix — last 60 days (1y ago in brackets)",
                labels=cols, values=[[round(float(cm.iloc[i, j]), 2) for j in range(len(cols))] for i in range(len(cols))],
                prev=[[round(float(cm_y.iloc[i, j]), 2) for j in range(len(cols))] for i in range(len(cols))],
                source="Yahoo Finance · FRED", info="Correlation of daily changes (yields in bp, others log returns).")
    return dict(id="cross", num="05", title="Cross-asset regimes & linkage",
                intro="Equity, rates and dollar states through time, and how tightly the macro complex is moving "
                      "together.", blocks=[timeline] + cfr_cov_blocks(R)[0]), dict(code=code, link=link, cov=cfr_cov_blocks(R)[1])


def rolling_attr(y, X, win=120, horizon=20):
    df = pd.concat([y.rename("_y"), X], axis=1).dropna()
    Y, M = df["_y"].values, df[X.columns].values
    contrib = np.full(M.shape, np.nan)
    r2 = np.full(len(df), np.nan)
    for i in range(win, len(df)):
        Xi, yi = M[i - win:i], Y[i - win:i]
        b, *_ = np.linalg.lstsq(Xi, yi, rcond=None)
        contrib[i] = M[i] * b
        fit = Xi @ b
        ss = ((yi - yi.mean()) ** 2).sum()
        r2[i] = 1 - ((yi - fit) ** 2).sum() / ss if ss > 0 else np.nan
    contrib = pd.DataFrame(contrib, index=df.index, columns=X.columns)
    resid = df["_y"] - contrib.sum(axis=1, min_count=1)
    out = {c: contrib[c].rolling(horizon).sum() for c in X.columns}
    out["Residual"] = resid.rolling(horizon).sum()
    total = df["_y"].rolling(horizon).sum()
    return out, total, pd.Series(r2, index=df.index)


def sec_gold(R):
    gold = R["yf:GC=F"]
    cf = R["cftc:gold"]
    mm = (cf.m_money_positions_long_all - cf.m_money_positions_short_all) / cf.open_interest_all * 100
    m = regime_engine(gold, R["yf:^GVZ"], zscore(mm, 156, 52), is_yield=False)
    dials, chart = regime_blocks("gold", "Gold", m, up_label="Gold up", down_label="Gold down", up_color=C["green"],
                                 down_color=C["red"], level_fmt="$", iv_label="GVZ",
                                 cftc_label="Managed money net gold (z)",
                                 sources="Yahoo Finance (GC=F, ^GVZ) · CFTC Disaggregated COT")
    df = bday_align(gold.rename("g"), R["fred:DFII10"].rename("r"), R["yf:DX-Y.NYB"].rename("d")).dropna()
    y = np.log(df.g).diff() * 100
    X = pd.DataFrame({"Real yield": df.r.diff() * 100, "Dollar": np.log(df.d).diff() * 100})
    comps, total, r2 = rolling_attr(y, X)
    attr = dict(type="chart", id="gold-attr", title="Gold · dollar, real yields and the rest", window=365, wide=True,
                source="Yahoo Finance · FRED (DFII10) · rolling 120-day regression",
                info="Top: gold against the 10Y TIPS real yield (inverted, right scale is real yield) and the dollar "
                     "index. Middle: gold's rolling 20-day return (%) split into what its 120-day sensitivity to real "
                     "yields and the dollar explains, and the residual — central-bank buying, geopolitics, "
                     "positioning. Bottom: how much of gold's daily variance the two macro drivers explain (R²).",
                panes=[dict(height=200, series=[
                    dict(type="line", name="Gold ($)", color=C["yellow"], data=ser(df.g, 1)),
                    dict(type="line", name="10Y real yield (inverted)", color=C["blue"], data=ser(df.r, 2),
                         scale="left", invert=True),
                ]), dict(height=200, series=[
                    dict(type="stack", components=[
                        dict(name="Real yield", color=C["blue"], data=ser(comps["Real yield"], 2)),
                        dict(name="Dollar", color=C["green"], data=ser(comps["Dollar"], 2)),
                        dict(name="Residual", color=C["gray"], data=ser(comps["Residual"], 2))]),
                    dict(type="line", name="Gold 20d return %", color=C["white"], data=ser(total, 2), zero=True)]),
                    dict(height=90, series=[dict(type="line", name="R² (120d)", color=C["purple"], data=ser(r2, 2))])])
    return dict(id="gold", num="07", title="Gold",
                intro="The same three regime angles run on gold, and gold's move split into dollar, real-yield and "
                      "residual drivers.", blocks=[dials, chart, attr]), m


def sec_fx(R):
    us5, us10 = R["fred:DGS5"], R["fred:DGS10"]
    boe = R["boe"]
    jg = R["jgb"]
    legs = {
        "EURUSD": dict(spot=R["yf:EURUSD=X"], f5=R["bbk:5"], f10=R["bbk:10"], sign=1, label="DE minus US",
                       src="Yahoo Finance · Bundesbank (Bund yields) · FRED"),
        "USDJPY": dict(spot=R["yf:JPY=X"], f5=jg["5Y"], f10=jg["10Y"], sign=-1, label="US minus JP",
                       src="Yahoo Finance · Japan MoF (JGB yields) · FRED"),
        "GBPUSD": dict(spot=R["yf:GBPUSD=X"], f5=boe["IUDSNZC"], f10=boe["IUDMNZC"], sign=1, label="UK minus US",
                       src="Yahoo Finance · Bank of England (gilt zero-coupon yields) · FRED"),
    }
    blocks = []
    for pair, L in legs.items():
        df = bday_align(L["spot"].rename("s"), L["f5"].rename("f5"), L["f10"].rename("f10"), us5.rename("u5"),
                        us10.rename("u10")).dropna()
        d5 = (df.f5 - df.u5) * L["sign"]
        d10 = (df.f10 - df.u10) * L["sign"]
        y = np.log(df.s).diff() * 100
        X = pd.DataFrame({"5Y differential": d5.diff() * 100, "Curve (10Y−5Y) differential": (d10 - d5).diff() * 100})
        comps, total, r2 = rolling_attr(y, X)
        corr = y.rolling(60).corr(d5.diff())
        diff_series = [dict(type="line", name=f"5Y diff ({L['label']})", color=C["orange"], data=ser(d5, 3)),
                       dict(type="line", name=f"10Y diff ({L['label']})", color=C["purple"], data=ser(d10, 3))]
        if pair == "GBPUSD":
            uk_real = boe["IUDMNZC"] - boe["IUDMIZC"]
            dd = bday_align(uk_real.rename("uk"), R["fred:DFII10"].rename("us")).dropna()
            diff_series.append(dict(type="line", name="10Y real diff (UK minus US)", color=C["cyan"],
                                    data=ser(dd.uk - dd.us, 3)))
        blocks.append(dict(
            type="chart", id=f"fx-{pair.lower()}", title=f"{pair} · rate differential model", window=365, wide=True,
            source=L["src"] + " · rolling 120-day regression",
            current=dict(name=f"60d corr with 5Y diff {corr.dropna().iloc[-1]:+.2f} · R² {r2.dropna().iloc[-1]:.2f}",
                         color=C["orange"]),
            info=f"Top: spot. Middle: 5Y and 10Y yield differentials ({L['label']}, %), signed so that a rising "
                 "differential should lift the pair. Bottom: the pair's rolling 20-day return (%) split into what "
                 "the front-end differential, the curve differential and everything else explain, using 120-day "
                 "rolling sensitivities. 5Y is used as the front tenor because it is the shortest free daily UK "
                 "gilt series, keeping all pairs comparable.",
            panes=[dict(height=170, series=[dict(type="line", name=pair, color=C["white"], data=ser(df.s, 4))]),
                   dict(height=140, series=diff_series),
                   dict(height=170, series=[
                       dict(type="stack", components=[
                           dict(name="5Y diff", color=C["orange"], data=ser(comps["5Y differential"], 2)),
                           dict(name="Curve diff", color=C["purple"], data=ser(comps["Curve (10Y−5Y) differential"], 2)),
                           dict(name="Residual", color=C["gray"], data=ser(comps["Residual"], 2))]),
                       dict(type="line", name="20d return %", color=C["white"], data=ser(total, 2), zero=True)])]))

    # AUDUSD: no free daily Australian yields -> commodity-FX model
    df = bday_align(R["yf:AUDUSD=X"].rename("s"), us5.rename("u5"), R["yf:HG=F"].rename("cu"),
                    R["yf:^GSPC"].rename("spx")).dropna()
    y = np.log(df.s).diff() * 100
    X = pd.DataFrame({"US 5Y": df.u5.diff() * 100, "Copper": np.log(df.cu).diff() * 100,
                      "S&P 500": np.log(df.spx).diff() * 100})
    comps, total, r2 = rolling_attr(y, X)
    blocks.append(dict(
        type="chart", id="fx-audusd", title="AUDUSD · commodity-FX model", window=365, wide=True,
        source="Yahoo Finance (AUDUSD=X, HG=F, ^GSPC) · FRED (DGS5) · rolling 120-day regression",
        current=dict(name=f"R² {r2.dropna().iloc[-1]:.2f}", color=C["teal"]),
        info="Australian government bond yields are not available daily for free, so AUD is modelled as the "
             "commodity / risk currency it trades as: its rolling 20-day return split into US 5Y yields, copper "
             "and equities, with 120-day rolling sensitivities.",
        panes=[dict(height=170, series=[dict(type="line", name="AUDUSD", color=C["white"], data=ser(df.s, 4)),
                                         dict(type="line", name="Copper", color=C["orange"], data=ser(df.cu, 3),
                                              scale="left")]),
               dict(height=170, series=[
                   dict(type="stack", components=[
                       dict(name="US 5Y", color=C["red"], data=ser(comps["US 5Y"], 2)),
                       dict(name="Copper", color=C["orange"], data=ser(comps["Copper"], 2)),
                       dict(name="S&P 500", color=C["green"], data=ser(comps["S&P 500"], 2)),
                       dict(name="Residual", color=C["gray"], data=ser(comps["Residual"], 2))]),
                   dict(type="line", name="20d return %", color=C["white"], data=ser(total, 2), zero=True)])]))
    br, _ = fx_breadth_blocks(R)
    fxa, fxa_t = attr_section_block(
        "fx-carry-attr", "ES · FX carry attribution (OLS/PCA)", R["yf:ES=F"],
        {"AUDJPY": R["yf:AUDJPY=X"], "MXNJPY": R["yf:MXNJPY=X"], "AUDUSD": R["yf:AUDUSD=X"],
         "DXY": R["yf:DX-Y.NYB"], "USDJPY": R["yf:JPY=X"]}, NEON[:5], n_pc=3,
        src="Yahoo Finance · port of your Pine 'Storm OLS/PCA Attribution [FX]'",
        info="The S&P future's 20-day return attributed to the FX carry complex — AUDJPY, MXNJPY, AUDUSD, the dollar "
             "and USDJPY — through the top 3 principal components of their 60-day daily returns, mapped back to "
             "per-pair betas. Big carry contributions mean equities are trading as a funding / risk-appetite story.")
    blocks = br + [fxa, fxa_t] + blocks
    return dict(id="fx", num="08", title="FX · breadth, carry & rate differentials",
                intro="Each pair against its yield differentials, with the recent move attributed to the front end, "
                      "the curve and everything else.", blocks=blocks)


def dial_item(title, sig, on, off, on_c, off_c, meta, win=252):
    v = sig.dropna()
    is_on = v.iloc[-1] > 0
    return dict(title=title, state=on if is_on else off, color=on_c if is_on else off_c,
                strength=round(float(strength(sig, win).dropna().iloc[-1])), value=round(float(v.iloc[-1]), 2),
                days=run_length((sig > 0).where(sig.notna())), meta=meta)


QUAD = ["Stocks ↑ · Bonds ↑", "Stocks ↑ · Bonds ↓", "Stocks ↓ · Bonds ↑", "Stocks ↓ · Bonds ↓"]
QUAD_COL = ["#3FD0B5", "#3DDC84", "#5B9DFF", "#FF5A5F"]
QUAD_READ = ["liquidity-driven: easing helps both", "risk-on: growth up, rates up",
             "risk-off: flight to quality", "rates / inflation shock: nowhere to hide"]


def sec_equities(R, curve_codes):
    es = R.get("yf:ES=F")
    spx_name = "ES (S&P 500 futures)"
    if es is None or len(es) < 500:
        es, spx_name = R["yf:^GSPC"], "S&P 500"
    start = "2018-07-01"  # XLC history begins mid-2018

    # ---- 1. rolling return attribution
    df = bday_align(es.rename("es"), R["fred:DGS10"].rename("y10"), R["yf:DX-Y.NYB"].rename("dxy"),
                    R["yf:^VIX"].rename("vix")).dropna()
    y = np.log(df.es).diff() * 100
    X = pd.DataFrame({"Interest-rate risk": df.y10.diff() * 100, "Dollar / cross-border": np.log(df.dxy).diff() * 100,
                      "Vol & positioning": df.vix.diff()})
    comps, total, r2 = rolling_attr(y, X)
    names = list(X.columns)
    last = {k: comps[k].dropna().iloc[-1] for k in names + ["Residual"]}
    top = max(names, key=lambda k: abs(last[k]))
    explained = 100 * (1 - abs(last["Residual"]) / max(sum(abs(v) for v in last.values()), 1e-9))
    attr = dict(type="chart", id="eq-attr", title=f"{spx_name} · rolling return attribution", window=365, wide=True,
                source="Yahoo Finance (ES=F, DX-Y.NYB, ^VIX) · US Treasury (10Y) · rolling 120-day regression",
                current=dict(name=f"20d {total.dropna().iloc[-1]:+.2f}% · top driver {top} {last[top]:+.2f}% · "
                                  f"macro explained {explained:.0f}%", color=C["green"]),
                info="Top: the S&P 500 front future. Bottom: its rolling 20-day return (%) split into interest-rate "
                     "risk (10Y Treasury yield), the dollar (a free stand-in for cross-border flows), volatility & "
                     "positioning (VIX), and a residual for internal rotation and stock-specific news — each "
                     "factor's 20-day move times its 120-day rolling sensitivity. 'Macro explained' is the share "
                     "of the latest attribution not left in the residual.",
                panes=[dict(height=190, series=[dict(type="line", name=spx_name, color=C["white"], data=ser(df.es, 1))]),
                       dict(height=200, series=[
                           dict(type="stack", components=[
                               dict(name="Interest-rate risk", color=C["blue"], data=ser(comps["Interest-rate risk"], 2)),
                               dict(name="Dollar / cross-border", color=C["orange"],
                                    data=ser(comps["Dollar / cross-border"], 2)),
                               dict(name="Vol & positioning", color=C["purple"], data=ser(comps["Vol & positioning"], 2)),
                               dict(name="Residual", color=C["gray"], data=ser(comps["Residual"], 2))]),
                           dict(type="line", name="20d return %", color=C["white"], data=ser(total, 2), zero=True)])])

    # ---- 2. stock-bond regime map
    sb = bday_align(es.rename("es"), R["yf:ZN=F"].rename("zn")).dropna()
    def voladj(p):
        r = np.log(p).diff()
        return np.log(p).diff(20) / (r.rolling(60, min_periods=40).std() * np.sqrt(20))
    ves, vzn = voladj(sb.es), voladj(sb.zn)
    quad = pd.Series(np.select([(ves > 0) & (vzn > 0), (ves > 0) & (vzn <= 0), (ves <= 0) & (vzn > 0)], [0, 1, 2], 3),
                     index=sb.index).where(ves.notna() & vzn.notna())
    rel = ves - vzn
    lead = (rel > 0).astype(float).where(rel.notna())
    q, lq = int(quad.dropna().iloc[-1]), run_length(quad)
    ribbons = [dict(type="band", data=cat(quad), colors=QUAD_COL, labels=QUAD),
               dict(type="line", name=spx_name, color=C["white"], data=ser(sb.es, 1))]
    curve_pane = []
    cname = ""
    if curve_codes and ("n", 2, 10) in curve_codes:
        cc = curve_codes[("n", 2, 10)].reindex(sb.index).ffill(limit=3)
        curve_pane = [dict(height=46, title="2s10s regime", series=[
            dict(type="band", data=cat(cc), colors=CURVE_COL, labels=CURVE_REG)])]
        cname = " · 2s10s " + CURVE_REG[int(cc.dropna().iloc[-1])]
    sbmap = dict(type="chart", id="eq-stockbond", title="Stock–bond regime map", window=365, wide=True,
                 source="Yahoo Finance (ES=F, ZN=F 10Y note future) · US Treasury curve · 20-day windows",
                 current=dict(name=f"{QUAD[q]} ({lq}d){cname} · {'stocks' if rel.iloc[-1] > 0 else 'bonds'} leading",
                              color=QUAD_COL[q]),
                 info="Are stocks and bonds moving together or apart? Top ribbon: the stock/bond quadrant on 20-day "
                      "returns — both up (liquidity), stocks up/bonds down (risk-on growth), stocks down/bonds up "
                      "(flight to quality), both down (a rates or inflation shock). Middle ribbon: which leg is "
                      "winning in volatility terms. Then the 2s10s curve regime from section 04. Bottom: each leg's "
                      "20-day return measured in units of its own 20-day-horizon volatility, so the two are "
                      f"comparable. Right now: {QUAD_READ[q]}.",
                 panes=[dict(height=190, series=ribbons),
                        dict(height=46, title="Stocks vs bonds", series=[
                            dict(type="band", data=cat(lead), colors=[C["blue"], C["green"]],
                                 labels=["Bonds leading", "Stocks leading"])])]
                       + curve_pane +
                       [dict(height=150, series=[
                           dict(type="line", name="ES (vol-adjusted)", color=C["green"], data=ser(ves, 2), zero=True),
                           dict(type="line", name="10Y note future (vol-adjusted)", color=C["blue"], data=ser(vzn, 2)),
                           dict(type="line", name="Relative (ES − bonds)", color=C["white"], data=ser(rel, 2),
                                width=1.4)])])

    # ---- 3. sector attribution (approximate, drifted weights)
    px = pd.concat({k: R["yf:" + k] for k in SECTORS if "yf:" + k in R}, axis=1)
    px = px[px.index.dayofweek < 5].ffill(limit=3)
    spx = R["yf:^GSPC"].reindex(px.index).ffill(limit=3)
    px = px[px.index >= start].dropna(how="all")
    spx = spx.reindex(px.index)
    anc = px.index[px.index.get_indexer([pd.Timestamp(WEIGHT_ANCHOR)], method="nearest")[0]]
    w0 = pd.Series({k: SECTORS[k][2] for k in px.columns})
    w = (px / px.loc[anc]) * w0
    w = w.div(w.sum(axis=1), axis=0)
    ret21 = px.pct_change(21)
    contrib = (w.shift(21) * ret21) * 100           # percentage points of index return
    idx21 = spx.pct_change(21) * 100
    resid = idx21 - contrib.sum(axis=1, min_count=len(px.columns))
    order = sorted(px.columns, key=lambda k: -SECTORS[k][2])
    best = ret21.iloc[-1].idxmax(); worst = ret21.iloc[-1].idxmin()
    topc = contrib.iloc[-1].idxmax(); botc = contrib.iloc[-1].idxmin()
    cumidx = (spx / spx.iloc[0] - 1) * 100
    sect = dict(type="chart", id="eq-sectors", title="S&P 500 · sector attribution", window=365, wide=True,
                source="Yahoo Finance (11 sector SPDR ETFs, ^GSPC) · weights approximate, see note",
                current=dict(name=f"1M {idx21.iloc[-1]:+.2f}% · best {SECTORS[best][0]} {ret21[best].iloc[-1] * 100:+.1f}% · "
                                  f"worst {SECTORS[worst][0]} {ret21[worst].iloc[-1] * 100:+.1f}%", color=C["green"]),
                info="Each bar splits the trailing one-month (21-day) S&P 500 move into what each sector "
                     "contributed: its index weight times its return, in percentage points. Together they add back "
                     "to the index move (grey = the small residual), so this shows who is actually carrying the tape "
                     f"rather than who merely rallied. Top contributor now: {SECTORS[topc][0]} "
                     f"{contrib[topc].iloc[-1]:+.2f}pp; biggest drag: {SECTORS[botc][0]} {contrib[botc].iloc[-1]:+.2f}pp. "
                     "Free data has no daily index weights, so weights start from an approximate mid-2025 snapshot "
                     "and drift with each sector's relative performance.",
                panes=[dict(height=150, series=[dict(type="line", name="S&P 500 cumulative %", color=C["white"],
                                                     data=ser(cumidx, 1))]),
                       dict(height=230, series=[
                           dict(type="stack", components=[dict(name=SECTORS[k][0], color=SECTORS[k][1],
                                                               data=ser(contrib[k], 2)) for k in order]
                                + [dict(name="Residual", color="#3a4350", data=ser(resid, 2))]),
                           dict(type="line", name="Index 1M return %", color=C["white"], data=ser(idx21, 2), zero=True)])])

    # ---- 4. breadth & dispersion
    above = (px > px.rolling(50).mean()).where(px.rolling(50).mean().notna())
    breadth = above.mean(axis=1) * 100
    disp = (ret21 * 100).std(axis=1)
    bp = breadth.rolling(252, min_periods=120).rank(pct=True) * 100
    dp = disp.rolling(252, min_periods=120).rank(pct=True) * 100
    bd = dict(type="chart", id="eq-breadth", title="S&P 500 · breadth & dispersion", window=365, wide=True,
              source="Yahoo Finance (11 sector SPDR ETFs)",
              current=dict(name=f"breadth {breadth.iloc[-1]:.0f}% ({bp.dropna().iloc[-1]:.0f}th pct 1y) · dispersion "
                                f"{disp.iloc[-1]:.2f}pp ({dp.dropna().iloc[-1]:.0f}th pct)", color=C["cyan"]),
              info="Breadth: the share of the 11 sectors trading above their own 50-day average — high means the "
                   "advance is broad, low means the index leans on a few sectors. Dispersion: the cross-sectional "
                   "standard deviation of the sectors' 21-day returns (percentage points) — high means sectors are "
                   "trading their own stories, low means one macro driver is moving everything.",
              panes=[dict(height=150, series=[dict(type="line", name="Sector breadth (% above 50d)", color=C["cyan"],
                                                   data=ser(breadth, 0))]),
                     dict(height=150, series=[dict(type="line", name="Cross-sector dispersion (pp)", color=C["orange"],
                                                   data=ser(disp, 2))])])

    # ---- 5. rotation map (RRG-style) + vol-scaled momentum ranks
    wk = px.resample("W-FRI").last().dropna(how="all")
    wspx = spx.resample("W-FRI").last().reindex(wk.index)
    trails = []
    for k in order:
        rs = wk[k] / wspx * 100
        ratio = 100 + (rs - rs.rolling(10).mean()) / rs.rolling(10).std()
        mom = 100 + (ratio - ratio.rolling(10).mean()) / ratio.rolling(10).std()
        t = pd.concat([ratio, mom], axis=1).dropna().iloc[-10:]
        if len(t):
            trails.append(dict(name=SECTORS[k][0], color=SECTORS[k][1],
                               trail=[[round(float(a), 3), round(float(b), 3)] for a, b in t.values]))
    rrg = dict(type="rrg", id="eq-rrg", title="Sector rotation map", trails=trails,
               source="Yahoo Finance · weekly closes, 10-week normalisation, 10-week trail",
               info="Each sector's strength relative to the S&P 500 (RS ratio, across) against the change in that "
                    "relative strength (RS momentum, up), weekly. Sectors tend to rotate clockwise: improving → "
                    "leading → weakening → lagging. The dot is this week; the tail shows the last 10 weeks. "
                    "A free approximation of a relative-rotation graph, normalised over 10 weeks.")
    r = px.pct_change()
    rs_ = spx.pct_change()
    def vs(x, rr):
        return x.pct_change(21) / (rr.rolling(21).std() * np.sqrt(21))
    score = pd.DataFrame({k: vs(px[k], r[k]) - vs(spx, rs_) for k in px.columns}).ewm(span=5).mean()
    last_s = score.iloc[-1].dropna().sort_values(ascending=False)
    ranks = dict(type="ranks", id="eq-ranks", title="Vol-scaled momentum vs the index",
                 items=[dict(name=SECTORS[k][0], value=round(float(v), 3), color=SECTORS[k][1]) for k, v in last_s.items()],
                 source="Yahoo Finance · 21-day returns ÷ 21-day volatility, minus the index, 5-day EMA",
                 info="Each sector's 21-day return scaled by its own volatility, compared with the index on the same "
                      "basis. Positive bars are sectors beating the index per unit of risk.")

    gy = {"US10Y": R["fred:DGS10"], "DE10Y": R["bbk:10"], "JP10Y": R["jgb"]["10Y"], "GB10Y": R["boe"]["IUDMNZC"]}
    attr, attr_t = attr_section_block(
        "eq-attr", f"{spx_name} · global rates attribution (OLS/PCA)", es, gy, NEON[:4], n_pc=4,
        src="Yahoo Finance (ES=F) · US Treasury · Bundesbank · Japan MoF · Bank of England · port of your Pine "
            "'Storm OLS/PCA Attribution [RATES]'",
        info="The S&P future's 20-day return attributed to moves in the US, German, Japanese and UK 10-year yields: "
             "betas come from a 60-day regression of daily % changes (with intercept), and each yield's 20-day % "
             "change times its beta is its contribution. The residual is everything the global rates complex does not "
             "explain; stack + residual equals the actual return.")
    csm = cs_momentum(R["yf:XLK"], {"SPY": R["yf:SPY"], "RSP": R["yf:RSP"],
                                    **{k: R["yf:" + k] for k in SECTORS if k != "XLK"}})
    lastm = csm.iloc[-1].sort_values(ascending=False)
    ranks = dict(type="ranks", id="eq-ranks", title="Storm CS Momentum · Info Tech (XLK) vs the field",
                 items=[dict(name=("XLK vs " + (SECTORS[k][0] if k in SECTORS else k)), value=round(float(v), 3),
                             color=SECTORS[k][1] if k in SECTORS else C["white"]) for k, v in lastm.items()],
                 source="Yahoo Finance · port of your Pine 'Storm CS Momentum' (US sector rotation preset) · "
                        "volatility-scaled 20-bar return, σ over 20, EMA 2",
                 info="Positive = XLK is outperforming that ETF per unit of its own volatility; negative = it is lagging.")
    csm_chart = dict(type="chart", id="eq-csm", title="Storm CS Momentum · XLK vs SPY / RSP / sectors", window=365,
                     wide=True, source=ranks["source"],
                     current=dict(name=f"XLK beats {int((csm.iloc[-1] > 0).sum())} of {csm.shape[1]} · vs SPY "
                                       f"{csm.SPY.iloc[-1]:+.2f} · vs RSP {csm.RSP.iloc[-1]:+.2f}", color=C["blue"]),
                     info=ranks["info"],
                     panes=[dict(height=240, series=[dict(type="line", name=("vs " + (SECTORS[k][0] if k in SECTORS else k)),
                                                          color=SECTORS[k][1] if k in SECTORS else
                                                          (C["white"] if k == "SPY" else C["gray"]),
                                                          data=ser(csm[k], 2), width=(2 if k in ("SPY", "RSP") else 1),
                                                          zero=(k == "SPY")) for k in csm.columns])])
    sec = dict(id="equities", num="06", title="Equities",
               intro="Drilling into the equity leg of the cross-asset regime: what is driving the S&P, how it trades "
                     "against bonds, which sectors are carrying it, and where leadership is rotating.",
               blocks=[attr, attr_t, sbmap, sect, bd, rrg, csm_chart, ranks])
    return sec, dict(spx=sb.es, quad=q, ret20=float((es.iloc[-1] / es.iloc[-21] - 1) * 100))



# ----------------------------------------------------------------------------
# 09 The Storm — ports of the user's own TradingView Pine models
# (Storm COV Regime · Storm COV (UB/ES/CL) · Storm N-ATR Ladder · Storm CS Oscillator)
# ----------------------------------------------------------------------------
STORM_PURPLE, STORM_YELLOW, STORM_GRAY = "#E879F9", "#F2CF5B", "#787b86"
NATR_COL = ["#A8323A", "#FF5A5F", "#2A9D5C", "#3DDC84"]  # low&contr, low&exp, high&contr, high&exp
NATR_TXT = ["LOW & CONTRACTING", "LOW & EXPANDING", "HIGH & CONTRACTING", "HIGH & EXPANDING"]
STORM_NAMES = ("UB", "ES", "CL")


def pine_ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def pine_rma(s, n):
    return s.ewm(alpha=1 / n, adjust=False).mean()


def natr(df, n, smooth=5):
    """Storm N-ATR (horizon drives both lengths): RMA true range rescaled to [-1,1] over n bars, EMA-5."""
    pc = df.close.shift()
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    tr.iloc[0] = df.high.iloc[0] - df.low.iloc[0]
    a = pine_rma(tr, n)
    hi, lo = a.rolling(n).max(), a.rolling(n).min()
    nv = (2 * (a - lo) / (hi - lo) - 1).where(hi != lo, 0.0).where(hi.notna())
    return pine_ema(nv.dropna(), smooth).reindex(df.index)


def natr_state(v):
    up = v > v.shift()
    st = pd.Series(np.select([(v > 0) & up, v > 0, (v < 0) & up, v < 0], [3, 2, 1, 0], -1), index=v.index)
    return st.where(v.notna() & (st >= 0))


def sec_storm(R):
    px = pd.concat([R["yf:UB=F"].rename("UB"), R["yf:ES=F"].rename("ES"), R["yf:CL=F"].rename("CL")], axis=1)
    px = px[px.index.dayofweek < 5].dropna()           # inner join: a date counts only if all three printed
    chg = px.pct_change() * 100

    # ---- Storm COV Regime: avg |ρ| of all pairs, ρ on 1-bar % changes over 10 obs, EMA 2, bounds 0.6/0.3
    pairs = [("UB", "ES"), ("UB", "CL"), ("ES", "CL")]
    rho10 = {p: chg[p[0]].rolling(10).corr(chg[p[1]]) for p in pairs}
    cov = pine_ema((sum(r.abs() for r in rho10.values()) / 3).dropna(), 2)
    reg = pd.Series(np.select([cov > 0.6, cov < 0.3], [2, 0], 1), index=cov.index)
    r_now = int(reg.iloc[-1])
    reg_txt = ["LOW COV (decoupled)", "NEUTRAL", "HIGH COV (moving together)"]
    reg_col = [STORM_YELLOW, STORM_GRAY, STORM_PURPLE]
    covr = dict(type="chart", id="storm-covr", title="Storm COV Regime · UB / ES / CL", window=365, wide=True,
                source="Yahoo Finance (UB=F, ES=F, CL=F) · port of your Pine script 'Storm COV Regime' · "
                       "ρ on 1-bar % changes, 10 obs, EMA 2",
                current=dict(name=f"{reg_txt[r_now]} · COV {cov.iloc[-1]:.2f} ({run_length(reg)}d) · ρ UB·ES "
                                  f"{rho10[pairs[0]].iloc[-1]:+.2f} · UB·CL {rho10[pairs[1]].iloc[-1]:+.2f} · "
                                  f"ES·CL {rho10[pairs[2]].iloc[-1]:+.2f}", color=reg_col[r_now]),
                info="Covariance regime filter. COV is the average absolute correlation across all three pairs "
                     "(Ultra bond, S&P, crude) on 1-day % changes over 10 days, EMA-smoothed. Above 0.6 the three "
                     "assets are moving together (purple — one macro factor is driving everything); below 0.3 they "
                     "are decoupled (yellow — asset-specific stories). The ribbon replaces the purple/yellow candle "
                     "colouring of a price chart.",
                panes=[dict(height=170, series=[
                           dict(type="band", data=cat(reg), colors=reg_col, labels=reg_txt),
                           dict(type="line", name="UB (Ultra bond future)", color=C["white"], data=ser(px.UB, 2))]),
                       dict(height=150, series=[
                           dict(type="line", name="COV (avg |ρ|)", color=STORM_PURPLE, data=ser(cov, 3),
                                levels=[dict(price=0.6, color=STORM_PURPLE), dict(price=0.3, color=STORM_YELLOW)]),
                           dict(type="line", name="ρ UB·ES", color=C["blue"], data=ser(rho10[pairs[0]], 2), width=1),
                           dict(type="line", name="ρ UB·CL", color=C["orange"], data=ser(rho10[pairs[1]], 2), width=1),
                           dict(type="line", name="ρ ES·CL", color=C["green"], data=ser(rho10[pairs[2]], 2), width=1)])])

    # ---- Storm COV (UB/ES/CL): vol-adjusted returns + 20-obs correlation matrix
    va = {k: (px[k] / px[k].shift(20) - 1) * 100 / chg[k].rolling(21).std(ddof=0) for k in STORM_NAMES}
    rho20 = {p: chg[p[0]].rolling(20).corr(chg[p[1]]) for p in pairs}
    avg20 = sum(r.abs() for r in rho20.values()) / 3
    a_now = float(avg20.iloc[-1])
    strength_ = "STRONG" if a_now > 0.6 else "MODERATE" if a_now > 0.3 else "WEAK"
    cols = {"UB": "#4EE6A0", "ES": "#6FB8FF", "CL": "#FF9F4A"}
    covc = dict(type="chart", id="storm-cov", title="Storm COV · vol-adjusted returns + covariance", window=365,
                wide=True,
                source="Yahoo Finance · port of your Pine script 'Storm COV (UB/ES/CL)' · 20-obs return ÷ "
                       "population σ of 1-obs changes (21) · ρ over 20 obs",
                current=dict(name=f"Avg |ρ| {a_now:.2f} {strength_} · VA-ret UB {va['UB'].iloc[-1]:+.2f} · "
                                  f"ES {va['ES'].iloc[-1]:+.2f} · CL {va['CL'].iloc[-1]:+.2f}", color="#E879F9"),
                info="Each line is a 20-day return divided by that asset's own daily volatility, so bonds, stocks "
                     "and oil sit on one scale (±2 is a big move). The lower pane is the average absolute 20-day "
                     "correlation between them on a 0–1 axis: STRONG above 0.6, WEAK below 0.3.",
                panes=[dict(height=200, series=[
                           dict(type="line", name=k, color=cols[k], data=ser(va[k], 2), zero=(k == "UB"))
                           for k in STORM_NAMES]),
                       dict(height=110, series=[
                           dict(type="area", name="Avg |ρ| (COV)", color="#E879F9", data=ser(avg20, 3),
                                levels=[dict(price=0.6, color=C["green"]), dict(price=0.3, color=C["yellow"])])])])

    def rcell(v):
        a = min(abs(v), 1)
        col = f"rgba(0,230,118,{0.1 + a * 0.55:.2f})" if v >= 0 else f"rgba(255,23,68,{0.1 + a * 0.55:.2f})"
        return dict(text=f"{v:+.2f}", bg=col)
    rows = []
    for k in STORM_NAMES:
        cells = []
        for j in STORM_NAMES:
            if j == k:
                cells.append(dict(text="—", dim=True))
            else:
                p = (k, j) if (k, j) in rho20 else (j, k)
                cells.append(rcell(float(rho20[p].iloc[-1])))
        v = float(va[k].iloc[-1])
        cells.append(dict(text=f"{v:+.2f}", color=C["green"] if v >= 0 else C["red"]))
        cells.append(dict(text=f"{chg[k].rolling(21).std(ddof=0).iloc[-1]:.2f}%", dim=True))
        rows.append(dict(name=k, color=cols[k], cells=cells))
    rows.append(dict(name="AVG |ρ|", color="#E879F9",
                     cells=[dict(text=f"{a_now:.2f}", color="#E879F9"),
                            dict(text=strength_, color=C["green"] if a_now > 0.6 else C["yellow"] if a_now > 0.3 else STORM_GRAY),
                            dict(text=""), dict(text=""), dict(text="")]))
    covtbl = dict(type="table", id="storm-cov-mx", title="Correlation matrix · 20 days",
                  head=["ρ 20d", "UB", "ES", "CL", "VA-RET", "σ 1-bar"], rows=rows,
                  source="Same model as the chart above · latest close")

    # ---- Storm N-ATR Ladder on UB (horizons 5/10/20/30/40/50, pane shows horizon 20)
    o = R["ohlc:UB=F"]
    o = o[o.index.dayofweek < 5]
    hz = [5, 10, 20, 30, 40, 50]
    nv = {h: natr(o, h) for h in hz}
    st20 = natr_state(nv[20])
    ladder = []
    for h in hz:
        sv = natr_state(nv[h]).dropna()
        k = int(sv.iloc[-1])
        ladder.append(dict(name=str(h), cells=[dict(text=NATR_TXT[k], bg=NATR_COL[k] + "8c"),
                                               dict(text=f"{nv[h].dropna().iloc[-1]:+.2f}")]))
    k20 = int(st20.dropna().iloc[-1])
    natr_c = dict(type="chart", id="storm-natr", title="Storm N-ATR · UB volatility regime", window=365, wide=True,
                  source="Yahoo Finance (UB=F daily OHLC) · port of your Pine script 'Storm N-ATR Ladder' · "
                         "RMA true range, horizon 20, EMA 5",
                  current=dict(name=f"{NATR_TXT[k20]} ({run_length(st20)}d) · N-ATR {nv[20].dropna().iloc[-1]:+.2f}",
                               color=NATR_COL[k20]),
                  info="Average true range of the Ultra bond future, rescaled to −1…+1 within its own 20-day range "
                       "and smoothed. Above zero = high volatility, below = low; rising = expanding, falling = "
                       "contracting. The ribbon shows the four states.",
                  panes=[dict(height=46, title="Vol regime (20)", series=[
                             dict(type="band", data=cat(st20), colors=NATR_COL, labels=NATR_TXT)]),
                         dict(height=170, series=[
                             dict(type="line", name="N-ATR (20)", color=C["white"], data=ser(nv[20], 3), zero=True),
                             dict(type="line", name="N-ATR (5)", color=C["gray"], data=ser(nv[5], 3), width=1)])])
    natr_t = dict(type="table", id="storm-natr-ladder", title="N-ATR ladder · all horizons",
                  head=["HZN", "VOL REGIME", "N-ATR"], rows=ladder, source="Horizon drives both ATR and normalisation length")

    # ---- Storm CS Oscillator: UB vs ES, UB vs CL (vol-scaled 20-bar return, EMA 2)
    r20 = px / px.shift(20) - 1
    vs = r20 / r20.rolling(20).std(ddof=0).replace(0, 1e-6)
    m1, m2 = pine_ema((vs.UB - vs.ES).dropna(), 2), pine_ema((vs.UB - vs.CL).dropna(), 2)
    cs_reg = pd.Series(np.select([(m1 > 0) & (m2 > 0), (m1 < 0) & (m2 < 0)], [2, 0], 1), index=m1.index)
    cs_txt = ["Bonds lagging both", "Mixed", "Bonds beating both"]
    cs_col = [C["red"], STORM_GRAY, C["green"]]
    c_now = int(cs_reg.iloc[-1])
    cso = dict(type="chart", id="storm-cso", title="Storm CS Oscillator · UB vs ES and CL", window=365, wide=True,
               source="Yahoo Finance · port of your Pine script 'Storm CS Oscillator' · volatility-scaled 20-bar "
                      "momentum, σ over 20, EMA 2",
               current=dict(name=f"{cs_txt[c_now]} · vs ES {m1.iloc[-1]:+.2f} · vs CL {m2.iloc[-1]:+.2f}",
                            color=cs_col[c_now]),
               info="Cross-sectional momentum of the Ultra bond against stocks and oil: each asset's 20-day return "
                    "divided by the volatility of that return, then UB minus the other. Positive = bonds "
                    "outperforming. The ribbon is green when bonds beat both, red when they lag both.",
               panes=[dict(height=46, title="Regime", series=[
                          dict(type="band", data=cat(cs_reg), colors=cs_col, labels=cs_txt)]),
                      dict(height=180, series=[
                          dict(type="area", name="UB vs ES", color=C["green"], data=ser(m1, 2), zero=True),
                          dict(type="line", name="UB vs CL", color="#C6E26B", data=ser(m2, 2), width=1.4)])])

    # ---- PEMA / PEMA Threshold board
    board = [("UB (Ultra bond)", R["yf:UB=F"], 2), ("ES (S&P)", R["yf:ES=F"], 2), ("NQ (Nasdaq)", R["yf:NQ=F"], 2),
             ("RTY (Russell)", R["yf:RTY=F"], 1), ("Gold", R["yf:GC=F"], 1), ("Silver", R["yf:SI=F"], 3),
             ("Crude", R["yf:CL=F"], 2), ("Dollar (DXY)", R["yf:DX-Y.NYB"], 3), ("US 10Y yield", R["fred:DGS10"], 3)]
    prow = []
    for name, sr, nd in board:
        z, flip, _ = pema(sr)
        zv, fv, cv = float(z.iloc[-1]), float(flip.iloc[-1]), float(sr.dropna().iloc[-1])
        st = run_length((z > 0).astype(float).where(z.notna()))
        prow.append(dict(name=name, cells=[
            dict(text="GREEN" if zv > 0 else "RED", bg=("#00e67699" if zv > 0 else "#ff174499"), color="#fff"),
            dict(text=f"{zv:+.2f}"), dict(text=f"{st}d", dim=True), dict(text=f"{cv:,.{nd}f}"),
            dict(text=f"→ {'RED' if zv > 0 else 'GREEN'} @ {fv:,.{nd}f} ({(fv / cv - 1) * 100:+.2f}%)")]))
    pema_t = dict(type="table", id="storm-pema", title="PEMA board · trend state & next flip price", rows=prow,
                  head=["Market", "State", "Z", "Run", "Last", "Next flip"], mhide=[1, 2],
                  source="Ports of your Pine 'PEMA' and 'PEMA Threshold': z-score of (close − EMA20) over 20 bars, "
                         "green above 0 / red below; flip = the close that would put the next bar's z at 0")
    # ---- CS Momentum + CS Correlation (SPY vs index & commodity futures)
    fut = {"ES": R["yf:ES=F"], "RTY": R["yf:RTY=F"], "NQ": R["yf:NQ=F"], "GC": R["yf:GC=F"], "SI": R["yf:SI=F"],
           "CL": R["yf:CL=F"]}
    csm = cs_momentum(R["yf:SPY"], fut)
    cpx = pd.concat([R["yf:SPY"].rename("_b")] + [v.rename(k) for k, v in fut.items()], axis=1)
    cpx = cpx[cpx.index.dayofweek < 5].ffill(limit=3).dropna()
    ccor = pd.DataFrame({k: cpx["_b"].rolling(20).corr(cpx[k]) for k in fut})
    fcol = {"ES": C["blue"], "RTY": C["orange"], "NQ": C["red"], "GC": C["green"], "SI": C["purple"], "CL": C["yellow"]}
    cs_chart = dict(type="chart", id="storm-csmom", title="CS Momentum & CS Correlation · SPY vs futures", window=365,
                    wide=True, source="Yahoo Finance · ports of your Pine 'CS Momentum' (volatility-scaled, 20/20, EMA 2) "
                                      "and 'CS Correlation' (price basis, 20 bars)",
                    current=dict(name=" · ".join(f"{k} {csm[k].iloc[-1]:+.2f}" for k in fut), color=C["white"]),
                    info="Top: SPY's volatility-scaled 20-day momentum minus each future's (positive = SPY ahead). "
                         "Bottom: 20-day correlation of SPY's price with each future.",
                    panes=[dict(height=200, series=[dict(type="line", name=f"SPY vs {k}", color=fcol[k],
                                                         data=ser(csm[k], 2), zero=(k == "ES"), width=1.6) for k in fut]),
                           dict(height=130, title="Correlation (price, 20)", series=[
                               dict(type="line", name=f"ρ {k}", color=fcol[k], data=ser(ccor[k], 2), width=1.2)
                               for k in fut])])
    sec = dict(id="storm", num="09", title="The Storm · UB / ES / CL",
               intro="Models rebuilt on free daily futures data and refreshed with the rest "
                     "of the dashboard: the covariance regime between the Ultra bond, S&P and crude, their "
                     "vol-adjusted returns, the bond volatility ladder and bond-vs-risk momentum. Yahoo's "
                     "continuous futures roll on different dates from TradingView's UB1!/ES1!/CL1!, so values can "
                     "differ slightly around rolls.",
               blocks=[covr, covc, covtbl, natr_c, natr_t, cso, pema_t, cs_chart])
    return sec, dict(reg=r_now, cov=float(cov.iloc[-1]), reg_txt=reg_txt[r_now], reg_col=reg_col[r_now],
                     natr=NATR_TXT[k20], natr_col=NATR_COL[k20])


# ----------------------------------------------------------------------------
# Ports of the user's own TradingView Pine scripts (replace the earlier home-made versions)
# ----------------------------------------------------------------------------
PINE_EXTRA_YF = ["AUDJPY=X", "MXNJPY=X", "CHF=X", "CAD=X", "SPY", "RSP", "ORCL", "IGV", "NQ=F", "RTY=F", "SI=F"]
NEON = ["#5FD3E8", "#FF9F4A", "#FF5A5F", "#3DDC84", "#E879F9", "#F2CF5B"]


def stack_block(bid, title, comps, total, *, source, info, current, window=365, extra_panes=None, total_name="Actual return %"):
    """Diverging stacked contributions + total line."""
    panes = [dict(height=230, series=[
        dict(type="stack", components=[dict(name=n, color=c, data=ser(s, 2)) for n, c, s in comps]),
        dict(type="line", name=total_name, color=C["white"], data=ser(total, 2), zero=True)])]
    return dict(type="chart", id=bid, title=title, window=window, wide=True, source=source, info=info,
                current=current, panes=panes + (extra_panes or []))


def pine_attr(target, factors, lookback=60, ret_len=20, n_pc=None, start=OUT_START):
    """Storm OLS/PCA Attribution v2: betas from centred 1-bar % returns over `lookback` bars (current bar
    included); the `ret_len`-bar return is attributed as beta_j x factor_j ret_len-bar return; residual nets it."""
    px = pd.concat([target.rename("_t")] + [f.rename(n) for n, f in factors.items()], axis=1)
    px = px[px.index.dayofweek < 5].ffill(limit=3).dropna()
    names = list(factors)
    r1 = (px.pct_change() * 100).replace([np.inf, -np.inf], np.nan)
    rN = ((px / px.shift(ret_len) - 1) * 100).replace([np.inf, -np.inf], np.nan)
    k = len(names)
    M = min(n_pc or k, k)
    contrib = pd.DataFrame(np.nan, index=px.index, columns=names)
    r2 = pd.Series(np.nan, index=px.index)
    first = max(lookback + ret_len + 5, int(np.searchsorted(px.index, pd.Timestamp(start))) - 5)
    Y1, X1, XN = r1["_t"].values, r1[names].values, rN[names].values
    pcinfo = ""
    for i in range(first, len(px)):
        y, X = Y1[i - lookback + 1:i + 1], X1[i - lookback + 1:i + 1]
        if not (np.isfinite(y).all() and np.isfinite(X).all() and np.isfinite(XN[i]).all()):
            continue
        Xc, yc = X - X.mean(0), y - y.mean()
        if M >= k:
            b = np.linalg.pinv(Xc.T @ Xc) @ (Xc.T @ yc)
        else:
            ev, V = np.linalg.eigh(Xc.T @ Xc / (lookback - 1))
            o = np.argsort(-np.abs(ev))[:M]
            Z = Xc @ V[:, o]
            pcb = (Z * yc[:, None]).sum(0) / np.maximum((Z * Z).sum(0), 1e-12)
            b = V[:, o] @ pcb
            if i == len(px) - 1:
                tot = np.abs(ev).sum()
                pcinfo = " · ".join(f"PC{m + 1} {100 * abs(ev[j]) / tot:.1f}%" for m, j in enumerate(o))
        fit = Xc @ b
        sst = (yc ** 2).sum()
        r2.iloc[i] = 1 - ((yc - fit) ** 2).sum() / sst if sst > 0 else np.nan
        contrib.iloc[i] = b * XN[i]
        if i == len(px) - 1:
            betas = dict(zip(names, b))
    total = rN["_t"].where(contrib.notna().all(axis=1))
    resid = total - contrib.sum(axis=1, min_count=1)
    return contrib, resid, total, r2, betas, pcinfo


def attr_section_block(bid, title, target, factors, colors, *, n_pc, src, info):
    contrib, resid, total, r2, betas, pcinfo = pine_attr(target, factors, n_pc=n_pc)
    last = {n: float(contrib[n].dropna().iloc[-1]) for n in factors}
    top = max(last, key=lambda n: abs(last[n]))
    comps = [(n, colors[j], contrib[n]) for j, n in enumerate(factors)] + [("Residual", C["gray"], resid)]
    blk = stack_block(bid, title, comps, total,
                      source=src + f" · 60-bar regression of 1-bar returns, 20-bar attribution, "
                                   f"{'OLS' if n_pc >= len(factors) else f'PCA {n_pc} comps'}",
                      info=info + (f" Latest PCA variance: {pcinfo}." if pcinfo else ""),
                      current=dict(name=f"20d {total.dropna().iloc[-1]:+.2f}% · top {top} {last[top]:+.2f}% · "
                                        f"residual {resid.dropna().iloc[-1]:+.2f}% · R² {r2.dropna().iloc[-1]:.2f}",
                                   color=colors[list(factors).index(top)]),
                      extra_panes=[dict(height=70, series=[dict(type="line", name="R² (1-bar fit)", color=C["white"],
                                                                data=ser(r2, 2))])])
    tbl = dict(type="table", id=bid + "-t", title=title.split("·")[0].strip() + " · betas & contributions",
               head=["Factor", "β", "Contrib %"],
               rows=[dict(name=n, color=colors[j], cells=[dict(text=f"{betas[n]:+.3f}"),
                                                         dict(text=f"{last[n]:+.2f}",
                                                              color=C["green"] if last[n] >= 0 else C["red"])])
                     for j, n in enumerate(factors)] +
                    [dict(name="Residual", cells=[dict(text="", dim=True),
                                                  dict(text=f"{resid.dropna().iloc[-1]:+.2f}", dim=True)]),
                     dict(name="Actual 20d", cells=[dict(text=f"R² {r2.dropna().iloc[-1]:.2f}", dim=True),
                                                    dict(text=f"{total.dropna().iloc[-1]:+.2f}")])],
               source="Stack + residual nets exactly to the actual return")
    return blk, tbl


# ---- CFR Cross-Asset COV (ES / US10Y / DXY) — same model as Storm COV, dashboard defaults
def cfr_cov_blocks(R):
    px = pd.concat([R["yf:ES=F"].rename("ES"), R["fred:DGS10"].rename("US10Y"), R["yf:DX-Y.NYB"].rename("DXY")], axis=1)
    px = px[px.index.dayofweek < 5].dropna()
    mode = {"ES": "pct", "US10Y": "bp", "DXY": "pct"}
    chg = pd.DataFrame({k: (px[k].pct_change() * 100 if m == "pct" else px[k].diff() * 100) for k, m in mode.items()})
    win = pd.DataFrame({k: ((px[k] / px[k].shift(20) - 1) * 100 if m == "pct" else (px[k] - px[k].shift(20)) * 100)
                        for k, m in mode.items()})
    vol = chg.rolling(21).std(ddof=0)
    va = win / vol.where(vol > 0)
    pairs = [("ES", "US10Y"), ("ES", "DXY"), ("US10Y", "DXY")]
    rho = {p: chg[p[0]].rolling(20).corr(chg[p[1]]) for p in pairs}
    avg = sum(r.abs() for r in rho.values()) / 3
    a = float(avg.iloc[-1])
    st = "STRONG" if a > 0.6 else "MODERATE" if a > 0.3 else "WEAK"
    cols = {"ES": "#4EE6A0", "US10Y": "#6FB8FF", "DXY": "#FF9F4A"}
    chart = dict(type="chart", id="cfr-cov", title="CFR Cross-Asset COV · ES vs US10Y vs DXY", window=365, wide=True,
                 source="Yahoo Finance (ES=F, DX-Y.NYB) · US Treasury (10Y) · port of your Pine 'CFR Cross-Asset — "
                        "Vol-Adjusted Returns + Covariance' · 20-obs window ÷ population σ (21) · ρ over 20 obs",
                 current=dict(name=f"Avg |ρ| {a:.2f} {st} · VA-ret ES {va.ES.iloc[-1]:+.2f} · 10Y "
                                   f"{va.US10Y.iloc[-1]:+.2f} · DXY {va.DXY.iloc[-1]:+.2f}", color="#E879F9"),
                 info="Vol-adjusted 20-day moves of the S&P future, the 10Y yield (in bp) and the dollar, each "
                      "divided by its own daily volatility so they share one scale. Lower pane: average absolute "
                      "20-day correlation of their daily changes — above 0.6 one macro story is moving all three, "
                      "below 0.3 they trade on their own drivers.",
                 panes=[dict(height=210, series=[dict(type="line", name=k, color=cols[k], data=ser(va[k], 2),
                                                      zero=(k == "ES")) for k in mode]),
                        dict(height=110, series=[dict(type="area", name="Avg |ρ| (COV)", color="#E879F9",
                                                      data=ser(avg, 3), levels=[dict(price=0.6, color=C["green"]),
                                                                                dict(price=0.3, color=C["yellow"])])])])
    rows = []
    for k in mode:
        cells = []
        for j in mode:
            if j == k:
                cells.append(dict(text="—", dim=True))
            else:
                v = float(rho[(k, j) if (k, j) in rho else (j, k)].iloc[-1])
                al = min(abs(v), 1)
                cells.append(dict(text=f"{v:+.2f}", bg=(f"rgba(0,230,118,{0.1 + al * 0.55:.2f})" if v >= 0
                                                        else f"rgba(255,23,68,{0.1 + al * 0.55:.2f})")))
        v = float(va[k].iloc[-1])
        cells.append(dict(text=f"{v:+.2f}", color=C["green"] if v >= 0 else C["red"]))
        cells.append(dict(text=f"{vol[k].iloc[-1]:.2f}{'bp' if mode[k] == 'bp' else '%'}", dim=True))
        rows.append(dict(name=k, color=cols[k], cells=cells))
    rows.append(dict(name="AVG |ρ|", color="#E879F9", cells=[dict(text=f"{a:.2f}", color="#E879F9"), dict(text=st),
                                                             dict(text=""), dict(text=""), dict(text="")]))
    tbl = dict(type="table", id="cfr-cov-t", title="Correlation matrix · 20 days", head=["ρ 20d", "ES", "US10Y", "DXY",
                                                                                         "VA-RET", "σ 1-bar"],
               rows=rows, source="Inner-joined dates only (a day counts when all three printed)")
    return [chart, tbl], a


# ---- US Rate Decomposition (Δnom = Δreal + Δinf), default 63-bar window, + all-window readout
def rate_decomp_blocks(df, t=10, win=63):
    n, r = df[f"n{t}"], df[f"r{t}"]
    dn, dr = (n - n.shift(win)) * 100, (r - r.shift(win)) * 100
    di = dn - dr
    sh = dr.abs() / (dr.abs() + di.abs()) * 100
    drv = "REAL" if sh.iloc[-1] >= 50 else "INFLATION"
    chart = dict(type="chart", id=f"ratedecomp{t}", title=f"US Rate Decomposition · {t}Y · ΔNom = ΔReal + ΔInf ({win}d)",
                 window=730, wide=True,
                 source=f"FRED (DGS{t}, DFII{t}) · port of your Pine 'US Rate Decomposition' · breakeven derived as "
                        "nominal − real so the identity holds exactly",
                 current=dict(name=f"ΔNom {dn.iloc[-1]:+.1f}bp = ΔReal {dr.iloc[-1]:+.1f} + ΔInf {di.iloc[-1]:+.1f} · "
                                   f"driver {drv} ({max(sh.iloc[-1], 100 - sh.iloc[-1]):.0f}%)",
                              color="#5B9DFF" if drv == "REAL" else "#C98A4B"),
                 info=f"Rolling {win}-business-day change in the {t}Y nominal yield (white) stacked into the real-yield "
                      "contribution (blue) and the inflation-expectations contribution (copper), both in bp. Shares "
                      "use absolute values so opposing moves still give sensible weights.",
                 panes=[dict(height=230, series=[
                            dict(type="stack", components=[dict(name="Real contribution", color="#5B9DFF", data=ser(dr, 1)),
                                                           dict(name="Inflation contribution", color="#C98A4B",
                                                                data=ser(di, 1))]),
                            dict(type="line", name="Δ nominal (bp)", color=C["white"], data=ser(dn, 1), zero=True)]),
                        dict(height=80, series=[dict(type="line", name="Real share of move %", color="#5B9DFF",
                                                     data=ser(sh, 0), levels=[dict(price=50, color=C["gray"])])])])
    rows = [dict(name="Level", cells=[dict(text=f"{n.iloc[-1]:.2f}%"), dict(text=f"{r.iloc[-1]:.2f}%"),
                                      dict(text=f"{(n - r).iloc[-1]:.2f}%"), dict(text="", dim=True)])]
    for w in [1, 5, 10, 21, 63]:
        a, b_ = (n.iloc[-1] - n.iloc[-1 - w]) * 100, (r.iloc[-1] - r.iloc[-1 - w]) * 100
        c_ = a - b_
        s = abs(b_) / (abs(b_) + abs(c_)) * 100 if abs(b_) + abs(c_) > 0 else np.nan
        rows.append(dict(name=f"Δ {w}d (bp)", cells=[dict(text=f"{a:+.1f}"), dict(text=f"{b_:+.1f}", color="#5B9DFF"),
                                                     dict(text=f"{c_:+.1f}", color="#C98A4B"),
                                                     dict(text="—" if np.isnan(s) else ("REAL " if s >= 50 else "INF ") +
                                                          f"{max(s, 100 - s):.0f}%")]))
    tbl = dict(type="table", id=f"ratedecomp{t}-t", title=f"{t}Y decomposition · every window", rows=rows,
               head=["", "Nominal", "Real", "Breakeven", "Driver"], source="FRED · latest business day")
    return [chart, tbl]


# ---- FX Breadth (base USD): is the dollar moving, or is everyone else?
FX_CCYS = ["USD", "EUR", "GBP", "JPY", "AUD", "CHF", "CAD"]


def fx_breadth_blocks(R, base="USD", horizon=21, trend_win=63):
    usd = {"EUR": -np.log(R["yf:EURUSD=X"]), "GBP": -np.log(R["yf:GBPUSD=X"]), "AUD": -np.log(R["yf:AUDUSD=X"]),
           "JPY": np.log(R["yf:JPY=X"]), "CHF": np.log(R["yf:CHF=X"]), "CAD": np.log(R["yf:CAD=X"])}
    L = pd.concat(usd, axis=1)                    # log price of USD in each other currency
    L = L[L.index.dayofweek < 5].ffill(limit=3).dropna()
    L["USD"] = 0.0

    def lp(a, b):                                  # log price of a expressed in b
        return L[b] - L[a]
    others = [c for c in FX_CCYS if c != base]
    X = pd.DataFrame({o: lp(base, o) for o in others})
    r = X - X.shift(horizon)
    d = X.diff()
    net = (r > 0).sum(axis=1) - (r < 0).sum(axis=1)
    net = net.where(r.notna().all(axis=1))
    meanR, msq = r.mean(axis=1), (r ** 2).mean(axis=1)
    share = (meanR ** 2 / msq.where(msq > 0)) * 100
    rms = np.sqrt(msq) * 100
    cumad = np.sign(d).sum(axis=1).cumsum()
    m1 = d.mean(axis=1)
    trend = (6 * m1 ** 2).rolling(trend_win).sum() / (d ** 2).sum(axis=1).rolling(trend_win).sum() * 100
    n_now, s_now = int(net.iloc[-1]), float(share.iloc[-1])
    ext, half = abs(n_now) >= 5, s_now >= 50
    verdict = "BASE-DRIVEN" if ext and half else "BASE + STRESS" if ext else "OTHERS MOVING" if not half else "QUIET / MIXED"
    vcol = {"BASE-DRIVEN": "#3DDC84", "BASE + STRESS": "#FF5A5F", "OTHERS MOVING": "#FF9F4A", "QUIET / MIXED": "#b0bec5"}[verdict]
    vcode = pd.Series(np.select([(net.abs() >= 5) & (share >= 50), net.abs() >= 5, share < 50], [0, 1, 2], 3),
                      index=net.index).where(net.notna() & share.notna())
    vtxt = ["BASE-DRIVEN", "BASE + STRESS", "OTHERS MOVING", "QUIET / MIXED"]
    vcols = ["#3DDC84", "#FF5A5F", "#FF9F4A", "#b0bec5"]
    chart = dict(type="chart", id="fx-breadth", title=f"FX Breadth · {base} vs the six majors", window=365, wide=True,
                 source="Yahoo Finance (EURUSD, GBPUSD, AUDUSD, USDJPY, USDCHF, USDCAD; crosses derived) · port of "
                        f"your Pine 'FX Breadth' · {horizon}-bar moves, {trend_win}-bar trend",
                 current=dict(name=f"{verdict} · net {n_now:+d} of 6 · {base} share {s_now:.0f}% · size {rms.iloc[-1]:.2f}%",
                              color=vcol),
                 info=f"Treats {base}'s six crosses like stocks in an index. Breadth = how many of the six {base} beat "
                      f"over {horizon} days (net −6…+6). Share = the fraction of all six moves that is {base}'s own "
                      "common move (mean² ÷ mean square); above 50% the base is driving, below it the others are. "
                      "Size = root-mean-square of the six moves. Verdict: |net| ≥ 5 and share ≥ 50% = base-driven.",
                 panes=[dict(height=34, title="Verdict", series=[dict(type="band", data=cat(vcode), colors=vcols,
                                                                      labels=vtxt)]),
                        dict(height=120, title="Breadth (net count)", series=[
                            dict(type="area", name="Net count", color="#6FB8FF", data=ser(net, 0), zero=True,
                                 levels=[dict(price=5, color=C["green"]), dict(price=-5, color=C["red"])])]),
                        dict(height=120, title="Share of movement", series=[
                            dict(type="area", name=f"{base} share %", color="#6FB8FF", data=ser(share, 1),
                                 levels=[dict(price=50, color=C["gray"])]),
                            dict(type="line", name=f"Trend ({trend_win}d) %", color=C["white"], data=ser(trend, 1), width=1.4,
                                 dash=True)]),
                        dict(height=100, title="Cumulative A/D · size", series=[
                            dict(type="line", name="Cumulative advance/decline", color=C["white"], data=ser(cumad, 0)),
                            dict(type="line", name="Size (rms %)", color="#F2CF5B", data=ser(rms, 2), scale="left")])])
    strength = {c: sum((lp(c, o) - lp(c, o).shift(horizon)) for o in FX_CCYS) / 7 for c in FX_CCYS}
    sb = float(strength[base].iloc[-1])
    rows = []
    for o in others:
        so = float(strength[o].iloc[-1])
        mv = float(r[o].iloc[-1]) * 100
        sh = abs(sb) / (abs(sb) + abs(so)) * 100 if abs(sb) + abs(so) > 0 else np.nan
        rows.append(dict(name=f"{base}/{o}", cells=[
            dict(text=f"{mv:+.2f}%", color=C["green"] if mv >= 0 else C["red"]),
            dict(text=f"{sb * 100:+.2f}%"), dict(text=f"{-so * 100:+.2f}%"), dict(text=f"{sh:.0f}%")]))
    tbl = dict(type="table", id="fx-breadth-t", title=f"Exact split · each {base} cross = {base} strength − other strength",
               head=["Cross", f"Move {horizon}d", f"{base} part", "Other part", f"{base} share"], rows=rows,
               source="Strength = a currency's mean move against all seven (self = 0)")
    return [chart, tbl], dict(verdict=verdict, vcol=vcol, net=n_now, share=s_now)


# ---- Multi-Factor Return Attribution (stock = market + sector + sub-sector + idiosyncratic)
FACTOR_STOCKS = [  # (ticker, name, group, sector ETF, sub-industry ETF) — the AI trade, from spenders to suppliers
    ("MSFT", "Microsoft", "Hyperscalers", "XLK", "IGV"), ("AMZN", "Amazon", "Hyperscalers", "XLY", "FDN"),
    ("GOOGL", "Alphabet", "Hyperscalers", "XLC", "FDN"), ("META", "Meta", "Hyperscalers", "XLC", "FDN"),
    ("ORCL", "Oracle", "Hyperscalers", "XLK", "IGV"), ("CRWV", "CoreWeave", "Hyperscalers", "XLK", "IGV"),
    ("NBIS", "Nebius", "Hyperscalers", "XLK", "IGV"),
    ("NVDA", "Nvidia", "AI chips", "XLK", "SMH"), ("AVGO", "Broadcom", "AI chips", "XLK", "SMH"),
    ("AMD", "AMD", "AI chips", "XLK", "SMH"), ("INTC", "Intel", "AI chips", "XLK", "SMH"),
    ("TSM", "TSMC", "AI chips", "XLK", "SMH"), ("MRVL", "Marvell", "AI chips", "XLK", "SMH"),
    ("ARM", "Arm", "AI chips", "XLK", "SMH"),
    ("MU", "Micron", "Memory", "XLK", "SMH"), ("SKHY", "SK Hynix", "Memory", "XLK", "SMH"),
    ("ASML", "ASML", "Chip equipment (SPE)", "XLK", "SMH"), ("AMAT", "Applied Materials", "Chip equipment (SPE)", "XLK", "SMH"),
    ("LRCX", "Lam Research", "Chip equipment (SPE)", "XLK", "SMH"), ("KLAC", "KLA", "Chip equipment (SPE)", "XLK", "SMH"),
    ("ANET", "Arista Networks", "Networking & optics", "XLK", "SMH"), ("CIEN", "Ciena", "Networking & optics", "XLK", "SMH"),
    ("LITE", "Lumentum", "Networking & optics", "XLK", "SMH"), ("COHR", "Coherent", "Networking & optics", "XLK", "SMH"),
    ("AAOI", "Applied Optoelectronics", "Networking & optics", "XLK", "SMH"),
    ("CRDO", "Credo", "Networking & optics", "XLK", "SMH"), ("ALAB", "Astera Labs", "Networking & optics", "XLK", "SMH"),
    ("VRT", "Vertiv", "Data-centre hardware", "XLI", "SMH"), ("SMCI", "Super Micro", "Data-centre hardware", "XLK", "SMH"),
    ("DELL", "Dell", "Data-centre hardware", "XLK", "SMH"),
    ("BE", "Bloom Energy", "Power", "XLI", "ICLN"), ("CEG", "Constellation Energy", "Power", "XLU", "URA"),
    ("VST", "Vistra", "Power", "XLU", "URA"), ("GEV", "GE Vernova", "Power", "XLI", "ICLN"),
    ("SPCX", "SpaceX", "Space", "XLI", "ITA")]
FACTOR_EXTRA_YF = sorted({t for t, *_ in FACTOR_STOCKS} | {x for *_, s1, s2 in FACTOR_STOCKS for x in (s1, s2)} | {"SPY"})
MFRA_COL = {"Market": "#5FD3E8", "Sector": "#FF9F4A", "Sub-sector": "#3DDC84", "Idiosyncratic": "#E879F9"}


def mfra(R, stock, sector, sub, market="SPY", N=21):
    px = pd.concat([R["yf:" + s].rename(k) for k, s in [("y", stock), ("m", market), ("s", sector), ("u", sub)]], axis=1)
    px = px[px.index.dayofweek < 5].dropna()
    r = px.pct_change().fillna(0)
    F = pd.DataFrame({"Market": r.m, "Sector": r.s - r.m, "Sub-sector": r.u - r.s})
    Y, Xa = r.y.values, np.column_stack([np.ones(len(F)), F.values])
    B = np.full((len(F), 4), np.nan)
    r2 = pd.Series(np.nan, index=F.index)
    for i in range(N, len(F)):
        Xi, yi = Xa[i - N + 1:i + 1], Y[i - N + 1:i + 1]
        b = np.linalg.lstsq(Xi, yi, rcond=None)[0]
        B[i] = b
        sst = ((yi - yi.mean()) ** 2).sum()
        r2.iloc[i] = 1 - ((yi - Xi @ b) ** 2).sum() / sst if sst > 0 else np.nan
    contrib = pd.DataFrame(B[:, 1:] * F.values * 100, index=F.index, columns=F.columns)
    total = (r.y * 100).where(contrib.notna().all(axis=1))
    contrib["Idiosyncratic"] = total - contrib.sum(axis=1, min_count=3)
    betas = pd.DataFrame(B[:, 1:], index=F.index, columns=["Market", "Sector", "Sub-sector"])
    return contrib, total, betas, r2


def fit_tag(r2):
    """How much of the stock's daily moves the factors explain: (label, colour)."""
    return ("weak", "#FF9F4A") if not r2 >= 0.4 else ("ok", None) if r2 < 0.7 else ("good", None)


def comp_ret(total, n=None):
    """Actual compounded return (%) from daily % moves: rolling n days, or over the whole series."""
    lg = np.log1p(total / 100)
    return np.expm1(lg.sum() if n is None else lg.rolling(n).sum()) * 100


def mfra_option(R, stock, name, sector, sub, market="SPY", N=21, roll=5, start="2024-01-01"):
    contrib, total, betas, r2 = mfra(R, stock, sector, sub, market, N)
    roll_c, roll_t = contrib.rolling(roll).sum(), comp_ret(total, roll)
    last = {k: float(roll_c[k].iloc[-1]) for k in MFRA_COL}
    top = max(last, key=lambda k: abs(last[k]))
    ytd = contrib.index >= f"{contrib.index[-1].year}-01-01"
    cum = contrib[ytd].sum()
    r2_now = float(r2.iloc[-1])
    fit, fit_col = fit_tag(r2_now)
    chart = dict(type="chart", id=f"mfra-{stock}", title=f"{name} ({stock}) · factor flows", window=365, wide=True,
                 source=f"Yahoo Finance ({stock}, {sector}, {sub}, {market}) · {N}-day rolling OLS with intercept, "
                        f"{roll}-day rolling sums",
                 current=dict(name=f"{roll}d {roll_t.iloc[-1]:+.2f}% · top {top} {last[top]:+.2f}% · R² {r2_now:.2f} ({fit} fit)",
                              color=MFRA_COL[top]),
                 info=f"{name}'s {roll}-day return split into four flows: the broad market ({market}), its sector "
                      f"({sector} minus the market), its sub-industry ({sub} minus the sector) and the idiosyncratic "
                      "remainder — company-specific news and fundamental flows. Each factor is measured relative "
                      "to the one above it, which reduces overlap but does not remove it: sector and sub-industry can "
                      "still move together, so read those two as a pair. Betas come from a rolling regression. Bars add "
                      "up daily contributions; the white line is the actual compounded return, so the two can differ "
                      "slightly. R² is the share of daily moves the factors explain; below 0.40 is a weak fit, so "
                      "treat the split as low confidence.",
                 panes=[dict(height=230, series=[
                            dict(type="stack", components=[dict(name=k, color=c, data=ser(roll_c[k], 2, start))
                                                           for k, c in MFRA_COL.items()]),
                            dict(type="line", name=f"{stock} {roll}d return %", color=C["white"], data=ser(roll_t, 2, start),
                                 zero=True)]),
                        dict(height=110, title="Rolling betas", series=[
                            dict(type="line", name=f"β {k.lower()}", color=MFRA_COL[k], data=ser(betas[k], 2, start),
                                 width=1.4) for k in betas.columns]),
                        dict(height=60, series=[dict(type="line", name="R²", color="#6FB8FF", data=ser(r2, 2, start),
                                                     width=1.2)])])

    def row(k):
        cells = [dict(text=f"{contrib[k].rolling(w).sum().iloc[-1]:+.2f}",
                      color=C["green"] if contrib[k].rolling(w).sum().iloc[-1] >= 0 else C["red"]) for w in (5, 21)]
        cells.append(dict(text=f"{cum[k]:+.1f}", color=C["green"] if cum[k] >= 0 else C["red"]))
        cells.append(dict(text=f"{betas[k].iloc[-1]:+.2f}" if k in betas else "", dim=True))
        return dict(name=k, color=MFRA_COL[k], cells=cells)
    rows = [row(k) for k in MFRA_COL]
    act = [float(comp_ret(total, 5).iloc[-1]), float(comp_ret(total, 21).iloc[-1]), float(comp_ret(total[ytd]))]
    simple = [float(total.rolling(5).sum().iloc[-1]), float(total.rolling(21).sum().iloc[-1]), float(total[ytd].sum())]
    dp = (2, 2, 1)
    rows.append(dict(name="Compounding", cells=[dict(text=f"{x - y:+.{d}f}", dim=True) for x, y, d in zip(act, simple, dp)]
                     + [dict(text="")]))
    rows.append(dict(name="Actual return", cells=[dict(text=f"{x:+.{d}f}") for x, d in zip(act, dp)]
                     + [dict(text=f"R² {r2_now:.2f} · {fit}", color=fit_col) if fit_col else
                        dict(text=f"R² {r2_now:.2f} · {fit}", dim=True)]))
    tbl = dict(type="table", id=f"mfra-{stock}-t", title=f"{stock} · attribution snapshot (% points)",
               head=["Flow", "5d", "21d", "YTD", "β now"], rows=rows,
               source="Flows are sums of daily contributions; Compounding is the gap between that sum and the "
                      "actual return")
    idio21 = float(contrib["Idiosyncratic"].rolling(21).sum().iloc[-1])
    return dict(label=f"{name} ({stock})", blocks=[chart, tbl]), dict(stock=stock, name=name, idio21=idio21,
                                                                     tot21=act[1],
                                                                     top=top, r2=r2_now)


def sec_factors(R):
    opts, summ = [], []
    for t, name, grp, s1, s2 in FACTOR_STOCKS:
        o, sm = mfra_option(R, t, name, s1, s2)
        o["group"] = grp
        opts.append(o)
        summ.append((grp, sm))
    sw = dict(type="switch", id="factor-switch", label="Stock", options=opts,
              note="Each stock is measured against the S&P 500 (SPY), its sector ETF and a sub-industry ETF "
                   "(software IGV, internet FDN, semiconductors SMH, clean energy ICLN, nuclear URA, aerospace ITA).")
    gcol = {"Hyperscalers": "#5FD3E8", "AI chips": "#76b900", "Memory": "#FFB86B", "Chip equipment (SPE)": "#3DDC84",
            "Networking & optics": "#5FD3E8", "Data-centre hardware": "#B79CFF", "Power": "#F2CF5B", "Space": "#FF7EB6"}
    def fit_cell(v):
        t, c = fit_tag(v)
        return dict(text=f"{v:.2f} · {t}", color=c) if c else dict(text=f"{v:.2f} · {t}", dim=True)
    rows = [dict(name=f"{sm['name']} ({sm['stock']}) · {g}", short=sm["stock"] + ("*" if fit_tag(sm["r2"])[0] == "weak" else ""), color=gcol.get(g, C["white"]),
                 cells=[dict(text=f"{sm['tot21']:+.1f}", color=C["green"] if sm["tot21"] >= 0 else C["red"]),
                        dict(text=f"{sm['idio21']:+.1f}", color=C["green"] if sm["idio21"] >= 0 else C["red"]),
                        dict(text=sm["top"], color=MFRA_COL[sm["top"]]), fit_cell(sm["r2"])])
            for g, sm in summ]
    overview = dict(type="table", id="factor-overview", mhide=[3], title="All names · last 21 days",
                    head=["Stock", "Return %", "Idiosyncratic %", "Biggest flow (5d)", "R² · fit"], rows=rows, wide=True,
                    source="Return = actual compounded return. Idiosyncratic = sum of daily moves the market, sector and "
                           "sub-industry do not explain. * or weak = weak fit (R² below 0.40): low confidence in the split")
    sec = dict(id="factors", num="10", title="Factor flows · the AI trade",
               intro="Single-stock return attribution across the AI trade — the hyperscalers spending the money, the "
                     "chip, memory and equipment makers it flows to, the networking, optics, server and power suppliers, "
                     "and SpaceX. Each name's moves are split into market, sector, sub-industry and company-specific "
                     "flows. Pick a stock from the dropdown.",
               blocks=[overview, sw])
    return sec


# ---- CS Momentum (vol-scaled), base vs a list — returns latest values per compare and the full frame
def cs_momentum(base, comps, lookback=20, vol_lb=20, smooth=2):
    df = pd.concat([base.rename("_b")] + [s.rename(k) for k, s in comps.items()], axis=1)
    df = df[df.index.dayofweek < 5].ffill(limit=3).dropna()
    ret = df / df.shift(lookback) - 1
    vs = ret / ret.rolling(vol_lb).std(ddof=0).replace(0, 1e-6)
    return pd.DataFrame({k: pine_ema((vs["_b"] - vs[k]).dropna(), smooth) for k in comps})


def pema(close, ema_n=20, z_n=20):
    """PEMA: z-score of (close − EMA) over z_n; flip price solves for z = 0 using the previous bar's stats."""
    c = close.dropna()
    e = pine_ema(c, ema_n)
    d = c - e
    z = (d - d.rolling(z_n).mean()) / d.rolling(z_n).std(ddof=0)
    a = 2 / (ema_n + 1)
    flip = d.rolling(z_n).mean() / (1 - a) + e    # close that puts tomorrow's z at 0 (thresholds 0/0)
    return z, flip, e


# ----------------------------------------------------------------------------
# 10 Capital Flows Substack models (post of 14 Dec 2026) — rebuilt in Python on public data
# ----------------------------------------------------------------------------
CREDIT_TIERS = {"AAA": "BAMLC0A1CAAA", "AA": "BAMLC0A2CAA", "A": "BAMLC0A3CA", "BBB": "BAMLC0A4CBBB",
                "BB": "BAMLH0A1HYBB", "B": "BAMLH0A2HYB", "CCC": "BAMLH0A3HYC"}
CF_FRED_LONG = ["DFF", "CPILFESL", "GDP"]          # need history back to 1990
CF_FRED = list(CREDIT_TIERS.values()) + ["BAMLH0A0HYM2"]


def yoy_by_date(s):
    """Year-on-year % change, looking up the value one year earlier by date (robust to skipped months)."""
    s = s.dropna()
    base = s.reindex(s.index - pd.DateOffset(years=1), method="ffill")
    return pd.Series((s.values / base.values - 1) * 100, index=s.index)


def yesno(ok, txt="", yes_bg="#3DDC84", no_bg="#FF5A5F", mid=None):
    bg = mid if mid else (yes_bg if ok else no_bg)
    return dict(text=(txt + "  " if txt else "") + ("YES" if ok else "NO"), bg=bg, color="#000")


def sec_cfmodels(R):
    blocks = []
    # ---- Model 1: Fed restrictiveness, cyclical vs structural
    pol = R["fred:DFF"].dropna()
    core = yoy_by_date(R["fred:CPILFESL"])
    gdp = yoy_by_date(R["fred:GDP"])
    idx = pol.resample("ME").mean().index
    polm = pol.resample("ME").mean()
    corem = core.resample("ME").last().reindex(idx).ffill()
    gdpm = gdp.resample("QE").last().reindex(idx, method="ffill")
    # today's reading: latest daily policy rate against the latest prints
    cyc_m, str_m = polm - corem, polm - gdpm
    both = ((cyc_m >= 1.0) & (str_m <= -1.5)).astype(float).where(cyc_m.notna() & str_m.notna())
    p_now, c_now, g_now = float(pol.iloc[-1]), float(core.iloc[-1]), float(gdp.iloc[-1])
    cyc, stru = p_now - c_now, p_now - g_now
    tight, loose = cyc >= 1.0, stru <= -1.5
    q = pd.concat([cyc_m, str_m], axis=1).dropna().resample("QE").mean()
    nq = int(((q.iloc[:, 0] >= 1.0) & (q.iloc[:, 1] <= -1.5))[q.index >= "1990-01-01"].sum())
    start = "1990-01-01"
    blocks.append(dict(type="chart", id="cf-fed", title="Fed stance · tight on inflation, loose on growth?",
                       window=365 * 12, wide=True,
                       source="FRED (DFF, CPILFESL, GDP) · monthly averages",
                       current=dict(name=f"Cyclical {cyc:+.2f} · Structural {stru:+.2f} · "
                                         f"{'TIGHT on inflation & LOOSE on growth' if tight and loose else 'not both'}",
                                    color="#F2CF5B" if tight and loose else C["gray"]),
                       info="Cyclical = fed funds minus core CPI (year on year): positive means policy is tight against "
                            "inflation. Structural = fed funds minus nominal GDP growth (year on year): negative means "
                            "money costs less than the economy grows, i.e. loose. Yellow = both at once (cyclical ≥ +1, "
                            f"structural ≤ −1.5). That pairing has shown up in {nq} quarters since 1990; it tends to "
                            "concentrate credit stress in specific places rather than spread it.",
                       panes=[dict(height=34, title="Both conditions", series=[
                                  dict(type="band", data=cat(both, start), colors=["#1a1f26", "#F2CF5B"],
                                       labels=["Not both", "Tight on inflation & loose on growth"])]),
                              dict(height=230, series=[
                                  dict(type="line", name="Cyclical: policy − core CPI", color="#5B9DFF",
                                       data=ser(cyc_m, 2, start), zero=True, levels=[dict(price=1.0, color="#5B9DFF")]),
                                  dict(type="line", name="Structural: policy − nominal GDP", color="#E879F9",
                                       data=ser(str_m, 2, start), levels=[dict(price=-1.5, color="#E879F9")])])]))
    blocks.append(dict(type="table", id="cf-fed-t", title="Fed stance · today", head=["", "Today"], rows=[
        dict(name="Policy rate (effective fed funds)", cells=[dict(text=f"{p_now:.2f}")]),
        dict(name="Core CPI, year on year", cells=[dict(text=f"{c_now:.2f}")]),
        dict(name="Nominal GDP, year on year", cells=[dict(text=f"{g_now:.2f}")]),
        dict(name="Is policy at least 1.0 above core CPI?", cells=[yesno(tight, f"{cyc:+.2f}")]),
        dict(name="Is policy at least 1.5 below nominal GDP?", cells=[yesno(loose, f"{stru:+.2f}")]),
        dict(name="Tight on inflation AND loose on growth?", cells=[yesno(tight and loose)])],
        source=f"Latest prints: CPI {R['fred:CPILFESL'].index[-1]:%b %Y} · GDP {R['fred:GDP'].index[-1]:%b %Y} (quarter start)"))

    # ---- Model 2: credit diffusion
    sp = pd.concat({k: R["fred:" + v] for k, v in CREDIT_TIERS.items()}, axis=1).dropna()
    wins = [5, 20, 60, 120]
    k = {n: (sp > sp.shift(n)).sum(axis=1).where(sp.shift(n).notna().all(axis=1)) for n in wins}
    davg = (sum(k.values()) / 28 * 100).dropna()
    hy = R["fred:BAMLH0A0HYM2"].dropna() * 100
    cccbb = (sp.CCC - sp.BB) * 100
    dreg = pd.Series(np.select([davg >= 75, davg <= 25], [2, 0], 1), index=davg.index)
    d_now = float(davg.iloc[-1])
    dtxt = ["Broad tightening", "Mixed", "Broad widening"]
    dcol = ["#3DDC84", C["gray"], "#FF5A5F"]
    blocks.append(dict(type="chart", id="cf-credit", title="Credit stress · how far has it spread?",
                       window=365 * 2, wide=True,
                       source="FRED · ICE BofA option-adjusted spreads by rating (AAA…CCC, HY index) · windows 5/20/60/120 "
                              "days",
                       current=dict(name=f"Diffusion {d_now:.0f}% · {dtxt[int(dreg.iloc[-1])]} · HY {hy.iloc[-1]:.0f}bp · "
                                         f"CCC−BB {cccbb.iloc[-1]:.0f}bp", color=dcol[int(dreg.iloc[-1])]),
                       info="Level tells you where credit stress is; diffusion tells you how far it has spread. "
                            "Diffusion = the share of the 7 rating tiers whose spread is wider than it was 5, 20, 60 "
                            "and 120 days ago, averaged. 100 = every tier wider on every window. At or above 75 is "
                            "broad widening (red), at or below 25 broad tightening (green). Note: FRED only "
                            "publishes the last few years of ICE BofA history.",
                       panes=[dict(height=34, title="Regime", series=[
                                  dict(type="band", data=cat(dreg), colors=dcol, labels=dtxt)]),
                              dict(height=170, series=[
                                  dict(type="area", name="Diffusion (avg of windows, %)", color="#FF9F4A",
                                       data=ser(davg, 1), levels=[dict(price=75, color="#FF5A5F"),
                                                                  dict(price=25, color="#3DDC84")])]),
                              dict(height=150, series=[
                                  dict(type="line", name="High yield spread (bp)", color=C["white"], data=ser(hy, 0)),
                                  dict(type="line", name="CCC − BB (bp)", color="#FF5A5F", data=ser(cccbb, 0),
                                       scale="left")])]))
    rows = []
    for n in wins:
        kn = int(k[n].dropna().iloc[-1])
        rows.append(dict(name=f"Are all 7 tiers wider than {n} days ago?",
                         cells=[dict(text=f"{kn} of 7  " + ("YES" if kn == 7 else "NO"), color="#000",
                                     bg="#FF5A5F" if kn == 7 else "#3DDC84" if kn == 0 else "#F2CF5B")]))
    rows += [dict(name="Is the widening broad (average at or above 75)?",
                  cells=[dict(text=f"{d_now:.0f}%  " + ("YES" if d_now >= 75 else "NO"), color="#000",
                              bg="#FF5A5F" if d_now >= 75 else "#3DDC84")]),
             dict(name="High yield spread", cells=[dict(text=f"{hy.iloc[-1]:.0f} bp")]),
             dict(name="CCC minus BB", cells=[dict(text=f"{cccbb.iloc[-1]:.0f} bp")])]
    tiers = [dict(text=f"{t} {sp[t].iloc[-1] * 100:.0f}", dim=True) for t in CREDIT_TIERS]
    blocks.append(dict(type="table", id="cf-credit-t", title="Credit stress · today", head=["", "Today"], rows=rows,
                       source=f"Spreads as of {sp.index[-1]:%d %b %Y} (bp): " +
                              " · ".join(f"{t} {sp[t].iloc[-1] * 100:.0f}" for t in CREDIT_TIERS)))

    # ---- Model 3: rotation vs risk-off (avg pairwise correlation of the 11 sector ETFs, 20 days)
    secs = pd.concat({t: R["yf:" + t] for t in SECTORS}, axis=1)
    secs = secs[secs.index.dayofweek < 5].dropna()
    ret = secs.pct_change()
    L = 20
    names = list(SECTORS)
    pair = [ret[a].rolling(L).corr(ret[b]) for i, a in enumerate(names) for b in names[i + 1:]]
    avgc = (sum(pair) / len(pair)).dropna()
    spx = R["yf:^GSPC"].reindex(avgc.index).ffill()
    idxret = (spx / spx.shift(L) - 1) * 100
    reg3 = pd.Series(np.select([avgc <= 0.25, (avgc >= 0.45) & (idxret < 0), avgc >= 0.45], [0, 1, 2], 3),
                     index=avgc.index).where(idxret.notna())
    r3txt = ["ROTATION", "RISK-OFF", "MELT-UP", "IN BETWEEN"]
    r3col = ["#3DDC84", "#FF5A5F", "#5B9DFF", "#F2CF5B"]
    a_now, r_now, i_now = float(avgc.iloc[-1]), int(reg3.dropna().iloc[-1]), float(idxret.dropna().iloc[-1])
    a_prev = float(avgc.iloc[-1 - L])
    blocks.append(dict(type="chart", id="cf-rotation", title="Sector rotation vs risk-off",
                       window=365 * 2, wide=True,
                       source="Yahoo Finance (11 SPDR sector ETFs, S&P 500) · 20-day window, "
                              "thresholds 0.25 / 0.45",
                       current=dict(name=f"{r3txt[r_now]} ({run_length(reg3)}d) · avg ρ {a_now:.2f} (was {a_prev:.2f} "
                                         f"20d ago) · S&P 20d {i_now:+.1f}%", color=r3col[r_now]),
                       info="The average correlation of daily returns across all 55 pairs of the 11 S&P sectors over "
                            "20 days. Low (≤ 0.25) = ROTATION: sectors move against each other and money changes "
                            "seats. High (≥ 0.45) = ONE TRADE: everything moves together, and the index direction "
                            "says which — down = RISK-OFF, up = MELT-UP.",
                       panes=[dict(height=34, title="Regime", series=[
                                  dict(type="band", data=cat(reg3), colors=r3col, labels=r3txt)]),
                              dict(height=210, series=[
                                  dict(type="line", name="Avg pairwise sector correlation", color="#F2CF5B",
                                       data=ser(avgc, 3), levels=[dict(price=0.25, color="#3DDC84"),
                                                                  dict(price=0.45, color="#FF5A5F")]),
                                  dict(type="line", name="S&P 500 20d return %", color=C["gray"], data=ser(idxret, 2),
                                       scale="left", width=1)])]))
    blocks.append(dict(type="table", id="cf-rotation-t", title="Sector rotation · today", head=["", "Today"], rows=[
        dict(name=f"Sector correlation, {L} days", cells=[dict(text=f"{a_now:.2f}")]),
        dict(name="Are sectors moving against each other?", cells=[yesno(a_now <= 0.25, "", "#3DDC84", "#F2CF5B")]),
        dict(name="Are sectors moving together?", cells=[yesno(a_now >= 0.45, "", "#FF9F4A", "#F2CF5B")]),
        dict(name=f"Is correlation higher than {L} days ago?", cells=[yesno(a_now > a_prev, f"{a_prev:.2f}", "#FF9F4A", "#3DDC84")]),
        dict(name=f"Is the index lower than {L} days ago?", cells=[yesno(i_now < 0, f"{i_now:+.1f}%", "#FF5A5F", "#3DDC84")]),
        dict(name="Regime", cells=[dict(text=r3txt[r_now], bg=r3col[r_now], color="#000")])],
        source="Sector prices are not dividend-adjusted here, so payout days add a little noise"))

    parts = {"policy": blocks[0:2], "cross": blocks[2:4], "equities": blocks[4:6]}
    sec = dict(id="cfmodels", num="10", title="Capital Flows models",
               intro="The three public-data models from the Capital Flows Substack post 'Is The Fed Blowing Up The "
                     "Credit Markets?' (14 Dec 2026), rebuilt in Python from the methods described there and "
                     "refreshed with the rest of the dashboard: where the Fed sits against inflation and growth, how "
                     "far credit stress has spread, and whether sectors are rotating or trading as one.",
               blocks=blocks)
    return parts, dict(both=tight and loose, diff=d_now, dreg=dtxt[int(dreg.iloc[-1])], dcol=dcol[int(dreg.iloc[-1])],
                     rot=r3txt[r_now], rcol=r3col[r_now], avgc=a_now)


def summary(rates_m, curve_codes, cross, gold_m, R, eq=None, storm=None, cf=None):
    items = []

    def st(sig, on, off, on_c, off_c):
        v = sig.dropna().iloc[-1]
        return (on, on_c) if v > 0 else (off, off_c)

    y10 = R["fred:DGS10"]
    ch = chg_at(y10, 7)
    items.append(dict(label="US 10Y", value=f"{y10.iloc[-1]:.3f}%", sub=f"{ch * 100:+.0f}bp 1w" if ch is not None else "",
                      href="#rates-regime"))
    for name, m, up, dn, uc, dc in [("10Y regime", rates_m, "Yields up", "Yields down", C["red"], C["green"]),
                                    ("Gold regime", gold_m, "Gold up", "Gold down", C["green"], C["red"])]:
        if m is None:
            continue
        v, vc = st(m["vol"], "Vol expanding", "Vol contracting", C["yellow"], C["blue"])
        d, dc_ = st(m["dir"], up, dn, uc, dc)
        aligned = (m["vol"].dropna().iloc[-1] > 0) and (m["pos"].dropna().iloc[-1] > 0)
        items.append(dict(label=name, value=d, color=dc_, sub=v + (" · all three aligned" if aligned else ""),
                          href="#rates-regime" if name.startswith("10Y") else "#gold"))
    if curve_codes:
        c = int(curve_codes[("n", 2, 10)].dropna().iloc[-1])
        items.append(dict(label="2s10s regime", value=CURVE_REG[c], color=CURVE_COL[c],
                          sub=f"{run_length(curve_codes[('n', 2, 10)])}d in regime", href="#curve"))
    if cross:
        c = int(cross["code"].dropna().iloc[-1])
        items.append(dict(label="Cross-asset", value=XREG[c], color=XCOL[c],
                          sub=f"ES·10Y·DXY avg |ρ| {cross['cov']:.2f}", href="#cross"))
    if eq:
        items.append(dict(label="S&P regime", value=QUAD[eq["quad"]], color=QUAD_COL[eq["quad"]],
                          sub=f"ES {eq['spx'].iloc[-1]:,.0f} · 20d {eq['ret20']:+.1f}%", href="#equities"))
    if storm:
        items.append(dict(label="Bond·stock·oil", value=storm["reg_txt"].split(" (")[0], color=storm["reg_col"],
                          sub=f"COV {storm['cov']:.2f} · UB vol {storm['natr'].lower()}", href="#storm"))
    if cf:
        items.append(dict(label="Sector regime", value=cf["rot"], color=cf["rcol"],
                          sub=f"avg ρ {cf['avgc']:.2f} · credit {cf['dreg'].lower()} {cf['diff']:.0f}%", href="#equities"))
    be = R["fred:DGS10"] - R["fred:DFII10"]
    be = be.dropna()
    items.append(dict(label="10Y breakeven", value=f"{be.iloc[-1]:.2f}%",
                      sub=f"real {R['fred:DFII10'].iloc[-1]:.2f}%", href="#decomp"))
    return dict(type="cards", id="tape", items=items)


# ----------------------------------------------------------------------------
# ----------------------------------------------------------------------------
# Public-facing titles and "How to read" notes (shown under every block)
# ----------------------------------------------------------------------------
SECTION_TEXT = {
    "storm": dict(title="Bonds · stocks · oil",
                  intro="How the long bond, the S&P 500 and crude oil are trading against each other: whether one macro "
                        "factor is moving all three, whether bond volatility is building, which asset has momentum, "
                        "and the trend state of the main futures. Built on free daily futures data, refreshed every few "
                        "hours."),
    "policy": dict(intro="The priced meeting path, and the growth and inflation data that decide it: core inflation, "
                         "nominal growth, the deficit, jobs and spending."),
    "decomp": dict(intro="Every yield split into real and inflation legs, and the long end split into the policy path "
                         "and term premia — which piece is driving tells you what kind of move it is."),
    "fx": dict(intro="Which currency is driving, the dollar against the 2-year rate gap, and each pair against its yield "
                     "differentials."),
}

BLOCK_TEXT = {
    "r10-chart": dict(read="Start with the shaded direction regime on the yield. Then check whether volatility and "
                           "positioning agree with it: when all three point the same way, moves tend to extend; when "
                           "they disagree, expect chop or a reversal."),
    "fedwatch": dict(read="Read across each row: the bars show the probability of each rate outcome at that meeting. "
                          "Compare the implied rate with today's to see how many cuts or hikes the market is pricing."),
    "ff-strip": dict(read="Solid bars are today's priced path, pale bars an earlier date. Bars lower than before mean "
                          "the market has added cuts; higher means it has priced them out."),
    "corridor": dict(read="Watch SOFR relative to IORB. SOFR sitting at or above IORB signals tight funding (reserves "
                          "getting scarce); comfortably below means liquidity is ample."),
    "cf-fed": dict(read="Blue line above +1 = policy is tight relative to inflation. Pink line below −1.5 = policy is "
                        "loose relative to nominal growth. Yellow shading marks the rare periods when both are true at "
                        "once — historically stress shows up in pockets (weak balance sheets) rather than across the "
                        "whole economy."),
    "cf-fed-t": dict(read="Each YES/NO answers one condition with today's data. Two YES answers = the 'tight on "
                          "inflation, loose on growth' regime is in force."),
    "curve-complex": dict(read="Solid lines are today, dashed lines a month ago. The gap between nominal and real at "
                               "each maturity is breakeven inflation; watch which line has shifted the most."),
    "curve-decomp": dict(read="Each bar is one maturity's yield change, split into real yield (growth / policy) and "
                              "breakeven (inflation). Real-led rises tighten financial conditions; breakeven-led rises "
                              "are an inflation scare."),
    "ratedecomp10": dict(title="10Y yield change · real vs inflation (3 months)",
                         read="The white line is the 10Y yield change over the last 63 trading days. Blue bars are the "
                              "part from real yields, copper bars the part from inflation expectations; they always add "
                              "up to the white line. The lower pane shows the real share: above 50% the move is about "
                              "growth and policy, below 50% it is about inflation."),
    "ratedecomp10-t": dict(read="Read down the rows from short to long windows: if the driver flips between real and "
                                "inflation, the latest move is a change of story rather than a continuation."),
    "ratedecomp5": dict(title="5Y yield change · real vs inflation (3 months)",
                        read="Same as the 10Y chart, for the 5-year — closer to the policy outlook, so real-yield moves "
                             "here usually reflect changing expectations for the Fed."),
    "ratedecomp5-t": dict(read="Compare with the 10Y table: inflation driving the 5Y but not the 10Y points to a "
                               "near-term price shock rather than a long-run inflation problem."),
    "curve-matrix": dict(read="Each cell is the current regime of one spread. Scan for agreement: if most cells show "
                              "the same regime, the curve is moving as one story."),
    "curve-trans": dict(read="Given today's 2s10s regime, these bars show what regime followed 20 trading days later "
                             "in the past. Use it as base rates, not a forecast."),
    "curve-ribbons": dict(read="Line = the spread level; shading underneath = its regime at the time. Long runs of one "
                               "colour mark persistent trends; rapid flips mean a range-bound curve."),
    "xasset-timeline": dict(read="Each day is sorted by the direction of stocks, yields and the dollar. Persistent "
                                 "colour blocks are stable macro regimes; frequent changes mean markets lack a theme."),
    "cfr-cov": dict(title="Stocks, 10Y yield and dollar · vol-adjusted moves and co-movement",
                    read="Upper pane: each line is a 20-day move in units of its own volatility (±2 is large), so the "
                         "three assets are comparable. Lower pane: average correlation between them — above 0.6 one "
                         "macro story is driving all three; below 0.3 each is trading on its own news."),
    "cfr-cov-t": dict(read="Green cells move together, red cells move in opposite directions; the stronger the colour, "
                           "the tighter the link. VA-RET is the volatility-adjusted 20-day move."),
    "cf-credit": dict(read="Orange area = share of rating buckets (AAA to CCC) whose spreads are wider than 5, 20, 60 "
                           "and 120 days ago. Above 75 (red) the widening is broad-based — contagion. Below 25 (green) "
                           "spreads are tightening across the board. The lower pane shows the high-yield spread and the "
                           "CCC−BB gap, which tells you whether the weakest borrowers are being hit hardest."),
    "cf-credit-t": dict(read="7 of 7 on every window means every rating tier is wider — stress has spread beyond the "
                             "riskiest borrowers. Watch the investment-grade tiers in the source line: when they widen "
                             "too, the problem is systemic."),
    "eq-attr": dict(title="S&P 500 futures · how much is global rates?",
                    read="Bars split the S&P's 20-day return into the parts explained by US, German, Japanese and UK "
                         "10Y yield moves, plus a grey residual for everything else. A small residual and high R² mean "
                         "equities are trading on rates; a large residual means company or sector news dominates."),
    "eq-attr-t": dict(read="β is the sensitivity to each yield over the last 60 days; 'Contrib' is how many % points of "
                           "the 20-day return that yield explains."),
    "eq-stockbond": dict(read="Top ribbon: which quadrant stocks and bonds are in. Stocks down with bonds up = flight "
                              "to quality; both down = a rates or inflation shock. Lower pane compares their moves on a "
                              "volatility-adjusted basis."),
    "eq-sectors": dict(read="Bars show how many % points each sector added to the S&P's 1-month move; tall single "
                            "colours mean the index is being carried (or dragged) by one sector."),
    "eq-breadth": dict(read="Breadth falling while the index holds up = narrow leadership (fragile). High dispersion "
                            "means sectors are diverging — a stock-picker's market."),
    "eq-rrg": dict(read="Right = stronger than the S&P; up = gaining momentum. Sectors rotate clockwise: improving "
                        "(top-left) → leading (top-right) → weakening (bottom-right) → lagging (bottom-left)."),
    "eq-csm": dict(title="Tech (XLK) momentum vs the market and other sectors",
                   read="Each line is tech's volatility-adjusted 20-day momentum minus another ETF's. Above zero, tech "
                        "is outperforming it; lines falling through zero together signal rotation out of tech."),
    "eq-ranks": dict(title="Tech (XLK) vs every sector · today",
                     read="Green bars: tech is ahead of that sector; red: tech is behind. Tech behind most sectors "
                          "means leadership has rotated elsewhere."),
    "cf-rotation": dict(read="Yellow line = average correlation between the 11 S&P sectors over 20 days. Green zone "
                             "(≤ 0.25): sectors move independently — money is rotating, the index can stay calm. Above "
                             "0.45 everything trades as one: red shading if the index is falling (risk-off), blue if "
                             "rising (melt-up)."),
    "cf-rotation-t": dict(read="The four questions build the regime: are sectors moving together, is that rising, "
                               "and which way is the index going."),
    "gold-chart": dict(read="Same three angles as the 10Y: direction (shading), volatility and positioning. Agreement "
                            "across all three marks the strongest trends."),
    "gold-attr": dict(read="Bars split gold's recent return into the dollar, real yields and a residual. A growing "
                           "residual means gold is trading on flows (central banks, ETFs, geopolitics) rather than "
                           "macro."),
    "fx-breadth": dict(title="Dollar breadth · is the dollar moving, or everyone else?",
                       read="Breadth counts how many of six major currencies the dollar beat over a month (+6 = all). "
                            "Share of movement above 50% means the dollar itself is driving FX; below 50% the other "
                            "currencies are. Top ribbon combines the two: 'base-driven' is a genuine dollar trend."),
    "fx-breadth-t": dict(read="Each cross's move is split into the dollar's own strength and the other currency's. A "
                              "high dollar share across the board confirms a broad dollar move."),
    "fx-carry-attr": dict(title="S&P 500 futures · how much is FX carry?",
                          read="Bars split the S&P's 20-day return into parts explained by carry currencies (AUDJPY, "
                               "MXNJPY, AUDUSD), the dollar and USDJPY. Large carry contributions mean stocks are "
                               "trading as a risk-appetite / funding story; a dominant grey residual means they are not."),
    "fx-carry-attr-t": dict(read="β is the 60-day sensitivity to each currency; 'Contrib' is its share of the 20-day "
                                 "return in % points."),
    "fx-eurusd": dict(read="When spot follows the yield-differential lines, rates explain the pair; a widening gap "
                           "between them is a dislocation that tends to close."),
    "fx-usdjpy": dict(read="When spot follows the yield-differential lines, rates explain the pair; a widening gap "
                           "between them is a dislocation that tends to close."),
    "fx-gbpusd": dict(read="When spot follows the yield-differential lines, rates explain the pair; a widening gap "
                           "between them is a dislocation that tends to close."),
    "fx-audusd": dict(read="AUD is modelled on commodities and equities; the residual is the part of the move those "
                           "drivers cannot explain."),
    "storm-covr": dict(title="Bond–stock–oil co-movement regime",
                       read="Lower pane: average correlation between the long bond, S&P and crude. Above 0.6 (purple "
                            "shading) one macro factor is moving all three — diversification is weak. Below 0.3 "
                            "(yellow) they are decoupled. The thin lines show which pair is driving it."),
    "storm-cov": dict(title="Bond, stock and oil · vol-adjusted moves",
                      read="Each line is a 20-day move in units of its own volatility, so a +2 in bonds and a +2 in oil "
                           "are equally large. Lines far apart in opposite directions = strong relative trends."),
    "storm-cov-mx": dict(read="Green = moving together, red = opposite directions; stronger colour = stronger link."),
    "storm-natr": dict(title="Long-bond volatility regime",
                       read="Volatility of the long-bond future rescaled to −1…+1 within its recent range. Above zero "
                            "= high volatility, below = low; rising = expanding. 'Low & expanding' (pink) is the early "
                            "warning that calm is ending."),
    "storm-natr-ladder": dict(title="Long-bond volatility · all horizons",
                              read="Read top (5 days) to bottom (50 days). Short horizons turning before long ones is "
                                   "how a volatility regime change starts."),
    "storm-cso": dict(title="Bonds vs stocks and oil · relative momentum",
                      read="Above zero the long bond is outperforming that asset on a volatility-adjusted basis. Green "
                           "shading = bonds beating both stocks and oil (defensive tone); red = lagging both (risk-on "
                           "or inflation tone)."),
    "storm-pema": dict(title="Trend board · state and next flip level",
                       read="GREEN = price is running above its trend (20-day EMA) by more than usual; RED = below. "
                            "'Next flip' is the closing price that would switch the state tomorrow — the closer it is, "
                            "the more fragile the trend."),
    "storm-csmom": dict(title="S&P 500 vs index and commodity futures · momentum & correlation",
                        read="Top: S&P momentum minus each future's (above zero = S&P ahead). Bottom: price correlation "
                             "with each — falling correlation with Nasdaq or Russell means leadership inside the market "
                             "is splitting."),
    "factor-overview": dict(read="Return is each stock's actual 21-day return. 'Idiosyncratic' is the part the market, sector "
                                 "and sub-industry do not explain — large values mean company-specific news or flows "
                                 "are driving the stock. A 'weak' fit means the factors explain little, so read "
                                 "that stock's split with caution."),
}


SECTION_TABS = {"rates-regime": "US 10Y regime", "policy": "Policy & short rates", "decomp": "Rate decomposition",
                "curve": "Curve regimes", "cross": "Cross-asset", "equities": "Equities", "gold": "Gold", "fx": "FX",
                "storm": "Bonds · stocks · oil", "factors": "AI trade factor flows"}



XMEAN = {  # (stocks up, yields up, dollar up)
    (0, 0, 0): "Growth scare with easing priced — defensive, but the dollar is not acting as a haven",
    (0, 0, 1): "Classic risk-off — money runs to Treasuries and the dollar",
    (0, 1, 0): "Stagflation-type shock — rates up, stocks down, dollar weak; hardest mix for balanced portfolios",
    (0, 1, 1): "Tightening shock — higher yields and a stronger dollar squeeze risk assets",
    (1, 0, 0): "Easy-money risk-on — falling yields and a weak dollar lift global assets",
    (1, 0, 1): "Lower yields lift stocks while the dollar stays firm — US-led, disinflationary rally",
    (1, 1, 0): "Global reflation — growth up, yields up, dollar down",
    (1, 1, 1): "US growth boom — stocks, yields and dollar all up; watch financial conditions tighten",
}
CURVE_MEAN = ["Short-end yields falling faster: rate cuts being priced",
              "Long-end yields falling faster: growth or inflation outlook fading, demand for duration",
              "Long-end yields rising faster: term premium, inflation or supply worries",
              "Short-end yields rising faster: rate hikes being priced",
              "Short end down, long end up: easing, but with inflation or supply concerns",
              "Short end up, long end down: tightening that the market expects to hurt growth"]


def _st(labels, colors, meanings):
    return [dict(label=l, color=c, meaning=m) for l, c, m in zip(labels, colors, meanings)]


def block_states():
    return {
        "r10-chart": [
            dict(label="Direction + vol expanding + positioning rising", color=C["yellow"],
                 meaning="All three agree: the strongest, most persistent trends"),
            dict(label="Direction + vol contracting", color=C["blue"],
                 meaning="Trend without conviction: slow grind, easy to reverse"),
            dict(label="Vol expanding, positioning falling", color=C["purple"],
                 meaning="Shake-out: crowded trades being cut, expect sharp counter-moves"),
            dict(label="All contracting / falling", color=C["gray"], meaning="Quiet range: no regime to lean on")],
        "gold-chart": [
            dict(label="Direction + vol expanding + positioning rising", color=C["yellow"],
                 meaning="All three agree: the strongest, most persistent trends"),
            dict(label="Direction + vol contracting", color=C["blue"],
                 meaning="Trend without conviction: slow grind, easy to reverse"),
            dict(label="Vol expanding, positioning falling", color=C["purple"],
                 meaning="Shake-out: crowded longs or shorts being cut"),
            dict(label="All contracting / falling", color=C["gray"], meaning="Quiet range: no regime to lean on")],
        "curve-ribbons": _st(CURVE_REG, CURVE_COL, CURVE_MEAN),
        "curve-matrix": _st(CURVE_REG, CURVE_COL, CURVE_MEAN),
        "xasset-timeline": _st(XREG, XCOL, [XMEAN[((i >> 2) & 1, (i >> 1) & 1, i & 1)] for i in range(8)]),
        "eq-stockbond": _st(QUAD, QUAD_COL, ["Easing helps both: liquidity-driven market",
                                             "Growth up, rates up: risk-on",
                                             "Flight to quality: bonds hedge stocks",
                                             "Rates or inflation shock: bonds fail to hedge"]),
        "cf-fed": _st(["Tight on inflation & loose on growth", "Not both"], ["#F2CF5B", "#1a1f26"],
                      ["Rare mix (1994, 2005–06, now): stress concentrates in weak balance sheets, the broad economy holds up",
                       "Policy is either clearly tight or clearly loose against both yardsticks"]),
        "cf-credit": _st(["Broad widening (≥ 75%)", "Mixed", "Broad tightening (≤ 25%)"], ["#FF5A5F", C["gray"], "#3DDC84"],
                         ["Stress spreading across ratings — contagion risk",
                          "Some tiers wider, some tighter — stress is isolated",
                          "Credit improving across the board — supportive for risk"]),
        "cf-rotation": _st(["ROTATION", "RISK-OFF", "MELT-UP", "IN BETWEEN"], ["#3DDC84", "#FF5A5F", "#5B9DFF", "#F2CF5B"],
                           ["Sectors move independently: money changes seats, index can stay calm",
                            "Everything sells together: macro de-risking",
                            "Everything rallies together: momentum / liquidity chase",
                            "No clear regime"]),
        "fx-breadth": _st(["BASE-DRIVEN", "BASE + STRESS", "OTHERS MOVING", "QUIET / MIXED"],
                          ["#3DDC84", "#FF5A5F", "#FF9F4A", "#b0bec5"],
                          ["A genuine dollar trend: it beats (or loses to) almost every currency",
                           "Dollar move is broad, but other currencies are also swinging hard — stressed FX",
                           "The other currencies, not the dollar, are driving moves",
                           "Small, mixed moves: no FX theme"]),
        "storm-covr": _st(["HIGH COV (> 0.6)", "NEUTRAL", "LOW COV (< 0.3)"], [STORM_PURPLE, STORM_GRAY, STORM_YELLOW],
                          ["One macro factor drives bonds, stocks and oil — diversification breaks down",
                           "Partial linkage", "Each asset trades its own story — diversification works"]),
        "storm-natr": _st(NATR_TXT[::-1], NATR_COL[::-1],
                          ["Volatility high and still rising: stress in progress",
                           "Volatility high but fading: stress passing its peak",
                           "Volatility low but turning up: early warning that calm is ending",
                           "Volatility low and falling: calm, trends can persist"]),
        "storm-cso": _st(["Bonds beating both", "Mixed", "Bonds lagging both"], [C["green"], STORM_GRAY, C["red"]],
                         ["Defensive tone: bonds outperforming stocks and oil",
                          "No clear leadership", "Risk-on or inflation tone: stocks and/or oil ahead of bonds"]),
        "storm-pema": _st(["GREEN", "RED"], ["#3DDC84", "#FF5A5F"],
                          ["Price stretched above its 20-day trend more than usual: uptrend in force",
                           "Price below its trend more than usual: downtrend in force"]),
    }


def apply_public_text(sections):
    import re
    states = block_states()
    pat = re.compile(r"\s*·?\s*(ports? of your Pine[^·]*|method: Capital Flows[^·]*)", re.I)
    for s in sections:
        t = SECTION_TEXT.get(s["id"])
        if t:
            s.update(t)
        if s["id"] in SECTION_TABS:
            s["tab"] = SECTION_TABS[s["id"]]

        def fix(b):
            if b.get("source"):
                b["source"] = pat.sub("", b["source"]).strip(" ·")
            for k, v in BLOCK_TEXT.get(b.get("id"), {}).items():
                b[k] = v
            if b.get("id") in states:
                b["states"] = states[b["id"]]
            if b.get("type") == "switch":
                for o in b["options"]:
                    for x in o["blocks"]:
                        fix(x)
                        if x["type"] == "chart" and not x.get("read"):
                            x["read"] = ("Bars split the stock's 5-day return into market, sector, sub-industry and "
                                         "company-specific (magenta) flows; the white line is the actual return. Large "
                                         "magenta bars mean the stock is moving on its own news. Middle pane: betas — "
                                         "a sector beta well above 1 means the stock amplifies its sector's moves.")
                        if x["type"] == "table" and not x.get("read"):
                            x["read"] = ("YTD shows which flow has driven the year; compare 5d with 21d to see whether "
                                         "the recent driver is new.")
        for b in s["blocks"]:
            fix(b)
    return sections


# ----------------------------------------------------------------------------
# Point-form briefs: Indicator · Now (live) · Why it matters · Outcomes
# ----------------------------------------------------------------------------
BRIEF = {
    # 01 rates regime
    "r10-dials": dict(ind="Three regime gauges on the US 10Y: volatility, positioning pressure, direction",
                      why="The biggest rate moves come when all three point the same way"),
    "r10-chart": dict(ind="US 10Y yield · MOVE-index volatility impulse · hedging premium (implied − realized vol) · "
                          "10-day move ÷ volatility",
                      why="Rates set the discount rate for every asset; a regime change here spreads everywhere"),
    # 02 policy
    "fedwatch": dict(ind="Fed funds futures: probability of each rate range after each FOMC meeting",
                     why="Shows how many hikes or cuts are priced, and how sure the market is",
                     out=["Most weight on higher ranges → hikes priced", "Most weight on lower ranges → cuts priced",
                          "Split rows → uncertain meeting: expect volatility around it"]),
    "ff-strip": dict(ind="Implied policy rate for each month, today vs 1 day / 1 week / 1 month ago",
                     why="The change in the path is what moves front-end yields and the dollar",
                     out=["Today above before → hikes added (hawkish repricing)",
                          "Today below before → cuts added (dovish repricing)"]),
    "cf-fed": dict(ind="Cyclical gap = fed funds − core CPI · Structural gap = fed funds − nominal GDP growth",
                   why="Tight on inflation but loose on growth = stress in weak borrowers while the economy holds up"),
    "cf-fed-t": dict(ind="Today's inputs and the two yes/no tests", why="Two YES = the regime is on"),
    # 03 decomp
    "curve-complex": dict(ind="Nominal, real (TIPS) and breakeven curves · today (solid) vs 1 month ago (dashed)",
                          why="Nominal = real + inflation; shows which part of the curve has moved",
                          out=["Real curve shifted most → growth / Fed story",
                               "Breakeven curve shifted most → inflation story"]),
    "curve-decomp": dict(ind="Each tenor's yield change split into real yield and breakeven",
                         why="Real-led rises tighten financial conditions; breakeven-led rises are an inflation scare",
                         out=["Mostly blue (real) → policy / growth driven", "Mostly copper (inflation) → inflation driven"]),
    "ratedecomp10": dict(ind="10Y yield change over 63 days = real-yield part + inflation part",
                         why="Tells you whether the 10Y is moving on growth / Fed or on inflation"),
    "ratedecomp10-t": dict(ind="The same split over every window", why="A driver flip between windows = the story is changing"),
    "ratedecomp5": dict(ind="5Y yield change over 63 days = real-yield part + inflation part",
                        why="Closer to the Fed outlook than the 10Y"),
    "ratedecomp5-t": dict(ind="The same split over every window",
                          why="Inflation driving the 5Y but not the 10Y = near-term price shock, not a long-run problem"),
    # 04 curve
    "curve-matrix": dict(ind="Regime of every spread pair on the nominal, real and breakeven curves (20 days)",
                         why="Agreement across cells = one story moving the whole curve"),
    "curve-trans": dict(ind="What the 2s10s regime turned into 20 trading days later, historically",
                        why="Base rates for the next regime, not a forecast"),
    "curve-ribbons": dict(ind="2s10s nominal, 5s30s real and 5s30s breakeven spreads with their regime underneath",
                          why="Long single-colour runs = persistent trend; fast flips = range-bound curve"),
    # 05 cross
    "xasset-timeline": dict(ind="Direction of S&P 500, 10Y yield and dollar (20-day move ÷ vol) → 8 regimes",
                            why="Names the macro trade the market is in today"),
    "cfr-cov": dict(ind="Vol-adjusted 20-day moves of S&P futures, 10Y yield, dollar · average |correlation| between them",
                    why="High linkage = one macro factor drives all three; diversification weakens",
                    out=["Avg |ρ| > 0.6 → one-factor market", "0.3–0.6 → moderate linkage", "< 0.3 → each asset trades its own story"]),
    "cfr-cov-t": dict(ind="20-day correlation matrix and vol-adjusted moves",
                      why="Green = move together, red = opposite; stronger colour = tighter link"),
    "cf-credit": dict(ind="Share of 7 rating tiers (AAA→CCC) with wider spreads than 5/20/60/120 days ago · HY spread · CCC−BB",
                      why="Shows whether credit stress has moved beyond the weakest borrowers"),
    "cf-credit-t": dict(ind="Tiers wider on each window, and the spread levels",
                        why="High diffusion + low HY level = early stage; high + high = late stage"),
    # 06 equities
    "eq-attr": dict(ind="S&P 500 futures 20-day return split into US, German, Japanese, UK 10Y yield moves + residual",
                    why="Shows whether stocks are trading on global rates or on their own news",
                    out=["Big coloured bars, high R² → rates-driven market", "Big grey residual → earnings / flows driven"]),
    "eq-attr-t": dict(ind="60-day betas and 20-day contributions per yield", why="Shows which country's yields matter most right now"),
    "eq-stockbond": dict(ind="20-day direction of stocks and bonds · who leads in vol terms · 2s10s regime",
                         why="Says whether bonds are hedging equities or falling with them"),
    "eq-sectors": dict(ind="Each sector's weighted contribution to the S&P 1-month return",
                       why="Shows whether the move is broad or carried by one or two sectors",
                       out=["One tall colour → narrow, fragile move", "Many small bars same sign → broad move"]),
    "eq-breadth": dict(ind="Share of 11 sector ETFs above their 50-day average · cross-sector dispersion",
                       why="Breadth confirms or contradicts the index; dispersion shows if sectors trade one story",
                       out=["High breadth → broad advance", "Low breadth with index up → narrow leadership",
                            "High dispersion → stock-picker's market", "Low dispersion → one macro driver"]),
    "eq-rrg": dict(ind="Sector relative strength vs S&P (x) and its momentum (y)",
                   why="Shows where each sector is in the leadership cycle",
                   out=["Top-right leading", "Bottom-right weakening", "Bottom-left lagging", "Top-left improving (next leaders)"]),
    "eq-csm": dict(ind="Tech (XLK) vol-adjusted 20-day momentum minus SPY, RSP and each sector",
                   why="Tech is the market's biggest weight; its lead or lag sets the index tone",
                   out=["Above zero → tech outperforming", "Lines falling through zero together → rotation out of tech"]),
    "eq-ranks": dict(ind="Tech's momentum gap vs every sector today", why="Green = tech ahead, red = behind"),
    "cf-rotation": dict(ind="Average pairwise correlation of the 11 S&P sectors (20 days) + S&P 20-day direction",
                        why="Separates money changing seats inside the market from money leaving it"),
    "cf-rotation-t": dict(ind="The four tests behind the regime", why="High and rising correlation with a falling index = risk-off"),
    # 07 gold
    "gold-dials": dict(ind="Three regime gauges on gold: volatility, positioning pressure, direction",
                       why="Gold's biggest moves come when all three agree"),
    "gold-chart": dict(ind="Gold futures · GVZ volatility impulse · hedging premium · 10-day move ÷ volatility",
                       why="Gold is the market's hedge against the dollar and real rates"),
    "gold-attr": dict(ind="Gold's 20-day move split into the dollar, real yields and a residual",
                      why="A growing residual means gold trades on flows (central banks, ETFs, geopolitics), not macro",
                      out=["Dollar / real-yield bars dominate → macro-driven", "Residual dominates → flow-driven"]),
    # 08 fx
    "fx-breadth": dict(ind="How many of 6 majors the dollar beat over a month · dollar's share of FX movement",
                       why="Separates a genuine dollar trend from moves in other currencies"),
    "fx-breadth-t": dict(ind="Each cross's move split into dollar strength and the other currency",
                         why="High dollar share across the board confirms a broad dollar move"),
    "fx-carry-attr": dict(ind="S&P 500 futures 20-day return split into carry FX (AUDJPY, MXNJPY, AUDUSD), dollar, USDJPY",
                          why="Large carry bars = stocks trading as a risk-appetite / funding story",
                          out=["Carry bars dominate → risk-appetite driven", "Grey residual dominates → FX not driving stocks"]),
    "fx-carry-attr-t": dict(ind="60-day betas and 20-day contributions per currency", why="Shows which FX pair matters most"),
    "fx-eurusd": dict(ind="EURUSD vs 2Y/5Y/10Y rate differentials (Germany − US)",
                      why="Rates explain FX over time; gaps between spot and differentials tend to close",
                      out=["Spot tracks differentials → rate-driven", "Spot diverges → dislocation or risk flows"]),
    "fx-usdjpy": dict(ind="USDJPY vs 2Y/5Y/10Y rate differentials (US − Japan)",
                      why="The yen leg of the global rate story",
                      out=["Spot tracks differentials → rate-driven", "Spot diverges → intervention / risk flows"]),
    "fx-gbpusd": dict(ind="GBPUSD vs 2Y/5Y/10Y rate differentials (UK − US)",
                      why="Sterling against the UK rate backdrop",
                      out=["Spot tracks differentials → rate-driven", "Spot diverges → UK-specific risk"]),
    "fx-audusd": dict(ind="AUDUSD modelled on commodities and equities",
                      why="The commodity currency: a global growth gauge",
                      out=["Small residual → explained by commodities / stocks", "Large residual → AUD-specific flows"]),
    # 09 bonds · stocks · oil
    "storm-covr": dict(ind="Average |correlation| of long-bond, S&P and crude futures (10 obs, EMA 2)",
                       why="When one factor drives all three, bonds stop diversifying a portfolio"),
    "storm-cov": dict(ind="Vol-adjusted 20-day moves of long-bond, S&P and crude futures",
                      why="Shows which of the three is trending hardest, on a comparable scale",
                      out=["Lines far apart in opposite directions → strong relative trends", "Lines bunched near zero → no trend"]),
    "storm-cov-mx": dict(ind="20-day correlation matrix", why="Green = move together, red = opposite"),
    "storm-natr": dict(ind="Long-bond ATR rescaled to −1…+1 within its range, and its slope",
                       why="Bond volatility leads cross-asset volatility"),
    "storm-natr-ladder": dict(ind="The same volatility state on horizons from 5 to 50 days",
                              why="Short horizons turning first is how a volatility regime change starts"),
    "storm-cso": dict(ind="Long-bond momentum minus S&P and minus crude momentum (vol-adjusted)",
                      why="Bonds beating both = defensive market; lagging both = risk-on or inflation tone"),
    "storm-pema": dict(ind="Price vs its 20-day trend, scaled by usual distance · price that flips it tomorrow",
                       why="The closer the flip level, the more fragile the trend"),
    "storm-csmom": dict(ind="S&P momentum minus each future's (top) · price correlation with each (bottom)",
                        why="Falling correlation with Nasdaq or Russell = leadership splitting inside the market",
                        out=["Above zero → S&P ahead of that future", "Below zero → that future leading"]),
    # 10 factors
    "factor-overview": dict(ind="21-day return of each AI-trade stock and its company-specific part",
                            why="Large idiosyncratic part = the stock moves on its own news, not the trade",
                            out=["Biggest flow 'Market' → riding the index", "'Idiosyncratic' → stock-specific story",
                                 "'Weak' fit → low confidence in the split"]),
}
FACTOR_BRIEF = dict(ind="5-day return split into market (SPY), sector, sub-industry and company-specific flows · rolling betas · R²",
                    why="Tells you whether the stock is moving with the AI trade or on its own",
                    out=["Magenta (idiosyncratic) bars large → own news", "Sector beta > 1 → amplifies its sector",
                         "R² falling → factors losing grip, stock decoupling"])
DROP_BLOCKS = {"corridor"}


def _now_text(b, dials):
    c = b.get("current")
    if isinstance(c, dict) and c.get("name"):
        return c["name"]
    if b.get("type") == "transitions" and isinstance(c, str):
        return f"{c} · {b.get('days', '?')} days in regime"
    if b.get("type") == "dials":
        return " · ".join(f"{i['title'].lower()} {i['state'].lower()}" for i in b["items"])
    if b.get("id") in ("r10-chart", "gold-chart") and dials:
        return dials
    if b.get("type") == "fedwatch" and b.get("rows"):
        r = b["rows"][0]
        return f"Next meeting {r['meeting']}: implied rate after {r['rate_after']:.2f}%"
    return None


def apply_briefs(sections):
    for s in sections:
        s["blocks"] = [b for b in s["blocks"] if b.get("id") not in DROP_BLOCKS]
        dials = next((_now_text(b, None) for b in s["blocks"] if b.get("type") == "dials"), None)

        def one(b, spec):
            if not spec:
                return
            brief = [["Indicator", spec["ind"]]]
            now = _now_text(b, dials)
            if now:
                brief.append(["Now", now])
            brief.append(["Why it matters", spec["why"]])
            if spec.get("out") and not b.get("states"):
                brief.append(["Outcomes", " · ".join(spec["out"])])
            b["brief"] = brief
            b.pop("read", None)

        for b in s["blocks"]:
            one(b, BRIEF.get(b.get("id")))
            if b.get("type") == "switch":
                for o in b["options"]:
                    for x in o["blocks"]:
                        one(x, FACTOR_BRIEF if x["type"] == "chart" else
                            dict(ind="5d / 21d / YTD contribution of each flow, and betas",
                                 why="Compare 5d with 21d to see whether the driver is new"))
    return sections


def main():
    t0 = time.time()
    old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    old_secs = {s["id"]: s for s in old.get("sections", [])}
    print("Fetching…")
    cache = os.environ.get("MM_CACHE")          # local dev only: reuse one fetch across builds
    if cache and Path(cache).exists():
        import pickle
        R, errors = pickle.loads(Path(cache).read_bytes())
    else:
        R, errors = fetch_all()
        if cache:
            import pickle
            Path(cache).write_bytes(pickle.dumps((R, errors)))
    print(f"  fetched {len(R)} series in {time.time() - t0:.0f}s ({len(errors)} errors)")

    sections, stale = [], []
    ctx = {}

    def build(sec_id, fn, *args):
        try:
            out = fn(*args)
            sec, extra = (out if isinstance(out, tuple) else (out, None))
            sections.append(sec)
            return extra
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            stale.append(sec_id)
            if sec_id in old_secs:
                s = dict(old_secs[sec_id])
                s["stale"] = True
                sections.append(s)
            return None

    ctx["rates"] = build("rates-regime", sec_rates_regime, R)
    build("policy", sec_policy, R)
    build("decomp", sec_decomp, R)
    ctx["curve"] = build("curve", sec_curve, R)
    ctx["cross"] = build("cross", sec_cross, R, R.get("fred:DGS10"))
    ctx["eq"] = build("equities", sec_equities, R, ctx["curve"])
    ctx["gold"] = build("gold", sec_gold, R)
    build("fx", sec_fx, R)
    ctx["storm"] = build("storm", sec_storm, R)
    try:
        parts, ctx["cf"] = sec_cfmodels(R)
        for sec_ in sections:
            bl = sec_["blocks"]
            sec_["blocks"] = [x for x in bl if x["type"] != "note"] + parts.get(sec_["id"], []) + \
                [x for x in bl if x["type"] == "note"]
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        ctx["cf"] = None
    try:
        extra = RC.blocks(R, sys.modules[__name__])
        for sec_ in sections:
            if sec_.get("stale"):
                continue
            bl = sec_["blocks"]
            sec_["blocks"] = [x for x in bl if x["type"] != "note"] + extra.get(sec_["id"], []) + \
                [x for x in bl if x["type"] == "note"]
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    build("factors", sec_factors, R)

    try:
        tape = summary(ctx["rates"], ctx["curve"], ctx["cross"], ctx["gold"], R, ctx.get("eq"), ctx.get("storm"), ctx.get("cf"))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        tape = None

    if not [s for s in sections if not s.get("stale")]:
        print("Every section failed — keeping the previous data.json", file=sys.stderr)
        sys.exit(1)

    order = ["rates-regime", "policy", "decomp", "curve", "cross", "equities", "gold", "fx", "storm", "factors"]
    sections.sort(key=lambda s: order.index(s["id"]))
    apply_public_text(sections)
    apply_briefs(sections)
    now = dt.datetime.now(dt.timezone.utc)
    data_to = last_date(R["fred:DGS10"]) if "fred:DGS10" in R else old.get("data_to")
    try:
        memo = MEMO.build(R, sections, data_to, old.get("memo"))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        memo = old.get("memo")
    data = dict(
        updated=now.strftime("%Y-%m-%dT%H:%MZ"),
        data_to=data_to, memo=memo,
        tape=tape, sections=sections, stale=stale,
        failed_sources=sorted(k for k in errors if not k.startswith("zq:")),
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    print(f"Wrote {OUT} ({OUT.stat().st_size / 1e6:.2f} MB) in {time.time() - t0:.0f}s; stale: {stale or 'none'}")


if __name__ == "__main__":
    main()
