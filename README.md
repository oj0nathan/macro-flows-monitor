# Macro Flows Monitor

A free, auto-refreshing macro dashboard: rate regimes, the priced Fed path, real/inflation decomposition, curve regimes, cross-asset linkage, gold and FX rate-differential models, Fed liquidity and corporate credit. Charts are draggable and zoomable (TradingView Lightweight Charts).

**Live:** https://oj0nathan-macro-flows-monitor.vercel.app

## How it works

```
GitHub Actions (every 3h) ──> scripts/build.py ──> public/data.json ──commit──> Vercel redeploys public/
```

- `scripts/build.py` pulls free data, runs the models and writes `public/data.json`. If one source fails, that section keeps its last good data and is flagged as stale on the page.
- `public/` is a static site (`index.html`, `app.js`, `style.css`). No build step.
- `config/fomc.json` holds FOMC decision dates. Add the next year's dates when the Fed publishes them.

## Data sources (all free, no API keys)

| Source | Used for |
|---|---|
| FRED (St. Louis Fed) | US nominal yields, TIPS real yields, EFFR, SOFR, IORB, target range |
| Yahoo Finance | MOVE, GVZ, S&P 500, DXY, gold, oil, copper, FX, fed funds futures (ZQ) |
| CFTC Commitments of Traders | 10Y leveraged-fund positioning, gold managed-money positioning |
| Bank of England | Gilt nominal yields and implied inflation (UK real yields) |
| Deutsche Bundesbank | German government bond yields |
| Japan Ministry of Finance | JGB yields |

Free-data proxies are named on each chart: the MOVE/GVZ implied-vol indices and the implied-minus-realized premium stand in for single-tenor options skew and dealer flows; TIPS breakevens stand in for inflation swaps; AUDUSD uses a commodity-FX model because Australian yields are not free daily.

## Run locally

```powershell
pip install -r requirements.txt
python scripts/build.py
python -m http.server 8765 --directory public
```

Then open http://localhost:8765.

Research and education only, not investment advice.
