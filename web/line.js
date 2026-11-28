// Sensor Cockpit – Linienprüfung: Teile auf dem Förderband, Regelkarte, Chargen, Meldungen, Handy-Kopplung.
// Wird vor app.js geladen; nutzt dessen Helfer ($, esc, num, GET/POST, modal, Chart …) erst beim Aufruf.
"use strict";

const RULE_LABEL = { lage_eg: "Eingriffsgrenze", lage_2v3: "2 von 3 über Warngrenze", lage_wg: "Warngrenze", lauf: "Lauf", trend: "Trend",
  streuung: "Streuung", ppk: "Prozessleistung", nio_quote: "NIO-Quote Charge", nio_folge: "NIO in Folge", prognose: "Prognose", signal: "Sensor", test: "Test" };
const ACK_CHIPS = ["Werkzeug getauscht", "Maschine nachjustiert", "Teile aussortiert und geprüft", "Sensor gereinigt", "Geprüft – kein Fehler"];

function lineLines(L, r) {
  const d = (r.decimals ?? 3) + 1;
  const out = [{ y: r.usl, color: "#111827", label: `OSG ${num(r.usl, d - 1)}` }, { y: r.lsl, color: "#111827", label: `USG ${num(r.lsl, d - 1)}` }];
  if (L) out.push({ y: L.ucl, color: "#c4161c", label: `OEG ${num(L.ucl, d)}` }, { y: L.uwl, color: "#e8730c", dash: true, label: `OWG ${num(L.uwl, d)}` },
    { y: L.center, color: "#16a34a", dash: true, label: `M ${num(L.center, d)}` }, { y: L.lwl, color: "#e8730c", dash: true, label: `UWG ${num(L.lwl, d)}` },
    { y: L.lcl, color: "#c4161c", label: `UEG ${num(L.lcl, d)}` });
  return out;
}
function sgColor(L) {
  return (v) => !L ? "#5f6368" : (v > L.ucl || v < L.lcl) ? "#c4161c" : (v > L.uwl || v < L.lwl) ? "#e8730c" : "#16a34a";
}
function lineChart(canvas, opts = {}) {
  return new Chart(canvas, { emptyText: opts.empty || "Stichproben erscheinen hier", padX: 0.5, zoomable: false, integerX: true, xFormat: (v) => `${Math.round(v)}`, axisUnits: false });
}
// Regelkarte: standardmäßig nur die Regelgrenzen, die Toleranz liegt meist weit außen und staucht sonst das Bild
function fillLineChart(ch, sgs, L, r, showTol) {
  ch.setSeries([{ id: "m", name: "Mittelwert x̄", unit: r.unit || "", axis: "x", decimals: (r.decimals ?? 3) + 1, color: "#5f6368", markers: true, connect: true, markerSize: 4,
    markerColor: sgColor(L), points: sgs.map((g) => [g[0], g[2]]) }]);
  ch.hlines = lineLines(L, r).filter((h) => showTol || !L || !/^[OU]SG/.test(h.label)).map((h) => ({ ...h, axis: "x" }));
  ch.draw();
}
function fillSChart(ch, sgs, L, r) {
  const d = (r.decimals ?? 3) + 1;
  ch.setSeries([{ id: "s", name: "Streuung s", unit: r.unit, axis: "s", decimals: d, color: "#5f6368", markers: true, connect: true, markerSize: 4,
    markerColor: (v) => L && v > L.s_ucl ? "#c4161c" : "#16a34a", points: sgs.filter((g) => g[3] != null).map((g) => [g[0], g[3]]) }]);
  ch.hlines = L ? [{ y: L.s_ucl, color: "#c4161c", label: `OEG ${num(L.s_ucl, d)}`, axis: "s" }, { y: L.s_center, color: "#16a34a", dash: true, label: `s̄ ${num(L.s_center, d)}`, axis: "s" }] : [];
  ch.draw();
}
function fillPartsChart(ch, parts, r) {
  ch.setSeries([{ id: "p", name: "Einzelteile", unit: r.unit, axis: "p", decimals: r.decimals ?? 3, color: "#9aa0a6", markers: true, connect: false, markerSize: 4,
    markerColor: (v, p) => p[3] === false ? "#c4161c" : "#1f5fae", points: parts.map((p) => [p[0], p[2], 0, p[3]]) }]);
  ch.hlines = [{ y: r.usl, color: "#111827", label: "OSG", axis: "p" }, { y: r.lsl, color: "#111827", label: "USG", axis: "p" }, { y: r.nominal, color: "#16a34a", dash: true, label: "Nennmaß", axis: "p" }];
  ch.draw();
}

function viewLine(view) {
  view.innerHTML = `<div class="page line-page" id="ln"></div>`;
  let charts = [], mode = null;
  const destroy = () => { charts.forEach((c) => c.destroy()); charts = []; };
  S.cleanup.push(destroy);
  const render = (l) => {
    const want = l && l.running ? "run" : "off";
    if (want !== mode) { mode = want; destroy(); want === "run" ? buildRun(l) : buildOff(l); }
    if (want === "run") update(l);
  };

  // -- Linie steht: Bauteiltyp wählen und starten -------------------------------------------
  const buildOff = (l) => {
    const recipes = (l && l.recipes) || [];
    const last = localStorage.getItem("mp-line-recipe");
    $("#ln").innerHTML = `<div class="card pad stack">
        <h2 style="margin:0">Linienprüfung</h2>
        <span class="muted">Der Sensor misst jedes Teil auf dem Förderband automatisch. Die Software bewertet IO/NIO, führt die Qualitätsregelkarte mit Warn- und Eingriffsgrenzen und meldet, sobald der Prozess wegläuft – bevor NIO-Teile entstehen.</span>
        <div class="row"><div class="field" style="min-width:240px"><label>Bauteiltyp</label><select id="ln-recipe">${recipes.map((r) => `<option value="${esc(r.id)}" ${r.id === last ? "selected" : ""}>${esc(r.name)}</option>`).join("")}</select></div>
          <div class="field"><label>Charge / Los (optional)</label><input type="text" id="ln-batch" placeholder="automatisch"></div>
          <div class="field" style="justify-content:flex-end"><button class="btn btn-primary btn-lg" id="ln-start" ${recipes.length ? "" : "disabled"}><i data-icon="play"></i>Linie starten</button></div></div>
        <div class="row"><button class="btn btn-sm" id="ln-new"><i data-icon="plus"></i>Neuer Bauteiltyp</button><button class="btn btn-sm" id="ln-edit" ${recipes.length ? "" : "disabled"}><i data-icon="edit"></i>Bauteiltyp bearbeiten</button>
          <button class="btn btn-sm btn-ghost" id="ln-pair"><i data-icon="phone"></i>Handy koppeln &amp; Push</button><a class="btn btn-sm btn-ghost" href="#/archiv?kind=line">Frühere Linienläufe</a></div></div>
      <details class="acc"><summary>So funktioniert die Überwachung</summary><div class="acc-body">
        <p><b>Teileerkennung:</b> Liegt der Messwert über der Auslöseschwelle, ist ein Teil unter dem Sensor. Gemessen wird der mittlere Bereich des Teils, die Kanten werden abgeschnitten.</p>
        <p><b>Regelkarte:</b> Je n Teile (üblich 5) bilden eine Stichprobe. Nach dem Vorlauf (20–25 Stichproben) berechnet die Software aus dem Prozess selbst die Warngrenzen (±2σ) und Eingriffsgrenzen (±3σ).</p>
        <p><b>Gelb – warnen:</b> Mittelwert außerhalb der Warngrenze, Lauf (7 in Folge auf einer Seite), Trend (7 in Folge steigend oder fallend), Ppk unter dem Mindestwert, auffällige NIO-Quote, Prognose.<br>
        <b>Rot – eingreifen:</b> außerhalb der Eingriffsgrenze, 2 von 3 außerhalb der Warngrenze, Streuung zu groß, Ppk unter 1,00, NIO-Quote der Charge statistisch klar zu hoch, mehrere NIO in Folge, Sensor liefert nichts.</p>
        <p>Die Ampel bleibt stehen, bis die Meldung mit einer kurzen Maßnahme quittiert ist. Alles landet im Chargenbericht.</p></div></details>`;
    icons($("#ln"));
    const rid = () => $("#ln-recipe").value;
    $("#ln-start").onclick = () => { localStorage.setItem("mp-line-recipe", rid()); guard(() => POST("/api/line/start", { recipe_id: rid(), batch: $("#ln-batch").value }), "Linie gestartet – Vorlauf läuft").then(loadFull); };
    $("#ln-new").onclick = () => recipeDialog(null);
    $("#ln-edit").onclick = () => GET("/api/line/recipes").then((x) => recipeDialog(x.recipes.find((r) => r.id === rid())));
    $("#ln-pair").onclick = pairDialog;
  };

  // -- Linie läuft --------------------------------------------------------------------------
  const buildRun = (l) => {
    const r = l.recipe;
    const demo = S.byId[r.device_id] && S.byId[r.device_id].demo;
    $("#ln").innerHTML = `
      <div class="card line-top"><div class="row between">
        <div class="row"><b style="font-size:16px">${esc(r.name)}</b><span class="pill" id="ln-batchpill"></span><span class="muted small" id="ln-since"></span></div>
        <div class="row"><button class="btn btn-sm" id="ln-newbatch">Neue Charge</button><button class="btn btn-sm btn-ghost" id="ln-pair"><i data-icon="phone"></i>Handy</button>
          <a class="btn btn-sm btn-ghost" href="/api/measurements/${l.id}/report" target="_blank"><i data-icon="doc"></i>Chargenbericht</a>
          <button class="btn btn-sm btn-danger" id="ln-stop"><i data-icon="stop"></i>Linie stoppen</button></div></div></div>
      <div id="ln-alarms"></div>
      <div class="line-kpis"><div class="lk" id="lk-status"></div><div class="lk" id="lk-ppk"></div><div class="lk" id="lk-quote"></div><div class="lk" id="lk-last"></div></div>
      <div class="notice hidden" id="ln-prog"><i data-icon="clock"></i><span></span></div>
      <div class="card"><div class="row between" style="padding:10px 14px 0"><b>Qualitätsregelkarte – Mittelwerte der Stichproben (n = ${r.subgroup_n})</b>
        <label class="small muted"><input type="checkbox" id="ln-tol"> Toleranz einblenden</label></div>
        <div class="chart-box" style="height:290px"><canvas id="ln-x"></canvas></div>
        <div class="legend-line small muted"><span><i class="lg" style="background:#16a34a"></i>im Regelbereich</span><span><i class="lg" style="background:#e8730c"></i>außerhalb Warngrenze</span><span><i class="lg" style="background:#c4161c"></i>außerhalb Eingriffsgrenze</span><span id="ln-limtxt"></span></div></div>
      <details class="acc" id="acc-s"><summary>Streuungskarte (s)</summary><div class="acc-body"><div class="chart-box" style="height:200px"><canvas id="ln-s"></canvas></div></div></details>
      <details class="acc" id="acc-p"><summary>Letzte Teile <span class="meta" id="ln-pmeta"></span></summary><div class="acc-body"><div class="chart-box" style="height:200px"><canvas id="ln-p"></canvas></div></div></details>
      <details class="acc" id="acc-b"><summary>Chargen <span class="meta" id="ln-bmeta"></span></summary><div class="acc-body" id="ln-batches"></div></details>
      <details class="acc" id="acc-h"><summary>Alle Meldungen <span class="meta" id="ln-hmeta"></span></summary><div class="acc-body" id="ln-hist"><span class="hint">Lädt …</span></div></details>
      <details class="acc"><summary>Regelgrenzen</summary><div class="acc-body"><span class="hint">Nach einer Maßnahme, die den Prozess bewusst verändert (z. B. neues Werkzeug), die Grenzen mit einem neuen Vorlauf neu berechnen.</span>
        <div><button class="btn btn-sm" id="ln-relimit">Grenzen neu berechnen (neuer Vorlauf)</button></div></div></details>
      ${demo ? `<details class="acc"><summary>Vorführung (Demo)</summary><div class="acc-body"><span class="hint">Typische Probleme in der Linie auslösen:</span><div class="row">
        <button class="btn btn-sm" data-ldemo="drift">Werkzeugverschleiß (Drift)</button><button class="btn btn-sm" data-ldemo="nio">1 NIO-Teil</button>
        <button class="btn btn-sm" data-ldemo="streuung">Mehr Streuung</button><button class="btn btn-sm" data-ldemo="stop">Band steht 20 s</button><button class="btn btn-sm btn-ghost" data-ldemo="reset">Normal</button></div></div></details>` : ""}`;
    icons($("#ln"));
    charts = [lineChart($("#ln-x")), lineChart($("#ln-s")), lineChart($("#ln-p"), { empty: "Noch keine Teile" })];
    $("#ln-tol").checked = localStorage.getItem("mp-line-tol") === "1";
    $("#ln-tol").onchange = () => { localStorage.setItem("mp-line-tol", $("#ln-tol").checked ? "1" : "0"); update(S.line); };
    $("#ln-stop").onclick = async () => { if (confirm("Linie stoppen? Die Prüfung wird im Archiv gespeichert.")) { await guard(() => POST("/api/line/stop"), "Linie gestoppt – im Archiv gespeichert"); loadFull(); } };
    $("#ln-newbatch").onclick = () => { const n = prompt("Name der neuen Charge (leer = automatisch):", ""); if (n !== null) guard(() => POST("/api/line/batch", { name: n }), "Neue Charge begonnen"); };
    $("#ln-relimit").onclick = () => { if (confirm("Grenzen verwerfen und mit einem neuen Vorlauf neu berechnen?")) guard(() => POST("/api/line/relimit"), "Neuer Vorlauf läuft"); };
    $("#ln-pair").onclick = pairDialog;
    $$("[data-ldemo]").forEach((b) => b.onclick = () => guard(() => POST(`/api/devices/${encodeURIComponent(r.device_id)}/demo`, { kind: b.dataset.ldemo }), "Ereignis ausgelöst"));
    ["acc-s", "acc-p"].forEach((id) => $(`#${id}`).addEventListener("toggle", () => update(S.line)));
    $("#acc-b").addEventListener("toggle", () => { if ($("#acc-b").open) loadFull(); });
    $("#acc-h").addEventListener("toggle", () => { if ($("#acc-h").open) histUpdate(S.line); });
  };

  const update = (l) => {
    if (!l || !l.running || !$("#lk-status")) return;
    const r = l.recipe, k = l.kpis, d = r.decimals ?? 3, u = r.unit;
    const vorlauf = l.phase === "vorlauf";
    const [color, text] = vorlauf && l.status === "ok" ? ["grey", "Vorlauf läuft"] : LINE_STATUS[l.status];
    const top = l.conditions[0];
    const waiting = l.status !== "ok" && l.active_status === "ok";
    $("#lk-status").className = `lk lk-${color}`;
    $("#lk-status").innerHTML = `<span>Prozess</span><b><span class="dot ${color}"></span>${text}</b><small>${vorlauf ? `Grenzen werden berechnet: ${l.vorlauf_done} von ${r.vorlauf} Stichproben` : top ? esc(top.message) : waiting ? "Wieder im Regelbereich – Meldung bitte quittieren" : "Alle Regeln erfüllt"}</small>`;
    const ppkC = k.ppk == null ? "" : k.ppk < 1 ? "bad" : k.ppk < 1.33 ? "warn" : "ok";
    $("#lk-ppk").innerHTML = `<span>Prozessleistung Ppk</span><b class="${ppkC}">${num(k.ppk, 2)}</b><small>letzte ${Math.min(k.parts, 125)} Teile · Ziel ≥ 1,33${k.cpk != null ? ` · Cpk ${num(k.cpk, 2)}` : ""}</small>`;
    const b = l.batch;
    const qc = l.conditions.find((c) => c.rule === "nio_quote");
    $("#lk-quote").innerHTML = `<span>NIO-Quote Charge ${esc(b.name)}</span><b class="${qc ? (qc.level === "act" ? "bad" : "warn") : ""}">${num(b.pct, 2)} %</b><small>${b.nio} NIO von ${b.parts} Teilen · erlaubt ${num(r.p0 * 100, 1)} %</small>`;
    $("#lk-last").innerHTML = `<span>Letztes Teil${k.parts ? ` (Nr. ${k.parts})` : ""}</span><b class="${k.last_ok === false ? "bad" : ""}">${num(k.last, d)} <small>${esc(u)}</small></b><small>${k.last_ok == null ? "noch kein Teil" : k.last_ok ? '<span class="pill ok">IO</span>' : '<span class="pill bad">NIO</span>'} · gesamt ${k.nio} NIO von ${k.parts}</small>`;
    $("#ln-batchpill").textContent = `Charge ${b.name} · ${b.parts} Teile`;
    $("#ln-since").textContent = k.since_last_part_s > 8 ? `Seit ${dur(k.since_last_part_s)} kein Teil – Band steht?` : `läuft seit ${dur(serverNow() - l.started)}`;
    // offene Meldungen: nur die wichtigste groß, der Rest als Zahl
    const open = l.open_alarms, a0 = open[0];
    $("#ln-alarms").innerHTML = a0 ? `<div class="line-alarm ${a0.level}"><i data-icon="warn"></i><div class="grow"><b>${a0.level === "act" ? "Eingreifen" : "Warnung"} · ${esc(RULE_LABEL[a0.rule] || a0.rule)}</b><span>${esc(a0.message)}</span>
      <small>${tm(a0.t)}${a0.count > 1 ? ` · ${a0.count}× aufgetreten` : ""}${a0.active ? "" : " · nicht mehr aktiv"}${open.length > 1 ? ` · <a href="#" id="ln-more">+ ${open.length - 1} weitere offene Meldung${open.length > 2 ? "en" : ""}</a>` : ""}</small></div>
      <div class="row" style="flex-wrap:nowrap"><button class="btn btn-sm" id="ln-ack1">Quittieren</button>${open.length > 1 ? `<button class="btn btn-sm" id="ln-ackall">Alle quittieren (${open.length})</button>` : ""}</div></div>` : "";
    icons($("#ln-alarms"));
    if (a0) {
      $("#ln-ack1").onclick = () => ackDialog(a0);
      if ($("#ln-ackall")) $("#ln-ackall").onclick = () => ackDialog(a0, open);
      if ($("#ln-more")) $("#ln-more").onclick = (ev) => { ev.preventDefault(); $("#acc-h").open = true; $("#acc-h").scrollIntoView({ behavior: "smooth" }); };
    }
    const pr = l.prognosis;
    $("#ln-prog").classList.toggle("hidden", !pr);
    if (pr) $("#ln-prog span").textContent = pr.text;
    const L = l.limits;
    $("#ln-limtxt").textContent = L ? `Grenzen ${L.source === "vorlauf" ? "aus Vorlauf" : "fest"} · σ = ${num(L.sigma, d + 1)} ${u}` : `Vorlauf ${l.vorlauf_done}/${r.vorlauf}`;
    const [cx, cs, cp] = charts;
    fillLineChart(cx, l.subgroups, L, r, $("#ln-tol").checked);
    if ($("#acc-s").open) fillSChart(cs, l.subgroups, L, r);
    if ($("#acc-p").open) fillPartsChart(cp, l.parts, r);
    $("#ln-pmeta").textContent = `${l.parts.filter((p) => !p[3]).length} NIO unter den letzten ${l.parts.length}`;
    if (l.batches) {
      $("#ln-bmeta").textContent = `${l.batches.length} abgeschlossen`;
      $("#ln-batches").innerHTML = batchTable(l.batches, r);
    }
  };
  const loadFull = () => GET("/api/line").then((x) => { S.line = x; render(x); }).catch(() => {});
  const histUpdate = (x) => {
    if (!x || !x.running || !$("#ln-hist")) return;
    GET(`/api/measurements/${x.id}`).then((m) => {
      $("#ln-hmeta").textContent = `${m.line.alarms.filter((a) => a.rule !== "test").length}`;
      $("#ln-hist").innerHTML = alarmTable(m.line.alarms); bindAcks($("#ln-hist"), m.line.alarms);
    }).catch(() => {});
  };
  S.lineSubs.add((x) => render({ ...x, batches: (S.line && S.line.batches) || x.batches }));
  every(5000, () => { if (S.line && S.line.running && $("#acc-h") && $("#acc-h").open) histUpdate(S.line); if ($("#acc-b") && $("#acc-b").open) GET("/api/line").then((x) => { if (S.line) S.line.batches = x.batches; update({ ...S.line, batches: x.batches }); }).catch(() => {}); });
  loadFull();
}

function batchTable(batches, r) {
  if (!batches.length) return '<span class="hint">Noch keine Charge abgeschlossen.</span>';
  const vd = { green: "ok", yellow: "warn", red: "bad" }, vt = { green: "in Ordnung", yellow: "beobachten", red: "Eingriff nötig" };
  return `<table class="table"><thead><tr><th>Charge</th><th>Zeitraum</th><th class="r">Teile</th><th class="r">NIO</th><th class="r">NIO-Quote</th><th class="r">Mittelwert</th><th class="r">Ppk</th><th>Bewertung</th></tr></thead><tbody>${
    batches.slice().reverse().map((b) => `<tr><td><b>${esc(b.name)}</b></td><td class="small">${dt(b.t_start, false)} – ${tm(b.t_end)}</td><td class="r">${b.parts}</td><td class="r">${b.nio}</td>
      <td class="r">${num(b.parts ? 100 * b.nio / b.parts : null, 2)} %</td><td class="r mono">${num(b.mean, (r.decimals ?? 3) + 1)}</td><td class="r">${num(b.ppk, 2)}</td><td><span class="pill ${vd[b.verdict]}">${vt[b.verdict]}</span></td></tr>`).join("")}</tbody></table>`;
}
function alarmTable(alarms) {
  const list = alarms.filter((a) => a.rule !== "test");
  if (!list.length) return '<span class="hint">Keine Meldungen.</span>';
  return `<table class="table"><thead><tr><th>Zeit</th><th>Stufe</th><th>Regel</th><th>Meldung</th><th>Quittiert</th></tr></thead><tbody>${list.map((a) => `<tr>
    <td class="mono small">${tm(a.t)}</td><td><span class="pill ${a.level === "act" ? "bad" : "warn"}">${a.level === "act" ? "Eingreifen" : "Warnung"}</span></td><td>${esc(RULE_LABEL[a.rule] || a.rule)}</td><td class="small">${esc(a.message)}</td>
    <td class="small">${a.ack_t ? `${tm(a.ack_t)} ${esc(a.ack_by || "")}: ${esc(a.ack_note || "")}` : `<button class="btn btn-sm" data-ack2="${a.id}">Quittieren</button>`}</td></tr>`).join("")}</tbody></table>`;
}
function bindAcks(root, alarms) { $$("[data-ack2]", root).forEach((b) => b.onclick = () => ackDialog(alarms.find((a) => a.id === +b.dataset.ack2))); }

function ackDialog(a, all) {
  if (!a) return;
  const list = all && all.length > 1 ? all : [a];
  const { box, close } = modal(`<h2>${list.length > 1 ? `${list.length} Meldungen quittieren` : "Meldung quittieren"}</h2>
    ${list.slice(0, 4).map((x) => `<div class="line-alarm ${x.level}" style="margin:0 0 8px"><i data-icon="warn"></i><div class="grow"><b>${x.level === "act" ? "Eingreifen" : "Warnung"} · ${esc(RULE_LABEL[x.rule] || x.rule)}</b><span>${esc(x.message)}</span><small>${dt(x.t)}</small></div></div>`).join("")}
    ${list.length > 4 ? `<div class="hint" style="margin-bottom:8px">… und ${list.length - 4} weitere</div>` : ""}
    <div class="field"><label>Was wurde getan?</label><div class="chips" id="ak-chips">${ACK_CHIPS.map((c) => `<button class="chip" data-c="${esc(c)}">${esc(c)}</button>`).join("")}</div>
      <textarea id="ak-note" rows="2" placeholder="z. B. Werkzeug an Station 3 getauscht"></textarea></div>
    <div class="field"><label>Name / Kürzel</label><input type="text" id="ak-by" value="${esc(localStorage.getItem("mp-ack-by") || "")}"></div>
    <div class="modal-actions"><button class="btn" data-close>Abbrechen</button><button class="btn btn-primary" id="ak-ok"><i data-icon="check"></i>Quittieren</button></div>`);
  $$("#ak-chips .chip", box).forEach((c) => c.onclick = () => { $("#ak-note", box).value = c.dataset.c; });
  $("#ak-ok", box).onclick = async () => {
    localStorage.setItem("mp-ack-by", $("#ak-by", box).value);
    let r = null;
    for (const x of list) { r = await guard(() => POST(`/api/line/alarms/${x.id}/ack`, { note: $("#ak-note", box).value, by: $("#ak-by", box).value })); if (!r) break; }
    if (r) toast(list.length > 1 ? `${list.length} Meldungen quittiert` : "Quittiert", "ok");
    if (r) { close(); GET("/api/line").then((x) => { S.line = x; S.lineSubs.forEach((f) => f(x)); }); }
  };
  setTimeout(() => $("#ak-note", box).focus(), 50);
}

async function pairDialog() {
  const p = await guard(() => GET("/api/line/pair"));
  if (!p) return;
  const cfg = await GET("/api/config");
  S.config = cfg;
  const line = cfg.line || {};
  const { box, close } = modal(`<h2>Handy koppeln &amp; Push-Meldungen</h2>
    <div class="two"><div class="stack">
      <b>1. Handy-Ansicht im WLAN der Linie</b>
      ${p.lan ? `<span class="muted small">Mit der Kamera-App scannen. Die Seite zeigt den Zustand der Linie und schlägt bei einer Meldung mit gelbem oder rotem Vollbild, Ton und Vibration an. Das Handy muss im selben Netz sein wie dieser PC.</span>
        <div class="qr">${p.qr_svg}</div><code class="small" style="word-break:break-all">${esc(p.url)}</code>
        <div class="row"><button class="btn btn-sm btn-ghost" id="pd-renew">Schlüssel erneuern (alte Handys abmelden)</button><button class="btn btn-sm btn-ghost" id="pd-lanoff">Netzzugang aus</button></div>`
      : `<div class="notice"><i data-icon="info"></i><span>Der Netzzugang ist aus: Das Cockpit ist nur an diesem PC erreichbar. Zum Koppeln einschalten. Windows fragt dann einmalig, ob Python im Netzwerk kommunizieren darf – <b>Private Netzwerke</b> erlauben.</span></div>
        <div><button class="btn btn-primary" id="pd-lan">Netzzugang einschalten</button></div>`}
      <span class="hint">Geschützt: Aus dem Netz geht nichts ohne den Schlüssel im QR-Code. Die Verbindung im WLAN ist aber unverschlüsselt (HTTP) – nur in vertrauenswürdigen Netzen verwenden.</span>
    </div><div class="stack">
      <b>2. Push aufs Handy, auch wenn es gesperrt ist</b>
      <span class="muted small">Über die kostenlose App <b>ntfy</b> (iPhone und Android): App installieren → <i>Subscribe to topic</i> → dasselbe Thema wie hier eintragen. Rot kommt mit höchster Priorität.</span>
      <div class="field"><label>ntfy-Adresse (Server und Thema)</label><div class="row" style="flex-wrap:nowrap"><input type="text" id="pd-ntfy" value="${esc(line.ntfy_url || "")}" placeholder="https://ntfy.sh/linie-3-…" style="flex:1"><button class="btn btn-sm" id="pd-gen">Zufällig</button></div>
        <span class="hint">Auf ntfy.sh kann jeder mitlesen, der den Themennamen kennt – deshalb einen zufälligen Namen nehmen. Gesendet werden nur kurze Meldungstexte. Ein eigener ntfy-Server geht auch.</span></div>
      <div class="field"><label>Zugangstoken (nur bei geschütztem ntfy-Server)</label><input type="password" id="pd-tok" autocomplete="off" placeholder="${line.ntfy_token_set ? "hinterlegt – leer lassen zum Behalten" : "optional"}"></div>
      <div class="field"><label>Push senden ab</label><div class="seg" id="pd-lvl"><button data-l="warn" class="${(line.push_level || "warn") === "warn" ? "on" : ""}">Gelb (Warnung)</button><button data-l="act" class="${line.push_level === "act" ? "on" : ""}">nur Rot (Eingreifen)</button></div></div>
      <div class="row"><button class="btn btn-primary" id="pd-save">Speichern</button><button class="btn btn-sm" id="pd-t1">Test Warnung</button><button class="btn btn-sm" id="pd-t2">Test Eingreifen</button></div>
      <span class="small muted" id="pd-res"></span>
    </div></div>
    <div class="modal-actions"><button class="btn" data-close>Schließen</button></div>`, { wide: true });
  let lvl = line.push_level || "warn";
  $$("#pd-lvl button", box).forEach((b) => b.onclick = () => { lvl = b.dataset.l; $$("#pd-lvl button", box).forEach((x) => x.classList.toggle("on", x === b)); });
  $("#pd-gen", box).onclick = () => { const a = new Uint8Array(10); crypto.getRandomValues(a); $("#pd-ntfy", box).value = "https://ntfy.sh/sensor-cockpit-" + [...a].map((x) => (x % 36).toString(36)).join(""); };
  const save = async () => { const r = await guard(() => PATCH("/api/config", { line: { ntfy_url: $("#pd-ntfy", box).value.trim(), push_level: lvl, ntfy_token: $("#pd-tok", box).value.trim() } }), "Gespeichert"); if (r) S.config = r; return r; };
  $("#pd-save", box).onclick = save;
  const test = async (level) => { if (!(await save())) return; $("#pd-res", box).textContent = "Sende …"; const r = await guard(() => POST("/api/line/test", { level })); if (r) $("#pd-res", box).textContent = `Ergebnis: ${r.push}`; };
  $("#pd-t1", box).onclick = () => test("warn"); $("#pd-t2", box).onclick = () => test("act");
  const relan = async (on) => { await guard(() => POST("/api/line/lan", { enabled: on }), on ? "Netzzugang wird eingeschaltet …" : "Netzzugang aus"); close(); if (on) setTimeout(pairDialog, 1800); };
  if ($("#pd-lan", box)) $("#pd-lan", box).onclick = () => relan(true);
  if ($("#pd-lanoff", box)) $("#pd-lanoff", box).onclick = () => relan(false);
  if ($("#pd-renew", box)) $("#pd-renew", box).onclick = async () => { if (confirm("Neuen Schlüssel erzeugen? Bereits gekoppelte Handys müssen neu scannen.")) { await guard(() => POST("/api/line/token/renew"), "Neuer Schlüssel"); close(); pairDialog(); } };
}

async function recipeDialog(rc) {
  const devs = S.devices;
  if (!devs.length) return toast("Erst einen Sensor anschließen", "warn");
  const e = rc ? { ...rc } : { name: "", device_id: devs[0].id, channel_id: majorOf(devs[0]).id, measure: "value", belt_distance: "", unit: majorOf(devs[0]).unit, decimals: 3,
    nominal: "", lsl: "", usl: "", trigger_level: "", trigger_above: true, feature: "mean", subgroup_n: 5, vorlauf: 25, limits_mode: "vorlauf",
    fixed_center: "", fixed_sigma: "", batch_mode: "count", batch_size: 500, batch_minutes: 60, p0: 0.005, nio_in_row: 3, notify_each_nio: false, ppk_min: 1.33, prognosis_min: 10 };
  const v = (x) => x == null ? "" : x;
  const { box, close } = modal(`<h2>${rc ? "Bauteiltyp bearbeiten" : "Neuer Bauteiltyp"}</h2>
    <div class="two"><div class="stack">
      <b>Bauteil</b>
      <div class="field"><label>Name</label><input type="text" id="rc-name" value="${esc(e.name)}" placeholder="z. B. Bolzen 12 mm"></div>
      <div class="inline-inputs"><div class="field"><label>Nennmaß</label><input type="number" step="any" id="rc-nom" value="${v(e.nominal)}"></div>
        <div class="field"><label>USG (untere Grenze)</label><input type="number" step="any" id="rc-lsl" value="${v(e.lsl)}"></div><div class="field"><label>OSG (obere Grenze)</label><input type="number" step="any" id="rc-usl" value="${v(e.usl)}"></div></div>
      <div class="inline-inputs"><div class="field"><label>Einheit</label><input type="text" id="rc-unit" value="${esc(e.unit)}"></div><div class="field"><label>Nachkommastellen</label><input type="number" id="rc-dec" min="0" max="6" value="${e.decimals}"></div></div>
      <b>Teileerkennung</b>
      <div class="field"><label>Sensor und Messwert</label><select id="rc-src">${devs.flatMap((x) => x.channels.map((c) => `<option value="${esc(x.id)}|${esc(c.id)}" ${x.id === e.device_id && c.id === e.channel_id ? "selected" : ""}>${esc(x.name)} – ${esc(c.name)} [${esc(c.unit)}]</option>`)).join("")}</select></div>
      <div class="field"><label>Gemessen wird</label><div class="seg" id="rc-meas"><button data-m="height" class="${e.measure === "height" ? "on" : ""}">Höhe über dem Band</button><button data-m="value" class="${e.measure !== "height" ? "on" : ""}">Messwert direkt</button></div>
        <span class="hint">Laser von oben: Höhe = Abstand Sensor–Band − gemessener Abstand.</span></div>
      <div class="field" id="rc-beltf"><label>Abstand Sensor–Band</label><div class="row" style="flex-wrap:nowrap"><input type="number" step="any" id="rc-belt" value="${v(e.belt_distance)}" style="flex:1"><button class="btn btn-sm" id="rc-beltnow">Jetzt messen (Band leer)</button></div></div>
      <div class="inline-inputs"><div class="field"><label>Auslöseschwelle</label><input type="number" step="any" id="rc-trig" value="${v(e.trigger_level)}"><span class="hint">Teil erkannt, wenn der Wert darüber liegt – etwa halbe Teilehöhe.</span></div>
        <div class="field"><label>Messwert je Teil</label><select id="rc-feat"><option value="mean" ${e.feature === "mean" ? "selected" : ""}>Mittelwert</option><option value="max" ${e.feature === "max" ? "selected" : ""}>Maximum</option><option value="min" ${e.feature === "min" ? "selected" : ""}>Minimum</option></select></div></div>
      <label class="small"><input type="checkbox" id="rc-below" ${e.trigger_above ? "" : "checked"}> Teil erkannt, wenn der Wert <b>unter</b> der Schwelle liegt</label>
    </div><div class="stack">
      <b>Statistik</b>
      <div class="inline-inputs"><div class="field"><label>Stichprobe n</label><input type="number" id="rc-n" min="2" max="10" value="${e.subgroup_n}"><span class="hint">üblich 5</span></div>
        <div class="field"><label>Vorlauf (Stichproben)</label><input type="number" id="rc-vl" min="5" max="100" value="${e.vorlauf}"><span class="hint">üblich 20–25</span></div></div>
      <div class="field"><label>Regelgrenzen</label><div class="seg" id="rc-lm"><button data-v="vorlauf" class="${e.limits_mode !== "fixed" ? "on" : ""}">aus Vorlauf berechnen</button><button data-v="fixed" class="${e.limits_mode === "fixed" ? "on" : ""}">fest vorgeben</button></div></div>
      <div class="inline-inputs" id="rc-fixed"><div class="field"><label>Mittellinie (leer = Nennmaß)</label><input type="number" step="any" id="rc-fc" value="${v(e.fixed_center)}"></div><div class="field"><label>Prozessstreuung σ</label><input type="number" step="any" id="rc-fs" value="${v(e.fixed_sigma)}"></div></div>
      <div class="inline-inputs"><div class="field"><label>Ppk-Mindestwert</label><input type="number" step="0.01" id="rc-ppk" value="${e.ppk_min}"><span class="hint">1,33 üblich, 1,67 streng</span></div>
        <div class="field"><label>Prognose warnt ab (min)</label><input type="number" id="rc-prog" value="${v(e.prognosis_min)}"><span class="hint">Toleranzgrenze bald erreicht</span></div></div>
      <b>Charge und Meldungen</b>
      <div class="field"><label>Neue Charge</label><div class="seg" id="rc-bm"><button data-v="count" class="${e.batch_mode === "count" ? "on" : ""}">nach Anzahl</button><button data-v="time" class="${e.batch_mode === "time" ? "on" : ""}">nach Zeit</button><button data-v="manual" class="${e.batch_mode === "manual" ? "on" : ""}">von Hand</button></div></div>
      <div class="inline-inputs"><div class="field" id="rc-bsf"><label>Teile je Charge</label><input type="number" id="rc-bs" value="${e.batch_size}"></div><div class="field" id="rc-bmf"><label>Minuten je Charge</label><input type="number" id="rc-bmin" value="${e.batch_minutes}"></div></div>
      <div class="inline-inputs"><div class="field"><label>Erlaubte NIO-Quote [%]</label><input type="number" step="any" id="rc-p0" value="${+(e.p0 * 100).toFixed(3)}"><span class="hint">Meldung erst, wenn die Charge statistisch klar darüber liegt</span></div>
        <div class="field"><label>NIO in Folge → rot</label><input type="number" id="rc-row" min="1" value="${e.nio_in_row}"></div></div>
      <label class="small"><input type="checkbox" id="rc-each" ${e.notify_each_nio ? "checked" : ""}> Zusätzlich jedes einzelne NIO-Teil melden (gelb)</label>
    </div></div>
    <div class="modal-actions">${rc && rc.id !== "demo-bolzen" ? '<button class="btn btn-danger" id="rc-del" style="margin-right:auto">Löschen</button>' : ""}<button class="btn" data-close>Abbrechen</button><button class="btn btn-primary" id="rc-save">Speichern</button></div>`, { wide: true });
  const seg = (id, key) => $$(`#${id} button`, box).forEach((b) => b.onclick = () => { $$(`#${id} button`, box).forEach((x) => x.classList.toggle("on", x === b)); e[key] = b.dataset.v || b.dataset.m; sync(); });
  const sync = () => { $("#rc-beltf", box).classList.toggle("hidden", e.measure !== "height"); $("#rc-fixed", box).classList.toggle("hidden", e.limits_mode !== "fixed");
    $("#rc-bsf", box).classList.toggle("hidden", e.batch_mode !== "count"); $("#rc-bmf", box).classList.toggle("hidden", e.batch_mode !== "time"); };
  seg("rc-meas", "measure"); seg("rc-lm", "limits_mode"); seg("rc-bm", "batch_mode"); sync();
  $("#rc-beltnow", box).onclick = () => { const [did, ch] = $("#rc-src", box).value.split("|"); const dd = S.byId[did]; const x = dd && lastLive(dd, ch); if (x == null) return toast("Gerade kein gültiger Messwert", "warn"); $("#rc-belt", box).value = (+x).toFixed(3); };
  $("#rc-nom", box).onchange = () => { if ($("#rc-trig", box).value === "" && $("#rc-nom", box).value) $("#rc-trig", box).value = +$("#rc-nom", box).value / 2; };
  if ($("#rc-del", box)) $("#rc-del", box).onclick = async () => { if (confirm(`Bauteiltyp „${rc.name}“ löschen?`) && await guard(() => DEL(`/api/line/recipes/${encodeURIComponent(rc.id)}`), "Gelöscht")) { close(); route(); } };
  $("#rc-save", box).onclick = async () => {
    const [did, ch] = $("#rc-src", box).value.split("|");
    const body = { ...e, id: rc ? rc.id : "", name: $("#rc-name", box).value, device_id: did, channel_id: ch, unit: $("#rc-unit", box).value, decimals: $("#rc-dec", box).value,
      nominal: $("#rc-nom", box).value, lsl: $("#rc-lsl", box).value, usl: $("#rc-usl", box).value, belt_distance: $("#rc-belt", box).value, trigger_level: $("#rc-trig", box).value,
      trigger_above: !$("#rc-below", box).checked, feature: $("#rc-feat", box).value, subgroup_n: $("#rc-n", box).value, vorlauf: $("#rc-vl", box).value,
      fixed_center: $("#rc-fc", box).value, fixed_sigma: $("#rc-fs", box).value, ppk_min: $("#rc-ppk", box).value, prognosis_min: $("#rc-prog", box).value,
      batch_size: $("#rc-bs", box).value, batch_minutes: $("#rc-bmin", box).value, p0: (parseFloat(String($("#rc-p0", box).value).replace(",", ".")) || 0) / 100,
      nio_in_row: $("#rc-row", box).value, notify_each_nio: $("#rc-each", box).checked };
    for (const k of ["nominal", "lsl", "usl", "trigger_level"]) if (body[k] === "") return toast("Bitte Nennmaß, Grenzen und Auslöseschwelle eintragen", "warn");
    const r = await guard(() => POST("/api/line/recipes", body), "Bauteiltyp gespeichert");
    if (r) { close(); localStorage.setItem("mp-line-recipe", r.id); route(); }
  };
}

// Archiv: (auch beendete) Linienprüfung
function renderLineDetail(body, m) {
  const r = (m.config || {}).recipe || {}, L = (m.config || {}).limits || null, ln = m.line, sum = m.summary || {};
  body.innerHTML = `<div class="card"><div class="card-pad stack">
      <div class="kpis"><div class="kpi"><span>Teile</span><b>${sum.parts ?? 0}</b></div><div class="kpi"><span>NIO</span><b>${sum.nio ?? 0} (${num(sum.nio_pct, 2)} %)</b></div>
        <div class="kpi"><span>Ppk</span><b>${num(sum.ppk, 2)}</b></div><div class="kpi"><span>Cpk</span><b>${num(sum.cpk, 2)}</b></div>
        <div class="kpi"><span>Eingriffe</span><b>${sum.alarms_act ?? 0}</b></div><div class="kpi"><span>Warnungen</span><b>${sum.alarms_warn ?? 0}</b></div></div>
      <span class="hint">${esc(r.name || "")} · Toleranz ${num(r.lsl, r.decimals)} … ${num(r.usl, r.decimals)} ${esc(r.unit || "")} · Stichprobe n = ${r.subgroup_n}${L ? ` · Grenzen ${L.source === "vorlauf" ? "aus Vorlauf" : "fest"}` : " · Vorlauf nicht abgeschlossen"}</span></div>
    <div class="chart-box" style="height:300px"><canvas id="dl-x"></canvas></div></div>
    <details class="acc" open><summary>Chargen <span class="meta">${ln.batches.length}</span></summary><div class="acc-body">${batchTable(ln.batches, r)}</div></details>
    <details class="acc" ${sum.alarms_open ? "open" : ""}><summary>Meldungen <span class="meta">${ln.alarms.filter((a) => a.rule !== "test").length}${sum.alarms_open ? ` · ${sum.alarms_open} offen` : ""}</span></summary><div class="acc-body" id="dl-al">${alarmTable(ln.alarms)}</div></details>`;
  bindAcks($("#dl-al"), ln.alarms);
  const ch = lineChart($("#dl-x"));
  fillLineChart(ch, ln.subgroups, L, r, false);
  S.cleanup.push(() => ch.destroy());
}
