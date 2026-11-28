// Messplatz-Diagramm: Canvas, mehrere Kurven, Zeitachse, Grenzbänder, Ereignisse,
// Fadenkreuz mit Werten, Ziehen zum Zoomen (Doppelklick = alles). Keine Fremdbibliothek.
"use strict";

const CHART_COLORS = ["#c4161c", "#1e6b34", "#e8730c", "#1f5fae", "#7b3fa0", "#0f8a8a", "#5f6368"];

class Chart {
  constructor(canvas, opts = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.opts = Object.assign({ live: false, windowS: 60, zoomable: true, axisUnits: true,
      emptyText: "Noch keine Messwerte", maxPoints: 4000 }, opts);
    this.series = [];          // {id, name, unit, color, decimals, points:[[t,v]], envelope:[[t,min,max]], hidden, axis}
    this.limits = [];          // {low, high, axis}
    this.hlines = [];          // {y, axis, color, dash, label} – z. B. Warn- und Eingriffsgrenzen einer Regelkarte
    this.events = [];          // {t0, t1, label}
    this.view = null;          // {t0, t1} beim Zoomen
    this.paused = false;
    this.hover = null;
    this.drag = null;
    this._raf = null;
    this._bind();
    this.resize();
  }

  _bind() {
    const c = this.canvas;
    this._ro = new ResizeObserver(() => this.resize());
    this._ro.observe(c.parentElement || c);
    c.addEventListener("mousemove", (e) => {
      const r = c.getBoundingClientRect();
      this.hover = { x: e.clientX - r.left, y: e.clientY - r.top };
      if (this.drag) this.drag.x1 = this.hover.x;
      this.draw();
    });
    c.addEventListener("mouseleave", () => { this.hover = null; this.drag = null; this.draw(); });
    c.addEventListener("mousedown", (e) => {
      if (!this.opts.zoomable) return;
      const r = c.getBoundingClientRect();
      this.drag = { x0: e.clientX - r.left, x1: e.clientX - r.left };
    });
    c.addEventListener("mouseup", () => {
      if (!this.drag) return;
      const { x0, x1 } = this.drag;
      this.drag = null;
      if (Math.abs(x1 - x0) > 8 && this._scale) {
        const a = this._scale.tOf(Math.min(x0, x1)), b = this._scale.tOf(Math.max(x0, x1));
        this.view = { t0: a, t1: b };
        if (this.opts.live) this.paused = true;
        this.onZoom && this.onZoom(this.view);
      }
      this.draw();
    });
    c.addEventListener("dblclick", () => { this.resetZoom(); });
  }

  resetZoom() {
    this.view = null;
    if (this.opts.live) this.paused = false;
    this.onZoom && this.onZoom(null);
    this.draw();
  }

  destroy() { this._ro.disconnect(); }

  resize() {
    const dpr = this.opts.dpr || window.devicePixelRatio || 1;
    const rect = this.canvas.getBoundingClientRect();
    if (!rect.width) return;
    this.w = rect.width; this.h = rect.height;
    this.canvas.width = Math.round(rect.width * dpr);
    this.canvas.height = Math.round(rect.height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.draw();
  }

  setSeries(list) {
    const old = Object.fromEntries(this.series.map((s) => [s.id, s]));
    this.series = list.map((s, i) => Object.assign({ points: [], envelope: null, hidden: false,
      color: CHART_COLORS[i % CHART_COLORS.length], decimals: 3, axis: s.unit }, old[s.id] ? { points: old[s.id].points, hidden: old[s.id].hidden } : {}, s));
    this.draw();
  }

  append(id, pts) {
    const s = this.series.find((x) => x.id === id);
    if (!s || !pts.length) return;
    const last = s.points.length ? s.points[s.points.length - 1][0] : -Infinity;
    for (const p of pts) if (p[0] > last) s.points.push(p);
    const keepFrom = Date.now() / 1000 - Math.max(this.opts.windowS * 2, 120);
    if (s.points.length > 20000 || (s.points.length && s.points[0][0] < keepFrom - 600)) {
      let i = 0;
      while (i < s.points.length && s.points[i][0] < keepFrom) i++;
      s.points.splice(0, i);
    }
    this.schedule();
  }

  schedule() {
    if (this._raf) return;
    this._raf = requestAnimationFrame(() => { this._raf = null; this.draw(); });
  }

  _range() {
    if (this.view) return [this.view.t0, this.view.t1];
    if (this.opts.live) {
      const now = this.paused && this._frozen ? this._frozen : (window.serverNow ? window.serverNow() : Date.now() / 1000);
      if (!this.paused) this._frozen = now;
      return [now - this.opts.windowS, now];
    }
    let t0 = Infinity, t1 = -Infinity;
    for (const s of this.series) {
      if (s.points.length) { t0 = Math.min(t0, s.points[0][0]); t1 = Math.max(t1, s.points[s.points.length - 1][0]); }
    }
    if (!isFinite(t0)) return [0, 1];
    if (this.opts.padX) { const p = Math.max((t1 - t0) * 0.04, this.opts.padX); t0 -= p; t1 += p; }
    if (t1 <= t0) t1 = t0 + 1;
    return [t0, t1];
  }

  draw() {
    const ctx = this.ctx, W = this.w, H = this.h;
    if (!W) return;
    ctx.clearRect(0, 0, W, H);
    const [t0, t1] = this._range();
    const visible = this.series.filter((s) => !s.hidden);
    const axes = [...new Set(visible.map((s) => s.axis))].slice(0, 2);
    const L = axes.length ? 64 : 20, R = axes.length > 1 ? 64 : 16, T = 14, B = 26;
    const PW = Math.max(10, W - L - R), PH = Math.max(10, H - T - B);
    const scales = {};
    for (const a of axes) {
      let lo = Infinity, hi = -Infinity;
      for (const s of visible.filter((x) => x.axis === a)) {
        for (const p of s.points) if (p[0] >= t0 && p[0] <= t1 && p[1] != null) { lo = Math.min(lo, p[1]); hi = Math.max(hi, p[1]); }
        if (s.envelope) for (const e of s.envelope) if (e[0] >= t0 && e[0] <= t1) {
          if (e[1] != null) lo = Math.min(lo, e[1]); if (e[2] != null) hi = Math.max(hi, e[2]);
        }
      }
      for (const lim of this.limits.filter((l) => l.axis === a)) {
        for (const v of [lim.low, lim.high]) if (v != null && isFinite(v) && isFinite(lo)) {
          if (v > lo - (hi - lo) * 2 && v < hi + (hi - lo) * 2) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
        }
      }
      for (const hl of this.hlines.filter((l) => l.axis === a)) if (hl.y != null && isFinite(hl.y) && (isFinite(lo) || true)) {
        lo = Math.min(isFinite(lo) ? lo : hl.y, hl.y); hi = Math.max(isFinite(hi) ? hi : hl.y, hl.y);
      }
      if (!isFinite(lo)) { lo = 0; hi = 1; }
      const pad = (hi - lo) * 0.1 || Math.abs(hi) * 0.001 || 0.001;
      scales[a] = { lo: lo - pad, hi: hi + pad };
    }
    const xOf = (t) => L + (t - t0) / (t1 - t0) * PW;
    const tOf = (x) => t0 + (x - L) / PW * (t1 - t0);
    const yOf = (a, v) => T + (scales[a].hi - v) / (scales[a].hi - scales[a].lo) * PH;
    this._scale = { xOf, tOf, L, R, T, B, PW, PH };
    const css = getComputedStyle(document.documentElement);
    const grid = css.getPropertyValue("--chart-grid").trim() || "#e5e7eb";
    const text = css.getPropertyValue("--chart-text").trim() || "#6b7280";
    ctx.font = "11px Inter, 'Segoe UI', system-ui, sans-serif";

    // Ereignisse
    for (const e of this.events) {
      const a = Math.max(L, xOf(e.t0)), b = Math.min(L + PW, xOf(e.t1 || e.t0));
      if (b < L || a > L + PW) continue;
      ctx.fillStyle = "rgba(220,38,38,.12)";
      ctx.fillRect(a, T, Math.max(3, b - a), PH);
    }
    // Sollbereiche
    for (const lim of this.limits) {
      if (!scales[lim.axis]) continue;
      if (lim.low != null && lim.high != null) {
        ctx.fillStyle = "rgba(22,163,74,.08)";
        const y1 = yOf(lim.axis, lim.high), y2 = yOf(lim.axis, lim.low);
        ctx.fillRect(L, Math.max(T, y1), PW, Math.min(T + PH, y2) - Math.max(T, y1));
      }
    }
    // Raster
    ctx.strokeStyle = grid; ctx.lineWidth = 1; ctx.fillStyle = text;
    axes.forEach((a, ai) => {
      const sc = scales[a];
      const dec = decimalsFor(sc.hi - sc.lo);
      for (let i = 0; i <= 4; i++) {
        const v = sc.lo + (sc.hi - sc.lo) * i / 4, y = yOf(a, v);
        if (ai === 0) { ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(L + PW, y); ctx.stroke(); }
        ctx.textAlign = ai === 0 ? "right" : "left";
        ctx.fillText(fmtNum(v, dec), ai === 0 ? L - 6 : L + PW + 6, y + 4);
      }
      if (this.opts.axisUnits) {
        ctx.textAlign = ai === 0 ? "left" : "right";
        ctx.fillText(a, ai === 0 ? 4 : W - 4, 11);
      }
    });
    ctx.textAlign = "center";
    const span = t1 - t0;
    if (this.opts.integerX) {
      const a = Math.ceil(t0), b = Math.floor(t1), step = Math.max(1, Math.ceil((b - a + 1) / 12));
      for (let t = a; t <= b; t += step) ctx.fillText(this.opts.xFormat ? this.opts.xFormat(t) : String(t), xOf(t), H - 8);
    } else for (let i = 0; i <= 5; i++) {
      const t = t0 + span * i / 5, x = xOf(t);
      ctx.fillText(this.opts.xFormat ? this.opts.xFormat(t) : fmtTime(t, span), Math.min(Math.max(x, L + 24), L + PW - 24), H - 8);
    }
    // Linien der Regelkarte (mit Beschriftung rechts im Diagramm)
    for (const hl of this.hlines) {
      if (!scales[hl.axis] || hl.y == null) continue;
      const y = yOf(hl.axis, hl.y);
      ctx.save(); ctx.setLineDash(hl.dash ? [6, 4] : []); ctx.strokeStyle = hl.color; ctx.lineWidth = hl.width || 1.4;
      ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(L + PW, y); ctx.stroke();
      if (hl.label) { ctx.setLineDash([]); ctx.fillStyle = hl.color; ctx.textAlign = "right"; ctx.font = "600 10.5px Inter, 'Segoe UI', sans-serif"; ctx.fillText(hl.label, L + PW - 4, y - 4); }
      ctx.restore();
    }
    // Grenzlinien
    ctx.setLineDash([5, 4]); ctx.strokeStyle = "#dc2626";
    for (const lim of this.limits) for (const v of [lim.low, lim.high]) {
      if (v == null || !scales[lim.axis]) continue;
      const y = yOf(lim.axis, v);
      if (y < T || y > T + PH) continue;
      ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(L + PW, y); ctx.stroke();
    }
    ctx.setLineDash([]);
    // Kurven
    ctx.save(); ctx.beginPath(); ctx.rect(L, T, PW, PH); ctx.clip();
    let empty = true;
    for (const s of visible) {
      if (!scales[s.axis]) continue;
      if (s.envelope && s.envelope.length) {
        ctx.fillStyle = hexA(s.color, 0.16); ctx.beginPath();
        let started = false;
        for (const e of s.envelope) if (e[2] != null) { const x = xOf(e[0]), y = yOf(s.axis, e[2]); started ? ctx.lineTo(x, y) : ctx.moveTo(x, y); started = true; }
        for (let i = s.envelope.length - 1; i >= 0; i--) { const e = s.envelope[i]; if (e[1] != null) ctx.lineTo(xOf(e[0]), yOf(s.axis, e[1])); }
        ctx.closePath(); ctx.fill();
      }
      ctx.strokeStyle = s.color; ctx.lineWidth = 1.6; ctx.beginPath();
      let pen = false, prev = null;
      const pts = s.points;
      let i = lowerBound(pts, t0);
      if (i > 0) i--;
      const step = Math.max(1, Math.floor((pts.length - i) / this.opts.maxPoints));
      for (; i < pts.length; i += step) {
        const p = pts[i];
        if (p[1] == null) { pen = false; continue; }
        const x = xOf(p[0]), y = yOf(s.axis, p[1]);
        if (!s.connect && prev && p[0] - prev > Math.max(span / 50, 2)) pen = false;
        pen ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
        pen = true; prev = p[0]; empty = false;
        if (p[0] > t1) break;
      }
      ctx.stroke();
      if (s.markers) {
        for (const p of pts) {
          if (p[1] == null || p[0] < t0 || p[0] > t1) continue;
          const lim = this.limits.find((l) => l.axis === s.axis) || {};
          const bad = (lim.low != null && p[1] < lim.low) || (lim.high != null && p[1] > lim.high);
          ctx.fillStyle = s.markerColor ? s.markerColor(p[1], p) : bad ? "#dc2626" : s.color;
          ctx.beginPath(); ctx.arc(xOf(p[0]), yOf(s.axis, p[1]), s.markerSize || 5, 0, 7); ctx.fill();
          ctx.strokeStyle = "#fff"; ctx.lineWidth = 1.5; ctx.stroke();
        }
      }
    }
    ctx.restore();
    if (empty) {
      ctx.fillStyle = text; ctx.textAlign = "center"; ctx.font = "14px Inter, 'Segoe UI', sans-serif";
      ctx.fillText(this.opts.emptyText, L + PW / 2, T + PH / 2);
    }
    // Auswahl beim Ziehen
    if (this.drag) {
      ctx.fillStyle = "rgba(37,99,235,.12)";
      ctx.fillRect(Math.min(this.drag.x0, this.drag.x1), T, Math.abs(this.drag.x1 - this.drag.x0), PH);
    }
    // Fadenkreuz
    if (this.hover && this.hover.x >= L && this.hover.x <= L + PW && !this.drag) {
      const t = tOf(this.hover.x);
      ctx.strokeStyle = "rgba(17,24,39,.35)"; ctx.beginPath(); ctx.moveTo(this.hover.x, T); ctx.lineTo(this.hover.x, T + PH); ctx.stroke();
      const rows = [];
      for (const s of visible) {
        const p = nearest(s.points, t);
        if (!p) continue;
        rows.push([s.color, `${s.name}: ${p[1] == null ? "ungültig" : fmtNum(p[1], s.decimals)} ${s.unit}`]);
        if (p[1] != null && scales[s.axis]) {
          ctx.fillStyle = s.color; ctx.beginPath(); ctx.arc(xOf(p[0]), yOf(s.axis, p[1]), 3.5, 0, 7); ctx.fill();
        }
      }
      rows.unshift([null, this.opts.xFormat ? this.opts.xFormat(nearest(visible[0] ? visible[0].points : [], t)?.[0] ?? t) : fmtTime(t, 1, true)]);
      ctx.font = "12px Inter, 'Segoe UI', sans-serif";
      const bw = Math.max(...rows.map((r) => ctx.measureText(r[1]).width)) + 26, bh = rows.length * 17 + 10;
      let bx = this.hover.x + 12; if (bx + bw > W) bx = this.hover.x - bw - 12;
      const by = T + 6;
      ctx.fillStyle = "rgba(17,24,39,.92)"; roundRect(ctx, bx, by, bw, bh, 8); ctx.fill();
      rows.forEach((r, i) => {
        if (r[0]) { ctx.fillStyle = r[0]; ctx.fillRect(bx + 8, by + 10 + i * 17, 8, 8); }
        ctx.fillStyle = "#fff"; ctx.textAlign = "left"; ctx.fillText(r[1], bx + (r[0] ? 20 : 8), by + 18 + i * 17);
      });
    }
  }

  toPNG(title) {
    // Diagramm in hoher Auflösung mit weißem Hintergrund (für Präsentationen)
    const scale = Math.max(2, this.opts.dpr || 2), W = this.w, H = this.h + (title ? 40 : 0);
    const c = document.createElement("canvas");
    c.width = W * scale; c.height = H * scale;
    const x = c.getContext("2d");
    x.scale(scale, scale);
    x.fillStyle = "#fff"; x.fillRect(0, 0, W, H);
    if (title) { x.fillStyle = "#111827"; x.font = "600 16px Inter, 'Segoe UI', sans-serif"; x.fillText(title, 16, 26); }
    const hover = this.hover; this.hover = null; this.draw();
    x.drawImage(this.canvas, 0, title ? 40 : 0, W, this.h);
    this.hover = hover; this.draw();
    return c.toDataURL("image/png");
  }
}

function lowerBound(pts, t) { let lo = 0, hi = pts.length; while (lo < hi) { const m = (lo + hi) >> 1; if (pts[m][0] < t) lo = m + 1; else hi = m; } return lo; }
function nearest(pts, t) { if (!pts.length) return null; const i = lowerBound(pts, t); const a = pts[Math.max(0, i - 1)], b = pts[Math.min(pts.length - 1, i)]; return Math.abs(a[0] - t) < Math.abs(b[0] - t) ? a : b; }
function decimalsFor(span) { if (!(span > 0)) return 2; return Math.max(0, Math.min(6, Math.ceil(-Math.log10(span / 10)))); }
function fmtNum(v, d = 3) { if (v == null || !isFinite(v)) return "–"; return v.toLocaleString("de-DE", { minimumFractionDigits: d, maximumFractionDigits: d }); }
function fmtTime(t, span, seconds) {
  const d = new Date(t * 1000), p = (n) => String(n).padStart(2, "0");
  const hms = `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  if (seconds) return `${p(d.getDate())}.${p(d.getMonth() + 1)}. ${hms}.${String(d.getMilliseconds()).padStart(3, "0")}`;
  if (span > 2 * 86400) return `${p(d.getDate())}.${p(d.getMonth() + 1)}. ${p(d.getHours())}:${p(d.getMinutes())}`;
  return span < 20 ? `${hms}.${String(Math.floor(d.getMilliseconds() / 100))}` : hms;
}
function hexA(hex, a) { const n = parseInt(hex.slice(1), 16); return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`; }
function roundRect(ctx, x, y, w, h, r) { ctx.beginPath(); ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r); ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath(); }

// Kleine Verlaufslinie für Übersichtskarten
function sparkline(canvas, pts, color) {
  const dpr = window.devicePixelRatio || 1, r = canvas.getBoundingClientRect();
  if (!r.width) return;
  canvas.width = r.width * dpr; canvas.height = r.height * dpr;
  const x = canvas.getContext("2d"); x.scale(dpr, dpr);
  const v = pts.filter((p) => p[1] != null);
  if (v.length < 2) return;
  const t0 = pts[0][0], t1 = pts[pts.length - 1][0] || t0 + 1;
  let lo = Math.min(...v.map((p) => p[1])), hi = Math.max(...v.map((p) => p[1]));
  if (hi === lo) { hi += 1e-9; lo -= 1e-9; }
  x.strokeStyle = color; x.lineWidth = 1.5; x.beginPath();
  v.forEach((p, i) => { const px = (p[0] - t0) / (t1 - t0 || 1) * r.width, py = 3 + (hi - p[1]) / (hi - lo) * (r.height - 6); i ? x.lineTo(px, py) : x.moveTo(px, py); });
  x.stroke();
}
