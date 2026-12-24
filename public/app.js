/* Macro Flows Monitor — renders public/data.json.
   Time-series charts use TradingView Lightweight Charts v5 (drag to pan, zoom, synced panes). */
(() => {
  "use strict";
  const LC = window.LightweightCharts;
  const DAY = 86400;
  const el = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null) continue;
      if (k === "class") n.className = v;
      else if (k === "style") n.style.cssText = v;
      else if (k === "html") n.innerHTML = v;
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v);
    }
    for (const c of kids.flat()) if (c != null) n.append(c.nodeType ? c : document.createTextNode(String(c)));
    return n;
  };
  const fmtNum = (v, d = 2) => (v == null || !isFinite(v) ? "–" : Number(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }));
  const sgn = (v, d = 0, unit = "") => (v == null ? "–" : (v > 0 ? "+" : v < 0 ? "−" : "") + fmtNum(Math.abs(v), d) + unit);
  const dayStr = (t) => new Date(t * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
  const alpha = (hex, a) => hex + Math.round(a * 255).toString(16).padStart(2, "0");
  const decimalsOf = (data) => {
    let d = 0;
    for (let i = Math.max(0, data.length - 30); i < data.length; i++) {
      const s = String(data[i][1]); const p = s.indexOf(".");
      if (p >= 0) d = Math.max(d, s.length - p - 1);
    }
    return Math.min(d, 4);
  };

  // ---------------------------------------------------------------- point-form description
  // Takeaway is always visible; method and reading guide fold away (the printed pack shows them all).
  function story(b) {
    const st = b.story;
    const ul = (items) => el("ul", {}, ...items.map((x) => el("li", {}, x)));
    const read = [];
    if (b.states) read.push(el("div", { class: "states" }, ...b.states.map((x) =>
      el("div", { class: "st" }, el("i", { style: `--c:${x.color}` }), el("b", {}, x.label), el("span", {}, x.meaning)))));
    if (st.read.length) read.push(ul(st.read));
    const more = [
      el("div", { class: "sy-c" }, el("h4", {}, "What we ran"), ul(st.ran)),
      el("div", { class: "sy-c sy-r" }, el("h4", {}, "How to read"), ...read),
      st.why ? el("div", { class: "sy-c sy-w" }, el("h4", {}, "Why it matters"), el("p", {}, st.why)) : null];
    return el("div", { class: "story" + (b.states ? " keyed" : "") },
      el("div", { class: "sy-t" }, el("h4", {}, "Takeaway"), ul(st.take)),
      PACK ? el("div", { class: "sy-more" }, ...more)
        : el("details", {}, el("summary", {}, "How it works and how to read it"), el("div", { class: "sy-more" }, ...more)));
  }

  // ---------------------------------------------------------------- card shell
  function card(b, extraHead) {
    const c = el("div", { class: "card" + (b.wide ? " wide" : ""), id: b.id });
    const info = b.info ? el("div", { class: "info", hidden: "" }, b.info) : null;
    const btn = b.info ? el("button", { class: "info-btn", type: "button", "aria-expanded": "false", title: "What this shows",
      onclick: (e) => { const open = info.hidden; info.hidden = !open; e.currentTarget.setAttribute("aria-expanded", String(open)); } }, "i") : null;
    const left = el("div", { class: "head-l" }, b.title ? el("h3", {}, b.title) : null,
      b.current ? el("span", { class: "pill", style: `--c:${b.current.color}` }, b.current.name + (b.current.days != null ? ` · ${b.current.days}d` : "")) : null,
      extraHead || null);
    c.append(el("div", { class: "head" }, left, btn));
    if (b.story) c.append(story(b));
    if (info) c.append(info);
    return c;
  }
  const source = (b) => (b.source ? el("div", { class: "src" }, "Source: " + b.source) : null);

  // ---------------------------------------------------------------- time-series chart
  const charts = [];
  // ?pack = printable intelligence pack: one block per 16:9 page, always laid out at desktop width
  const PACK = new URLSearchParams(location.search).has("pack");
  const MOBILE = !PACK && window.matchMedia("(max-width: 640px)").matches;
  if (PACK) { const vp = document.querySelector('meta[name="viewport"]'); if (vp) vp.content = "width=1320"; }
  // Desktop: charts drawn 35% taller than their spec. Phone: shorter, so a chart fits on one screen.
  const SCALE = MOBILE ? 0.82 : 1.35;
  const paneH = (h) => (MOBILE ? Math.max(Math.round(h * SCALE), h < 60 ? 30 : 90) : Math.round(h * SCALE));
  function chartBlock(b) {
    b = { ...b, wide: true, panes: b.panes.map((p) => ({ ...p, height: paneH(p.height || 200) })) };
    const c = card(b);
    const legend = el("div", { class: "legend" });
    const wrap = el("div", { class: "chartwrap" });
    const box = el("div", { class: "chartbox" });
    const total = b.panes.reduce((a, p) => a + (p.height || 200), 0);
    if (!PACK) box.style.height = total + "px";
    wrap.append(box, el("div", { class: "hint" }, MOBILE ? "drag · pinch to zoom" : "drag · click+scroll to zoom · double-click to reset"));
    c.append(legend, wrap);
    const src = source(b); if (src) c.append(src);

    const chart = LC.createChart(box, {
      autoSize: true,
      layout: { background: { type: "solid", color: "transparent" }, textColor: "#8a94a0", fontFamily: "JetBrains Mono, Consolas, monospace", fontSize: MOBILE ? 10 : 12.5,
        panes: { separatorColor: "#1d2229", separatorHoverColor: "#4c9aff55", enableResize: true },
        attributionLogo: true },
      grid: { vertLines: { color: "#0e1115" }, horzLines: { color: "#0e1115" } },
      rightPriceScale: { borderColor: "#1d2229" },
      leftPriceScale: { borderColor: "#1d2229", visible: false },
      timeScale: { borderColor: "#1d2229", rightOffset: 3, minBarSpacing: 0.05 },
      crosshair: { mode: 0 },
      handleScroll: { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
      handleScale: { mouseWheel: false, pinch: true, axisPressedMouseMove: { time: true, price: true }, axisDoubleClickReset: true },
    });

    // Wheel zoom only after the user clicks into the chart, so the page still scrolls normally.
    box.addEventListener("mousedown", () => chart.applyOptions({ handleScale: { mouseWheel: true } }));
    box.addEventListener("mouseleave", () => chart.applyOptions({ handleScale: { mouseWheel: false } }));

    const legendItems = []; // {name,color,kind,lookup(time)->string}
    let lastTime = 0;
    let usesLeftByPane = {};

    b.panes.forEach((pane, pi) => {
      pane.series.forEach((s) => {
        if (s.type === "band") {
          const ser = chart.addSeries(LC.HistogramSeries, {
            priceScaleId: "band" + pi, lastValueVisible: false, priceLineVisible: false, base: 0,
            autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 1 } }),
            crosshairMarkerVisible: false,
          }, pi);
          ser.priceScale().applyOptions({ scaleMargins: { top: 0, bottom: 0 }, visible: false });
          const cols = s.colors.map((x) => alpha(x, 0.36));
          ser.setData(s.data.map(([d, v]) => ({ time: d * DAY, value: 1, color: cols[v] })));
          const map = new Map(s.data.map(([d, v]) => [d * DAY, v]));
          lastTime = Math.max(lastTime, s.data.length ? s.data[s.data.length - 1][0] * DAY : 0);
          const key = JSON.stringify([s.labels, s.data.slice(-10)]);
          if (!legendItems.some((x) => x.key === key))
            legendItems.push({ kind: "band", key, prefix: pane.title || "", labels: s.labels, colors: s.colors, lookup: (t) => map.get(t), last: s.data.length ? s.data[s.data.length - 1][1] : null });
          return;
        }
        if (s.type === "stack") {
          const n = s.components.length;
          const maps = s.components.map((cpt) => new Map(cpt.data.map(([d, v]) => [d, v])));
          const days = [...new Set(s.components.flatMap((cpt) => cpt.data.map((x) => x[0])))].sort((a, b) => a - b);
          // Draw cumulative layers outermost first so inner layers paint over them.
          for (const sign of [1, -1]) {
            for (let k = n - 1; k >= 0; k--) {
              const ser = chart.addSeries(LC.HistogramSeries, { lastValueVisible: false, priceLineVisible: false, base: 0,
                priceFormat: { type: "price", precision: 2, minMove: 0.01 } }, pi);
              const data = [];
              for (const d of days) {
                let cum = 0;
                for (let j = 0; j <= k; j++) { const v = maps[j].get(d); if (v != null && Math.sign(v) === sign) cum += v; }
                data.push({ time: d * DAY, value: cum, color: alpha(s.components[k].color, 0.85) });
              }
              ser.setData(data);
            }
          }
          s.components.forEach((cpt, j) => legendItems.push({ kind: "box", name: cpt.name, color: cpt.color, dec: 2,
            lookup: (t) => maps[j].get(t / DAY), last: cpt.data.length ? cpt.data[cpt.data.length - 1][1] : null }));
          if (days.length) lastTime = Math.max(lastTime, days[days.length - 1] * DAY);
          return;
        }
        const scale = s.scale === "left" ? "left" : "right";
        if (scale === "left") usesLeftByPane[pi] = true;
        const dec = decimalsOf(s.data);
        const common = { color: s.color, lineWidth: s.width ? Math.min(s.width, MOBILE ? 1.4 : 9) : MOBILE ? 1.7 : 2.2, priceScaleId: scale, lastValueVisible: true,
          priceLineVisible: false, priceFormat: { type: "price", precision: dec, minMove: Math.pow(10, -dec) },
          title: "" };
        let ser;
        if (s.type === "hist") {
          ser = chart.addSeries(LC.HistogramSeries, { priceScaleId: scale, lastValueVisible: true, priceLineVisible: false, base: 0,
            priceFormat: { type: "price", precision: dec, minMove: Math.pow(10, -dec) } }, pi);
          ser.setData(s.data.map(([d, v]) => ({ time: d * DAY, value: v, color: alpha(v < 0 && s.neg ? s.neg : s.color, 0.8) })));
          const map = new Map(s.data.map(([d, v]) => [d * DAY, v]));
          if (s.data.length) lastTime = Math.max(lastTime, s.data[s.data.length - 1][0] * DAY);
          legendItems.push({ kind: "box", name: s.name, color: s.color, dec, lookup: (t) => map.get(t), last: s.data.length ? s.data[s.data.length - 1][1] : null });
          return;
        }
        if (s.type === "area") ser = chart.addSeries(LC.AreaSeries, { ...common, lineColor: s.color, topColor: alpha(s.color, 0.35), bottomColor: alpha(s.color, 0.02) }, pi);
        else ser = chart.addSeries(LC.LineSeries, { ...common, lineType: s.step ? 1 : 0, lineStyle: s.dash ? 2 : 0 }, pi);
        ser.setData(s.data.map(([d, v]) => ({ time: d * DAY, value: v })));
        if (s.invert) ser.priceScale().applyOptions({ invertScale: true });
        (s.levels || []).forEach((lv) => ser.createPriceLine({ price: lv.price, color: alpha(lv.color, 0.7), lineWidth: 1, lineStyle: 2, axisLabelVisible: !MOBILE }));
        if (s.zero) ser.createPriceLine({ price: 0, color: "#5c6878", lineWidth: 1, lineStyle: 2, axisLabelVisible: false });
        const map = new Map(s.data.map(([d, v]) => [d * DAY, v]));
        if (s.data.length) lastTime = Math.max(lastTime, s.data[s.data.length - 1][0] * DAY);
        legendItems.push({ kind: "line", name: s.name + (s.invert ? " ⇅" : ""), color: s.color, dec, lookup: (t) => map.get(t),
          last: s.data.length ? s.data[s.data.length - 1][1] : null });
      });
    });
    // phones: keep the second axis hidden to give the plot the width (values stay in the legend)
    if (Object.keys(usesLeftByPane).length && !MOBILE) chart.applyOptions({ leftPriceScale: { visible: true } });
    // pane heights + titles
    const panesApi = chart.panes();
    const titles = [];
    let top = 0;
    b.panes.forEach((p, i) => {
      // proportional stretch keeps small ribbon panes small once the chart lays out
      if (panesApi[i] && p.height) { if (panesApi[i].setStretchFactor) panesApi[i].setStretchFactor(p.height); else panesApi[i].setHeight(p.height); }
      if (p.title) { const t = el("div", { class: "pane-title", style: `top:${top + i + 4}px` }, p.title); titles.push([i, t]); wrap.append(t); }
      top += p.height || 200;
    });
    // snap titles to the real pane positions once the chart has laid out
    const placeTitles = () => {
      // pane rows are the tall <tr>s; 1px separator rows sit between them, the time axis is last
      const rows = [...box.querySelectorAll("table tr")];
      const tops = [], hts = []; const base = box.getBoundingClientRect().top;
      rows.slice(0, -1).forEach((r) => { const rc = r.getBoundingClientRect(); if (rc.height > 4) { tops.push(rc.top - base); hts.push(rc.height); } });
      if (tops.length < b.panes.length) return;
      let lw = 0; try { lw = chart.priceScale("left").width() || 0; } catch (e) { lw = 0; }
      titles.forEach(([i, t]) => { const mini = hts[i] < 30; t.classList.toggle("mini", mini); t.style.top = (tops[i] + (mini ? 2 : 4)) + "px"; t.style.left = (lw + 6) + "px"; });
    };
    [60, 400, 1500].forEach((ms) => setTimeout(placeTitles, ms));
    new ResizeObserver(placeTitles).observe(box);
    // charts first drawn while hidden (dropdown options) re-place their titles once they come into view
    new IntersectionObserver((ents) => { if (ents.some((e) => e.isIntersecting)) setTimeout(placeTitles, 50); }).observe(box);

    const renderLegend = (t) => {
      legend.innerHTML = "";
      legend.append(el("span", { class: "date" }, t ? dayStr(t) : "latest"));
      for (const it of legendItems) {
        const v = t ? it.lookup(t) : it.last;
        if (it.kind === "band") {
          if (v == null) continue;
          legend.append(el("span", { class: "it" }, el("span", { class: "sw box", style: `--c:${it.colors[v]}` }), it.prefix && legendItems.filter((x) => x.kind === "band").length > 1 ? it.prefix : null, el("b", {}, it.labels[v])));
        } else {
          legend.append(el("span", { class: "it" }, el("span", { class: "sw" + (it.kind === "box" ? " box" : ""), style: `--c:${it.color}` }),
            it.name, el("b", {}, v == null ? "–" : fmtNum(v, it.dec))));
        }
      }
    };
    renderLegend(null);
    chart.subscribeCrosshairMove((p) => renderLegend(p && p.time ? p.time : null));

    const reset = () => {
      const from = lastTime - (b.window || 365) * DAY;
      try { chart.timeScale().setVisibleRange({ from, to: lastTime }); } catch (e) { console.warn("range", b.id, e.message); }
    };
    box.addEventListener("dblclick", reset);
    requestAnimationFrame(reset);
    charts.push(chart);
    return c;
  }

  // ---------------------------------------------------------------- dials
  function gauge(pct, color) {
    const r = 52, cx = 65, cy = 66;
    const a = Math.PI * (1 - Math.max(0, Math.min(100, pct)) / 100);
    const x = cx + r * Math.cos(a), y = cy - r * Math.sin(a);
    const large = 0;
    return `<svg viewBox="0 0 130 74" aria-hidden="true">
      <path d="M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx + r} ${cy}" fill="none" stroke="#1d2229" stroke-width="9" stroke-linecap="round"/>
      <path d="M ${cx - r} ${cy} A ${r} ${r} 0 ${large} 1 ${x.toFixed(1)} ${y.toFixed(1)}" fill="none" stroke="${color}" stroke-width="9" stroke-linecap="round"/>
      <text x="${cx}" y="${cy - 8}" text-anchor="middle" style="font-size:20px;font-weight:650;fill:#e6edf3">${pct}%</text></svg>`;
  }
  function dialsBlock(b) {
    const c = el("div", { class: "card wide", id: b.id });
    const lv = b.level;
    const val = lv.text != null ? lv.text : lv.fmt === "$" ? "$" + fmtNum(lv.value, 1) : fmtNum(lv.value, 3) + "%";
    const g = el("div", { class: "dials" },
      el("div", { class: "lvl" }, el("div", { class: "l" }, lv.name), el("div", { class: "big" }, val),
        el("div", { class: "l" }, "as of " + lv.asof), el("div", { class: "note" }, b.note)),
      ...b.items.map((it) => el("div", { class: "dial", style: `--c:${it.color}` },
        el("div", { class: "t" }, it.title), el("div", { html: gauge(it.strength, it.color) }),
        el("div", { class: "st" }, it.state), el("div", { class: "meta" }, it.meta || `impulse ${sgn(it.value, 2)} · ${it.days}d in regime`))));
    c.append(g);
    if (b.story && !PACK) c.append(story(b));     // in the pack the gauges sit beside the chart that carries the description
    return c;
  }

  // ---------------------------------------------------------------- fedwatch table
  function fedwatchBlock(b) {
    const c = card({ ...b, wide: true });
    // phones: drop rate ranges that never reach 2% at any meeting
    const buckets = MOBILE ? b.buckets.filter((k) => k.now || b.rows.some((r) => (r.dist[String(k.step)] || 0) >= 2)) : b.buckets;
    const head = el("tr", {}, el("th", { class: "lft" }, "Meeting"),
      ...buckets.map((k) => el("th", { class: k.now ? "now" : "" }, k.label, k.now ? el("span", { class: "s" }, "(now)") : null)));
    const rows = b.rows.map((r) => {
      const max = Math.max(...Object.values(r.dist));
      const mt = MOBILE ? r.meeting.replace(/, 20(\d\d)$/, " '$1") : r.meeting;
      return el("tr", {}, el("td", { class: "lft" }, mt, el("span", { class: "s" }, `${r.contract} @ ${fmtNum(r.price, 3)} · rate after ${fmtNum(r.rate_after, 3)}%`)),
        ...buckets.map((k) => {
          const p = r.dist[String(k.step)];
          if (p == null || p < 0.05) return el("td", { style: "color:#5c6878" }, "–");
          const a = 0.12 + 0.6 * (p / 100);
          return el("td", { style: `background:${p === max ? "rgba(76,154,255," + a + ")" : "rgba(76,154,255," + a * 0.6 + ")"};color:#e6edf3;${p === max ? "font-weight:650" : ""}` }, fmtNum(p, 1) + "%");
        }));
    });
    c.append(el("div", { class: "tblwrap" }, el("table", { class: "t" }, el("thead", {}, head), el("tbody", {}, rows))));
    c.append(el("div", { class: "src", style: "color:#8b98a8" }, b.note));
    c.append(source(b));
    return c;
  }

  // ---------------------------------------------------------------- SVG helpers
  const NS = "http://www.w3.org/2000/svg";
  const svgEl = (tag, attrs = {}, text) => { const n = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); if (text != null) n.textContent = text; return n; };
  function niceTicks(min, max, n = 5) {
    const span = max - min || 1; const step0 = span / n; const mag = Math.pow(10, Math.floor(Math.log10(step0)));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= n) || mag * 10;
    const out = []; for (let v = Math.ceil(min / step) * step; v <= max + 1e-9; v += step) out.push(+v.toFixed(6)); return out;
  }
  function toggles(keys, active, onPick) {
    const t = el("div", { class: "toggles" });
    keys.forEach((k) => t.append(el("button", { type: "button", class: k === active ? "on" : "", onclick: (e) => {
      t.querySelectorAll("button").forEach((x) => x.classList.remove("on")); e.currentTarget.classList.add("on"); onPick(k);
    } }, k)));
    return t;
  }

  // Draw an SVG at the holder's real pixel width (no stretching), redraw when the width changes.
  function fitDraw(holder, fn) {
    let lastW = 0;
    const go = (force) => {
      const w = Math.round(holder.clientWidth);
      if (!w || (!force && Math.abs(w - lastW) < 4)) return;
      lastW = w; holder.innerHTML = ""; holder.append(fn(w));
    };
    new ResizeObserver(() => go(false)).observe(holder);
    return () => go(true);
  }
  const mkSvg = (W, H) => svgEl("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, style: "display:block;max-width:100%" });
  const CH = 6.6; // approx width of one 11px mono character

  // ---------------------------------------------------------------- strip (policy path bars)
  function stripBlock(b) {
    let win = b.default;
    const holder = el("div", { class: "svgfit" });
    const c = card(b, toggles(Object.keys(b.before), win, (k) => { win = k; redraw(); }));
    c.append(holder, source(b));
    const redraw = fitDraw(holder, (W) => {
      const narrow = W < 520;
      const H = narrow ? 230 : 260, L = 38, B = 34, T = 34;
      const before = b.before[win];
      const vals = [...b.now, ...before].filter((v) => v != null);
      const lo = Math.min(...vals) - 0.1, hi = Math.max(...vals) + 0.05;
      const y = (v) => T + (H - T - B) * (1 - (v - lo) / (hi - lo));
      const n = b.categories.length, bw = (W - L - 4) / n;
      const w = Math.min(bw * 0.62, 30);
      const lab = (s) => narrow ? s.slice(0, 3) : s;                       // "Dec'26" -> "Dec" on phones
      const step = Math.max(1, Math.ceil((lab(b.categories[0]).length * CH + 8) / bw));
      const vstep = Math.max(1, Math.ceil((5 * CH + 6) / bw));
      const svg = mkSvg(W, H);
      niceTicks(lo, hi, 4).forEach((t) => { svg.append(svgEl("line", { x1: L, x2: W, y1: y(t), y2: y(t), class: "ax" })); svg.append(svgEl("text", { x: L - 4, y: y(t) + 3, "text-anchor": "end" }, t.toFixed(2))); });
      let lastYr = null;
      b.categories.forEach((cat, i) => {
        const cx = L + (i + 0.5) * bw, x = cx - w / 2;
        const p = before[i], v = b.now[i];
        const anc = i === n - 1 && bw < 5 * CH ? "end" : "middle", tx = anc === "end" ? cx + w / 2 + 2 : cx;
        if (p != null) svg.append(svgEl("rect", { x: x - 2, y: y(p), width: w + 4, height: H - B - y(p), fill: "#5B9DFF", opacity: 0.18, rx: 2 }));
        if (v != null) {
          svg.append(svgEl("rect", { x, y: y(v), width: w, height: H - B - y(v), fill: "#5B9DFF", opacity: 0.85, rx: 2 }));
          if (i % vstep === 0 || i === n - 1) {
            svg.append(svgEl("text", { x: tx, y: y(Math.max(v, p ?? v)) - (p != null ? 18 : 5), "text-anchor": anc, style: "fill:#e6edf3;font-size:10.5px" }, v.toFixed(2)));
            if (p != null) { const d = Math.round((v - p) * 100); svg.append(svgEl("text", { x: tx, y: y(Math.max(v, p)) - 4, "text-anchor": anc, style: `font-size:10px;fill:${d > 0 ? "#FF5A5F" : d < 0 ? "#3DDC84" : "#8b98a8"}` }, (d > 0 ? "+" : "") + d + "bp")); }
          }
        }
        if (i % step === 0) {
          svg.append(svgEl("text", { x: cx, y: H - B + 15, "text-anchor": "middle" }, lab(cat)));
          const yr = cat.slice(-2);
          if (narrow && yr !== lastYr) { svg.append(svgEl("text", { x: cx, y: H - B + 28, "text-anchor": "middle", style: "fill:#5c6878;font-size:9.5px" }, "20" + yr)); lastYr = yr; }
        }
      });
      return svg;
    });
    return c;
  }

  // ---------------------------------------------------------------- xlines (curve shapes)
  function xlinesBlock(b) {
    const c = card(b);
    const holder = el("div", { class: "svgfit" });
    const lg = el("div", { class: "legend" }, el("span", { class: "date" }, "as of " + b.asof),
      ...b.lines.filter((l) => !l.dash).map((l) => el("span", { class: "it" }, el("span", { class: "sw", style: `--c:${l.color}` }), l.name)),
      el("span", { class: "it" }, "dashed = 1 month ago"));
    c.append(lg, holder, source(b));
    fitDraw(holder, (W) => {
      const narrow = W < 520;
      const H = narrow ? 250 : 280, L = 36, B = 24, T = 14, R = 14;
      const all = b.lines.flatMap((l) => l.values);
      const lo = Math.min(...all) - 0.2, hi = Math.max(...all) + 0.2;
      const n = b.categories.length;
      const x = (i) => L + (W - L - R) * (i / (n - 1));
      const y = (v) => T + (H - T - B) * (1 - (v - lo) / (hi - lo));
      const svg = mkSvg(W, H);
      niceTicks(lo, hi, 5).forEach((t) => { svg.append(svgEl("line", { x1: L, x2: W - R, y1: y(t), y2: y(t), class: "ax" })); svg.append(svgEl("text", { x: L - 5, y: y(t) + 3, "text-anchor": "end" }, t.toFixed(1))); });
      b.categories.forEach((cat, i) => svg.append(svgEl("text", { x: x(i), y: H - 7, "text-anchor": i === 0 ? "start" : i === n - 1 ? "end" : "middle" }, cat)));
      b.lines.forEach((l) => {
        svg.append(svgEl("polyline", { points: l.values.map((v, i) => `${x(i)},${y(v)}`).join(" "), fill: "none", stroke: l.color, "stroke-width": l.dash ? 1.3 : 2.2, "stroke-dasharray": l.dash ? "4 4" : "", opacity: l.dash ? 0.6 : 1 }));
        if (!l.dash) l.values.forEach((v, i) => {
          svg.append(svgEl("circle", { cx: x(i), cy: y(v), r: 3, fill: l.color }));
          if (!narrow || i === 0 || i === n - 1 || i % 2 === 0) svg.append(svgEl("text", { x: x(i), y: y(v) - 7, "text-anchor": i === 0 ? "start" : i === n - 1 ? "end" : "middle", style: `fill:${l.color};font-size:10px` }, v.toFixed(2)));
        });
      });
      return svg;
    });
    return c;
  }

  // ---------------------------------------------------------------- decomposition bars
  function decompBlock(b) {
    let win = b.default;
    const holder = el("div", { class: "svgfit" });
    const c = card(b, toggles(Object.keys(b.windows), win, (k) => { win = k; redraw(); }));
    const lg = el("div", { class: "legend" },
      el("span", { class: "it" }, el("span", { class: "sw box", style: "--c:#5B9DFF" }), "Δ real"),
      el("span", { class: "it" }, el("span", { class: "sw box", style: "--c:#FF9F4A" }), "Δ breakeven"),
      el("span", { class: "it" }, el("span", { class: "sw box", style: "--c:#e6edf3;border-radius:50%" }), "Δ nominal"));
    c.append(lg, holder, source(b));
    const redraw = fitDraw(holder, (W) => {
      const d = b.windows[win];
      const H = W < 520 ? 250 : 280, L = 36, B = 24, T = 20;
      const pos = d.real.map((r, i) => Math.max(r, 0) + Math.max(d.be[i], 0));
      const neg = d.real.map((r, i) => Math.min(r, 0) + Math.min(d.be[i], 0));
      let lo = Math.min(0, ...neg, ...d.nom), hi = Math.max(0, ...pos, ...d.nom);
      const pad = (hi - lo) * 0.12 || 5; lo -= pad; hi += pad;
      const y = (v) => T + (H - T - B) * (1 - (v - lo) / (hi - lo));
      const n = b.categories.length, bw = (W - L - 6) / n;
      const w = Math.min(bw * 0.5, 34);
      const svg = mkSvg(W, H);
      niceTicks(lo, hi, 5).forEach((t) => { svg.append(svgEl("line", { x1: L, x2: W, y1: y(t), y2: y(t), class: "ax", "stroke-width": t === 0 ? 1.5 : 1 })); svg.append(svgEl("text", { x: L - 5, y: y(t) + 3, "text-anchor": "end" }, t)); });
      b.categories.forEach((cat, i) => {
        const cx = L + (i + 0.5) * bw, x = cx - w / 2;
        let up = 0, dn = 0;
        [[d.real[i], "#5B9DFF"], [d.be[i], "#FF9F4A"]].forEach(([v, col]) => {
          if (v >= 0) { svg.append(svgEl("rect", { x, y: y(up + v), width: w, height: Math.max(0.5, y(up) - y(up + v)), fill: col, rx: 1.5 })); up += v; }
          else { svg.append(svgEl("rect", { x, y: y(dn), width: w, height: Math.max(0.5, y(dn + v) - y(dn)), fill: col, rx: 1.5 })); dn += v; }
        });
        svg.append(svgEl("circle", { cx, cy: y(d.nom[i]), r: 4.5, fill: "#e6edf3", stroke: "#0b0f14", "stroke-width": 1.5 }));
        svg.append(svgEl("text", { x: cx, y: y(Math.max(up, d.nom[i])) - 8, "text-anchor": "middle", style: "fill:#e6edf3;font-size:10.5px" }, (d.nom[i] > 0 ? "+" : "") + d.nom[i]));
        svg.append(svgEl("text", { x: cx, y: H - 7, "text-anchor": "middle" }, cat));
      });
      return svg;
    });
    return c;
  }

  // ---------------------------------------------------------------- grouped bars (categories x series)
  function barsBlock(b) {
    const keys = b.windows ? Object.keys(b.windows) : null;
    let win = keys ? b.default || keys[0] : null;
    const cur = () => (keys ? { ...b, ...b.windows[win] } : b);
    const holder = el("div", { class: "svgfit" });
    const lg = el("div", { class: "legend" });
    const c = card(b, keys ? toggles(keys, win, (k) => { win = k; drawLegend(); redraw(); }) : null);
    const drawLegend = () => { lg.innerHTML = ""; cur().series.forEach((x) => lg.append(el("span", { class: "it" }, el("span", { class: "sw box", style: `--c:${x.color}` }), x.name))); };
    drawLegend();
    c.append(lg, holder, source(b));
    const dec = b.decimals != null ? b.decimals : 0, unit = b.unit || "";
    const fmt = (v) => (v > 0 && b.ymax == null ? "+" : v < 0 ? "−" : "") + fmtNum(Math.abs(v), dec);
    const redraw = fitDraw(holder, (W) => {
      const d = cur(), S = d.series, n = b.categories.length, k = S.length;
      const narrow = W < 520;
      const foot = d.foot || b.foot;
      const fs = narrow ? 9.5 : 10.5;
      if ((W - 46) / n < 58) return hbars(W, d, S, n, k, foot, fs);
      const lines = b.categories.map((x) => wrapLabel(x, Math.max(6, Math.floor((W - 44) / n / (narrow ? 5.6 : 6.6)))));
      const nl = Math.max(...lines.map((l) => l.length));
      const L = 40, T = 22, B = 12 + nl * 12 + (foot ? 14 : 0), H = (narrow ? 230 : 270) + B;
      const all = S.flatMap((x) => x.values).filter((v) => v != null);
      let lo = Math.min(0, ...all), hi = b.ymax != null ? b.ymax : Math.max(0, ...all);
      const pad = (hi - lo) * 0.14 || 1; if (lo < 0) lo -= pad; if (b.ymax == null) hi += pad;
      const y = (v) => T + (H - T - B) * (1 - (v - lo) / (hi - lo));
      const gw = (W - L - 6) / n, bw = Math.min((gw * 0.78) / k, 34);
      const svg = mkSvg(W, H);
      niceTicks(lo, hi, 5).forEach((t) => { svg.append(svgEl("line", { x1: L, x2: W, y1: y(t), y2: y(t), class: "ax", "stroke-width": t === 0 ? 1.5 : 1 })); svg.append(svgEl("text", { x: L - 5, y: y(t) + 3, "text-anchor": "end" }, fmtNum(Math.abs(t) < 1e-9 ? 0 : t, Math.abs(hi - lo) < 3 ? 1 : 0) + (t === 0 ? "" : unit === "%" ? "%" : ""))); });
      b.categories.forEach((cat, i) => {
        const gx = L + i * gw + (gw - bw * k) / 2;
        S.forEach((x, j) => {
          const v = x.values[i]; if (v == null) return;
          const bx = gx + j * bw, top = y(Math.max(v, 0)), h = Math.max(0.8, Math.abs(y(v) - y(0)));
          svg.append(svgEl("rect", { x: bx + 1, y: top, width: Math.max(1, bw - 2), height: h, fill: x.color, rx: 1.5, opacity: 0.9 }));
          if (bw >= (narrow ? 15 : 18) || k === 1) svg.append(svgEl("text", { x: bx + bw / 2, y: v >= 0 ? y(v) - 4 : y(v) + 11, "text-anchor": "middle", style: `fill:#e6edf3;font-size:${fs}px` }, fmt(v)));
        });
        const cx = L + (i + 0.5) * gw;
        lines[i].forEach((ln, li) => svg.append(svgEl("text", { x: cx, y: H - B + 14 + li * 12, "text-anchor": "middle", style: `font-size:${fs}px` }, ln)));
        if (foot && foot[i]) svg.append(svgEl("text", { x: cx, y: H - B + 14 + nl * 12 + 2, "text-anchor": "middle", style: `font-size:${fs - 0.5}px;fill:#8b98a8` }, foot[i]));
      });
      return svg;
    });
    // narrow screens with many groups: one row per group, bars running sideways
    function hbars(W, d, S, n, k, foot, fs) {
      const LW = 96, R = 40, bh = 10, gap = 12;
      const rowH = Math.max(k * bh, foot ? 26 : 14) + gap;
      const all = S.flatMap((x) => x.values).filter((v) => v != null);
      const lo = Math.min(0, ...all), hi = b.ymax != null ? b.ymax : Math.max(0, ...all);
      const x = (v) => LW + (W - LW - R) * ((v - lo) / (hi - lo || 1));
      const H = n * rowH + 6;
      const svg = mkSvg(W, H);
      svg.append(svgEl("line", { x1: x(0), x2: x(0), y1: 0, y2: H, class: "ax", "stroke-width": 1.5 }));
      b.categories.forEach((cat, i) => {
        const top = i * rowH + gap / 2;
        svg.append(svgEl("text", { x: 0, y: top + 9, style: `font-size:${fs}px;fill:#c9d1d9` }, cat.length > 15 ? cat.slice(0, 14) + "…" : cat));
        if (foot && foot[i]) svg.append(svgEl("text", { x: 0, y: top + 21, style: `font-size:${fs - 1}px;fill:#8b98a8` }, foot[i]));
        S.forEach((sr, j) => {
          const v = sr.values[i]; if (v == null) return;
          const yy = top + j * bh, x0 = Math.min(x(0), x(v)), w = Math.max(1, Math.abs(x(v) - x(0)));
          svg.append(svgEl("rect", { x: x0, y: yy, width: w, height: bh - 2, fill: sr.color, rx: 1.5, opacity: 0.9 }));
          svg.append(svgEl("text", { x: v >= 0 ? x(v) + 3 : x(v) - 3, y: yy + 8, "text-anchor": v >= 0 ? "start" : "end", style: `fill:#e6edf3;font-size:${fs - 0.5}px` }, fmt(v)));
        });
      });
      return svg;
    }
    if (b.foot_label) c.insertBefore(el("div", { class: "src", style: "margin-top:0" }, "Under each group: " + b.foot_label), c.lastChild);
    return c;
  }
  function wrapLabel(s, max) {
    const out = []; let line = "";
    for (const w of s.split(" ")) { if ((line + " " + w).trim().length > max && line) { out.push(line); line = w; } else line = (line + " " + w).trim(); }
    if (line) out.push(line);
    return out;
  }

  // ---------------------------------------------------------------- matrix / transitions / heatmap
  function matrixBlock(b) {
    const c = card(b);
    const cell = (x) => !x ? el("td", { class: "na" }, "–") :
      el("td", { class: "cell", style: `background:${x.color}` }, x.regime, el("span", { class: "s" }, `${sgn(x.spread, 0)}bp · ${x.days}d`));
    let head, rows;
    if (MOBILE) { // phones: spreads down the side, the three curves across
      head = el("tr", {}, el("th", { class: "lft" }, "Spread"), ...b.rows.map((r) => el("th", {}, r.name)));
      rows = b.cols.map((k) => el("tr", {}, el("td", { class: "lft" }, k), ...b.rows.map((r) => cell(r.cells[k]))));
    } else {
      head = el("tr", {}, el("th", { class: "lft" }, "Curve"), ...b.cols.map((k) => el("th", {}, k)));
      rows = b.rows.map((r) => el("tr", {}, el("td", { class: "lft" }, r.name), ...b.cols.map((k) => cell(r.cells[k]))));
    }
    c.append(el("div", { class: "tblwrap" }, el("table", { class: "t mx", style: "border-collapse:separate;border-spacing:3px" }, el("thead", {}, head), el("tbody", {}, rows))));
    c.append(el("div", { class: "swatches" }, ...b.legend.map((l) => el("span", {}, el("i", { style: `--c:${l.color}` }), l.name))));
    c.append(source(b));
    return c;
  }
  function transitionsBlock(b) {
    const c = card({ ...b, current: { name: b.current, color: b.color, days: b.days } });
    c.append(el("div", { class: "tr-head" },
      el("div", {}, el("b", {}, b.median_run != null ? b.median_run + "d" : "–"), "median length of this regime"),
      el("div", {}, el("b", {}, sgn(b.avg_fwd, 1, "bp")), "avg 2s10s change over next 20d"),
      el("div", {}, el("b", {}, b.samples), "past days in this regime")));
    const max = Math.max(...b.probs.map((p) => p.p));
    c.append(el("div", { class: "bars" }, el("div", { style: "color:#8b98a8;font-size:12px;margin-bottom:4px" }, "Regime in place 20 business days later"),
      ...b.probs.map((p) => el("div", { class: "row" }, el("span", {}, p.name),
        el("div", { class: "track" }, el("div", { class: "bar", style: `--c:${p.color};width:${(p.p / max) * 100}%` })), el("b", { style: "text-align:right" }, fmtNum(p.p, 0) + "%")))));
    c.append(el("div", { class: "trigger", style: `--c:${b.color}` }, b.trigger));
    c.append(source(b));
    return c;
  }
  function heatmapBlock(b) {
    const c = card(b);
    const col = (v) => v >= 0 ? `rgba(46,204,113,${Math.abs(v) * 0.75})` : `rgba(255,92,92,${Math.abs(v) * 0.75})`;
    const head = el("tr", {}, el("th", {}), ...b.labels.map((l) => el("th", {}, l)));
    const rows = b.labels.map((l, i) => el("tr", {}, el("td", { class: "lft" }, l), ...b.labels.map((_, j) => i === j ? el("td", { style: "color:#5c6878" }, "—") :
      el("td", { style: `background:${col(b.values[i][j])};color:#e6edf3` }, fmtNum(b.values[i][j], 2), el("span", { class: "s" }, `(${fmtNum(b.prev[i][j], 2)})`)))));
    c.append(el("div", { class: "tblwrap" }, el("table", { class: "t", style: "border-collapse:separate;border-spacing:2px" }, el("thead", {}, head), el("tbody", {}, rows))));
    c.append(source(b));
    return c;
  }

  // ---------------------------------------------------------------- rotation map / ranks
  function rrgBlock(b) {
    const c = card(b);
    const W = MOBILE ? 340 : 560, H = MOBILE ? 360 : 430, P = MOBILE ? 20 : 34;
    const pts = b.trails.flatMap((t) => t.trail);
    let dx = Math.max(2.5, ...pts.map((p) => Math.abs(p[0] - 100))) * 1.08;
    let dy = Math.max(2.5, ...pts.map((p) => Math.abs(p[1] - 100))) * 1.08;
    const X = (v) => P + ((v - (100 - dx)) / (2 * dx)) * (W - 2 * P);
    const Y = (v) => H - P - ((v - (100 - dy)) / (2 * dy)) * (H - 2 * P);
    const cx = X(100), cy = Y(100);
    const quad = (x, y, w, h, col, label, lx, ly, anchor) =>
      `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${col}" opacity="0.07"/>` +
      `<text x="${lx}" y="${ly}" text-anchor="${anchor}" style="font:700 ${MOBILE ? 9 : 11}px var(--mono);letter-spacing:.14em;fill:${col}">${label}</text>`;
    let svg = `<svg viewBox="0 0 ${W} ${H}" class="rrg" role="img" aria-label="${b.title}">`;
    svg += quad(cx, P, W - P - cx, cy - P, "#3DDC84", "LEADING", W - P - 6, P + 16, "end");
    svg += quad(cx, cy, W - P - cx, H - P - cy, "#F2CF5B", "WEAKENING", W - P - 6, H - P - 8, "end");
    svg += quad(P, cy, cx - P, H - P - cy, "#FF5A5F", "LAGGING", P + 6, H - P - 8, "start");
    svg += quad(P, P, cx - P, cy - P, "#5B9DFF", "IMPROVING", P + 6, P + 16, "start");
    svg += `<line x1="${P}" x2="${W - P}" y1="${cy}" y2="${cy}" stroke="#2a313a"/><line x1="${cx}" x2="${cx}" y1="${P}" y2="${H - P}" stroke="#2a313a"/>`;
    svg += `<text x="${W - P}" y="${cy - 6}" text-anchor="end" style="font:10px var(--mono);fill:#5c6878">RS RATIO →</text>`;
    svg += `<text x="${cx + 6}" y="${P - 8}" style="font:10px var(--mono);fill:#5c6878">RS MOMENTUM ↑</text>`;
    // label placement: push labels apart vertically so names never sit on top of each other
    const fs = MOBILE ? 10 : 11, cw = fs * 0.62, lh = fs + 3;
    const labs = b.trails.map((t) => {
      const [lx, ly] = t.trail[t.trail.length - 1];
      const x = X(lx), flip = x > W * 0.7, w = t.name.length * cw;
      return { t, x: flip ? x - 8 - w : x + 8, w, y: Y(ly) + 4, y0: Y(ly) + 4, flip };
    }).sort((a, b2) => a.y - b2.y);
    for (let pass = 0; pass < 30; pass++) {
      let moved = false;
      for (let i = 0; i < labs.length; i++) for (let k = i + 1; k < labs.length; k++) {
        const a = labs[i], q = labs[k];
        const xo = a.x < q.x + q.w + 4 && q.x < a.x + a.w + 4, yo = Math.abs(a.y - q.y) < lh;
        if (xo && yo) { const d = (lh - Math.abs(a.y - q.y)) / 2 + 0.5; if (a.y <= q.y) { a.y -= d; q.y += d; } else { a.y += d; q.y -= d; } moved = true; }
      }
      if (!moved) break;
    }
    const labelAt = new Map(labs.map((l) => [l.t, l]));
    for (const t of b.trails) {
      const pp = t.trail.map((p) => `${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`);
      const [lx, ly] = t.trail[t.trail.length - 1];
      svg += `<polyline points="${pp.join(" ")}" fill="none" stroke="${t.color}" stroke-width="1.3" opacity="0.35"/>`;
      t.trail.slice(0, -1).forEach((p) => { svg += `<circle cx="${X(p[0]).toFixed(1)}" cy="${Y(p[1]).toFixed(1)}" r="1.6" fill="${t.color}" opacity="0.35"/>`; });
      svg += `<circle cx="${X(lx).toFixed(1)}" cy="${Y(ly).toFixed(1)}" r="5" fill="${t.color}"><title>${t.name}: ratio ${lx.toFixed(2)}, momentum ${ly.toFixed(2)}</title></circle>`;
      const L = labelAt.get(t);
      if (Math.abs(L.y - L.y0) > 2) svg += `<line x1="${X(lx).toFixed(1)}" y1="${Y(ly).toFixed(1)}" x2="${(L.flip ? L.x + L.w : L.x).toFixed(1)}" y2="${(L.y - 4).toFixed(1)}" stroke="${t.color}" stroke-width="0.7" opacity="0.6"/>`;
      svg += `<text x="${L.x.toFixed(1)}" y="${L.y.toFixed(1)}" style="font:600 ${fs}px var(--mono);fill:${t.color};paint-order:stroke;stroke:#05070a;stroke-width:3px">${t.name}</text>`;
    }
    svg += "</svg>";
    c.append(el("div", { html: svg }));
    c.append(source(b));
    return c;
  }
  function ranksBlock(b) {
    const c = card(b);
    const max = Math.max(...b.items.map((x) => Math.abs(x.value)), 1e-9);
    c.append(el("div", { class: "ranks" }, ...b.items.map((x) => {
      const w = (Math.abs(x.value) / max) * 50;
      return el("div", { class: "rk" }, el("span", { class: "nm" }, x.name),
        el("div", { class: "track" }, el("div", { class: "bar", style: `background:${x.value >= 0 ? "#3DDC84" : "#FF5A5F"};left:${x.value >= 0 ? 50 : 50 - w}%;width:${w}%` }), el("i", {})),
        el("b", { style: `color:${x.value >= 0 ? "#3DDC84" : "#FF5A5F"}` }, sgn(x.value, 2)));
    })));
    c.append(source(b));
    return c;
  }

  // ---------------------------------------------------------------- page
  // JohoBlogs palette: champagne brand on pure black, one high-contrast hue per section
  const BRAND = "#E9D7A5";
  const ACCENT = { "rates-regime": "#F2E6C9", policy: "#FF7F50", decomp: "#62D2E8", curve: "#C6E26B", cross: "#C9A0FF",
    equities: "#4EE6A0", gold: "#FFB547", fx: "#FF6B9A", storm: "#8FA8FF", factors: "#E879F9" };
  function tableBlock(b) {
    const c = card(b);
    const hide = new Set(MOBILE ? b.mhide || [] : []);  // cell columns dropped on phones
    const head = el("tr", {}, ...b.head.filter((_, i) => !hide.has(i - 1)).map((h, i) => el("th", { class: i ? "" : "lft" }, h)));
    const rows = b.rows.map((r) => el("tr", {}, el("td", { class: "lft", style: r.color ? `color:${r.color}` : "", title: r.name }, MOBILE && r.short ? r.short : r.name),
      ...r.cells.filter((_, i) => !hide.has(i)).map((x) => el("td", { class: "gc" + (x.dim ? " dim" : ""), style: (x.bg ? `background:${x.bg};` : "") + (x.color ? `color:${x.color}` : "") }, x.text))));
    c.append(el("div", { class: "tblwrap" }, el("table", { class: "t gt" }, el("thead", {}, head), el("tbody", {}, rows))));
    const src = source(b); if (src) c.append(src);
    return c;
  }
  // dropdown: one option's blocks shown at a time, each option rendered the first time it is picked
  function switchBlock(b) {
    const wrap = el("div", { class: "card wide switch", id: b.id });
    const groups = [...new Set(b.options.map((o) => o.group || ""))];
    const sel = el("select", { class: "switch-sel", "aria-label": b.label || "Select" },
      ...groups.map((g) => {
        const opts = b.options.map((o, i) => [o, i]).filter(([o]) => (o.group || "") === g).map(([o, i]) => el("option", { value: String(i) }, o.label));
        return g ? el("optgroup", { label: g }, ...opts) : opts;
      }).flat());
    const holders = b.options.map(() => el("div", { class: "grid switch-grid", hidden: "" }));
    const done = new Set();
    const show = (i) => {
      holders.forEach((h, j) => { h.hidden = j !== i; });
      if (!done.has(i)) {
        done.add(i);
        for (const blk of b.options[i].blocks) {
          const fn = RENDER[blk.type];
          if (!fn) continue;
          try { holders[i].append(fn(blk)); } catch (e) { console.error(blk.id, e); holders[i].append(el("div", { class: "card" }, `Could not draw ${blk.title || blk.id}.`)); }
        }
        fillOrphans(holders[i]);
      }
    };
    sel.addEventListener("change", () => show(Number(sel.value)));
    wrap.append(el("div", { class: "switch-head" }, el("label", {}, b.label || "Select", sel), b.note ? el("span", { class: "switch-note" }, b.note) : null), ...holders);
    show(0);
    return wrap;
  }
  const RENDER = { table: tableBlock, switch: switchBlock, chart: chartBlock, dials: dialsBlock, fedwatch: fedwatchBlock, strip: stripBlock, xlines: xlinesBlock,
    decomp: decompBlock, bars: barsBlock, matrix: matrixBlock, rrg: rrgBlock, ranks: ranksBlock, transitions: transitionsBlock, heatmap: heatmapBlock,
    note: (b) => el("div", { class: "note-card" }, b.text) };

  function render(data) {
    const upd = new Date(data.updated.replace("Z", ":00Z"));
    const status = document.getElementById("updated");
    const yrEl = document.getElementById("yr"); if (yrEl) yrEl.textContent = String(upd.getFullYear());
    status.innerHTML = "";
    const ago = (d) => { const m = Math.max(0, Math.round((Date.now() - d) / 60000)); return m < 60 ? `${m}m ago` : m < 2880 ? `${Math.round(m / 60)}h ago` : `${Math.round(m / 1440)}d ago`; };
    status.append(`Updated ${ago(upd)} · data to ${dayStr(Date.parse(data.data_to) / 1000)}`);
    status.title = "Rebuilt " + upd.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZoneName: "short" }) + " · refreshes every 3 hours";
    if (data.failed_sources && data.failed_sources.length) status.append(el("span", { class: "stale", title: data.failed_sources.join(", ") }, ` · ${data.failed_sources.length} feed(s) unavailable this run`));

    const tabs = document.getElementById("tabs");
    const main = document.getElementById("main");
    const tape = document.getElementById("tape");
    if (data.tape) data.tape.items.forEach((it) => tape.append(el("a", { class: "tcard", href: it.href, style: it.color ? `--c:${it.color}` : "" },
      el("div", { class: "l" }, it.label), el("div", { class: "v" }, it.value), el("div", { class: "s" }, it.sub))));

    const updTag = el("span", { class: "tabs-upd", title: status.title }, el("i", {}), `Updated ${ago(upd)}`);
    for (const s of data.sections) {
      const acc = ACCENT[s.id] || BRAND;
      tabs.append(el("a", { href: "#" + s.id, style: `--c:${acc}` }, el("span", { class: "n" }, s.num), s.tab || s.title));
      const sec = el("section", { class: "section", id: s.id, style: `--sec:${acc}` },
        el("div", { class: "kicker" }, `Section ${s.num}`),
        el("header", {}, el("h2", {}, el("span", { class: "n" }, s.num), s.title), s.stale ? el("span", { class: "stale-tag" }, "showing last good data — a source failed this run") : null),
        el("p", { class: "intro" }, s.intro));
      const grid = el("div", { class: "grid" });
      for (const b of s.blocks) {
        const fn = RENDER[b.type];
        if (!fn) continue;
        try { grid.append(fn(b)); } catch (e) { console.error(b.id, e); grid.append(el("div", { class: "card" }, `Could not draw ${b.title || b.id}.`)); }
      }
      fillOrphans(grid);
      sec.append(grid);
      main.append(sec);
    }
    tabs.append(updTag);
    // highlight current tab
    const links = [...tabs.querySelectorAll("a")];
    const obs = new IntersectionObserver((ents) => ents.forEach((e) => { if (e.isIntersecting) links.forEach((a) => a.classList.toggle("on", a.getAttribute("href") === "#" + e.target.id)); }), { rootMargin: "-40% 0px -55% 0px" });
    document.querySelectorAll(".section").forEach((s) => obs.observe(s));
    if (location.hash) { const t = document.getElementById(location.hash.slice(1)); if (t) requestAnimationFrame(() => t.scrollIntoView()); }
  }

  const PACK_URL = "https://github.com/oj0nathan/macro-flows-monitor/releases/download/pack/JohoBlogs_Intelligence_Pack.pdf";
  const INSPIRED = "Some approaches are inspired by research from Capital Flows Research. JohoBlogs is independent and is not affiliated with or endorsed by Capital Flows Research.";
  const DISCLAIMER = [
    "This material is published by JohoBlogs for general information and education only. It is not investment, financial, legal or tax advice, and it is not a recommendation, solicitation or offer to buy or sell any security, currency, commodity, derivative or other instrument.",
    "Nothing here takes into account your objectives, financial situation or needs. Markets carry risk, including the loss of capital. Past performance, and the past behaviour of any model shown, is not a reliable indicator of future results.",
    "The models are simplified and built from free public data that may be delayed, revised, incomplete or wrong. Readings can change after publication. No representation or warranty is made as to accuracy or completeness.",
    "Do your own research and consider speaking with a licensed financial adviser before making any investment decision. JohoBlogs accepts no liability for any loss arising from the use of this material.",
  ];
  // ---------------------------------------------------------------- two-page memo at the front of the pack
  function renderMemo(main, m, pages, { longDate, dataTo, yr, TOC }) {
    const where = {};
    pages.forEach((pg) => pg.blocks.forEach((b) => { if (b.id && !(b.id in where)) where[b.id] = pg.n; }));
    const ref = (id) => (id && where[id] ? el("a", { class: "m-ref", href: `#p-${where[id]}` }, `p.${where[id]}`) : null);
    const head = (n) => el("div", { class: "m-head" },
      el("div", { class: "m-mark" }, el("b", {}, "JOHO"), el("i", {}, "BLOGS"), el("span", {}, "Macro Memo")),
      el("div", { class: "m-meta" }, `${longDate} · page ${n - 1} of 2`));
    const foot = (n) => el("div", { class: "m-foot" },
      el("span", {}, `© ${yr} JohoBlogs. For information only; not investment advice. See Important information at the end of this pack.`),
      el("span", {}, `page ${n} of the pack · data to ${dataTo}`));
    const theme = (t) => el("div", { class: "m-theme" }, el("h4", {}, t.title, ref(t.ref)), el("p", {}, t.text));
    const list = (items) => el("ul", { class: "m-list" }, ...items.map((x) => el("li", {}, x.text, ref(x.ref))));
    const arrow = (r) => (r.up == null ? "" : r.up ? "▲ " : "▼ ");
    const table = el("table", { class: "m-table" },
      el("thead", {}, el("tr", {}, el("th", {}, "Indicator"), el("th", {}, "Level"), el("th", {}, "1 week"), el("th", {}, "1 month"))),
      el("tbody", {}, ...m.table.map((r) => el("tr", {},
        el("td", {}, where[r.ref] ? el("a", { href: `#p-${where[r.ref]}` }, r.name) : r.name),
        el("td", {}, r.level), el("td", { class: r.w.startsWith("+") ? "pos" : r.w.startsWith("−") ? "neg" : "" }, arrow(r), r.w),
        el("td", { class: r.m.startsWith("+") ? "pos" : r.m.startsWith("−") ? "neg" : "" }, r.m)))));
    const split = m.views ? 0 : Math.min(4, m.themes.length);
    const vcls = (v) => (v.side > 0 ? "ow" : v.side < 0 ? "uw" : "n");
    const views = m.views ? el("table", { class: "m-views" },
      el("thead", {}, el("tr", {}, el("th", {}, "Asset"), el("th", {}, "Tilt"), el("th", {}, "Why"), el("th", {}, "What would change it"))),
      el("tbody", {}, ...m.views.map((v) => el("tr", {},
        el("td", { class: "a" }, where[v.ref] ? el("a", { href: `#p-${where[v.ref]}` }, v.asset) : v.asset),
        el("td", {}, el("span", { class: `m-pill ${vcls(v)}` }, v.view),
          el("div", { class: "m-since" }, v.prev && v.prev !== v.view ? `from ${v.prev}` : `since ${dayStr(Date.parse(v.since) / 1000).replace(/ \d{4}$/, "")}`)),
        el("td", { class: "w" }, v.why),
        el("td", { class: "t" }, v.trigger || "–"))))) : null;
    const p1 = el("div", { class: "pg memo", id: "p-2" }, head(2), el("div", { class: "pg-body" }, el("div", { class: "pg-in m-in" },
      el("div", { class: "m-to" },
        el("div", {}, el("span", {}, "To"), "Readers of the Macro Flows Monitor"),
        el("div", {}, el("span", {}, "From"), "JohoBlogs"),
        el("div", {}, el("span", {}, "Date"), `${longDate} (data to ${dataTo})`),
        el("div", { class: "m-re" }, el("span", {}, "Re"), m.headline)),
      el("div", { class: "m-cols" },
        el("div", { class: "m-main" },
          el("h3", {}, "Bottom line"),
          el("ol", { class: "m-bl" }, ...m.bottom_line.map((b) => el("li", {}, b))),
          ...(m.views ? [el("h3", {}, "Signal tilt", el("span", { class: "m-h-sub" }, "what the dashboard's signals lean towards · next 1–4 weeks")), views] : m.themes.slice(0, split).map(theme))),
        el("div", { class: "m-side" }, el("h3", {}, "Key readings"), table,
          el("p", { class: "m-note" }, "Changes are over 5 and 21 trading days. Rates and spreads in basis points. Page numbers link to the full chart."))))), foot(2));
    const p2 = el("div", { class: "pg memo", id: "p-3" }, head(3), el("div", { class: "pg-body" }, el("div", { class: "pg-in m-in" },
      el("div", { class: "m-cols" },
        el("div", { class: "m-main" }, el("h3", {}, m.views ? "What the data is telling us" : "What the data is telling us (continued)"), ...m.themes.slice(split).map(theme)),
        el("div", { class: "m-side" },
          el("h3", {}, "What changed this week"), list(m.changed),
          el("h3", {}, "What to watch next"), list(m.watch))),
      el("p", { class: "m-close" }, `The rest of this pack holds every chart behind these readings, starting with the contents on page ${TOC}. This memo is written automatically from the data at each refresh; the signal tilt is a mechanical score of the dashboard's signals over a 1–4 week horizon, not a forecast and not personal advice. It takes no account of anyone's objectives or circumstances.`))), foot(3));
    main.append(p1, p2);
  }

  // ---------------------------------------------------------------- intelligence pack (?pack)
  function renderPack(data) {
    document.body.classList.add("pack");
    const upd = new Date(data.updated.replace("Z", ":00Z"));
    const longDate = upd.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });
    const dataTo = dayStr(Date.parse(data.data_to) / 1000);
    document.title = `JohoBlogs Intelligence Pack · ${longDate}`;
    const main = document.getElementById("main");
    main.innerHTML = "";
    // pages: [{sec, title, blocks}] — a dials block shares the page of the chart that follows it
    const pages = [];
    for (const s of data.sections) {
      let carry = [];
      const blocks = s.blocks.flatMap((b) => (b.type === "switch" ? (b.options[0] ? b.options[0].blocks.map((x) => ({ ...x, _opt: b.options[0].label })) : []) : [b]));
      for (const b of blocks) {
        if (b.type === "note" || !RENDER[b.type]) continue;
        if (b.type === "dials") { carry.push(b); continue; }
        const title = (b.title || s.title) + (b._opt && !(b.title || "").includes((b._opt.match(/\(([^)]+)\)/) || [, b._opt])[1]) ? ` · ${b._opt}` : "");
        // long tables run over several pages instead of shrinking to an unreadable size
        const ROWS = 17;
        if (b.type === "table" && b.rows.length > ROWS + 3) {
          const parts = Math.ceil(b.rows.length / ROWS);
          for (let k = 0; k < parts; k++)
            pages.push({ sec: s, title: `${title} (${k + 1}/${parts})`, blocks: [...(k ? [] : carry), { ...b, story: k ? null : b.story, rows: b.rows.slice(k * ROWS, (k + 1) * ROWS) }] });
        } else pages.push({ sec: s, title, blocks: [...carry, b] });
        carry = [];
      }
      if (carry.length) pages.push({ sec: s, title: s.title, blocks: carry });
    }
    const first = {};
    const TOC = data.memo ? 4 : 2, P0 = TOC + 1;
    pages.forEach((pg, i) => { pg.n = i + P0; if (!(pg.sec.id in first)) first[pg.sec.id] = pg.n; });
    const accent = (s) => ACCENT[s.id] || BRAND;
    const yr = upd.getFullYear();
    const foot = (n) => el("div", { class: "pg-foot" }, el("span", {}, `© ${yr} JohoBlogs · Macro Intelligence Pack`, el("br"), "For information only · not investment advice"),
      el("span", {}, `${longDate} · page ${n}`, el("br"), `data to ${dataTo}`));
    const chips = (cur) => el("nav", { class: "pg-tabs" }, el("a", { href: `#p-${TOC}`, title: "Contents" }, "⌂"),
      ...data.sections.filter((s) => s.id in first).map((s) => el("a", { href: `#p-${first[s.id]}`, class: s.id === cur ? "on" : "", style: `--c:${accent(s)}` }, s.tab || s.title)));

    main.append(el("div", { class: "pack-bar" },
      el("a", { href: location.pathname }, "← Back to dashboard"),
      el("span", {}, `${pages.length + P0} pages`),
      el("a", { class: "dl", href: PACK_URL, download: "" }, "Download PDF")));

    // cover: white wordmark on black
    const cover = el("div", { class: "pg cover", id: "p-1" });
    const art = el("div", { class: "cover-art" },
      el("div", { class: "joho" }, "JOHO"), el("div", { class: "blogs" }, "BLOGS"),
      el("div", { class: "cover-title" }, "Intelligence Pack"));
    cover.append(art, el("div", { class: "cover-band" },
      el("div", {}, el("div", { class: "cover-date" }, longDate), el("div", { class: "cover-sub" }, `Macro regimes, rates, cross-asset, gold, FX and AI-trade flows · data to ${dataTo}`),
        el("div", { class: "cover-copy" }, `© ${yr} JohoBlogs · All rights reserved · Not investment advice`)),
      el("div", { class: "cover-secs" }, ...data.sections.filter((s) => s.id in first).map((s) =>
        el("a", { href: `#p-${first[s.id]}`, style: `--c:${accent(s)}` }, el("i"), s.tab || s.title)))));
    main.append(cover);

    // contents
    const toc = el("div", { class: "toc" });
    for (const s of data.sections) {
      const mine = pages.filter((pg) => pg.sec === s);
      if (!mine.length) continue;
      toc.append(el("div", { class: "toc-sec", style: `--c:${accent(s)}` },
        el("h4", {}, el("span", {}, s.num), s.title),
        ...mine.map((pg) => el("a", { href: `#p-${pg.n}` }, el("span", {}, pg.title), el("b", {}, pg.n)))));
    }
    if (data.memo) renderMemo(main, data.memo, pages, { longDate, dataTo, yr, TOC });
    main.append(el("div", { class: "pg", id: `p-${TOC}`, style: "--sec:#c9b48a" },
      el("div", { class: "pg-top" }, el("div", {}, el("div", { class: "pg-kick" }, "JohoBlogs · Intelligence Pack"), el("h2", {}, "Contents")),
        el("div", { class: "pg-note" }, "Every entry is a link. The tab row on each page jumps between sections; ⌂ returns here.")),
      el("div", { class: "pg-body" }, el("div", { class: "pg-in" }, toc)), foot(TOC)));

    for (const pg of pages) {
      const acc = accent(pg.sec);
      const side = pg.blocks.length > 1 && pg.blocks[0].type === "dials";
      const inner = el("div", { class: "pg-in" + (side ? " side" : "") });
      const body = el("div", { class: "pg-body" }, inner);
      const page = el("div", { class: "pg", id: `p-${pg.n}`, style: `--sec:${acc};--accent:${acc}` },
        el("div", { class: "pg-top" }, el("div", {}, el("div", { class: "pg-kick" }, `Section ${pg.sec.num} · ${pg.sec.tab || pg.sec.title}`), el("h2", {}, pg.title)),
          el("div", { class: "pg-brand" }, "JohoBlogs", el("br"), "Intelligence Pack")),
        chips(pg.sec.id), body, foot(pg.n));
      main.append(page);
      for (const b of pg.blocks) {
        let node;
        try { node = RENDER[b.type](b); } catch (e) { console.error(b.id, e); node = el("div", { class: "card" }, `Could not draw ${b.title || b.id}.`); }
        if (node.querySelector && node.querySelector(".chartbox")) node.classList.add("grow");
        inner.append(node);
      }
    }
    const lastN = pages.length + P0;
    main.append(el("div", { class: "pg disc", id: `p-${lastN}`, style: "--sec:#c9b48a" },
      el("div", { class: "pg-top" }, el("div", {}, el("div", { class: "pg-kick" }, "JohoBlogs · Intelligence Pack"), el("h2", {}, "Important information"))),
      el("div", { class: "pg-body" }, el("div", { class: "pg-in" },
        ...DISCLAIMER.map((t) => el("p", {}, t)),
        el("p", { class: "src-note" }, "Data: FRED (Federal Reserve Bank of St. Louis), U.S. Treasury, Yahoo Finance, CFTC Commitments of Traders, Bank of England, Deutsche Bundesbank, Japan Ministry of Finance, Bank of Canada. Charts drawn with TradingView Lightweight Charts™."),
        el("p", { class: "src-note" }, INSPIRED),
        el("p", { class: "copy" }, `© ${yr} JohoBlogs. All rights reserved. No part of this pack may be reproduced or redistributed without permission.`))),
      foot(lastN)));
    // pages whose content is taller than the page are scaled down to fit (charts then fill the space left)
    const fit = () => document.querySelectorAll(".pg-in").forEach((inn) => {
      inn.style.zoom = ""; inn.style.height = "";
      const have = inn.parentElement.clientHeight, need = inn.scrollHeight;
      if (need > have + 2) { const z = Math.max(0.4, have / need); inn.style.zoom = String(z); inn.style.height = have / z + "px"; }
    });
    [300, 1200, 3000].forEach((ms) => setTimeout(fit, ms));
    window.addEventListener("beforeprint", fit);
    if (location.hash) { const t = document.getElementById(location.hash.slice(1)); if (t) setTimeout(() => t.scrollIntoView(), 400); }
  }

  function fillOrphans(grid) {
    const isFull = (c) => c.classList.contains("wide") || c.classList.contains("note-card");
    let open = null;
    for (const c of grid.children) {
      if (isFull(c)) { if (open) open.classList.add("wide", "orphan"); open = null; }
      else if (open) open = null;
      else open = c;
    }
    if (open) open.classList.add("wide", "orphan");
  }

  const helpBtn = document.getElementById("help-btn");
  helpBtn.addEventListener("click", () => { const h = document.getElementById("help"); h.hidden = !h.hidden; helpBtn.setAttribute("aria-expanded", String(!h.hidden)); });

  fetch("data.json", { cache: "no-cache" }).then((r) => r.json()).then(PACK ? renderPack : render).catch((e) => {
    document.getElementById("updated").textContent = "Could not load data.json";
    console.error(e);
  });
})();
