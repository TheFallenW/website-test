// Messplatz – Oberfläche. Reines JavaScript, kein Build-Schritt, keine Internetverbindung nötig.
"use strict";

// ---------------------------------------------------------------------------
// Zustand, Helfer
// ---------------------------------------------------------------------------
const S = {
  devices: [], byId: {}, recordings: [], status: null, config: null,
  live: {},                 // live[devId][channel] = [[t, v], ...] (letzte 15 min, im Browser)
  liveSubs: new Set(), deviceSubs: new Set(), eventSubs: new Set(),
  feed: [], cleanup: [], offset: 0, started: Date.now(), connected: false,
  line: null, lineSubs: new Set(),
};
window.serverNow = () => Date.now() / 1000 + S.offset;

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v, d = 3) => (v == null || !isFinite(v)) ? "–" : Number(v).toLocaleString("de-DE", { minimumFractionDigits: d, maximumFractionDigits: d });
const pct = (v) => v == null ? "–" : `${num(v, 1)} %`;
const dt = (t, withSec = true) => t ? new Date(t * 1000).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", ...(withSec ? { second: "2-digit" } : {}) }) : "–";
const tm = (t) => t ? new Date(t * 1000).toLocaleTimeString("de-DE") : "–";
function dur(s) {
  if (s == null) return "–"; s = Math.max(0, Math.round(s));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  return h ? `${h} h ${m} min` : m ? `${m} min ${x} s` : `${x} s`;
}
const KIND = { laser: { label: "Laser-Abstand", icon: "laser" }, capacitive: { label: "Kapazitiv", icon: "capa" }, thermo: { label: "Temperatur", icon: "thermo" }, calc: { label: "Berechnet", icon: "bolt" } };
const RULES = { limit: "Grenzwert", spike: "Großer Ausschlag", deviation: "Abweichung vom Startwert", signal: "Signalverlust" };
const KIND_LABEL = { continuous: "Dauermessung", single: "Einzelmessreihe", msa: "Fähigkeitsstudie", line: "Linienprüfung" };
const VERDICT_MSA = { green: "Messmittel fähig", yellow: "Studie noch nicht abgeschlossen", red: "Messmittel nicht fähig" };
const VERDICT = { green: ["In Ordnung", "Alles im grünen Bereich"], yellow: ["Beobachten", "Im Blick behalten"], red: ["Handlungsbedarf", "Handlungsbedarf"] };

async function api(method, path, body) {
  const res = await fetch(path, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body ? JSON.stringify(body) : undefined });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Fehler ${res.status}`);
  return data;
}
const GET = (p) => api("GET", p), POST = (p, b) => api("POST", p, b || {}), PATCH = (p, b) => api("PATCH", p, b), DEL = (p) => api("DELETE", p);

function toast(text, kind = "") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`; el.textContent = text;
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), kind === "bad" ? 9000 : 4500);
}
async function guard(fn, okText) {
  try { const r = await fn(); if (okText) toast(okText, "ok"); return r; } catch (e) { toast(e.message, "bad"); return null; }
}
function modal(html, opts = {}) {
  const box = $("#modal-box");
  box.className = `modal-box ${opts.wide ? "wide" : ""}`;
  box.innerHTML = html; icons(box);
  $("#modal").classList.remove("hidden");
  const close = () => $("#modal").classList.add("hidden");
  $$("[data-close]", box).forEach((b) => b.onclick = close);
  return { box, close };
}
$("#modal").addEventListener("mousedown", (e) => { if (e.target.id === "modal") $("#modal").classList.add("hidden"); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("#modal").classList.add("hidden"); });
function download(url) { const a = document.createElement("a"); a.href = url; a.download = ""; document.body.appendChild(a); a.click(); a.remove(); }
function downloadData(dataUrl, name) { const a = document.createElement("a"); a.href = dataUrl; a.download = name; a.click(); }

// ---------------------------------------------------------------------------
// Symbole (eigene, schlichte SVG-Pfade)
// ---------------------------------------------------------------------------
const ICONS = {
  grid: '<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/>',
  wave: '<path d="M2 12h3l3-7 4 14 3-9 2 2h5"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4"/><path d="M12 1v4M12 19v4M1 12h4M19 12h4"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6V14M12 17.5v.5"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  laser: '<rect x="3" y="5" width="9" height="9" rx="2"/><path d="M7.5 14v4M12 9.5h3M15 9.5l5 9M15 9.5l3 9"/>',
  capa: '<path d="M8 4v16M16 4v16M2 12h6M16 12h6"/>',
  thermo: '<path d="M14 14.8V5a2 2 0 1 0-4 0v9.8a4 4 0 1 0 4 0z"/><path d="M12 9v7"/>',
  play: '<path d="M7 4v16l13-8z"/>', pause: '<path d="M7 4h3v16H7zM14 4h3v16h-3z"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
  plus: '<path d="M12 5v14M5 12h14"/>', trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
  download: '<path d="M12 4v11M7 10l5 5 5-5M4 20h16"/>', doc: '<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5M10 13h6M10 17h6"/>',
  image: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="m21 16-5-5-9 9"/>',
  slide: '<rect x="2" y="4" width="20" height="13" rx="2"/><path d="M8 21h8M12 17v4M6 13l3-3 3 2 5-5"/>',
  zero: '<circle cx="12" cy="12" r="8"/><path d="M8 12h8"/>', zoom: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5M8 11h6"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/>', warn: '<path d="M12 3 2 20h20z"/><path d="M12 10v4M12 17v.5"/>',
  back: '<path d="M15 5l-7 7 7 7"/>', chevron: '<path d="m6 9 6 6 6-6"/>', table: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 4v16"/>',
  bolt: '<path d="M13 2 4 14h7l-1 8 9-12h-7z"/>',
  line: '<path d="M2 17h20M4 17l2 3M20 17l-2 3"/><rect x="5" y="10" width="5" height="7" rx="1"/><rect x="13" y="12" width="5" height="5" rx="1"/><path d="M12 2v5M10 5l2 2 2-2"/>',
  phone: '<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>', bell: '<path d="M6 16V11a6 6 0 1 1 12 0v5l2 2H4z"/><path d="M10 20a2 2 0 0 0 4 0"/>', check: '<path d="m5 12 5 5 9-10"/>', edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
};
function icon(name) { return `<svg viewBox="0 0 24 24" width="100%" height="100%" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">${ICONS[name] || ""}</svg>`; }
function icons(root = document) { $$("[data-icon]", root).forEach((el) => { if (!el.dataset.done) { el.innerHTML = icon(el.dataset.icon); el.dataset.done = 1; } }); }

// ---------------------------------------------------------------------------
// Live-Verbindung zum Server (Server-Sent Events)
// ---------------------------------------------------------------------------
function connect() {
  const es = new EventSource("/api/stream");
  es.addEventListener("hello", () => { S.connected = true; topbar(); });
  es.addEventListener("live", (e) => {
    const data = JSON.parse(e.data);
    let latest = 0;
    for (const [dev, chans] of Object.entries(data)) {
      S.live[dev] = S.live[dev] || {};
      for (const [ch, pts] of Object.entries(chans)) {
        const buf = (S.live[dev][ch] = S.live[dev][ch] || []);
        const last = buf.length ? buf[buf.length - 1][0] : 0;
        for (const p of pts) if (p[0] > last) buf.push(p);
        const cut = Date.now() / 1000 + S.offset - 900;
        if (buf.length > 30000 || (buf.length && buf[0][0] < cut - 60)) buf.splice(0, buf.findIndex((p) => p[0] >= cut));
        if (pts.length) latest = Math.max(latest, pts[pts.length - 1][0]);
      }
    }
    if (latest) { const off = latest - Date.now() / 1000; if (Math.abs(off - S.offset) > 0.3) S.offset = off; }
    S.liveSubs.forEach((f) => f(data));
  });
  es.addEventListener("devices", (e) => {
    S.devices = JSON.parse(e.data);
    S.byId = Object.fromEntries(S.devices.map((d) => [d.id, d]));
    onDevicesGlobal();
    S.deviceSubs.forEach((f) => f(S.devices));
  });
  es.addEventListener("recordings", (e) => { S.recordings = JSON.parse(e.data); topbar(); });
  es.addEventListener("device", (e) => {
    const d = JSON.parse(e.data);
    if (Date.now() - S.started < 4000 || (S.byId[d.id] && S.byId[d.id].demo)) return;
    if (d.event === "added") toast(`Sensor gefunden: ${d.name}`, "ok");
    if (d.event === "verbunden") toast(`${d.name} ist verbunden`, "ok");
    if (d.event === "getrennt") toast(`${d.name} wurde getrennt`, "warn");
  });
  es.addEventListener("event", (e) => {
    const ev = JSON.parse(e.data);
    S.feed.unshift(ev); S.feed = S.feed.slice(0, 100);
    if (ev.open) toast(`Auffälligkeit (${ev.measurement}): ${ev.message}`, "bad");
    S.eventSubs.forEach((f) => f(ev));
  });
  es.addEventListener("recording", (e) => {
    const r = JSON.parse(e.data);
    toast(r.event === "started" ? `Dauermessung gestartet: ${r.name}` : `Dauermessung beendet: ${r.name}`, "ok");
  });
  es.addEventListener("search", (e) => { const s = JSON.parse(e.data); S.searching = !!s.running; });
  es.addEventListener("line", (e) => { S.line = JSON.parse(e.data); linePill(); S.lineSubs.forEach((f) => f(S.line)); });
  es.addEventListener("line_alarm", (e) => {
    const a = JSON.parse(e.data);
    toast(`${a.level === "act" ? "EINGREIFEN" : "Warnung"} – ${a.message}`, a.level === "act" ? "bad" : "warn");
  });
  es.onerror = () => { S.connected = false; topbar(); };
}


// ---------------------------------------------------------------------------
// Aktueller Sensor (immer genau einer, oben auswählbar)
// ---------------------------------------------------------------------------
S.sel = localStorage.getItem("mp-sensor") || "";
S.userPicked = localStorage.getItem("mp-sensor-picked") === "1";
S.lastRec = {};
const CH_COLORS = CHART_COLORS;

function current() { return S.byId[S.sel] || null; }
function ensureSelection() {
  if (S.byId[S.sel]) return false;
  const d = S.devices.find((x) => x.status === "verbunden" && !x.demo) || S.devices.find((x) => x.status === "verbunden") || S.devices[0];
  if (d) { S.sel = d.id; localStorage.setItem("mp-sensor", d.id); return true; }
  return false;
}
function selectSensor(id, byUser = true) {
  S.sel = id; localStorage.setItem("mp-sensor", id);
  if (byUser) { S.userPicked = true; localStorage.setItem("mp-sensor-picked", "1"); }
  closeMenu(); header();
  if (!/^#\/(archiv|messung|einstellungen|info)/.test(location.hash)) route();
}
// wird bei jeder Geräteliste aufgerufen (unabhängig von der Ansicht)
let lastRealIds = "";
function onDevicesGlobal() {
  const changed = ensureSelection();
  const real = S.devices.filter((d) => !d.demo && d.status === "verbunden");
  const ids = real.map((d) => d.id).join();
  if (ids && ids !== lastRealIds) {
    const fresh = real.find((d) => !lastRealIds.split(",").includes(d.id));
    const cur = current();
    // echter Sensor angesteckt und gerade Demo zu sehen: direkt umschalten (wie sensorTOOL)
    if (fresh && (!cur || cur.demo || cur.status !== "verbunden")) { toast(`${fresh.name} erkannt – wird angezeigt`, "ok"); selectSensor(fresh.id, false); lastRealIds = ids; return; }
  }
  lastRealIds = ids;
  header();
  if (changed && !/^#\/(archiv|messung|einstellungen|info)/.test(location.hash)) route();
}

function header() {
  const d = current();
  $("#sensor-img").innerHTML = d ? sensorArt(d.kind) : "";
  $("#sensor-name").textContent = d ? d.name : (S.connected ? "Kein Sensor gefunden" : "Verbinde …");
  $("#sensor-sub").innerHTML = d ? `<span class="dot ${d.status === "verbunden" ? "green" : d.status === "verbindet" ? "yellow" : "red"}"></span>${esc(d.family)} · ${esc(d.kind === "calc" ? prettyFormula(d.model) : d.model)}${d.demo ? ' · <span class="pill demo">Demo</span>' : ""}` : "";
  const rec = $("#rec-pill");
  rec.classList.toggle("hidden", !S.recordings.length);
  rec.textContent = S.recordings.length === 1 ? `Aufnahme läuft: ${S.recordings[0].name}` : `${S.recordings.length} Aufnahmen laufen`;
  rec.onclick = () => location.hash = "#/dauer";
  const sb = $("#statusbar");
  if (!S.connected) { sb.innerHTML = '<span class="dot red"></span>Keine Verbindung zum Messplatz-Programm – läuft das schwarze Fenster noch?'; return; }
  if (!d) { sb.innerHTML = '<span class="dot grey"></span>Suche Sensoren … Sensor per Ethernet anstecken.'; return; }
  const invalid = d.status === "verbunden" && d.channels.some((c) => liveVal(d, c.id).last == null) ? ` · <span class="value-bad">${esc(d.invalid_reason || "ungültiger Messwert")}</span>` : "";
  sb.innerHTML = `<span><span class="dot ${d.status === "verbunden" ? "green" : "red"}"></span> <b>${d.status === "verbunden" ? "Bereit" : d.status === "verbindet" ? "Verbinde …" : "Getrennt"}</b></span>
    <span>${d.kind === "calc" ? "berechnet aus " + Object.entries(d.address.sources || {}).map(([v, ref]) => `${esc(v)} = ${esc((S.byId[ref.split("/")[0]] || {}).name || ref)}`).join(", ") : esc(d.connection)}</span><span>${num(d.rate_hz, 0)} Werte/s</span>${d.serial ? `<span>SN ${esc(d.serial)}</span>` : ""}${invalid}
    <span style="margin-left:auto">${S.devices.filter((x) => x.status === "verbunden").length} Sensor(en) verfügbar</span>`;
}
function topbar() { header(); }
const LINE_STATUS = { ok: ["green", "Prozess stabil"], warn: ["yellow", "Warnung"], act: ["red", "Eingreifen"], off: ["grey", "Linie steht"] };
function linePill() {
  const p = $("#line-pill"), l = S.line;
  if (!p) return;
  p.classList.toggle("hidden", !l || !l.running);
  if (!l || !l.running) return;
  const st = l.phase === "vorlauf" && l.status === "ok" ? ["grey", `Vorlauf ${l.vorlauf_done}/${l.recipe.vorlauf}`] : LINE_STATUS[l.status];
  p.className = `pill line-pill ${st[0]}`;
  p.innerHTML = `<span class="dot ${st[0]}"></span>Linie: ${st[1]}${l.open_alarms.length ? ` · ${l.open_alarms.length} offen` : ""}`;
  p.onclick = () => location.hash = "#/linie";
}

function renderMenu() {
  const m = $("#sensor-menu");
  m.innerHTML = (S.devices.length ? S.devices.map((d) => `<div class="menu-item ${d.id === S.sel ? "on" : ""}" data-id="${esc(d.id)}">
      <div class="sensor-img">${sensorArt(d.kind)}</div><div class="grow"><b>${esc(d.name)}</b><span class="small muted">${esc(d.family)} · ${esc(d.model)}</span></div>
      ${d.demo ? '<span class="pill demo">Demo</span>' : d.status === "verbunden" ? '<span class="pill ok">verbunden</span>' : '<span class="pill bad">getrennt</span>'}</div>`).join("")
    : '<div class="empty">Noch kein Sensor gefunden</div>') +
    `<div class="menu-sep"></div><div class="menu-action" id="mn-search"><i data-icon="search"></i>Jetzt nach Sensoren suchen</div>
     <div class="menu-action" id="mn-thermo"><i data-icon="plus"></i>Thermo-Sensor (Ethernet) eintragen</div>
     <div class="menu-action" id="mn-calc"><i data-icon="plus"></i>Berechneten Kanal anlegen (z. B. Dicke)</div>`;
  icons(m);
  $$(".menu-item", m).forEach((el) => el.onclick = () => selectSensor(el.dataset.id));
  $("#mn-search").onclick = () => { closeMenu(); guard(() => POST("/api/devices/search"), "Suche läuft – neue Sensoren erscheinen gleich"); };
  $("#mn-thermo").onclick = () => { closeMenu(); addThermoDialog(); };
  $("#mn-calc").onclick = () => { closeMenu(); calcDialog(); };
}
function closeMenu() { $("#sensor-menu").classList.add("hidden"); }
$("#sensor-pick").onclick = (e) => { e.stopPropagation(); const m = $("#sensor-menu"); if (m.classList.contains("hidden")) { renderMenu(); m.classList.remove("hidden"); } else closeMenu(); };
document.addEventListener("click", (e) => { if (!e.target.closest("#sensor-menu") && !e.target.closest("#sensor-pick")) closeMenu(); });

// ---------------------------------------------------------------------------
// Navigation
// ---------------------------------------------------------------------------
const VIEWS = {
  "": ["live", viewLive], einzel: ["single", viewSingle], dauer: ["continuous", viewContinuous], linie: ["line", viewLine], archiv: ["archive", viewArchive],
  messung: ["archive", viewDetail], einstellungen: ["settings", viewSettings], info: ["help", viewHelp], hilfe: ["help", viewHelp],
};
function route() {
  S.cleanup.forEach((f) => { try { f(); } catch (e) { /* egal */ } });
  S.cleanup = []; S.liveSubs.clear(); S.deviceSubs.clear(); S.eventSubs.clear(); S.lineSubs.clear();
  const [path, query] = location.hash.replace(/^#\/?/, "").split("?");
  const [name, arg] = path.split("/");
  const [nav, fn] = VIEWS[name] || VIEWS[""];
  $$("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.view === nav));
  const view = $("#view");
  view.innerHTML = ""; view.scrollTop = 0;
  fn(view, decodeURIComponent(arg || ""), new URLSearchParams(query || ""));
  icons(view);
}
window.addEventListener("hashchange", route);
function onDevices(f) { S.deviceSubs.add(f); }
function every(ms, f) { const id = setInterval(f, ms); S.cleanup.push(() => clearInterval(id)); }
function majorOf(d) { return d.channels.find((c) => c.major) || d.channels[0]; }
function liveVal(d, ch) { return d && d.live && d.live[ch] ? d.live[ch] : {}; }
function lastLive(d, ch) { const b = ((S.live[d.id] || {})[ch]) || []; return b.length ? b[b.length - 1][1] : liveVal(d, ch).last; }
function limitState(v, lim) {
  if (v == null || !lim) return "";
  if ((lim.high != null && v > lim.high) || (lim.low != null && v < lim.low)) return "value-bad";
  return "";
}
function decimals(d, c) { const v = localStorage.getItem(`mp-dec-${d.id}-${c.id}`); return v == null ? c.decimals : +v; }
function noSensor(view) {
  view.innerHTML = `<div class="card empty"><b>Kein Sensor ausgewählt</b>Sensor per Ethernet anstecken – er erscheint oben automatisch. Thermo-Sensoren einmal über das Sensormenü oben links eintragen.</div>`;
  onDevices(() => { if (current()) route(); });
}
function recOf(devId) { return S.recordings.find((r) => r.series.some((s) => s.device_id === devId)); }
function statusPill(d) {
  if (d.status === "verbunden") return d.demo ? '<span class="pill demo">Demo</span>' : '<span class="pill ok">Verbunden</span>';
  return d.status === "verbindet" ? '<span class="pill warn">Verbindet …</span>' : '<span class="pill bad">Getrennt</span>';
}

// ---------------------------------------------------------------------------
// Datenaufnahme (Startansicht)
// ---------------------------------------------------------------------------
function viewLive(view) {
  let d = current();
  if (!d) return noSensor(view);
  const id = d.id;
  const settings = (d.settings || []);
  view.innerHTML = `<div class="live ${localStorage.getItem("mp-side") === "closed" ? "side-closed" : ""}" id="lv">
    <aside class="side">
      <button class="side-toggle" id="lv-toggle" title="Seitenleiste ein-/ausblenden"><i data-icon="back"></i></button>
      <div class="card daq"><button class="start" id="daq-start"><i data-icon="play"></i>Aufnahme starten</button>
        <button class="stop" id="daq-stop"><i data-icon="stop"></i>Stoppen</button><div class="daq-state" id="daq-state"></div></div>
      <details class="acc"><summary>Signalverarbeitung</summary><div class="acc-body" id="acc-proc"></div></details>
      <details class="acc"><summary>Master (Nullpunkt)</summary><div class="acc-body" id="acc-master"></div></details>
      <details class="acc"><summary>Grenzwerte</summary><div class="acc-body" id="acc-limits"></div></details>
      ${settings.length ? `<details class="acc"><summary>${d.kind === "thermo" ? "Einstellungen Infrarot" : "Einstellungen am Sensor"}</summary><div class="acc-body" id="acc-dev"></div></details>` : ""}
      <details class="acc" id="acc-last-wrap"><summary>Letzte Aufnahme</summary><div class="acc-body" id="acc-last"><span class="hint">Nach dem Stoppen einer Aufnahme stehen hier die Exporte bereit.</span></div></details>
      <details class="acc"><summary>Sensor</summary><div class="acc-body" id="acc-info"></div></details>
      ${d.demo ? `<details class="acc"><summary>Vorführung (Demo)</summary><div class="acc-body"><span class="hint">${d.kind === "calc" ? "Stoß auf das Bauteil: beide Laser schwingen, die Dicke bleibt ruhig." : "Typische Ereignisse auslösen."}</span>
        <div class="row"><button class="btn btn-sm" data-demo="spike">Stoß</button><button class="btn btn-sm" data-demo="drift">Drift</button><button class="btn btn-sm" data-demo="dropout">Signalverlust</button><button class="btn btn-sm btn-ghost" data-demo="reset">Normal</button></div></div></details>` : ""}
    </aside>
    <section class="card">
      <div class="values" id="lv-values"></div>
      <div class="chart-bar"><div class="seg" id="lv-window"><button data-w="10">10 s</button><button data-w="30">30 s</button><button data-w="60" class="on">1 min</button><button data-w="300">5 min</button><button data-w="600">10 min</button></div>
        <button class="btn btn-sm" id="lv-pause"></button><span class="grow"></span>
        <span class="hint">Ziehen = vergrößern · Doppelklick = zurück</span><button class="btn btn-sm btn-ghost" id="lv-png" title="Diagramm als Bild speichern"><i data-icon="image"></i></button></div>
      <div class="chart-box"><canvas id="lv-chart"></canvas></div>
      <table class="ch" id="lv-table"></table>
    </section></div>`;
  icons(view);
  $("#lv-toggle").onclick = () => { const c = $("#lv").classList.toggle("side-closed"); localStorage.setItem("mp-side", c ? "closed" : "open"); setTimeout(() => chart.resize(), 50); };

  // Diagramm
  const chart = new Chart($("#lv-chart"), { live: true, windowS: 60 });
  S.cleanup.push(() => chart.destroy());
  const hidden = JSON.parse(localStorage.getItem(`mp-hidden-${id}`) || "[]");
  chart.setSeries(d.channels.map((c, i) => ({ id: c.id, name: c.name, unit: c.unit, decimals: decimals(d, c), color: CH_COLORS[i % CH_COLORS.length], hidden: hidden.includes(c.id) })));
  const syncLimits = () => { chart.limits = d.channels.map((c) => ({ ...(liveVal(d, c.id).limits || {}), axis: c.unit })); chart.draw(); };
  syncLimits();
  for (const c of d.channels) {
    GET(`/api/devices/${encodeURIComponent(id)}/live?channel=${encodeURIComponent(c.id)}&since=${window.serverNow() - 600}&max=3000`)
      .then((r) => { const s = chart.series.find((x) => x.id === c.id); if (!s) return;
        const lastT = r.points.length ? r.points[r.points.length - 1][0] : 0;
        s.points = r.points.concat(s.points.filter((p) => p[0] > lastT)); chart.draw(); }).catch(() => {});
  }
  S.liveSubs.add((data) => { const x = data[id]; if (x) for (const [ch, pts] of Object.entries(x)) chart.append(ch, pts); });
  every(250, () => chart.schedule());
  $$("#lv-window button").forEach((b) => b.onclick = () => { $$("#lv-window button").forEach((x) => x.classList.toggle("on", x === b)); chart.opts.windowS = +b.dataset.w; chart.view = null; chart.draw(); });
  const pauseBtn = $("#lv-pause");
  const syncPause = () => { pauseBtn.innerHTML = chart.paused ? '<i data-icon="play"></i>Weiter' : '<i data-icon="pause"></i>Anhalten'; delete pauseBtn.dataset.done; icons(pauseBtn); };
  pauseBtn.onclick = () => { chart.paused = !chart.paused; if (!chart.paused) chart.view = null; syncPause(); chart.draw(); };
  chart.onZoom = syncPause; syncPause();
  $("#lv-png").onclick = () => downloadData(chart.toPNG(`${d.name} – ${new Date().toLocaleString("de-DE")}`), `${d.name}_${Date.now()}.png`);

  // Große Werte oben und Kanaltabelle unten (wie sensorTOOL)
  $("#lv-values").innerHTML = d.channels.map((c, i) => `<div class="v" data-v="${c.id}"><span>${esc(c.name)} (${esc(c.unit)})</span><b style="color:${CH_COLORS[i % CH_COLORS.length]}">–</b><div class="warnline"></div></div>`).join("") +
    (d.kind === "calc" ? `<div class="formula"><span>Formel</span><b>${esc(d.name)} = ${esc(prettyFormula(d.address.formula))}</b><div id="lv-src"></div></div>` : "");
  $("#lv-table").innerHTML = `<thead><tr><th></th><th>Name</th><th>Farbe</th><th>Aktueller Wert</th><th>Min</th><th>Max</th><th>Peak-to-peak</th><th>Mastering</th><th>Einheit</th><th>Nachkommastellen</th></tr></thead><tbody>${
    d.channels.map((c, i) => `<tr data-row="${c.id}"><td><input type="checkbox" data-show="${c.id}" ${hidden.includes(c.id) ? "" : "checked"} title="Im Diagramm zeigen"></td><td>${esc(c.name)}</td>
      <td><span class="swatch" style="background:${CH_COLORS[i % CH_COLORS.length]}"></span></td><td data-c="cur"></td><td data-c="min"></td><td data-c="max"></td><td data-c="p2p"></td>
      <td><input type="checkbox" data-master="${c.id}" title="Aktuellen Wert als Nullpunkt setzen"></td><td>${esc(c.unit)}</td>
      <td><input type="number" min="0" max="6" data-dec="${c.id}" value="${decimals(d, c)}"></td></tr>`).join("")}</tbody>`;
  $$("[data-show]").forEach((cb) => cb.onchange = () => {
    const s = chart.series.find((x) => x.id === cb.dataset.show); s.hidden = !cb.checked; chart.draw();
    localStorage.setItem(`mp-hidden-${id}`, JSON.stringify(chart.series.filter((x) => x.hidden).map((x) => x.id)));
  });
  $$("[data-dec]").forEach((inp) => inp.onchange = () => {
    localStorage.setItem(`mp-dec-${id}-${inp.dataset.dec}`, Math.max(0, Math.min(6, +inp.value || 0)));
    const s = chart.series.find((x) => x.id === inp.dataset.dec); s.decimals = +inp.value; update();
  });
  $$("[data-master]").forEach((cb) => cb.onchange = () => guard(async () => {
    d = await POST(`/api/devices/${encodeURIComponent(id)}/zero`, cb.checked ? { channel: cb.dataset.master } : { channel: cb.dataset.master, clear: true });
    S.byId[id] = d; panels();
  }, cb.checked ? "Nullpunkt gesetzt" : "Nullpunkt aufgehoben"));
  const update = () => {
    for (const c of d.channels) {
      const dec = decimals(d, c), lv = liveVal(d, c.id), cur = d.status === "verbunden" ? lastLive(d, c.id) : null;
      const vb = $(`[data-v="${CSS.escape(c.id)}"] b`); if (!vb) continue;
      vb.textContent = d.status !== "verbunden" ? "–" : cur == null ? "ungültig" : num(cur, dec);
      const bad = !!limitState(cur, lv.limits);
      vb.classList.toggle("value-bad", bad);
      vb.nextElementSibling.textContent = bad ? `außerhalb ${lv.limits.low != null ? num(lv.limits.low, dec) : "–"} … ${lv.limits.high != null ? num(lv.limits.high, dec) : "–"}` : "";
      const row = $(`[data-row="${CSS.escape(c.id)}"]`);
      row.querySelector('[data-c="cur"]').textContent = cur == null ? "–" : num(cur, dec);
      row.querySelector('[data-c="cur"]').className = limitState(cur, lv.limits);
      row.querySelector('[data-c="min"]').textContent = num(lv.min, dec);
      row.querySelector('[data-c="max"]').textContent = num(lv.max, dec);
      row.querySelector('[data-c="p2p"]').textContent = num(lv.p2p, dec);
      const m = row.querySelector("[data-master]"); if (document.activeElement !== m) m.checked = !!lv.zeroed;
    }
    if (d.kind === "calc" && $("#lv-src")) $("#lv-src").innerHTML = Object.entries(d.address.sources || {}).map(([v, ref]) => {
      const [sid, ch] = ref.split("/"); const sd = S.byId[sid]; const sc = sd && sd.channels.find((x) => x.id === ch);
      const sv = sd && sd.status === "verbunden" ? lastLive(sd, ch) : null;
      return `<span><b>${esc(v)}</b> ${esc(sd ? sd.name : sid)}: ${sv == null ? "–" : num(sv, sc ? decimals(sd, sc) : 3)} ${esc(sc ? sc.unit : "")}</span>`; }).join("");
    const rec = recOf(id);
    $("#daq-start").disabled = !!rec || d.status !== "verbunden"; $("#daq-stop").disabled = !rec;
    $("#daq-state").innerHTML = rec ? `<span class="value-bad">●</span> Aufnahme läuft seit ${dur(window.serverNow() - rec.started)} · ${rec.events} Auffälligkeit(en)` : "Keine Aufnahme aktiv";
  };
  update(); every(250, update);

  // Seitenleiste
  const panels = () => {
    const p = d.processing || {};
    $("#acc-proc").innerHTML = `<div class="field"><label>Mittelung</label><select id="pp-avg">${[1, 2, 4, 8, 16, 32, 64, 128, 256].map((n) => `<option value="${n}" ${n === p.averaging ? "selected" : ""}>${n === 1 ? "Deaktiviert" : `gleitend über ${n} Werte`}</option>`).join("")}</select><span class="hint">Glättet das Signal – ruhiger, aber träger.</span></div>
      <div class="field"><label>Unterabtastung</label><select id="pp-sub">${[1, 2, 5, 10, 20, 50].map((n) => `<option value="${n}" ${n === p.subsample ? "selected" : ""}>${n === 1 ? "Deaktiviert" : `jeder ${n}. Wert`}</option>`).join("")}</select></div>
      <button class="btn btn-sm" id="pp-reset">Min/Max zurücksetzen</button>`;
    $("#pp-avg").onchange = (e) => guard(() => POST(`/api/devices/${encodeURIComponent(id)}/processing`, { averaging: +e.target.value }), "Mittelung geändert");
    $("#pp-sub").onchange = (e) => guard(() => POST(`/api/devices/${encodeURIComponent(id)}/processing`, { subsample: +e.target.value }), "Unterabtastung geändert");
    $("#pp-reset").onclick = () => guard(() => POST(`/api/devices/${encodeURIComponent(id)}/reset-stats`), "Min/Max zurückgesetzt");
    $("#acc-master").innerHTML = `<span class="hint">Setzt den aktuellen Wert als Bezug, z. B. am Referenzteil. Optional mit Sollwert.</span>` +
      d.channels.filter((c) => d.kind !== "thermo" || c.major).map((c) => `<div class="field"><label>${esc(c.name)}</label><div class="row">
        <input type="number" step="any" placeholder="Sollwert 0" data-target="${c.id}" style="width:100px"><button class="btn btn-sm" data-zero="${c.id}">Mastern</button>
        ${liveVal(d, c.id).zeroed ? `<button class="btn btn-sm btn-ghost" data-unzero="${c.id}">Aufheben</button>` : ""}</div></div>`).join("");
    $$("[data-zero]").forEach((b) => b.onclick = () => guard(async () => { const t = $(`[data-target="${b.dataset.zero}"]`).value;
      d = await POST(`/api/devices/${encodeURIComponent(id)}/zero`, { channel: b.dataset.zero, target: t === "" ? 0 : +t }); S.byId[id] = d; panels(); }, "Nullpunkt gesetzt"));
    $$("[data-unzero]").forEach((b) => b.onclick = () => guard(async () => { d = await POST(`/api/devices/${encodeURIComponent(id)}/zero`, { channel: b.dataset.unzero, clear: true }); S.byId[id] = d; panels(); }, "Nullpunkt aufgehoben"));
    $("#acc-limits").innerHTML = `<span class="hint">Werte außerhalb werden rot und als „nicht in Ordnung“ bewertet.</span>` +
      d.channels.map((c) => { const l = liveVal(d, c.id).limits || {}; return `<div class="field"><label>${esc(c.name)} [${esc(c.unit)}]</label><div class="two">
        <input type="number" step="any" placeholder="unten" data-low="${c.id}" value="${l.low ?? ""}"><input type="number" step="any" placeholder="oben" data-high="${c.id}" value="${l.high ?? ""}"></div></div>`; }).join("") +
      `<button class="btn btn-sm btn-primary" id="lim-save">Übernehmen</button>`;
    $("#lim-save").onclick = () => guard(async () => {
      const limits = {}; for (const c of d.channels) limits[c.id] = { low: $(`[data-low="${c.id}"]`).value, high: $(`[data-high="${c.id}"]`).value };
      d = await POST(`/api/devices/${encodeURIComponent(id)}/processing`, { limits }); S.byId[id] = d; syncLimits();
    }, "Grenzwerte gespeichert");
    if ($("#acc-dev")) {
      $("#acc-dev").innerHTML = (d.settings || []).map((s) => s.type === "select"
        ? `<div class="field"><label>${esc(s.label)}</label><select data-setting="${s.key}">${s.options.map((o) => `<option ${o === s.value ? "selected" : ""}>${esc(o)}</option>`).join("")}</select></div>`
        : `<div class="field"><label>${esc(s.label)}</label><div class="row"><input type="number" data-setting="${s.key}" value="${s.value ?? ""}" step="${s.step || "any"}" min="${s.min ?? ""}" max="${s.max ?? ""}" style="width:90px"><button class="btn btn-sm" data-apply="${s.key}">Setzen</button></div>${s.help ? `<span class="hint">${esc(s.help)}</span>` : ""}</div>`).join("");
      $$("[data-apply]").forEach((b) => b.onclick = () => guard(() => POST(`/api/devices/${encodeURIComponent(id)}/settings`, { key: b.dataset.apply, value: +$(`[data-setting="${b.dataset.apply}"]`).value }), "Am Sensor eingestellt"));
      $$("select[data-setting]").forEach((s) => s.onchange = () => guard(() => POST(`/api/devices/${encodeURIComponent(id)}/settings`, { key: s.dataset.setting, value: s.value }), "Am Sensor eingestellt"));
    }
    $("#acc-info").innerHTML = `<div class="field"><label>Anzeigename</label><div class="row"><input type="text" id="inf-name" value="${esc(d.name)}" style="flex:1"><button class="btn btn-sm" id="inf-save">Speichern</button></div></div>
      <div class="small" style="line-height:1.7"><span class="muted">Typ</span> ${esc(d.family)} · ${esc(d.model)}<br>${d.serial ? `<span class="muted">Seriennummer</span> ${esc(d.serial)}<br>` : ""}<span class="muted">Verbindung</span> ${esc(d.connection)}<br><span class="muted">Messrate</span> ${num(d.rate_hz, 0)} Werte/s</div>`;
    $("#inf-save").onclick = () => guard(() => PATCH(`/api/devices/${encodeURIComponent(id)}`, { name: $("#inf-name").value }), "Name gespeichert");
    if (d.kind === "calc" && !d.demo) {
      $("#acc-info").insertAdjacentHTML("beforeend", `<div class="row"><button class="btn btn-sm" id="inf-calc-edit"><i data-icon="edit"></i>Formel bearbeiten</button><button class="btn btn-sm btn-danger" id="inf-calc-del"><i data-icon="trash"></i>Löschen</button></div>`);
      icons($("#acc-info"));
      $("#inf-calc-edit").onclick = () => GET("/api/calc").then((r) => calcDialog(r.calc_channels.find((e) => e.id === id)));
      $("#inf-calc-del").onclick = async () => { if (confirm(`Berechneten Kanal „${d.name}“ löschen? Gespeicherte Messungen bleiben erhalten.`)) { if (await guard(() => DEL(`/api/calc/${encodeURIComponent(id)}`), "Gelöscht")) { S.sel = ""; ensureSelection(); route(); } } };
    }
  };
  panels();
  const demoTarget = d.kind === "calc" ? "demo-laser" : id;    // Dicke (Demo): Ereignis trifft das Bauteil unter beiden Lasern
  $$("[data-demo]").forEach((b) => b.onclick = () => guard(() => POST(`/api/devices/${encodeURIComponent(demoTarget)}/demo`, { kind: b.dataset.demo }), b.dataset.demo === "reset" ? "Zurück auf normal" : "Ereignis ausgelöst"));

  // Aufnahme starten / stoppen (wie DAQ im sensorTOOL) – mit Grenzwerten als Messprotokoll
  const showLast = (mid) => {
    $("#acc-last").innerHTML = `<span class="small">Gespeichert im Archiv.</span><div class="export-bar">${exportButtons(mid, true)}</div><a href="#/messung/${mid}" class="small">Im Archiv öffnen</a>`;
    icons($("#acc-last")); bindExport($("#acc-last"), { id: mid }); $("#acc-last-wrap").open = true;
  };
  if (S.lastRec[id]) showLast(S.lastRec[id]);
  $("#daq-start").onclick = () => guard(async () => {
    const channels = d.channels.filter((c) => !chart.series.find((s) => s.id === c.id).hidden).map((c) => {
      const l = liveVal(d, c.id).limits || {};
      const rules = [{ type: "signal", seconds: 2 }];
      if (l.low != null || l.high != null) rules.unshift({ type: "limit", low: l.low, high: l.high });
      return { device_id: id, channel_id: c.id, rules };
    });
    await POST("/api/recordings", { name: `${d.name} ${new Date().toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}`, channels });
  });
  $("#daq-stop").onclick = () => guard(async () => { const r = recOf(id); if (!r) return; await POST(`/api/recordings/${r.id}/stop`); S.lastRec[id] = r.id; showLast(r.id); });

  onDevices(() => {
    if (!S.byId[id]) return;
    const before = d.channels.map((c) => c.id).join(), sBefore = JSON.stringify(d.settings);
    d = S.byId[id];
    if (d.channels.map((c) => c.id).join() !== before) return route();     // Sensor meldet andere Kanäle (z. B. nach Verbinden)
    if (JSON.stringify(d.settings) !== sBefore && !$("#acc-dev")?.contains(document.activeElement)) panels();
  });
}

// ---------------------------------------------------------------------------
// Einzelwert
// ---------------------------------------------------------------------------
function viewSingle(view) {
  if (!current()) return noSensor(view);
  const mode = localStorage.getItem("mp-single-mode") === "msa" ? "msa" : "single";
  (mode === "msa" ? viewMsa : viewSingleMeasure)(view);
  const page = view.querySelector(".single");
  page.insertAdjacentHTML("afterbegin", `<div class="mode"><div class="seg" id="sg-mode"><button data-m="single" class="${mode === "single" ? "on" : ""}">Einzelmessung</button><button data-m="msa" class="${mode === "msa" ? "on" : ""}">Prüfmittelfähigkeit (Cg/Cgk)</button></div></div>`);
  $$("#sg-mode button").forEach((b) => b.onclick = () => { localStorage.setItem("mp-single-mode", b.dataset.m); route(); });
}

function viewSingleMeasure(view) {
  const d = current();
  const stored = JSON.parse(localStorage.getItem("mp-single") || "{}");
  let seriesId = stored.series || "", duration = stored.duration || 1, counter = 1;
  const chanKey = `mp-single-ch-${d.id}`;
  let chans = JSON.parse(localStorage.getItem(chanKey) || "null") || [majorOf(d).id];
  chans = chans.filter((c) => d.channels.some((x) => x.id === c)); if (!chans.length) chans = [majorOf(d).id];
  view.innerHTML = `<div class="single">
    <div class="card"><div class="single-value" id="sv"></div>
      <div class="single-go"><input type="text" id="sg-label" placeholder="Bauteil 1">
        <div class="seg" id="sg-dur">${[[0.2, "0,2 s"], [1, "1 s"], [3, "3 s"], [10, "10 s"]].map(([v, l]) => `<button data-d="${v}" class="${v === duration ? "on" : ""}">${l}</button>`).join("")}</div>
        <button class="btn btn-primary btn-lg" id="sg-go"><i data-icon="target"></i>Messen</button><span class="hint">oder <span class="kbd">Leertaste</span></span></div></div>
    <div id="sg-result"></div>
    <details class="acc"><summary>Messreihe und Optionen <span class="meta" id="sg-meta"></span></summary><div class="acc-body">
      <div class="two"><div class="field"><label>Messreihe</label><select id="sg-series"></select></div><div class="field" id="sg-newname-f"><label>Name der neuen Reihe</label><input type="text" id="sg-newname" placeholder="z. B. Wareneingang Charge 42"></div></div>
      <div class="field"><label>Messwerte</label><div class="chips">${d.channels.map((c) => `<label class="chip"><input type="checkbox" value="${c.id}" ${chans.includes(c.id) ? "checked" : ""}>${esc(c.name)}</label>`).join("")}</div></div>
      <div class="field"><label>Notiz zur nächsten Messung</label><input type="text" id="sg-note" placeholder="optional"></div>
      <span class="hint">Mittelwert über die gewählte Zeit. Bewertung „in Ordnung“ nach den Grenzwerten aus der Datenaufnahme.</span></div></details>
    <div class="card"><div class="pad row between"><h2 style="margin:0" id="sg-title">Messreihe</h2><div class="export-bar" id="sg-export"></div></div><div id="sg-list"></div></div>
  </div>`;
  icons(view);
  const save = () => localStorage.setItem("mp-single", JSON.stringify({ series: seriesId, duration }));
  $$("#sg-dur button").forEach((b) => b.onclick = () => { $$("#sg-dur button").forEach((x) => x.classList.toggle("on", x === b)); duration = +b.dataset.d; save(); });
  $$(".chips input").forEach((cb) => cb.onchange = () => { chans = $$(".chips input:checked").map((x) => x.value); localStorage.setItem(chanKey, JSON.stringify(chans)); live(); });
  const live = () => {
    const dd = S.byId[d.id] || d;
    $("#sv").innerHTML = chans.map((cid) => { const c = dd.channels.find((x) => x.id === cid); if (!c) return ""; const v = dd.status === "verbunden" ? lastLive(dd, cid) : null; const lv = liveVal(dd, cid);
      return `<div class="lbl">${esc(c.name)} – aktuell</div><div class="num ${limitState(v, lv.limits)}">${v == null ? "–" : num(v, decimals(dd, c))} <small>${esc(c.unit)}</small></div>`; }).join("");
  };
  live(); every(250, live);
  const loadSeries = async () => {
    const r = await GET("/api/measurements?kind=single");
    if (seriesId && !r.measurements.some((m) => m.id === seriesId)) seriesId = "";
    $("#sg-series").innerHTML = `<option value="">+ Neue Messreihe</option>` + r.measurements.map((m) => `<option value="${m.id}" ${m.id === seriesId ? "selected" : ""}>${esc(m.name)} (${m.single_count})</option>`).join("");
    $("#sg-newname-f").classList.toggle("hidden", !!seriesId);
    await loadList();
  };
  $("#sg-series").onchange = (e) => { seriesId = e.target.value; save(); $("#sg-newname-f").classList.toggle("hidden", !!seriesId); loadList(); };
  const loadList = async () => {
    if (!seriesId) { $("#sg-title").textContent = "Neue Messreihe"; $("#sg-meta").textContent = "neue Reihe"; $("#sg-export").innerHTML = ""; counter = 1; $("#sg-label").placeholder = "Bauteil 1";
      $("#sg-list").innerHTML = '<div class="empty">Die erste Messung legt die Reihe an.</div>'; return; }
    const m = await GET(`/api/measurements/${seriesId}`);
    counter = m.singles.length + 1; $("#sg-label").placeholder = `Bauteil ${counter}`;
    $("#sg-title").textContent = m.name; $("#sg-meta").textContent = `${m.name} · ${m.singles.length} Messungen`;
    $("#sg-export").innerHTML = exportButtons(m.id, true); icons($("#sg-export")); bindExport($("#sg-export"), m);
    $("#sg-list").innerHTML = m.singles.length ? `<table class="table"><thead><tr><th>Nr.</th><th>Zeit</th><th>Bezeichnung</th><th>Ergebnis</th><th>Bewertung</th><th></th></tr></thead><tbody>${
      m.singles.slice().reverse().slice(0, 50).map((s, i) => `<tr><td>${m.singles.length - i}</td><td class="mono">${tm(s.t)}</td><td><b>${esc(s.label)}</b>${s.note ? `<div class="small muted">${esc(s.note)}</div>` : ""}</td>
        <td class="mono">${Object.values(s.values.channels || {}).map((c) => `${esc(c.name)}: <b>${num(c.mean, c.decimals)}</b> ${esc(c.unit)}`).join("<br>")}</td>
        <td>${Object.values(s.values.channels || {}).map((c) => c.ok === true ? '<span class="pill ok">i.O.</span>' : c.ok === false ? '<span class="pill bad">n.i.O.</span>' : '<span class="muted">–</span>').join(" ")}</td>
        <td class="r"><button class="btn btn-sm btn-ghost" data-del="${s.id}" title="Löschen"><i data-icon="trash"></i></button></td></tr>`).join("")}</tbody></table>`
      : '<div class="empty">Noch keine Messungen in dieser Reihe.</div>';
    icons($("#sg-list"));
    $$("[data-del]").forEach((b) => b.onclick = () => guard(async () => { await DEL(`/api/measurements/${seriesId}/singles/${b.dataset.del}`); loadList(); }, "Messung gelöscht"));
  };
  let busy = false;
  const measure = async () => {
    if (busy) return;
    if (!chans.length) return toast("Bitte unter „Optionen“ mindestens einen Messwert wählen", "warn");
    busy = true; const btn = $("#sg-go"); btn.disabled = true; btn.textContent = "Messe …";
    const r = await guard(() => POST("/api/single", { device_id: d.id, channels: chans, duration_s: duration, label: $("#sg-label").value || `Bauteil ${counter}`,
      note: $("#sg-note").value, series_id: seriesId || null, series_name: $("#sg-newname").value }));
    busy = false; btn.disabled = false; btn.innerHTML = '<i data-icon="target"></i>Messen'; icons(btn);
    if (!r) return;
    const vals = Object.values(r.result.channels), oks = vals.map((c) => c.ok);
    const cls = oks.includes(false) ? "nok" : oks.includes(true) ? "ok" : "";
    $("#sg-result").innerHTML = `<div class="result ${cls}"><div style="flex:1"><div class="small muted">${esc(r.label)} · gespeichert in der Messreihe</div>
      ${vals.map((c) => `<b>${c.mean == null ? "ungültig" : num(c.mean, c.decimals)}</b> <span class="muted">${esc(c.unit)} ${vals.length > 1 ? esc(c.name) : ""} · ±${num(c.std, (c.decimals || 3) + 1)}</span>`).join("<br>")}</div>
      ${cls ? `<span class="badge ${cls}">${cls === "ok" ? "In Ordnung" : "Nicht in Ordnung"}</span>` : ""}</div>`;
    seriesId = r.series_id; save(); $("#sg-label").value = ""; $("#sg-note").value = ""; $("#sg-newname").value = "";
    loadSeries();
  };
  $("#sg-go").onclick = measure;
  const key = (e) => { if (e.code === "Space" && !/INPUT|TEXTAREA|SELECT|BUTTON/.test(document.activeElement.tagName)) { e.preventDefault(); measure(); } };
  document.addEventListener("keydown", key); S.cleanup.push(() => document.removeEventListener("keydown", key));
  loadSeries();
}

// ---------------------------------------------------------------------------
// Prüfmittelfähigkeit (Messsystemanalyse Verfahren 1): Normal n-mal messen -> Cg/Cgk
// ---------------------------------------------------------------------------
function viewMsa(view) {
  const d = current();
  const key = `mp-msa-${d.id}`;
  let mid = localStorage.getItem(key) || "", auto = false, busy = false, chart = null;
  view.innerHTML = `<div class="single"><div id="ms-main" class="stack"></div><div id="ms-result"></div></div>`;
  const live = () => {
    const el = $("#ms-live"); if (!el) return;
    const dd = S.byId[d.id] || d, c = dd.channels.find((x) => x.id === el.dataset.ch) || majorOf(dd);
    const v = dd.status === "verbunden" ? lastLive(dd, c.id) : null;
    el.innerHTML = `<div class="lbl">${esc(c.name)} – aktuell</div><div class="num">${v == null ? "–" : num(v, decimals(dd, c))} <small>${esc(c.unit)}</small></div>`;
  };
  every(250, live);

  const setup = () => {
    const c0 = majorOf(d);
    const last = JSON.parse(localStorage.getItem("mp-msa-last") || "{}");
    $("#ms-result").innerHTML = "";
    $("#ms-main").innerHTML = `<div class="card pad stack"><h2 style="margin:0">Ist der Sensor genau genug für meine Toleranz?</h2>
      <span class="muted">Ein Normal (Teil mit bekanntem Maß) wird mehrfach gemessen. Ergebnis sind <b>Cg</b> (Streuung) und <b>Cgk</b> (Streuung + Abweichung vom Normal). Beide ab 1,33: Messmittel fähig.</span>
      ${d.channels.length > 1 ? `<div class="field"><label>Messwert</label><select id="ms-ch">${d.channels.map((c) => `<option value="${c.id}" ${c.id === c0.id ? "selected" : ""}>${esc(c.name)} [${esc(c.unit)}]</option>`).join("")}</select></div>` : ""}
      <div class="two"><div class="field"><label>Maß des Normals [<span class="ms-unit">${esc(c0.unit)}</span>]</label><input type="number" step="any" id="ms-ref" placeholder="z. B. 10,000"></div>
        <div class="field"><label>Toleranz des Bauteils (gesamt) [<span class="ms-unit">${esc(c0.unit)}</span>]</label><input type="number" step="any" id="ms-tol" value="${last.tolerance ?? ""}" placeholder="z. B. 0,1 bei ±0,05"></div></div>
      <div class="row"><div class="field"><label>Anzahl Messungen</label><div class="seg" id="ms-n">${[10, 25, 50].map((n) => `<button data-n="${n}" class="${n === (last.n || 25) ? "on" : ""}">${n}</button>`).join("")}</div></div>
        <div class="field"><label>Mittelung je Messung</label><div class="seg" id="ms-dur">${[[0.2, "0,2 s"], [0.5, "0,5 s"], [1, "1 s"]].map(([v, l]) => `<button data-d="${v}" class="${v === (last.duration_s || 0.5) ? "on" : ""}">${l}</button>`).join("")}</div></div></div>
      <div class="row"><button class="btn btn-primary btn-lg" id="ms-start"><i data-icon="play"></i>Studie starten</button><button class="btn btn-sm btn-ghost" id="ms-ref-now">Aktuellen Wert als Maß übernehmen</button></div>
      <span class="hint">Üblich sind 25 oder 50 Messungen. Frühere Studien stehen im Archiv.</span></div>`;
    icons($("#ms-main"));
    let n = last.n || 25, dur = last.duration_s || 0.5;
    $$("#ms-n button").forEach((b) => b.onclick = () => { $$("#ms-n button").forEach((x) => x.classList.toggle("on", x === b)); n = +b.dataset.n; });
    $$("#ms-dur button").forEach((b) => b.onclick = () => { $$("#ms-dur button").forEach((x) => x.classList.toggle("on", x === b)); dur = +b.dataset.d; });
    const ch = () => ($("#ms-ch") ? $("#ms-ch").value : c0.id);
    if ($("#ms-ch")) $("#ms-ch").onchange = () => { const c = d.channels.find((x) => x.id === ch()); $$(".ms-unit").forEach((x) => x.textContent = c.unit); };
    $("#ms-ref-now").onclick = () => { const dd = S.byId[d.id] || d; const c = dd.channels.find((x) => x.id === ch()); const v = lastLive(dd, c.id); if (v == null) return toast("Gerade kein gültiger Messwert", "warn"); $("#ms-ref").value = (+v.toFixed(decimals(dd, c))); };
    $("#ms-start").onclick = async () => {
      const ref = $("#ms-ref").value, tol = $("#ms-tol").value;
      if (ref === "" || tol === "") return toast("Bitte Maß des Normals und Toleranz eintragen", "warn");
      const r = await guard(() => POST("/api/msa", { device_id: d.id, channel_id: ch(), reference: +ref, tolerance: +tol, n, duration_s: dur }));
      if (!r) return;
      localStorage.setItem("mp-msa-last", JSON.stringify({ tolerance: +tol, n, duration_s: dur }));
      mid = r.id; localStorage.setItem(key, mid); load();
    };
  };

  const study = (m) => {
    const cfg = m.config.msa, N = cfg.n, n = m.singles.length, done = n >= N;
    if (!$("#ms-live")) {
      $("#ms-main").innerHTML = `<div class="card"><div class="single-value" id="ms-live" data-ch="${esc(cfg.channel_id)}"></div>
        <div class="pad stack" style="padding-top:0"><div class="row between"><b id="ms-count"></b><span class="hint">Normal: ${num(cfg.reference, cfg.decimals)} ${esc(cfg.unit)} · Toleranz ${num(cfg.tolerance, cfg.decimals)} ${esc(cfg.unit)}</span></div>
          <div class="progress"><div id="ms-bar"></div></div>
          <div class="single-go" style="padding:6px 0 0" id="ms-go-row"><button class="btn btn-primary btn-lg" id="ms-go"><i data-icon="target"></i>Messen</button>
            <button class="btn btn-lg" id="ms-auto"><i data-icon="play"></i>Automatisch</button><span class="hint">oder <span class="kbd">Leertaste</span></span></div>
          <div id="ms-done" class="hidden"></div>
          <div class="row between"><span class="hint">Am genauesten: Normal zwischen den Messungen neu einlegen. „Automatisch“ misst ohne Umlegen.</span>
            <button class="btn btn-sm btn-ghost" id="ms-new">Neue Studie</button></div></div></div>`;
      icons($("#ms-main")); live();
      $("#ms-go").onclick = () => measure();
      $("#ms-auto").onclick = () => { auto = !auto; syncAuto(); if (auto) runAuto(); };
      $("#ms-new").onclick = () => { if (n && !done && !confirm("Studie abbrechen? Die bisherigen Messungen bleiben im Archiv.")) return; auto = false; mid = ""; localStorage.removeItem(key); $("#ms-main").innerHTML = ""; setup(); };
    }
    $("#ms-count").textContent = `${n} von ${N} Messungen`;
    $("#ms-bar").style.width = `${Math.min(100, 100 * n / N)}%`;
    $("#ms-go-row").classList.toggle("hidden", done);
    const sum = m.summary.msa || {};
    if (done) {
      auto = false;
      const color = m.summary.verdict;
      $("#ms-done").classList.remove("hidden");
      $("#ms-done").innerHTML = `<div class="verdict ${color}"><span class="dot ${color}"></span><div><b>${color === "green" ? "Messmittel fähig" : "Messmittel nicht fähig"}</b>${esc(sum.sentence || "")}</div></div>
        <div class="row" style="margin-top:8px"><div class="export-bar" id="ms-exp">${exportButtons(m.id, true)}</div><a class="btn btn-sm" href="#/messung/${m.id}">Im Archiv öffnen</a></div>`;
      icons($("#ms-done")); bindExport($("#ms-exp"), m);
    }
    if (chart) chart.destroy();
    chart = renderMsa($("#ms-result"), m);
  };
  const syncAuto = () => { const b = $("#ms-auto"); if (!b) return; b.innerHTML = auto ? '<i data-icon="pause"></i>Anhalten' : '<i data-icon="play"></i>Automatisch'; delete b.dataset.done; icons(b); };
  const measure = async () => {
    if (busy || !mid) return false;
    busy = true; const b = $("#ms-go"); if (b) b.disabled = true;
    const m0 = await GET(`/api/measurements/${mid}`).catch(() => null);
    if (!m0 || m0.singles.length >= m0.config.msa.n) { busy = false; if (b) b.disabled = false; return false; }
    const cfg = m0.config.msa;
    const r = await guard(() => POST("/api/single", { device_id: cfg.device_id, channels: [cfg.channel_id], duration_s: cfg.duration_s, series_id: mid, label: `Messung ${m0.singles.length + 1}` }));
    busy = false; if (b) b.disabled = false;
    if (r && r.result.channels[cfg.channel_id] && r.result.channels[cfg.channel_id].mean == null) toast("Ungültiger Messwert – bitte Normal und Sensor prüfen", "warn");
    await load();
    return !!r;
  };
  const runAuto = async () => { syncAuto(); while (auto && view.isConnected && $("#ms-auto")) { if (!(await measure())) break; await new Promise((res) => setTimeout(res, 250)); } auto = false; syncAuto(); };
  S.cleanup.push(() => { auto = false; if (chart) chart.destroy(); });
  const keyH = (e) => { if (e.code === "Space" && !/INPUT|TEXTAREA|SELECT|BUTTON/.test(document.activeElement.tagName) && $("#ms-go") && !auto) { e.preventDefault(); measure(); } };
  document.addEventListener("keydown", keyH); S.cleanup.push(() => document.removeEventListener("keydown", keyH));

  const load = async () => {
    let m = null;
    if (mid) m = await GET(`/api/measurements/${mid}`).catch(() => null);
    if (!m || m.kind !== "msa") { mid = ""; localStorage.removeItem(key); return setup(); }
    study(m);
  };
  load();
}

// Ergebnis der Fähigkeitsstudie (live und im Archiv)
function renderMsa(el, m, opts = {}) {
  const cfg = (m.config || {}).msa || {}, r = (m.summary || {}).msa || {}, d = cfg.decimals ?? 3, u = cfg.unit || "";
  const pts = m.singles.map((s, i) => [i + 1, ((s.values.channels || {})[cfg.channel_id] || {}).mean]);
  const cls = (v) => v == null ? "" : v >= 1.33 ? "ok" : "bad";
  el.innerHTML = `<div class="card"><div class="card-pad stack">
      <div class="msa-big"><div class="kpi"><span>Cg – Streuung</span><b class="${cls(r.cg)}">${num(r.cg, 2)}</b></div><div class="kpi"><span>Cgk – Streuung und Abweichung</span><b class="${cls(r.cgk)}">${num(r.cgk, 2)}</b></div></div>
      <div class="kpis"><div class="kpi"><span>Messungen</span><b>${r.n ?? 0} / ${r.n_target ?? cfg.n}</b></div><div class="kpi"><span>Mittelwert</span><b>${num(r.mean, d + 1)} ${esc(u)}</b></div>
        <div class="kpi"><span>Streuung s</span><b>${num(r.std, d + 1)}</b></div><div class="kpi"><span>Abweichung vom Normal</span><b>${num(r.bias, d + 1)}</b></div>
        <div class="kpi"><span>Anteil an Toleranz</span><b>${r.bias_pct == null ? "–" : pct(r.bias_pct)}</b></div></div>
      <span class="hint">Mindestwert 1,33. Grüne Fläche im Diagramm: Normal ± 10 % der Toleranz. ${esc(cfg.device_name || "")} · ${esc(cfg.channel_name || "")}</span></div>
    <div class="chart-box" style="height:300px"><canvas></canvas></div>
    ${opts.table && m.singles.length ? `<table class="table"><thead><tr><th>Nr.</th><th>Zeit</th><th class="r">Messwert</th><th class="r">Abweichung</th></tr></thead><tbody>${
      pts.map(([i, v], k) => `<tr><td>${i}</td><td class="mono">${dt(m.singles[k].t)}</td><td class="r mono">${num(v, d + 1)} ${esc(u)}</td><td class="r mono">${v == null ? "–" : num(v - cfg.reference, d + 1)}</td></tr>`).join("")}</tbody></table>` : ""}</div>`;
  const ch = new Chart(el.querySelector("canvas"), { emptyText: "Noch keine Messungen", padX: 0.5, zoomable: false, integerX: true, xFormat: (v) => `Nr. ${Math.round(v)}` });
  ch.setSeries([{ id: "v", name: cfg.channel_name || "Wert", unit: u, decimals: d + 1, color: CHART_COLORS[0], markers: true, connect: true, points: pts }]);
  if (r.band_low != null && pts.some((p) => p[1] != null)) ch.limits = [{ low: r.band_low, high: r.band_high, axis: u }];
  ch.draw();
  return ch;
}

// ---------------------------------------------------------------------------
// Dauermessung mit Messprotokoll
// ---------------------------------------------------------------------------
function viewContinuous(view) {
  const d = current();
  if (!d) return noSensor(view);
  const sel = {};
  const c0 = majorOf(d); sel[`${d.id}|${c0.id}`] = defaultRules(d, c0);
  view.innerHTML = `<div class="page">
    <div class="card pad stack"><h2>Neue Dauermessung mit ${esc(d.name)}</h2>
      <div class="field"><label>Name</label><input type="text" id="ct-name" placeholder="z. B. Langzeittest Spindel 3"></div>
      <div class="field"><label>Messwerte</label><div class="chips" id="ct-chips"></div></div>
      <div class="two"><div class="field"><label>Dauer</label><select id="ct-dur"><option value="">bis ich stoppe</option><option value="60">1 Minute</option><option value="600">10 Minuten</option><option value="3600">1 Stunde</option><option value="28800">8 Stunden (Schicht)</option><option value="86400">24 Stunden</option></select></div>
        <div class="field"><label>Speicherrate</label><select id="ct-rate">${[1, 2, 5, 10, 20, 50, 100].map((n) => `<option value="${n}" ${n === ((S.config && S.config.store_rate_hz) || 10) ? "selected" : ""}>${n} Werte pro Sekunde</option>`).join("")}</select></div></div>
      <div class="row"><button class="btn btn-primary btn-lg" id="ct-start"><i data-icon="play"></i>Dauermessung starten</button><span class="hint">läuft weiter, auch wenn der Browser geschlossen ist</span></div>
    </div>
    <details class="acc"><summary>Messprotokoll – wann soll etwas gemeldet werden? <span class="meta" id="ct-rule-meta"></span></summary><div class="acc-body" id="ct-rules"></div></details>
    <details class="acc"><summary>Weitere Optionen</summary><div class="acc-body">
      <div class="field"><label>Notiz (erscheint im Bericht)</label><textarea id="ct-note" placeholder="Aufbau, Charge, Bediener …"></textarea></div>
      <div class="field"><label>Vorlage</label><div class="row"><select id="ct-tpl" style="flex:1"><option value="">– Vorlage laden –</option></select><button class="btn btn-sm" id="ct-tpl-save">Aktuelle Einstellungen als Vorlage speichern</button></div></div>
      <div class="field"><label>Weitere Sensoren in dieselbe Messung aufnehmen</label><div id="ct-others" class="chips"></div></div></div></details>
    <div class="card"><div class="pad"><h2 style="margin:0">Laufende Messungen</h2></div><div id="ct-running"></div></div>
    <details class="acc" id="ct-ev"><summary>Auffälligkeiten <span class="meta" id="ct-ev-meta"></span></summary><div class="acc-body" id="ct-feed"></div></details>
  </div>`;
  icons(view);
  const chip = (dev, c) => { const k = `${dev.id}|${c.id}`; return `<label class="chip"><input type="checkbox" data-key="${esc(k)}" ${sel[k] ? "checked" : ""}>${dev.id === d.id ? "" : esc(dev.name) + ": "}${esc(c.name)}</label>`; };
  const render = () => {
    $("#ct-chips").innerHTML = d.channels.map((c) => chip(d, c)).join("");
    $("#ct-others").innerHTML = S.devices.filter((x) => x.id !== d.id).map((x) => x.channels.map((c) => chip(x, c)).join("")).join("") || '<span class="hint">Keine weiteren Sensoren verfügbar.</span>';
    $$("input[data-key]", view).forEach((cb) => cb.onchange = () => {
      const [dId, cId] = cb.dataset.key.split("|"); const dev = S.byId[dId]; const c = dev.channels.find((x) => x.id === cId);
      if (cb.checked) sel[cb.dataset.key] = defaultRules(dev, c); else delete sel[cb.dataset.key];
      render();
    });
    const keys = Object.keys(sel);
    $("#ct-rules").innerHTML = keys.length ? keys.map((k) => { const [dId, cId] = k.split("|"); const dev = S.byId[dId]; const c = dev.channels.find((x) => x.id === cId);
      return `<div class="stack"><b>${esc(dev.name)} – ${esc(c.name)}</b>${sel[k].map((r, i) => ruleEditor(k, r, i, c.unit)).join("")}</div>`; }).join("")
      : '<span class="hint">Erst oben einen Messwert auswählen.</span>';
    $("#ct-rule-meta").textContent = `${keys.reduce((n, k) => n + sel[k].filter((r) => r.enabled).length, 0)} Regeln aktiv`;
    $$("[data-rule]", view).forEach((el) => el.oninput = el.onchange = () => {
      const [k, i, field] = el.dataset.rule.split("#");
      sel[k][+i][field] = el.type === "checkbox" ? el.checked : el.value;
      if (field === "enabled") render();
    });
  };
  const ruleEditor = (key, r, i, unit) => {
    const f = (field, label) => `<div class="field"><label>${label}</label><input type="number" step="any" data-rule="${esc(key)}#${i}#${field}" value="${r[field] ?? ""}"></div>`;
    const inputs = { limit: f("low", `Untergrenze [${unit}]`) + f("high", `Obergrenze [${unit}]`), spike: f("threshold", `Schwankung größer als [${unit}]`) + f("window_s", "innerhalb von [s]"),
      deviation: f("threshold", `Abweichung größer als ± [${unit}]`) + f("baseline_s", "Startwert aus ersten [s]"), signal: f("seconds", "länger als [s]") }[r.type];
    return `<div class="rule ${r.enabled ? "" : "off"}"><label class="check"><input type="checkbox" data-rule="${esc(key)}#${i}#enabled" ${r.enabled ? "checked" : ""}><b>${RULES[r.type]}</b></label>${r.enabled ? `<div class="two">${inputs}</div>` : ""}</div>`;
  };
  render();
  const collect = () => ({ name: $("#ct-name").value, note: $("#ct-note").value, store_rate_hz: +$("#ct-rate").value, duration_s: $("#ct-dur").value ? +$("#ct-dur").value : null,
    channels: Object.entries(sel).map(([k, rules]) => { const [device_id, channel_id] = k.split("|");
      return { device_id, channel_id, rules: rules.map((r) => Object.fromEntries(Object.entries(r).map(([a, v]) => [a, v === "" ? null : (typeof v === "string" && !isNaN(+v) ? +v : v)]))) }; }) });
  $("#ct-start").onclick = async () => { const spec = collect(); if (!spec.channels.length) return toast("Bitte mindestens einen Messwert auswählen", "warn"); if (await guard(() => POST("/api/recordings", spec))) { $("#ct-name").value = ""; $("#ct-note").value = ""; } };
  GET("/api/templates").then((r) => {
    $("#ct-tpl").innerHTML = '<option value="">– Vorlage laden –</option>' + r.templates.map((t) => `<option value="${t.id}">${esc(t.name)}</option>`).join("");
    $("#ct-tpl").onchange = (e) => { const t = r.templates.find((x) => x.id === e.target.value); if (!t) return; Object.keys(sel).forEach((k) => delete sel[k]);
      for (const ch of t.config.channels || []) if (S.byId[ch.device_id]) sel[`${ch.device_id}|${ch.channel_id}`] = ch.rules;
      $("#ct-rate").value = t.config.store_rate_hz || 10; $("#ct-dur").value = t.config.duration_s || ""; if (!$("#ct-name").value) $("#ct-name").value = t.name; render(); toast(`Vorlage „${t.name}“ geladen`, "ok"); };
  });
  $("#ct-tpl-save").onclick = () => {
    const { box, close } = modal(`<h2>Als Vorlage speichern</h2><p class="muted">Messwerte, Regeln, Speicherrate und Dauer werden gespeichert – dieselbe Prüfung startet später mit einem Klick.</p>
      <div class="field"><label>Name</label><input type="text" id="tpl-name" value="${esc($("#ct-name").value)}"></div>
      <div class="modal-actions"><button class="btn" data-close>Abbrechen</button><button class="btn btn-primary" id="tpl-ok">Speichern</button></div>`);
    $("#tpl-ok", box).onclick = async () => { if (await guard(() => POST("/api/templates", { name: $("#tpl-name", box).value, config: collect() }), "Vorlage gespeichert")) close(); };
  };
  const running = () => {
    $("#ct-running").innerHTML = S.recordings.length ? S.recordings.map((r) => `<div class="rec-row"><span class="dot red"></span><div class="grow"><b>${esc(r.name)}</b><div class="small muted">${r.series.map((s) => esc(s.name)).join(", ")} · seit ${dur(window.serverNow() - r.started)}${r.ends ? ` · noch ${dur(r.ends - window.serverNow())}` : ""} · ${r.samples.toLocaleString("de-DE")} Werte</div></div>
      <span class="pill ${r.open_events ? "bad" : r.events ? "warn" : "ok"}">${r.events} Auffälligkeit${r.events === 1 ? "" : "en"}</span>
      <a class="btn btn-sm" href="#/messung/${r.id}">Ansehen</a><button class="btn btn-sm btn-danger" data-stop="${r.id}"><i data-icon="stop"></i>Stoppen</button></div>`).join("")
      : '<div class="pad muted">Keine Dauermessung aktiv.</div>';
    icons($("#ct-running"));
    $$("[data-stop]").forEach((b) => b.onclick = () => { if (confirm("Dauermessung beenden?")) guard(() => POST(`/api/recordings/${b.dataset.stop}/stop`), "Dauermessung beendet"); });
  };
  running(); every(1000, running);
  const feed = () => {
    $("#ct-feed").innerHTML = S.feed.length ? S.feed.slice(0, 40).map((e) => `<div class="feed-item ${e.open ? "open" : ""}"><time>${tm(e.open ? e.t_start : (e.t_end || e.t_start))}</time><div><b>${RULES[e.rule] || e.rule}</b> · ${esc(e.measurement || "")}<br>${esc(e.message)}</div></div>`).join("") : '<span class="hint">Noch keine Auffälligkeiten.</span>';
    $("#ct-ev-meta").textContent = S.feed.length ? `${S.feed.length} gemeldet` : "";
  };
  feed(); S.eventSubs.add(feed);
  if (!S.feed.length) Promise.all(S.recordings.map((r) => GET(`/api/measurements/${r.id}`).catch(() => null))).then((list) => {
    for (const m of list.filter(Boolean)) for (const e of m.events) S.feed.push({ ...e, measurement: m.name, open: !e.t_end });
    S.feed.sort((a, b) => (b.t_end || b.t_start) - (a.t_end || a.t_start)); feed();
  });
}

// ---------------------------------------------------------------------------
// Einstellungen
// ---------------------------------------------------------------------------
async function viewSettings(view) {
  const [cfg, st] = await Promise.all([GET("/api/config"), GET("/api/status")]);
  S.config = cfg;
  const ml = st.search.medaqlib;
  view.innerHTML = `<div class="page">
    <details class="acc" open><summary>Sensoren und Suche</summary><div class="acc-body">
      <label class="check"><input type="checkbox" id="se-demo" ${cfg.demo ? "checked" : ""}> Demo-Sensoren anzeigen (zum Ausprobieren ohne Hardware)</label>
      <div class="field"><label>Automatisch suchen alle</label><select id="se-interval">${[3, 5, 10, 30, 60].map((n) => `<option value="${n}" ${n === cfg.search_interval_s ? "selected" : ""}>${n} Sekunden</option>`).join("")}</select></div>
      <div class="notice ${ml.loaded ? "" : "warn"}"><i data-icon="${ml.loaded ? "check" : "warn"}"></i><div><b>MEDAQLib (Laser und kapazitiv):</b> ${ml.loaded ? "geladen und bereit." : esc(ml.error || "noch nicht geladen")}</div></div>
    </div></details>
    <details class="acc"><summary>Thermo-Sensoren (Ethernet) <span class="meta">${cfg.thermo_sensors.length} eingetragen</span></summary><div class="acc-body">
      ${cfg.thermo_sensors.length ? `<table class="table"><tbody>${cfg.thermo_sensors.map((t) => `<tr><td>${esc(t.name || t.model)}</td><td class="mono">${esc(t.ip)}:${esc(t.port)}</td><td class="r"><button class="btn btn-sm btn-ghost" data-rm="${esc(t.id)}"><i data-icon="trash"></i></button></td></tr>`).join("")}</tbody></table>` : '<span class="hint">Noch keine eingetragen.</span>'}
      <div><button class="btn btn-sm" id="se-add-thermo"><i data-icon="plus"></i>Thermo-Sensor eintragen</button></div>
      <span class="hint">Ethernet-Adapter des thermoMETER auf „TCP/IP“ (nicht Modbus TCP) stellen. IP-Adresse und Port stehen in seiner Weboberfläche.</span></div></details>
    <details class="acc"><summary>Berechnete Kanäle (z. B. Dicke) <span class="meta">${cfg.calc_channels.length} angelegt</span></summary><div class="acc-body">
      ${cfg.calc_channels.length ? `<table class="table"><tbody>${cfg.calc_channels.map((c) => `<tr><td><b>${esc(c.name)}</b></td><td class="mono">${esc(prettyFormula(c.formula))}</td><td class="small muted">${Object.entries(c.sources).map(([k, v]) => `${esc(k)} = ${esc((S.byId[v.split("/")[0]] || {}).name || v)}`).join(", ")}</td>
        <td class="r"><button class="btn btn-sm btn-ghost" data-calc-edit="${esc(c.id)}"><i data-icon="edit"></i></button><button class="btn btn-sm btn-ghost" data-calc-rm="${esc(c.id)}"><i data-icon="trash"></i></button></td></tr>`).join("")}</tbody></table>` : '<span class="hint">Noch keine angelegt. Für die Demo gibt es „Dicke (Demo)“.</span>'}
      <div><button class="btn btn-sm" id="se-add-calc"><i data-icon="plus"></i>Berechneten Kanal anlegen</button></div></div></details>
    <details class="acc"><summary>KI-Auswertung <span class="meta">${cfg.ai.api_key_set ? "aktiv" : "ohne KI"}</span></summary><div class="acc-body">
      <span class="hint">„Auswertung in Worten“ gibt es bei jeder Messung im Archiv. Ohne Schlüssel entsteht ein fester Text aus den Kennzahlen. Mit einem API-Schlüssel von Anthropic schreibt Claude die Auswertung und beantwortet Fragen. Dafür werden Kennzahlen, Auffälligkeiten und ein grober Kurvenverlauf übertragen (keine Rohdaten); der PC braucht Internet.</span>
      <div class="field"><label>API-Schlüssel</label><input type="password" id="se-ai-key" autocomplete="off" placeholder="${cfg.ai.api_key_set ? "hinterlegt – leer lassen, um ihn zu behalten" : "sk-ant-…"}">
        <span class="hint">Wird nur auf diesem PC gespeichert (data/config.json) und nie im Browser angezeigt. Alternativ Umgebungsvariable ANTHROPIC_API_KEY.</span></div>
      <div class="field"><label>Modell</label><input type="text" id="se-ai-model" value="${esc(cfg.ai.model || "")}"></div>
      ${cfg.ai.api_key_set ? '<div><button class="btn btn-sm btn-danger" id="se-ai-clear">Schlüssel entfernen</button></div>' : ""}</div></details>
    <details class="acc"><summary>Export und Bericht</summary><div class="acc-body">
      <div class="two"><div class="field"><label>CSV-Trennzeichen</label><select id="se-sep"><option value=";" ${cfg.csv.separator === ";" ? "selected" : ""}>Semikolon ;</option><option value="," ${cfg.csv.separator === "," ? "selected" : ""}>Komma ,</option></select></div>
        <div class="field"><label>Dezimalzeichen</label><select id="se-dec"><option value="," ${cfg.csv.decimal === "," ? "selected" : ""}>Komma</option><option value="." ${cfg.csv.decimal === "." ? "selected" : ""}>Punkt</option></select></div></div>
      <div class="field"><label>Standard-Speicherrate für Dauermessungen</label><select id="se-rate">${[1, 2, 5, 10, 20, 50, 100].map((n) => `<option value="${n}" ${n === cfg.store_rate_hz ? "selected" : ""}>${n} Werte pro Sekunde</option>`).join("")}</select></div>
      <div class="two"><div class="field"><label>Firma / Bereich (im Bericht)</label><input type="text" id="se-company" value="${esc(cfg.report.company)}"></div><div class="field"><label>Standort / Linie</label><input type="text" id="se-site" value="${esc(cfg.report.site)}"></div></div>
      <div class="field"><label>Erstellt von</label><input type="text" id="se-author" value="${esc(cfg.report.author)}"></div></div></details>
    <details class="acc"><summary>Experten: MEDAQLib und Anbindung an andere Software</summary><div class="acc-body">
      <div class="field"><label>Pfad zur MEDAQLib.dll (leer = automatisch)</label><input type="text" id="se-dll" value="${esc(cfg.medaqlib_dll)}" placeholder="C:\\Program Files\\MEDAQLib-5.6.1.414\\Release-x64\\MEDAQLib.dll"></div>
      <div class="field"><label>Gesuchte Sensortypen (MEDAQLib-Namen)</label><input type="text" id="se-types" value="${esc(cfg.medaqlib_types.join(", "))}"><span class="hint">ILD5500, ILD2300, ILD1900 = optoNCDT-Laser · DT62, DT65 = capaNCDT-Controller</span></div>
      <div class="field"><label>Webhook-URL (optional)</label><input type="text" id="se-webhook" value="${esc(cfg.webhook_url)}" placeholder="http://andere-software:5000/ereignis"><span class="hint">Jede Auffälligkeit wird zusätzlich als JSON per HTTP POST hierhin geschickt. API-Übersicht: <a href="/api" target="_blank">/api</a>, Beschreibung in INTEGRATION.md.</span></div>
      <span class="hint">Version ${esc(st.version)} · API-Version ${st.api_version} · Daten im Ordner „data“</span></div></details>
    <div><button class="btn btn-primary btn-lg" id="se-save"><i data-icon="check"></i>Speichern</button></div></div>`;
  icons(view);
  $("#se-add-thermo").onclick = addThermoDialog;
  $("#se-add-calc").onclick = () => calcDialog();
  $$("[data-calc-edit]").forEach((b) => b.onclick = () => calcDialog(cfg.calc_channels.find((c) => c.id === b.dataset.calcEdit)));
  $$("[data-calc-rm]").forEach((b) => b.onclick = async () => { if (confirm("Berechneten Kanal löschen? Gespeicherte Messungen bleiben erhalten.") && await guard(() => DEL(`/api/calc/${encodeURIComponent(b.dataset.calcRm)}`), "Gelöscht")) route(); });
  if ($("#se-ai-clear")) $("#se-ai-clear").onclick = async () => { if (confirm("API-Schlüssel entfernen?")) { const r = await guard(() => PATCH("/api/config", { ai: { api_key_clear: true } }), "Schlüssel entfernt"); if (r) { S.config = r; route(); } } };
  $$("[data-rm]").forEach((b) => b.onclick = async () => { if (await guard(() => DEL(`/api/thermo/${b.dataset.rm}`), "Entfernt")) route(); });
  $("#se-save").onclick = async () => {
    const r = await guard(() => PATCH("/api/config", {
      demo: $("#se-demo").checked, search_interval_s: +$("#se-interval").value, medaqlib_dll: $("#se-dll").value.trim(),
      medaqlib_types: $("#se-types").value.split(",").map((s) => s.trim()).filter(Boolean), store_rate_hz: +$("#se-rate").value,
      csv: { ...cfg.csv, separator: $("#se-sep").value, decimal: $("#se-dec").value },
      report: { company: $("#se-company").value, site: $("#se-site").value, author: $("#se-author").value }, webhook_url: $("#se-webhook").value.trim(),
      ai: { api_key: $("#se-ai-key").value.trim(), model: $("#se-ai-model").value.trim() },
    }), "Einstellungen gespeichert");
    if (r) { const keyChanged = !!$("#se-ai-key").value; S.config = r; $("#se-ai-key").value = ""; if (keyChanged) route(); }
  };
}

// ---------------------------------------------------------------------------
// Info / Hilfe
// ---------------------------------------------------------------------------
function viewHelp(view) {
  view.innerHTML = `<div class="page help">
    <details class="acc" open><summary>So geht's in 4 Schritten</summary><div class="acc-body">
      <p><b>1. Sensor anstecken.</b> Laser- und kapazitive Sensoren per Ethernet – sie erscheinen nach wenigen Sekunden oben links. Thermo-Sensoren einmal über das Sensormenü (oben links) eintragen.</p>
      <p><b>2. Datenaufnahme.</b> Die Startseite zeigt sofort die Live-Werte des gewählten Sensors. <b>Aufnahme starten</b> speichert alles ins Archiv.</p>
      <p><b>Linie.</b> Für Sensoren über dem Förderband: Bauteiltyp wählen, <b>Linie starten</b>. Jedes Teil wird automatisch gemessen, die Regelkarte meldet gelb (warnen) oder rot (eingreifen). Handy per QR-Code koppeln für Alarme unterwegs.</p>
      <p><b>3. Einzelwert.</b> Für Stichproben: Bezeichnung eingeben, <b>Messen</b> (oder Leertaste). Jeder Wert wird gemittelt, bewertet und in einer Messreihe gesammelt. Umschalter oben: <b>Prüfmittelfähigkeit</b> (Cg/Cgk).</p>
      <p><b>4. Weitergeben.</b> Im Archiv: <b>Bericht (PDF)</b> für das Management, <b>Präsentationsfolie</b> für PowerPoint, <b>Excel</b> für die Planung.</p></div></details>
    <details class="acc"><summary>Dauermessung und Messprotokoll</summary><div class="acc-body">
      <p>Für längere Beobachtung. Im Messprotokoll legen Sie fest, was gemeldet werden soll: Grenzwert verlassen, großer Ausschlag, Abweichung vom Startwert, Signalverlust. Jede Auffälligkeit wird mit Uhrzeit und einem verständlichen Satz notiert. Die Messung läuft weiter, auch wenn der Browser zu ist.</p></div></details>
    <details class="acc"><summary>Echte Sensoren unter Windows einrichten</summary><div class="acc-body"><ol>
      <li>Python 3 installieren (python.org, Haken bei „Add python.exe to PATH“).</li><li>MEDAQLib von Micro-Epsilon installieren (für Laser und kapazitive Sensoren).</li>
      <li>PC und Sensor ins selbe Netz: Werksadresse vieler Sensoren ist 169.254.168.150; ein PC ohne Router bekommt meist automatisch eine 169.254.x.x-Adresse.</li><li><b>start_windows.bat</b> doppelklicken.</li></ol></div></details>
    <details class="acc"><summary>Begriffe einfach erklärt</summary><div class="acc-body"><dl class="glossary">
      <dt>Laser-Abstandssensor (optoNCDT)</dt><dd>Misst berührungslos den Abstand zu einer Oberfläche – typisch auf tausendstel Millimeter genau.</dd>
      <dt>Kapazitiver Sensor (capaNCDT)</dt><dd>Misst kleinste Abstände (µm = 0,001 mm) zu Metallflächen über ein elektrisches Feld.</dd>
      <dt>Pyrometer (thermoMETER)</dt><dd>Misst die Oberflächentemperatur berührungslos über die Wärmestrahlung.</dd>
      <dt>Emissionsgrad</dt><dd>Wie stark eine Oberfläche Wärme abstrahlt (0 bis 1). Matt/dunkel ≈ 0,95, blankes Metall deutlich weniger.</dd>
      <dt>Mittelung</dt><dd>Mehrere Werte werden zusammengefasst – ruhiger, aber träger.</dd>
      <dt>Mastern / Nullpunkt</dt><dd>Der aktuelle Wert wird zum Bezug, z. B. am Referenzteil.</dd>
      <dt>Peak-to-peak / Spanne</dt><dd>Abstand zwischen kleinstem und größtem Wert.</dd>
      <dt>Warn- und Eingriffsgrenze</dt><dd>Grenzen auf der Qualitätsregelkarte, berechnet aus der Streuung des eigenen Prozesses (nicht aus der Toleranz): Warngrenze ±2σ, Eingriffsgrenze ±3σ des Stichprobenmittelwerts. Sie schlagen an, bevor NIO-Teile entstehen.</dd>
      <dt>Lauf / Trend</dt><dd>7 Stichproben in Folge auf einer Seite der Mittellinie (Lauf) oder 7 in Folge steigend bzw. fallend (Trend): Der Prozess verändert sich systematisch, z. B. durch Verschleiß.</dd>
      <dt>Ppk / Cpk</dt><dd>Prozessleistung bzw. Prozessfähigkeit: Abstand des Mittelwerts zur näheren Toleranzgrenze, geteilt durch 3σ. Ab 1,33 fähig, in der Automobilindustrie oft 1,67 gefordert.</dd>
      <dt>p-Karte / NIO-Quote</dt><dd>Prüft, ob der Anteil NIO-Teile einer Charge statistisch klar über der erlaubten Quote liegt – ein einzelnes NIO-Teil löst noch keinen Alarm aus.</dd>
      <dt>Berechneter Kanal / Dicke</dt><dd>Ein „virtueller Sensor“, der aus anderen Sensoren rechnet. Dicke = Abstand der beiden Laser − A − B: schwingt das Teil, ändern sich A und B gegenläufig, die Dicke bleibt richtig.</dd>
      <dt>Cg / Cgk (Prüfmittelfähigkeit)</dt><dd>Zeigt, ob der Sensor für eine Toleranz genau genug ist. Ein Normal wird z. B. 25-mal gemessen. Cg bewertet die Streuung, Cgk zusätzlich die Abweichung vom Normal. Beide ab 1,33: fähig.</dd>
      <dt>Auswertung in Worten</dt><dd>Kurzer Text zu jeder Messung im Archiv – ohne Schlüssel nach festen Regeln, mit API-Schlüssel von der KI (Claude), die dann auch Fragen beantwortet.</dd>
      <dt>Cpk</dt><dd>Wie sicher ein Prozess die Grenzen einhält. Ab 1,33 gut, unter 1,0 kritisch.</dd>
      <dt>Ampel im Bericht</dt><dd><span class="dot green"></span> in Ordnung · <span class="dot yellow"></span> beobachten · <span class="dot red"></span> Handlungsbedarf.</dd></dl></div></details>
  </div>`;
}

function addThermoDialog() {
  const { box, close } = modal(`<h2>Thermo-Sensor eintragen</h2>
    <p class="muted">thermoMETER-Pyrometer melden sich nicht von selbst. Tragen Sie die Adresse des Ethernet-Adapters einmal ein (steht in dessen Weboberfläche, Modus „TCP/IP“). Danach verbindet sich der Messplatz automatisch, sobald der Sensor erreichbar ist.</p>
    <div class="stack"><div class="field"><label>Name</label><input type="text" id="th-name" placeholder="z. B. Ofen links"></div>
    <div class="inline-inputs"><div class="field"><label>IP-Adresse</label><input type="text" id="th-ip" placeholder="192.168.0.50"></div>
    <div class="field"><label>Port</label><input type="number" id="th-port" placeholder="z. B. 6363"></div></div>
    <div class="field"><label>Typ (optional)</label><input type="text" id="th-model" placeholder="z. B. CT-SF22"></div></div>
    <div class="modal-actions"><button class="btn" data-close>Abbrechen</button><button class="btn btn-primary" id="th-save">Eintragen</button></div>`);
  $("#th-save", box).onclick = async () => {
    const r = await guard(() => POST("/api/thermo", { name: $("#th-name", box).value, ip: $("#th-ip", box).value, port: $("#th-port", box).value, model: $("#th-model", box).value }), "Thermo-Sensor eingetragen");
    if (r) close();
  };
}


// ---------------------------------------------------------------------------
// Berechnete Kanäle (z. B. Dicke aus zwei Lasern)
// ---------------------------------------------------------------------------
function prettyFormula(f) { return String(f || "").replace(/(\d)\.(\d)/g, "$1,$2").replace(/\*/g, "·").replace(/-/g, "−"); }
function calcDialog(entry) {
  const srcList = S.devices.filter((x) => x.kind !== "calc").flatMap((x) => x.channels.map((c) => ({ ref: `${x.id}/${c.id}`, label: `${x.name} – ${c.name} [${c.unit}]`, unit: c.unit, dev: x, ch: c })));
  if (!srcList.length) return toast("Erst einen Sensor anschließen – berechnete Kanäle rechnen mit dessen Werten", "warn");
  const lasers = srcList.filter((x) => x.dev.kind === "laser" && x.ch.major);
  const e = entry || { name: "Dicke", unit: lasers[0] ? lasers[0].unit : srcList[0].unit, decimals: 3, formula: "50 - A - B",
    sources: { A: (lasers[0] || srcList[0]).ref, B: (lasers[1] || srcList[1] || srcList[0]).ref } };
  const vars = Object.keys(e.sources).sort();
  const { box, close } = modal(`<h2>${entry ? "Berechneten Kanal bearbeiten" : "Berechneten Kanal anlegen"}</h2>
    <p class="muted">Rechnet live aus den Werten anderer Sensoren – z. B. die Dicke eines Bauteils zwischen zwei Lasern. Danach wie ein eigener Sensor nutzbar: Live, Grenzwerte, Einzelwert, Dauermessung, Export.</p>
    <div class="stack">
      <div class="seg" id="cd-preset"><button data-p="thick">Dicke (2 Laser)</button><button data-p="diff">Differenz</button><button data-p="mean">Mittelwert</button><button data-p="own">Eigene Formel</button></div>
      <div class="inline-inputs"><div class="field" style="flex:2"><label>Name</label><input type="text" id="cd-name" value="${esc(e.name)}"></div>
        <div class="field"><label>Einheit</label><input type="text" id="cd-unit" value="${esc(e.unit)}"></div>
        <div class="field"><label>Nachkommastellen</label><input type="number" id="cd-dec" min="0" max="6" value="${e.decimals}"></div></div>
      <div class="field"><label>Variablen</label><div class="stack" id="cd-vars" style="gap:6px"></div>
        <div><button class="btn btn-sm btn-ghost" id="cd-addvar"><i data-icon="plus"></i>Variable hinzufügen</button></div></div>
      <div class="field"><label>Formel</label><input type="text" id="cd-formula" value="${esc(e.formula)}" spellcheck="false" style="font-family:ui-monospace,monospace">
        <span class="hint">Erlaubt: Zahlen (Komma oder Punkt), A, B, C …, + − * / ^, Klammern, abs(), min(), max(), sqrt(), mean().</span></div>
      <div class="notice hidden" id="cd-thick"><i data-icon="info"></i><div class="stack" style="gap:6px"><span><b>Dicke = Abstand der Laser zueinander − A − B.</b> Den Abstand am einfachsten mit einem Normal bestimmen: Teil bekannter Dicke einlegen, Dicke eintragen, übernehmen.</span>
        <div class="row"><input type="number" step="any" id="cd-master" placeholder="Dicke des Normals" style="width:150px"><button class="btn btn-sm" id="cd-master-go">Abstand aus aktuellen Werten berechnen</button></div></div></div>
      <div class="hint" id="cd-preview"></div>
    </div>
    <div class="modal-actions"><button class="btn" data-close>Abbrechen</button><button class="btn btn-primary" id="cd-save">${entry ? "Speichern" : "Anlegen"}</button></div>`, { wide: false });
  const renderVars = () => {
    $("#cd-vars", box).innerHTML = vars.map((v) => `<div class="row" style="flex-wrap:nowrap"><b style="width:18px">${v}</b><select data-var="${v}" style="flex:1">${srcList.map((x) => `<option value="${esc(x.ref)}" ${x.ref === e.sources[v] ? "selected" : ""}>${esc(x.label)}</option>`).join("")}</select>
      ${vars.length > 1 ? `<button class="btn btn-sm btn-ghost" data-rmvar="${v}" title="Entfernen"><i data-icon="trash"></i></button>` : ""}</div>`).join("");
    icons($("#cd-vars", box));
    $$("[data-var]", box).forEach((sel) => sel.onchange = () => { e.sources[sel.dataset.var] = sel.value; preview(); });
    $$("[data-rmvar]", box).forEach((b) => b.onclick = () => { vars.splice(vars.indexOf(b.dataset.rmvar), 1); delete e.sources[b.dataset.rmvar]; renderVars(); preview(); });
  };
  const valOf = (ref) => { const [sid, ch] = ref.split("/"); const sd = S.byId[sid]; return sd && sd.status === "verbunden" ? lastLive(sd, ch) : null; };
  // Vorschau im Browser (nur grob, das Ergebnis rechnet der Server)
  const preview = () => {
    const f = $("#cd-formula", box).value.replace(/(\d),(\d)/g, "$1.$2").replace(/;/g, ",").replace(/\^/g, "**").replace(/−/g, "-");
    const env = {}; for (const v of vars) env[v] = valOf(e.sources[v]);
    let out = "";
    const safe = /^[\d\s.+\-*/(),A-H]*$/.test(f.replace(/\b(abs|min|max|sqrt|mean)\b/g, ""));   // nur Rechenzeichen und Variablen
    if (safe && vars.every((v) => env[v] != null)) {
      try {
        const fn = new Function(...vars, "abs", "min", "max", "sqrt", "mean", `"use strict"; return (${f});`);
        const r = fn(...vars.map((v) => env[v]), Math.abs, Math.min, Math.max, Math.sqrt, (...a) => a.reduce((x, y) => x + y, 0) / a.length);
        if (isFinite(r)) out = `Aktuell ergibt das: <b>${num(r, +$("#cd-dec", box).value || 3)} ${esc($("#cd-unit", box).value)}</b>`;
      } catch (err) { out = ""; }
    }
    $("#cd-preview", box).innerHTML = out || (vars.every((v) => env[v] != null) ? "Formel prüfen …" : "Vorschau, sobald alle Quellen Werte liefern.");
  };
  $("#cd-addvar", box).onclick = () => { const v = "ABCDEFGH".split("").find((x) => !vars.includes(x)); if (!v) return; vars.push(v); e.sources[v] = srcList[0].ref; renderVars(); preview(); };
  const setPreset = (p) => {
    $$("#cd-preset button", box).forEach((b) => b.classList.toggle("on", b.dataset.p === p));
    $("#cd-thick", box).classList.toggle("hidden", p !== "thick");
    const two = () => { while (vars.length < 2) { const v = "ABCDEFGH".split("").find((x) => !vars.includes(x)); vars.push(v); e.sources[v] = (lasers[vars.length - 1] || srcList[0]).ref; } renderVars(); };
    if (p === "thick") { two(); if (!/- *A *- *B/.test($("#cd-formula", box).value)) $("#cd-formula", box).value = "50 - A - B"; if (!entry) $("#cd-name", box).value = "Dicke"; }
    if (p === "diff") { two(); $("#cd-formula", box).value = "A - B"; if (!entry) $("#cd-name", box).value = "Differenz"; }
    if (p === "mean") { two(); $("#cd-formula", box).value = "mean(A; B)"; if (!entry) $("#cd-name", box).value = "Mittelwert"; }
    preview();
  };
  $$("#cd-preset button", box).forEach((b) => b.onclick = () => setPreset(b.dataset.p));
  $("#cd-master-go", box).onclick = () => {
    const known = parseFloat(String($("#cd-master", box).value).replace(",", "."));
    const a = valOf(e.sources.A), b = valOf(e.sources.B);
    if (!isFinite(known)) return toast("Bitte die Dicke des Normals eintragen", "warn");
    if (a == null || b == null) return toast("Beide Laser müssen gerade gültige Werte liefern", "warn");
    const gap = known + a + b;
    $("#cd-formula", box).value = `${gap.toFixed(4)} - A - B`; preview(); toast(`Abstand der Laser: ${num(gap, 4)} – in die Formel übernommen`, "ok");
  };
  $("#cd-formula", box).oninput = preview; $("#cd-unit", box).oninput = preview;
  renderVars();
  setPreset(entry ? (/- *A *- *B/.test(e.formula) ? "thick" : "own") : "thick");
  const tick = setInterval(() => { if (!box.isConnected || $("#modal").classList.contains("hidden")) return clearInterval(tick); preview(); }, 500);
  $("#cd-save", box).onclick = async () => {
    const r = await guard(() => POST("/api/calc", { id: entry ? entry.id : undefined, name: $("#cd-name", box).value, unit: $("#cd-unit", box).value,
      decimals: +$("#cd-dec", box).value, formula: $("#cd-formula", box).value, sources: Object.fromEntries(vars.map((v) => [v, e.sources[v]])) }), entry ? "Gespeichert" : "Berechneter Kanal angelegt");
    if (!r) return;
    close();
    const list = await GET("/api/devices");
    S.devices = list.devices; S.byId = Object.fromEntries(list.devices.map((x) => [x.id, x]));
    selectSensor(r.id);
  };
}

function defaultRules(d, c) {
  const lim = liveVal(d, c.id).limits || {};
  const span = c.unit === "°C" ? 2 : c.unit === "µm" ? 5 : 0.5;
  return [
    { type: "limit", enabled: lim.low != null || lim.high != null, low: lim.low ?? "", high: lim.high ?? "" },
    { type: "spike", enabled: c.major, threshold: span, window_s: 1 },
    { type: "deviation", enabled: false, threshold: span, baseline_s: 10 },
    { type: "signal", enabled: true, seconds: 2 },
  ];
}

// ---------------------------------------------------------------------------
// Archiv
// ---------------------------------------------------------------------------
function viewArchive(view, arg, params) {
  let kind = (params && params.get("kind")) || "", query = "";
  view.innerHTML = `<div class="toolbar"><div class="seg" id="ar-kind"><button data-k="" class="on">Alle</button><button data-k="continuous">Dauermessungen</button><button data-k="single">Einzelmessreihen</button><button data-k="msa">Fähigkeit</button><button data-k="line">Linie</button></div>
    <input type="search" id="ar-q" placeholder="Suchen nach Name, Notiz …"></div><div class="card" id="ar-list"></div>`;
  const load = async () => {
    const r = await GET(`/api/measurements?kind=${kind}&q=${encodeURIComponent(query)}`);
    $("#ar-list").innerHTML = r.measurements.length ? `<table class="table"><thead><tr><th></th><th>Messung</th><th>Art</th><th>Start</th><th>Dauer</th><th>Sensoren</th><th class="r">Ergebnis</th></tr></thead><tbody>${
      r.measurements.map((m) => `<tr class="click" data-id="${m.id}"><td><span class="dot ${m.status === "running" ? "red" : (m.summary && m.summary.verdict) || "grey"}"></span></td>
        <td><b>${esc(m.name)}</b>${m.note ? `<div class="muted small">${esc(m.note.slice(0, 80))}</div>` : ""}</td><td>${KIND_LABEL[m.kind] || m.kind}</td>
        <td class="mono">${dt(m.started, false)}</td><td>${m.status === "running" ? '<span class="pill bad">läuft</span>' : m.kind !== "continuous" && m.kind !== "line" ? "–" : dur((m.ended || m.started) - m.started)}</td>
        <td class="small">${[...new Set(m.series.map((s) => s.device_name))].map(esc).join(", ") || "–"}</td>
        <td class="r">${m.kind === "line" ? `${(m.summary || {}).parts ?? "–"} Teile · ${(m.summary || {}).nio ?? 0} NIO` : m.kind === "msa" && m.summary && m.summary.msa && m.summary.msa.cg != null ? `Cg ${num(m.summary.msa.cg, 2)} · Cgk ${num(m.summary.msa.cgk, 2)}` : m.kind !== "continuous" ? `${m.single_count} Messungen` : `${m.event_count} Auffälligkeit${m.event_count === 1 ? "" : "en"}`}${m.status === "aborted" ? '<div class="muted small">abgebrochen</div>' : ""}</td></tr>`).join("")}</tbody></table>`
      : '<div class="empty"><b>Keine Messungen gefunden</b>Einzelmessungen und Dauermessungen erscheinen hier automatisch.</div>';
    $$("#ar-list tr[data-id]").forEach((tr) => tr.onclick = () => location.hash = `#/messung/${tr.dataset.id}`);
  };
  $$("#ar-kind button").forEach((b) => b.classList.toggle("on", b.dataset.k === kind));
  $$("#ar-kind button").forEach((b) => b.onclick = () => { $$("#ar-kind button").forEach((x) => x.classList.toggle("on", x === b)); kind = b.dataset.k; load(); });
  let timer; $("#ar-q").oninput = (e) => { clearTimeout(timer); timer = setTimeout(() => { query = e.target.value; load(); }, 250); };
  load();
}

function exportButtons(id, compact) {
  return `<a class="btn btn-sm btn-primary" href="/api/measurements/${id}/report" target="_blank"><i data-icon="doc"></i>Bericht (PDF)</a>
    ${compact ? "" : '<button class="btn btn-sm" data-x="slide"><i data-icon="slide"></i>Präsentationsfolie</button>'}
    <button class="btn btn-sm" data-x="xlsx"><i data-icon="table"></i>Excel</button><button class="btn btn-sm" data-x="csv"><i data-icon="download"></i>CSV</button>
    ${compact ? "" : '<button class="btn btn-sm" data-x="json" title="Für andere Software">JSON</button>'}`;
}
function bindExport(root, m, charts) {
  const on = (k, f) => { const b = root.querySelector(`[data-x="${k}"]`); if (b) b.onclick = f; };
  on("xlsx", () => download(`/api/measurements/${m.id}/export.xlsx`));
  on("json", () => download(`/api/measurements/${m.id}/export.json`));
  on("csv", () => {
    const c = (S.config && S.config.csv) || {};
    const { box, close } = modal(`<h2>CSV exportieren</h2><p class="muted">Für deutsches Excel: Semikolon und Komma. Für andere Programme oft: Komma und Punkt.</p>
      <div class="inline-inputs"><div class="field"><label>Trennzeichen</label><select id="csv-sep"><option value="semicolon" ${c.separator === ";" ? "selected" : ""}>Semikolon ;</option><option value="comma" ${c.separator === "," ? "selected" : ""}>Komma ,</option><option value="tab">Tabulator</option></select></div>
      <div class="field"><label>Dezimalzeichen</label><select id="csv-dec"><option value="comma" ${c.decimal !== "." ? "selected" : ""}>Komma 1,23</option><option value="point" ${c.decimal === "." ? "selected" : ""}>Punkt 1.23</option></select></div></div>
      <div class="modal-actions"><button class="btn" data-close>Abbrechen</button><button class="btn btn-primary" id="csv-go"><i data-icon="download"></i>Herunterladen</button></div>`);
    $("#csv-go", box).onclick = () => { download(`/api/measurements/${m.id}/export.csv?sep=${$("#csv-sep", box).value}&decimal=${$("#csv-dec", box).value}`); close(); };
  });
  on("slide", () => slideDialog(m, charts));
}

function viewDetail(view, id) {
  let charts = [];
  const load = async (keepCharts) => {
    let m;
    try { m = await GET(`/api/measurements/${id}`); } catch (e) { view.innerHTML = `<div class="card empty"><b>Messung nicht gefunden</b><a href="#/archiv">Zum Archiv</a></div>`; return; }
    if (keepCharts) { updateRunning(m); return; }
    const sum = m.summary || {};
    const v = VERDICT[sum.verdict] || VERDICT.green;
    view.innerHTML = `<div class="row between" style="margin-bottom:14px"><a href="#/archiv" class="btn btn-sm btn-ghost"><i data-icon="back"></i>Archiv</a>
      <div class="export-bar" id="dt-export">${exportButtons(m.id)}<button class="btn btn-sm btn-danger" id="dt-del"><i data-icon="trash"></i>Löschen</button></div></div>
      <div class="card card-pad stack">
        <div class="row between"><div style="flex:1;min-width:0"><h2 style="font-size:22px;margin:0"><span class="editable" contenteditable="true" id="dt-name" spellcheck="false">${esc(m.name)}</span></h2>
          <div class="muted">${KIND_LABEL[m.kind] || m.kind} · ${dt(m.started)} ${m.ended && m.kind === "continuous" ? `bis ${tm(m.ended)} · ${dur(m.ended - m.started)}` : ""} · ID ${esc(m.id)}</div></div>
          <div id="dt-run"></div></div>
        <div class="verdict ${sum.verdict || "green"}" id="dt-verdict"><span class="dot ${sum.verdict || "green"}"></span><div><b>${m.kind === "msa" ? VERDICT_MSA[sum.verdict || "yellow"] : v[1]}</b>${m.kind === "msa" ? esc((sum.msa || {}).sentence || "") : m.kind === "single" ? `${sum.singles || 0} Einzelmessungen, davon ${sum.nok || 0} außerhalb der Grenzen` : `${sum.events || 0} Auffälligkeit(en)${m.running ? " bisher" : ""}`}</div></div>
        <details class="acc" id="dt-ai"><summary>Auswertung in Worten <span class="meta" id="ai-meta"></span></summary><div class="acc-body" id="ai-body"></div></details>
        <details class="acc" ${m.note ? "" : ""}><summary>Notiz (erscheint im Bericht) <span class="meta">${m.note ? esc(m.note.slice(0, 60)) : "leer"}</span></summary><div class="acc-body"><textarea id="dt-note" placeholder="Was wurde gemessen, warum, Besonderheiten …">${esc(m.note || "")}</textarea></div></details>
      </div>
      <div id="dt-body" class="stack" style="margin-top:16px"></div>`;
    icons(view);
    bindExport($("#dt-export"), m, () => charts);
    $("#dt-name").onblur = (e) => guard(() => PATCH(`/api/measurements/${id}`, { name: e.target.textContent.trim() }), "Name gespeichert");
    $("#dt-name").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); e.target.blur(); } };
    $("#dt-note").onchange = (e) => guard(() => PATCH(`/api/measurements/${id}`, { note: e.target.value }), "Notiz gespeichert");
    $("#dt-del").onclick = async () => { if (confirm(`„${m.name}“ und alle Messwerte endgültig löschen?`)) { if (await guard(() => DEL(`/api/measurements/${id}`), "Messung gelöscht")) location.hash = "#/archiv"; } };
    updateRunning(m);
    aiPanel(m);
    const body = $("#dt-body");
    if (m.kind === "msa") { const c = renderMsa(body, m, { table: true }); charts = []; S.cleanup.push(() => c.destroy()); return; }
    if (m.kind === "line") { renderLineDetail(body, m); charts = []; return; }
    if (m.kind === "single") { renderSingles(body, m); return; }
    const data = await GET(`/api/measurements/${id}/data?max=1500`);
    charts = [];
    body.innerHTML = data.series.map((s, i) => {
      const st = ((sum.series || []).find((x) => x.idx === s.idx) || {}).stats || {};
      const ser = (sum.series || []).find((x) => x.idx === s.idx) || {};
      const d = s.decimals;
      return `<div class="card"><div class="card-pad stack"><div class="row between"><h2 style="margin:0">${esc(s.channel_name)} <span class="muted small">${esc(s.device_name)} · ${esc(s.device_model || "")}</span></h2>
        <div class="row"><button class="btn btn-sm" data-png="${i}"><i data-icon="image"></i>Bild</button><button class="btn btn-sm" data-reset="${i}"><i data-icon="zoom"></i>Ganzer Zeitraum</button></div></div>
        ${ser.sentence ? `<div class="muted">${esc(ser.sentence)}</div>` : ""}
        <div class="kpis"><div class="kpi"><span>Durchschnitt</span><b>${num(st.mean, d)} ${esc(s.unit)}</b></div><div class="kpi"><span>Minimum</span><b>${num(st.min, d)}</b></div>
        <div class="kpi"><span>Maximum</span><b>${num(st.max, d)}</b></div><div class="kpi"><span>Spanne</span><b>${num(st.p2p, d)}</b></div><div class="kpi"><span>Streuung σ</span><b>${num(st.std, d + 1)}</b></div>
        ${st.in_tolerance_pct != null ? `<div class="kpi"><span>Im Sollbereich</span><b>${pct(st.in_tolerance_pct)}</b></div>` : ""}${st.cpk != null ? `<div class="kpi"><span>Cpk</span><b>${num(st.cpk, 2)}</b></div>` : ""}</div></div>
        <div class="chart-box"><canvas data-chart="${i}"></canvas></div></div>`;
    }).join("") + `<details class="acc" ${m.events.length && m.events.length <= 5 ? "open" : ""}><summary>Auffälligkeiten <span class="meta">${m.events.length}</span></summary><div class="acc-body">${m.events.length ? `<table class="table"><thead><tr><th>Beginn</th><th>Dauer</th><th>Art</th><th>Was ist passiert</th></tr></thead><tbody>${
      m.events.map((e, i) => `<tr class="click" data-ev="${i}"><td class="mono">${dt(e.t_start)}</td><td>${e.t_end ? `${num(e.t_end - e.t_start, 1)} s` : '<span class="pill bad">läuft</span>'}</td><td>${RULES[e.rule] || e.rule}</td><td>${esc(e.message)}</td></tr>`).join("")}</tbody></table><p class="muted small">Klick auf eine Zeile zeigt den Zeitraum im Diagramm.</p>` : '<p class="muted">Keine Auffälligkeiten.</p>'}</div></details>`;
    icons(body);
    data.series.forEach((s, i) => {
      const c = new Chart(body.querySelector(`[data-chart="${i}"]`), { emptyText: "Keine Messwerte" });
      c.setSeries([{ id: "v", name: s.channel_name, unit: s.unit, decimals: s.decimals, color: CHART_COLORS[i % CHART_COLORS.length], points: s.points, envelope: s.envelope }]);
      c.limits = [{ low: s.low, high: s.high, axis: s.unit }];
      c.events = m.events.filter((e) => e.idx === s.idx).map((e) => ({ t0: e.t_start, t1: e.t_end || Date.now() / 1000 }));
      c.onZoom = async (v) => {
        const q = v ? `&t0=${v.t0}&t1=${v.t1}` : "";
        const d = await GET(`/api/measurements/${id}/data?max=1500${q}`);
        const ds = d.series.find((x) => x.idx === s.idx);
        if (ds) { c.series[0].points = ds.points; c.series[0].envelope = ds.envelope; c.draw(); }
      };
      charts.push(c); S.cleanup.push(() => c.destroy());
      body.querySelector(`[data-png="${i}"]`).onclick = () => downloadData(c.toPNG(`${m.name} – ${s.channel_name} (${s.device_name})`), `${m.name}_${s.channel_name}.png`);
      body.querySelector(`[data-reset="${i}"]`).onclick = () => c.resetZoom();
    });
    $$("[data-ev]", body).forEach((tr) => tr.onclick = () => {
      const e = m.events[+tr.dataset.ev]; const i = data.series.findIndex((s) => s.idx === e.idx); const c = charts[i]; if (!c) return;
      const pad = Math.max(5, ((e.t_end || e.t_start) - e.t_start) * 2);
      c.view = { t0: e.t_start - pad, t1: (e.t_end || e.t_start) + pad }; c.onZoom(c.view); c.canvas.scrollIntoView({ behavior: "smooth", block: "center" });
    });
  };
  const updateRunning = (m) => {
    const el = $("#dt-run"); if (!el) return;
    el.innerHTML = m.running ? `<div class="row"><span class="pill bad">Läuft seit ${dur(Date.now() / 1000 + S.offset - m.started)}</span><button class="btn btn-sm btn-danger solid" id="dt-stop"><i data-icon="stop"></i>Stoppen</button></div>`
      : `<span class="pill ${m.status === "aborted" ? "warn" : "ok"}">${m.status === "aborted" ? "Abgebrochen" : "Abgeschlossen"}</span>`;
    icons(el);
    const b = $("#dt-stop"); if (b) b.onclick = async () => { if (await guard(() => POST(`/api/recordings/${id}/stop`), "Dauermessung beendet")) load(false); };
  };
  load(false);
  let wasRunning = null;
  every(5000, async () => {
    const r = S.recordings.some((x) => x.id === id);
    // laufende Messung: regelmäßig neu laden – aber nicht, während jemand zoomt oder tippt
    const busy = charts.some((c) => c.view) || /TEXTAREA|INPUT/.test(document.activeElement.tagName) || document.activeElement.isContentEditable;
    if ((r && !busy) || (wasRunning && !r)) { const top = view.scrollTop; await load(false); view.scrollTop = top; }
    wasRunning = r;
  });
}

// Auswertung in Worten: mit KI (Claude), wenn ein Schlüssel hinterlegt ist, sonst feste Regeln
async function aiPanel(m) {
  if (!S.config) S.config = await GET("/api/config").catch(() => ({}));
  const keySet = !!((S.config || {}).ai || {}).api_key_set;
  const ai = (m.config || {}).ai || {};
  const paras = (t) => String(t || "").split("\n").filter((x) => x.trim()).map((x) => `<p>${esc(x)}</p>`).join("");
  const meta = () => { $("#ai-meta").innerHTML = ai.text ? (ai.source === "claude" ? '<span class="tag-ai">KI</span> ' : "ohne KI · ") + `vom ${dt(ai.t, false)}` : "noch nicht erstellt"; };
  if (!$("#ai-body")) return;
  $("#ai-body").innerHTML = `<div class="ai-text" id="ai-text">${paras(ai.text)}</div>
    <div class="row"><button class="btn btn-sm btn-primary" id="ai-go"><i data-icon="bolt"></i>${ai.text ? "Neu auswerten" : "Jetzt auswerten"}</button>
      <span class="hint">${keySet ? "Mit KI (Claude). Übertragen werden Kennzahlen, Auffälligkeiten und ein grober Verlauf – keine Rohdaten. Erscheint auch im Bericht." : "Ohne KI (feste Regeln) – erscheint auch im Bericht. Für KI-Texte und Fragen: API-Schlüssel unter Einstellungen → KI-Auswertung."}</span></div>
    ${keySet ? `<div class="row"><input type="text" id="ai-q" placeholder="Frage zur Messung, z. B. Wann war es am unruhigsten?" style="flex:1"><button class="btn btn-sm" id="ai-ask">Fragen</button></div><div id="ai-answers" class="stack"></div>` : ""}`;
  icons($("#ai-body")); meta();
  if (ai.text) $("#dt-ai").open = true;
  $("#ai-go").onclick = async () => {
    const b = $("#ai-go"); b.disabled = true; b.textContent = keySet ? "KI wertet aus …" : "Werte aus …";
    const r = await guard(() => POST(`/api/measurements/${m.id}/ai`, {}));
    b.disabled = false; b.innerHTML = '<i data-icon="bolt"></i>Neu auswerten'; delete b.dataset.done; icons(b);
    if (r) { Object.assign(ai, r); $("#ai-text").innerHTML = paras(r.text); meta(); $("#dt-ai").open = true; }
  };
  const ask = async () => {
    const q = $("#ai-q").value.trim(); if (!q) return;
    const box = document.createElement("div"); box.className = "ai-qa"; box.innerHTML = `<div class="q">${esc(q)}</div><div class="muted">KI denkt nach …</div>`;
    $("#ai-answers").prepend(box); $("#ai-q").value = "";
    try { const r = await POST(`/api/measurements/${m.id}/ai`, { question: q }); box.lastElementChild.outerHTML = `<div class="ai-text">${paras(r.text)}</div>`; }
    catch (e) { box.lastElementChild.textContent = e.message; box.lastElementChild.className = "value-bad"; }
  };
  if (keySet) { $("#ai-ask").onclick = ask; $("#ai-q").onkeydown = (e) => { if (e.key === "Enter") ask(); }; }
}

function renderSingles(body, m) {
  const chans = {};
  m.singles.forEach((s, n) => Object.entries(s.values.channels || {}).forEach(([cid, c]) => {
    const key = `${s.values.device_name}|${cid}`;
    const e = (chans[key] = chans[key] || { name: c.name, unit: c.unit, decimals: c.decimals, dev: s.values.device_name, low: null, high: null, pts: [] });
    if (c.low != null || c.high != null) { e.low = c.low; e.high = c.high; }   // zuletzt gültige Grenzen
    e.pts.push([s.t, c.mean, s.label, n + 1, c.ok]);
  }));
  body.innerHTML = Object.values(chans).map((c, i) => {
    const vals = c.pts.map((p) => p[1]).filter((v) => v != null);
    const mean = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
    return `<div class="card"><div class="card-pad stack"><h2 style="margin:0">${esc(c.name)} <span class="muted small">${esc(c.dev)}</span></h2>
      <div class="kpis"><div class="kpi"><span>Messungen</span><b>${c.pts.length}</b></div><div class="kpi"><span>Mittelwert</span><b>${num(mean, c.decimals)} ${esc(c.unit)}</b></div>
      <div class="kpi"><span>Kleinster Wert</span><b>${num(Math.min(...vals), c.decimals)}</b></div><div class="kpi"><span>Größter Wert</span><b>${num(Math.max(...vals), c.decimals)}</b></div>
      ${c.pts.some((p) => p[4] != null) ? `<div class="kpi"><span>In Ordnung</span><b>${c.pts.filter((p) => p[4] === true).length} / ${c.pts.filter((p) => p[4] != null).length}</b></div>` : ""}</div></div>
      <div class="chart-box"><canvas data-sc="${i}"></canvas></div></div>`;
  }).join("") + `<div class="card"><table class="table"><thead><tr><th>Nr.</th><th>Zeit</th><th>Bezeichnung</th><th>Sensor</th><th>Ergebnis</th><th>Bewertung</th><th>Notiz</th></tr></thead><tbody>${
    m.singles.map((s, n) => `<tr><td>${n + 1}</td><td class="mono">${dt(s.t)}</td><td><b>${esc(s.label)}</b></td><td>${esc(s.values.device_name)}</td>
      <td class="mono">${Object.values(s.values.channels || {}).map((c) => `${esc(c.name)}: <b>${num(c.mean, c.decimals)}</b> ${esc(c.unit)}`).join("<br>")}</td>
      <td>${Object.values(s.values.channels || {}).map((c) => c.ok === true ? '<span class="pill ok">i.O.</span>' : c.ok === false ? '<span class="pill bad">n.i.O.</span>' : "–").join(" ")}</td><td class="small">${esc(s.note || "")}</td></tr>`).join("")}</tbody></table></div>`;
  Object.values(chans).forEach((c, i) => {
    // jede Einzelmessung als Punkt, x = Messungsnummer (Reihenfolge wichtiger als Uhrzeit); rot = außerhalb der Grenzen
    const ch = new Chart(body.querySelector(`[data-sc="${i}"]`), { emptyText: "Keine Messwerte", padX: 0.5, zoomable: false, integerX: true,
      xFormat: (v) => `Nr. ${Math.round(v)}` });
    ch.setSeries([{ id: "v", name: c.name, unit: c.unit, decimals: c.decimals, color: CHART_COLORS[i % 7], markers: true, connect: true,
      points: c.pts.map((p) => [p[3], p[1]]) }]);
    ch.limits = [{ low: c.low, high: c.high, axis: c.unit }];
    S.cleanup.push(() => ch.destroy());
  });
}

// Präsentationsfolie (16:9, als PNG für PowerPoint & Co.)
function slideDialog(m, chartsFn) {
  GET(`/api/measurements/${m.id}`).then((full) => {
    const sum = full.summary || {}, v = VERDICT[sum.verdict] || VERDICT.green;
    const W = 1920, H = 1080, c = document.createElement("canvas"); c.width = W; c.height = H;
    const x = c.getContext("2d");
    const font = (w, s) => `${w} ${s}px Inter, "Segoe UI", system-ui, sans-serif`;
    x.fillStyle = "#fff"; x.fillRect(0, 0, W, H);
    x.fillStyle = "#111827"; x.font = font(700, 58); x.fillText(full.name, 90, 130);
    x.fillStyle = "#6b7280"; x.font = font(400, 30);
    const period = full.kind !== "continuous" ? `${sum.singles || 0} Einzelmessungen · ${dt(full.started, false)}` : `${dt(full.started, false)} – ${dt(full.ended || Date.now() / 1000, false)} · ${dur((full.ended || Date.now() / 1000) - full.started)}`;
    x.fillText(period, 90, 182);
    const colors = { green: ["#ecfdf5", "#16a34a"], yellow: ["#fffbeb", "#f59e0b"], red: ["#fef2f2", "#dc2626"] }[sum.verdict || "green"];
    x.fillStyle = colors[0]; roundRect(x, 90, 225, W - 180, 120, 24); x.fill();
    x.fillStyle = colors[1]; x.beginPath(); x.arc(160, 285, 30, 0, 7); x.fill();
    x.fillStyle = "#111827"; x.font = font(700, 44); x.fillText(full.kind === "msa" ? VERDICT_MSA[sum.verdict || "yellow"] : v[1], 220, 282);
    x.font = font(400, 28); x.fillStyle = "#374151";
    x.fillText(full.kind === "msa" ? ((sum.msa || {}).sentence || "") : full.kind === "single" ? `${sum.nok || 0} außerhalb der Grenzen` : `${sum.events || 0} Auffälligkeit(en) während der Messung`, 220, 325);
    const ser = (sum.series || [])[0], s0 = (full.series || [])[0];
    let kpis = [];
    if (full.kind !== "single" && ser && s0) {
      const st = ser.stats || {}, d = s0.decimals;
      kpis = [["Durchschnitt", `${num(st.mean, d)} ${s0.unit}`], ["Bereich", `${num(st.min, d)} … ${num(st.max, d)}`], ["Schwankung σ", `${num(st.std, d + 1)} ${s0.unit}`],
        st.in_tolerance_pct != null ? ["Im Sollbereich", pct(st.in_tolerance_pct)] : ["Auffälligkeiten", String(ser.events)]];
    } else if (full.kind === "msa") {
      const r = sum.msa || {}, c = (full.config || {}).msa || {};
      kpis = [["Cg", num(r.cg, 2)], ["Cgk", num(r.cgk, 2)], ["Messungen", `${r.n || 0}`], ["Toleranz", `${num(c.tolerance, c.decimals)} ${c.unit || ""}`]];
    } else {
      kpis = [["Einzelmessungen", String(sum.singles || 0)], ["Außerhalb Grenzen", String(sum.nok || 0)]];
    }
    const kw = (W - 180 - (kpis.length - 1) * 30) / kpis.length;
    kpis.forEach(([label, val], i) => {
      const kx = 90 + i * (kw + 30);
      x.fillStyle = "#f9fafb"; roundRect(x, kx, 385, kw, 150, 20); x.fill(); x.strokeStyle = "#e5e7eb"; x.lineWidth = 2; x.stroke();
      x.fillStyle = "#6b7280"; x.font = font(500, 26); x.fillText(label, kx + 28, 432);
      x.fillStyle = "#111827"; x.font = font(700, 46); x.fillText(val, kx + 28, 500);
    });
    const finish = () => {
      x.fillStyle = "#9ca3af"; x.font = font(400, 22);
      x.fillText(`${s0 ? `${s0.device_name} · ${s0.channel_name}` : ""}   ·   Sensor Cockpit · erstellt ${new Date().toLocaleDateString("de-DE")}`, 90, H - 50);
      const url = c.toDataURL("image/png");
      const { box } = modal(`<h2>Präsentationsfolie</h2><img class="slide-preview" src="${url}" alt="Folie">
        <p class="muted small">Als Bild speichern und in PowerPoint, Keynote oder Google Slides einfügen (16:9, Full HD).</p>
        <div class="modal-actions"><button class="btn" data-close>Schließen</button><button class="btn btn-primary" id="sl-dl"><i data-icon="download"></i>Als Bild speichern</button></div>`, { wide: true });
      $("#sl-dl", box).onclick = () => downloadData(url, `${full.name}_Folie.png`);
    };
    const charts = typeof chartsFn === "function" ? chartsFn() : [];
    if (charts && charts[0]) {
      // eigenes, größer gezeichnetes Diagramm für die Folie (gut lesbare Schrift)
      const holder = document.createElement("div");
      holder.style.cssText = "position:fixed;left:-10000px;top:0;width:870px;height:245px";
      holder.innerHTML = "<canvas style='width:100%;height:100%'></canvas>";
      document.body.appendChild(holder);
      const big = new Chart(holder.firstChild, { dpr: 2, zoomable: false });
      big.setSeries(charts[0].series.map((s) => ({ ...s })));
      big.limits = charts[0].limits; big.events = charts[0].events; big.resize();
      const png = big.toPNG(); big.destroy(); holder.remove();
      const img = new Image();
      img.onload = () => { const ih = H - 590 - 90, iw = Math.min(W - 180, ih * img.width / img.height); x.drawImage(img, 90 + (W - 180 - iw) / 2, 570, iw, ih); finish(); };
      img.src = png;
    } else finish();
  });
}


// ---------------------------------------------------------------------------
// Start
// ---------------------------------------------------------------------------
icons();
loadBrandAssets().then(() => header());
connect();
GET("/api/config").then((c) => S.config = c).catch(() => {});
GET("/api/devices").then((r) => { S.devices = r.devices; S.byId = Object.fromEntries(r.devices.map((d) => [d.id, d])); ensureSelection(); header(); route(); }).catch(() => route());
