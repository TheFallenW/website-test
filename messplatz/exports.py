"""Exporte: CSV (wie sensorTOOL, einstellbar), Excel (.xlsx), JSON und Management-Bericht.

Excel wird ohne Zusatzpaket erzeugt (eine .xlsx ist eine ZIP-Datei mit XML).
Der Bericht ist eine HTML-Seite, die im Browser über "Drucken -> Als PDF speichern"
zu einem sauberen PDF wird; Diagramme sind SVG und bleiben gestochen scharf.
"""

from __future__ import annotations

import html
import io
import json
import math
import time
import zipfile
from datetime import datetime
from typing import Any, Optional
from xml.sax.saxutils import escape

from . import API_VERSION, __version__
from .stats import decimate_minmax, summarize, verdict
from .storage import Storage

KIND_LABEL = {"continuous": "Dauermessung", "single": "Einzelmessreihe", "msa": "Fähigkeitsstudie (Messmittel)",
              "line": "Linienprüfung"}
RULE_LABEL = {"limit": "Grenzwert", "spike": "Großer Ausschlag", "deviation": "Abweichung vom Startwert",
              "signal": "Signalverlust"}
VERDICT_LABEL = {"green": "In Ordnung", "yellow": "Beobachten", "red": "Handlungsbedarf"}


def ts(t: Optional[float], fmt: str = "%d.%m.%Y %H:%M:%S") -> str:
    return datetime.fromtimestamp(t).strftime(fmt) if t else ""


def num(v: Optional[float], decimals: int = 3, decimal: str = ",") -> str:
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return ""
    return f"{v:.{decimals}f}".replace(".", decimal)


def duration_text(seconds: Optional[float]) -> str:
    if not seconds:
        return "–"
    seconds = int(seconds)
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    if h:
        return f"{h} h {m} min"
    if m:
        return f"{m} min {s} s"
    return f"{s} s"


# ---------------------------------------------------------------------------
# Tabellen aus einer Messung
# ---------------------------------------------------------------------------

def table(storage: Storage, mid: str) -> tuple[list[str], list[list[Any]]]:
    """Breite Tabelle: Zeit | je Kanal Mittelwert (+ Min/Max) bzw. Einzelmessungen."""
    m = storage.measurement(mid)
    if m is None:
        raise KeyError(mid)
    if m["kind"] == "line":
        rcp = (m.get("config") or {}).get("recipe") or {}
        names = {b["idx"]: b["name"] for b in storage.line_batches(mid)}
        header = ["Nr.", "Zeit", "Charge", f"{m['series'][0]['channel_name'] if m['series'] else 'Messwert'} [{rcp.get('unit', '')}]",
                  "i.O.", "Dauer unter Sensor [s]"]
        rows = [[p["nr"], p["t"], names.get(p["batch"], str(p["batch"])), p["value"], "ja" if p["ok"] else "nein",
                 p["duration"]] for p in storage.line_parts(mid)]
        return header, rows
    if m["kind"] in ("single", "msa"):
        singles = storage.singles(mid)
        keys: list[tuple[str, str]] = []
        for s in singles:
            dev = s["values"].get("device_name", "")
            for cid, c in s["values"].get("channels", {}).items():
                key = (dev, cid)
                if key not in keys:
                    keys.append(key)
        header = ["Nr.", "Zeit", "Bezeichnung", "Sensor"]
        for dev, cid in keys:
            unit = next((s["values"]["channels"][cid]["unit"] for s in singles
                         if cid in s["values"].get("channels", {})), "")
            name = next((s["values"]["channels"][cid]["name"] for s in singles
                         if cid in s["values"].get("channels", {})), cid)
            header += [f"{name} [{unit}]", f"{name} Streuung [{unit}]", f"{name} i.O."]
        header.append("Notiz")
        rows = []
        for n, s in enumerate(singles, 1):
            row: list[Any] = [n, s["t"], s["label"], s["values"].get("device_name", "")]
            for dev, cid in keys:
                c = s["values"].get("channels", {}).get(cid) if s["values"].get("device_name", "") == dev else None
                row += [c.get("mean") if c else None, c.get("std") if c else None,
                        ("ja" if c.get("ok") else "nein") if c and c.get("ok") is not None else ""]
            row.append(s.get("note", ""))
            rows.append(row)
        return header, rows
    series = m["series"]
    header = ["Zeit"]
    for s in series:
        label = f"{s['device_name']} {s['channel_name']} [{s['unit']}]"
        header += [label, f"{label} min", f"{label} max"]
    by_time: dict[float, list[Any]] = {}
    interval = 1.0 / float((m.get("config") or {}).get("store_rate_hz") or 10)
    for s in series:
        for t, v, vmin, vmax in storage.samples(mid, s["idx"]):
            key = round(round(t / interval) * interval, 3)     # Sensoren auf gemeinsame Zeitpunkte legen
            row = by_time.setdefault(key, [None] * (3 * len(series)))
            row[3 * s["idx"]: 3 * s["idx"] + 3] = [v, vmin, vmax]
    rows = [[t, *vals] for t, vals in sorted(by_time.items())]
    return header, rows


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------

def to_csv(storage: Storage, mid: str, separator: str = ";", decimal: str = ",") -> bytes:
    header, rows = table(storage, mid)
    m = storage.measurement(mid) or {}
    series = m.get("series", [])
    decimals = [None] + sum(([s["decimals"]] * 3 for s in series), [])
    out = io.StringIO()
    out.write(f"# {KIND_LABEL.get(m.get('kind'), '')}: {m.get('name')}\n")
    out.write(f"# Start: {ts(m.get('started'))}; Ende: {ts(m.get('ended'))}; Messplatz {__version__}\n")
    out.write(separator.join(_csv_cell(h, separator) for h in header) + "\n")
    for row in rows:
        cells = []
        for i, v in enumerate(row):
            if header[i] == "Zeit":
                cells.append(datetime.fromtimestamp(v).strftime("%d.%m.%Y %H:%M:%S.%f")[:-3])
            elif isinstance(v, float):
                d = decimals[i] if m.get("kind") == "continuous" and i < len(decimals) and decimals[i] else 4
                cells.append(num(v, d + 1, decimal))
            elif v is None:
                cells.append("")
            else:
                cells.append(_csv_cell(str(v), separator))
        out.write(separator.join(cells) + "\n")
    return ("﻿" + out.getvalue()).encode("utf-8")      # BOM: Excel erkennt Umlaute


def _csv_cell(text: str, sep: str) -> str:
    if sep in text or '"' in text or "\n" in text:
        return '"' + text.replace('"', '""') + '"'
    return text


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------

def _col(n: int) -> str:
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _sheet(rows: list[list[Any]], widths: Optional[list[int]] = None, header_rows: int = 1) -> str:
    parts = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetViews><sheetView workbookViewId="0"><pane ySplit="%d" topLeftCell="A%d" activePane="bottomLeft" '
             'state="frozen"/></sheetView></sheetViews>' % (header_rows, header_rows + 1)]
    if widths:
        parts.append("<cols>" + "".join(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>'
                                        for i, w in enumerate(widths)) + "</cols>")
    parts.append("<sheetData>")
    for r, row in enumerate(rows, 1):
        parts.append(f'<row r="{r}">')
        for c, v in enumerate(row):
            ref = f"{_col(c)}{r}"
            style = ' s="1"' if r <= header_rows else ""
            if v is None or v == "":
                continue
            if isinstance(v, datetime):
                serial = (v - datetime(1899, 12, 30)).total_seconds() / 86400
                parts.append(f'<c r="{ref}" s="2"><v>{serial:.10f}</v></c>')
            elif isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
                parts.append(f'<c r="{ref}"{style}><v>{v!r}</v></c>')
            else:
                parts.append(f'<c r="{ref}" t="inlineStr"{style}><is><t xml:space="preserve">'
                             f'{escape(str(v))}</t></is></c>')
        parts.append("</row>")
    parts.append("</sheetData></worksheet>")
    return "".join(parts)


def to_xlsx(storage: Storage, mid: str, summary: dict[str, Any]) -> bytes:
    m = storage.measurement(mid)
    if m is None:
        raise KeyError(mid)
    header, rows = table(storage, mid)
    data_rows: list[list[Any]] = [header]
    for row in rows:
        row = list(row)
        tcol = 0 if m["kind"] == "continuous" else 1
        row[tcol] = datetime.fromtimestamp(row[tcol])
        data_rows.append(row)
    overview: list[list[Any]] = [["Messung", m["name"]], ["Art", KIND_LABEL.get(m["kind"], m["kind"])],
                                 ["Start", ts(m["started"])], ["Ende", ts(m["ended"])],
                                 ["Dauer", duration_text((m["ended"] or time.time()) - m["started"])],
                                 ["Bewertung", VERDICT_LABEL.get(summary.get("verdict"), "")],
                                 ["Auffälligkeiten", summary.get("events", 0)], ["Notiz", m.get("note", "")], [],
                                 ["Sensor", "Messwert", "Einheit", "Mittelwert", "Minimum", "Maximum", "Spanne",
                                  "Streuung (σ)", "Untergrenze", "Obergrenze", "Im Sollbereich %", "Cpk"]]
    for s in m["series"]:
        st = next((x["stats"] for x in summary.get("series", []) if x["idx"] == s["idx"]), {})
        overview.append([s["device_name"], s["channel_name"], s["unit"], st.get("mean"), st.get("min"),
                         st.get("max"), st.get("p2p"), st.get("std"), s["low"], s["high"],
                         st.get("in_tolerance_pct"), st.get("cpk")])
    events = [["Beginn", "Ende", "Dauer [s]", "Art", "Beschreibung"]]
    for e in storage.events(mid):
        events.append([datetime.fromtimestamp(e["t_start"]),
                       datetime.fromtimestamp(e["t_end"]) if e["t_end"] else None,
                       round(e["t_end"] - e["t_start"], 2) if e["t_end"] else None,
                       RULE_LABEL.get(e["rule"], e["rule"]), e["message"]])
    sheets = [("Übersicht", _sheet(overview, [24, 30, 10, 14, 14, 14, 12, 14, 12, 12, 16, 10], header_rows=0)),
              ("Messwerte", _sheet(data_rows, [22] + [18] * (len(header) - 1))),
              ("Auffälligkeiten", _sheet(events, [22, 22, 10, 22, 90]))]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.'
                   'spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.'
                   'spreadsheetml.styles+xml"/>' +
                   "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" ContentType="application/'
                           f'vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                           for i in range(len(sheets))) + "</Types>")
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                   'relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>' +
                   "".join(f'<sheet name="{escape(n)}" sheetId="{i + 1}" r:id="rId{i + 1}"/>'
                           for i, (n, _) in enumerate(sheets)) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
                   "".join(f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/'
                           f'2006/relationships/worksheet" Target="worksheets/sheet{i + 1}.xml"/>'
                           for i in range(len(sheets))) +
                   f'<Relationship Id="rId{len(sheets) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/'
                   f'2006/relationships/styles" Target="styles.xml"/></Relationships>')
        z.writestr("xl/styles.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                   '<numFmts count="1"><numFmt numFmtId="164" formatCode="dd.mm.yyyy hh:mm:ss.000"/></numFmts>'
                   '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
                   '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
                   '<fills count="2"><fill><patternFill patternType="none"/></fill>'
                   '<fill><patternFill patternType="gray125"/></fill></fills>'
                   '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs>'
                   '<cellXfs count="3"><xf/><xf fontId="1" applyFont="1"/>'
                   '<xf numFmtId="164" applyNumberFormat="1"/></cellXfs>'
                   '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
        for i, (_, xml) in enumerate(sheets):
            z.writestr(f"xl/worksheets/sheet{i + 1}.xml", xml)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# JSON (für andere Software)
# ---------------------------------------------------------------------------

def to_json(storage: Storage, mid: str, summary: dict[str, Any]) -> bytes:
    m = storage.measurement(mid)
    if m is None:
        raise KeyError(mid)
    doc = {"format": "messplatz-measurement", "api_version": API_VERSION, "app_version": __version__,
           "measurement": {k: m[k] for k in ("id", "kind", "name", "note", "tags", "status", "created", "started",
                                             "ended", "config")},
           "series": m["series"], "summary": summary, "events": storage.events(mid)}
    if m["kind"] == "line":
        doc["parts"] = storage.line_parts(mid)
        doc["batches"] = storage.line_batches(mid)
        doc["alarms"] = storage.line_alarms(mid)
    elif m["kind"] in ("single", "msa"):
        doc["singles"] = storage.singles(mid)
    else:
        doc["samples"] = {str(s["idx"]): [list(r) for r in storage.samples(mid, s["idx"])] for s in m["series"]}
    return json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8")


# ---------------------------------------------------------------------------
# Management-Bericht
# ---------------------------------------------------------------------------

COLORS = ["#c4161c", "#1e6b34", "#e8730c", "#1f5fae", "#7b3fa0", "#0f8a8a"]


def svg_chart(points: list[list], low: Optional[float], high: Optional[float], unit: str, color: str,
              events: list[dict[str, Any]], width: int = 900, height: int = 260, decimals: int = 3,
              envelope: Optional[list[tuple[float, float, float]]] = None) -> str:
    valid = [p for p in points if p[1] is not None]
    if not valid:
        return '<p class="muted">Keine gültigen Messwerte.</p>'
    t0, t1 = points[0][0], points[-1][0]
    if t1 <= t0:
        t1 = t0 + 1
    vals = [p[1] for p in valid]
    if envelope:
        vals += [e[1] for e in envelope if e[1] is not None] + [e[2] for e in envelope if e[2] is not None]
    vals += [x for x in (low, high) if x is not None]
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * 0.08 or abs(hi) * 0.01 or 1
    lo, hi = lo - pad, hi + pad
    L, R, T, B = 64, 12, 12, 28
    W, H = width - L - R, height - T - B

    def x(t: float) -> float:
        return L + (t - t0) / (t1 - t0) * W

    def y(v: float) -> float:
        return T + (hi - v) / (hi - lo) * H

    parts = [f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" class="chart" '
             f'font-family="Inter, Segoe UI, sans-serif" font-size="11">']
    if low is not None and high is not None:
        parts.append(f'<rect x="{L}" y="{y(high):.1f}" width="{W}" height="{max(0, y(low) - y(high)):.1f}" '
                     f'fill="#16a34a" opacity="0.07"/>')
    for e in events:
        xs, xe = x(e["t_start"]), x(e.get("t_end") or e["t_start"])
        parts.append(f'<rect x="{xs:.1f}" y="{T}" width="{max(2.0, xe - xs):.1f}" height="{H}" fill="#dc2626" '
                     f'opacity="0.12"/>')
    for i in range(5):
        v = lo + (hi - lo) * i / 4
        parts.append(f'<line x1="{L}" x2="{L + W}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="#e5e7eb"/>'
                     f'<text x="{L - 6}" y="{y(v) + 4:.1f}" text-anchor="end" fill="#6b7280">'
                     f'{num(v, decimals)}</text>')
    for i in range(5):
        t = t0 + (t1 - t0) * i / 4
        fmt = "%H:%M:%S" if t1 - t0 < 86400 else "%d.%m. %H:%M"
        anchor = "start" if i == 0 else "end" if i == 4 else "middle"
        parts.append(f'<text x="{x(t):.1f}" y="{height - 8}" text-anchor="{anchor}" fill="#6b7280">'
                     f'{datetime.fromtimestamp(t).strftime(fmt)}</text>')
    for lim in (low, high):
        if lim is not None:
            parts.append(f'<line x1="{L}" x2="{L + W}" y1="{y(lim):.1f}" y2="{y(lim):.1f}" stroke="#dc2626" '
                         f'stroke-dasharray="5 4"/>')
    if envelope:
        top = " ".join(f"{x(t):.1f},{y(mx):.1f}" for t, mn, mx in envelope if mx is not None)
        bottom = " ".join(f"{x(t):.1f},{y(mn):.1f}" for t, mn, mx in reversed(envelope) if mn is not None)
        if top and bottom:
            parts.append(f'<polygon points="{top} {bottom}" fill="{color}" opacity="0.15"/>')
    path, pen = [], False
    for t, v in points:
        if v is None:
            pen = False
            continue
        path.append(f"{'L' if pen else 'M'}{x(t):.1f},{y(v):.1f}")
        pen = True
    parts.append(f'<path d="{" ".join(path)}" fill="none" stroke="{color}" stroke-width="1.6"/>')
    parts.append(f'<text x="{L}" y="{T - 2}" fill="#6b7280">{html.escape(unit)}</text></svg>')
    return "".join(parts)


def svg_points(values: list[Optional[float]], ref: float, band_low: float, band_high: float, unit: str,
               decimals: int = 3, width: int = 900, height: int = 240) -> str:
    """Punktdiagramm für die Fähigkeitsstudie: x = Messung Nr., y = Wert, Band = Referenz ± 0,1·T."""
    pts = [(i + 1, v) for i, v in enumerate(values) if v is not None]
    if not pts:
        return '<p class="muted">Keine Messwerte.</p>'
    ys = [v for _, v in pts] + [band_low, band_high]
    lo, hi = min(ys), max(ys)
    pad = (hi - lo) * 0.1 or 1e-3
    lo, hi = lo - pad, hi + pad
    L, T, W, H = 64, 14, width - 80, height - 44
    n = max(len(values), 2)
    x = lambda i: L + (i - 0.5) / n * W                       # noqa: E731
    y = lambda v: T + (hi - v) / (hi - lo) * H                # noqa: E731
    parts = [f'<svg class="chart" viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" '
             f'font-size="11" font-family="Inter, Segoe UI, sans-serif">',
             f'<rect x="{L}" y="{y(band_high):.1f}" width="{W}" height="{y(band_low) - y(band_high):.1f}" fill="#16a34a" opacity="0.10"/>',
             f'<line x1="{L}" x2="{L + W}" y1="{y(ref):.1f}" y2="{y(ref):.1f}" stroke="#16a34a" stroke-dasharray="5 4"/>']
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        parts.append(f'<line x1="{L}" x2="{L + W}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="#eef0f3"/>'
                     f'<text x="{L - 6}" y="{y(v) + 4:.1f}" text-anchor="end" fill="#6b7280">{num(v, decimals + 1)}</text>')
    step = max(1, n // 10)
    for i in range(1, n + 1, step):
        parts.append(f'<text x="{x(i):.1f}" y="{height - 10}" text-anchor="middle" fill="#6b7280">{i}</text>')
    parts.append('<path d="' + " ".join(f"{'M' if k == 0 else 'L'}{x(i):.1f},{y(v):.1f}" for k, (i, v) in enumerate(pts))
                 + '" fill="none" stroke="#c4161c" stroke-width="1.2" opacity="0.5"/>')
    for i, v in pts:
        inside = band_low <= v <= band_high
        parts.append(f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="3.2" fill="{"#c4161c" if inside else "#7f1d1d"}"/>')
    parts.append(f'<text x="{L}" y="{T - 2}" fill="#6b7280">{html.escape(unit)} · Messung Nr.</text></svg>')
    return "".join(parts)


def report_html(storage: Storage, mid: str, summary: dict[str, Any], meta: dict[str, Any]) -> str:
    m = storage.measurement(mid)
    if m is None:
        raise KeyError(mid)
    events = storage.events(mid)
    e = html.escape
    color = summary.get("verdict", "green")
    started, ended = m.get("started"), m.get("ended") or time.time()
    blocks = []
    if m["kind"] == "continuous":
        for i, s in enumerate(m["series"]):
            rows = storage.samples(mid, s["idx"])
            pts = decimate_minmax([(r[0], r[1]) for r in rows], 900)
            env = None
            if len(rows) > 900:
                step = len(rows) / 450
                env = []
                for b in range(450):
                    chunk = rows[int(b * step):int((b + 1) * step)]
                    mins = [r[2] for r in chunk if r[2] is not None]
                    maxs = [r[3] for r in chunk if r[3] is not None]
                    if chunk:
                        env.append((chunk[0][0], min(mins) if mins else None, max(maxs) if maxs else None))
            else:
                env = [(r[0], r[2], r[3]) for r in rows]
            st = next((x for x in summary.get("series", []) if x["idx"] == s["idx"]), {"stats": {}})
            stats = st["stats"]
            d = s["decimals"]
            ev_s = [x for x in events if x["idx"] == s["idx"]]
            kpis = [("Durchschnitt", num(stats.get("mean"), d) + f" {s['unit']}"),
                    ("Bereich", f"{num(stats.get('min'), d)} … {num(stats.get('max'), d)} {s['unit']}"),
                    ("Schwankung (σ)", num(stats.get("std"), d + 1) + f" {s['unit']}"),
                    ("Im Sollbereich", (num(stats.get("in_tolerance_pct"), 1) + " %")
                     if stats.get("in_tolerance_pct") is not None else "keine Grenzen festgelegt"),
                    ("Auffälligkeiten", str(len(ev_s)))]
            if stats.get("cpk") is not None:
                kpis.append(("Prozessfähigkeit Cpk", num(stats["cpk"], 2)))
            limits = ""
            if s["low"] is not None or s["high"] is not None:
                limits = (f'<p class="muted">Sollbereich: {num(s["low"], d) or "–"} bis '
                          f'{num(s["high"], d) or "–"} {e(s["unit"])}</p>')
            blocks.append(
                f'<section class="series"><h2>{e(s["channel_name"])} – {e(s["device_name"])}'
                f' <span class="model">{e(s["device_model"] or "")}</span></h2>'
                f'<p class="sentence {st.get("verdict", "green")}">{e(st.get("sentence", ""))}</p>'
                f'<div class="kpis">' + "".join(f'<div><span>{k}</span><b>{v}</b></div>' for k, v in kpis) +
                f'</div>{limits}' +
                svg_chart(pts, s["low"], s["high"], s["unit"], COLORS[i % len(COLORS)], ev_s, decimals=d,
                          envelope=env) + "</section>")
    else:
        singles = storage.singles(mid)
        msa = summary.get("msa")
        if m["kind"] == "msa" and msa:
            cfg = (m.get("config") or {}).get("msa") or {}
            d = int(cfg.get("decimals", 3))
            unit = cfg.get("unit", "")
            vals = [((x["values"].get("channels") or {}).get(cfg.get("channel_id")) or {}).get("mean") for x in singles]
            kpis = [("Normal (Referenz)", f"{num(msa['reference'], d)} {unit}"), ("Toleranz T", f"{num(msa['tolerance'], d)} {unit}"),
                    ("Messungen", f"{msa['n']} von {msa['n_target']}"), ("Mittelwert", f"{num(msa['mean'], d + 1)} {unit}"),
                    ("Streuung s", f"{num(msa['std'], d + 1)} {unit}"), ("Abweichung vom Normal", f"{num(msa['bias'], d + 1)} {unit}"),
                    ("Cg", num(msa["cg"], 2)), ("Cgk", num(msa["cgk"], 2))]
            blocks.append(
                f'<section class="series"><h2>Prüfmittelfähigkeit (Verfahren 1) – {e(cfg.get("channel_name", ""))}'
                f' <span class="model">{e(cfg.get("device_name", ""))}</span></h2>'
                f'<p class="sentence {color}">{e(msa.get("sentence", ""))}</p><div class="kpis">' +
                "".join(f'<div><span>{k}</span><b>{v}</b></div>' for k, v in kpis) + '</div>' +
                svg_points(vals, msa["reference"], msa["band_low"], msa["band_high"], unit, d) +
                '<p class="muted">Cg = 0,2·T / (6·s), Cgk = (0,1·T − |x̄ − Referenz|) / (3·s). '
                'Beide ab 1,33: Messmittel fähig. Grüne Fläche: Referenz ± 10 % der Toleranz.</p></section>')
        rows_html = []
        for n, x in enumerate(singles, 1):
            for c in x["values"].get("channels", {}).values():
                ok = c.get("ok")
                badge = {True: '<span class="ok">i.O.</span>', False: '<span class="nok">n.i.O.</span>'}.get(ok, "")
                rows_html.append(f'<tr><td>{n}</td><td>{ts(x["t"], "%d.%m. %H:%M:%S")}</td><td>{e(x["label"])}</td>'
                                 f'<td>{e(x["values"].get("device_name", ""))}</td><td>{e(c["name"])}</td>'
                                 f'<td class="r">{num(c.get("mean"), c.get("decimals", 3))} {e(c["unit"])}</td>'
                                 f'<td class="r">{num(c.get("std"), c.get("decimals", 3) + 1)}</td><td>{badge}</td></tr>')
        blocks.append('<section><h2>Einzelmessungen</h2><table><thead><tr><th>Nr.</th><th>Zeit</th>'
                      '<th>Bezeichnung</th><th>Sensor</th><th>Messwert</th><th class="r">Ergebnis</th>'
                      '<th class="r">Streuung</th><th>Bewertung</th></tr></thead><tbody>' + "".join(rows_html) +
                      '</tbody></table></section>')
    ev_rows = "".join(f'<tr><td>{ts(x["t_start"], "%d.%m. %H:%M:%S")}</td>'
                      f'<td>{RULE_LABEL.get(x["rule"], x["rule"])}</td><td>{e(x["message"] or "")}</td></tr>'
                      for x in events)
    ev_block = (f'<section><h2>Auffälligkeiten im Detail</h2><table><thead><tr><th>Zeitpunkt</th><th>Art</th>'
                f'<th>Was ist passiert</th></tr></thead><tbody>{ev_rows}</tbody></table></section>'
                if events else '<section><h2>Auffälligkeiten</h2><p>Während der Messung gab es keine '
                               'Auffälligkeiten.</p></section>')
    company = " · ".join(x for x in (meta.get("company"), meta.get("site")) if x)
    headline = {"green": "Alles im grünen Bereich", "yellow": "Im Blick behalten",
                "red": "Handlungsbedarf"}[color]
    sub = (f"{summary.get('events', 0)} Auffälligkeit(en) in {duration_text(ended - started)} Messzeit"
           if m["kind"] == "continuous" else
           (summary.get("msa") or {}).get("sentence", "") if m["kind"] == "msa" else
           f"{summary.get('singles', 0)} Einzelmessungen, davon {summary.get('nok', 0)} außerhalb der Grenzen")
    if m["kind"] == "msa":
        headline = {"green": "Messmittel fähig", "yellow": "Studie noch nicht abgeschlossen",
                    "red": "Messmittel nicht fähig"}[color]
    ai = (m.get("config") or {}).get("ai") or {}
    ai_block = (f'<section><h2>Auswertung{" (KI)" if ai.get("source") == "claude" else ""}</h2>'
                + "".join(f"<p>{e(p)}</p>" for p in str(ai.get("text", "")).split("\n") if p.strip()) +
                '</section>') if ai.get("text") else ""
    return f"""<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<title>Messbericht – {e(m["name"])}</title>
<style>
@page {{ size: A4 landscape; margin: 14mm; }}
body {{ font-family: Inter, "Segoe UI", system-ui, sans-serif; color: #111827; margin: 0; background: #f3f4f6; }}
.page {{ max-width: 1100px; margin: 0 auto; background: #fff; padding: 36px 44px; }}
header {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #c4161c;
  padding-bottom: 14px; margin-bottom: 22px; }}
h1 {{ font-size: 26px; margin: 0 0 4px; }} h2 {{ font-size: 17px; margin: 26px 0 8px; }}
.model {{ font-weight: 400; color: #6b7280; font-size: 13px; }}
.muted {{ color: #6b7280; font-size: 13px; }}
.verdict {{ display: flex; gap: 18px; align-items: center; padding: 18px 22px; border-radius: 14px; margin: 8px 0 6px; }}
.verdict .dot {{ width: 26px; height: 26px; border-radius: 50%; flex: none; }}
.verdict b {{ font-size: 21px; display: block; }}
.green {{ background: #ecfdf5; }} .green .dot {{ background: #16a34a; }}
.yellow {{ background: #fffbeb; }} .yellow .dot {{ background: #f59e0b; }}
.red {{ background: #fef2f2; }} .red .dot {{ background: #dc2626; }}
.sentence {{ padding: 8px 12px; border-radius: 8px; font-size: 14px; }}
.kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin: 12px 0; }}
.kpis div {{ background: #f9fafb; border: 1px solid #e5e7eb; border-radius: 10px; padding: 10px 12px; }}
.kpis span {{ display: block; font-size: 12px; color: #6b7280; }} .kpis b {{ font-size: 18px; }}
.chart {{ width: 100%; height: auto; }}
table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
th, td {{ text-align: left; padding: 6px 8px; border-bottom: 1px solid #e5e7eb; vertical-align: top; }}
th {{ background: #f9fafb; }} .r {{ text-align: right; }}
.ok {{ color: #15803d; font-weight: 600; }} .nok {{ color: #b91c1c; font-weight: 600; }}
.facts {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px 18px; font-size: 13px; }}
.facts span {{ color: #6b7280; display: block; }}
footer {{ margin-top: 30px; font-size: 11px; color: #9ca3af; border-top: 1px solid #e5e7eb; padding-top: 8px; }}
.toolbar {{ position: sticky; top: 0; background: #fff; color: #1d2329; border-top: 4px solid #c4161c; border-bottom: 1px solid #dcdfe4; padding: 10px 20px; display: flex; gap: 10px;
  align-items: center; }}
.toolbar button {{ background: #c4161c; color: #fff; border: 0; border-radius: 8px; padding: 8px 14px; font-weight: 600; cursor: pointer; }}
section {{ break-inside: avoid; }}
@media print {{ .toolbar {{ display: none; }} body {{ background: #fff; }} .page {{ padding: 0; max-width: none; }} }}
</style></head><body>
<div class="toolbar"><b style="color:#c4161c">Sensor Cockpit</b>&nbsp;· Messbericht <span style="flex:1"></span>
<button onclick="window.print()">Als PDF speichern / drucken</button></div>
<div class="page">
<header><div><div class="muted">{e(company) or "Messbericht"}</div><h1>{e(m["name"])}</h1>
<div class="muted">{KIND_LABEL.get(m["kind"], "")} · {ts(started, "%d.%m.%Y %H:%M")} bis {ts(ended, "%d.%m.%Y %H:%M")}</div></div>
<div class="muted" style="text-align:right">Erstellt {datetime.now().strftime("%d.%m.%Y %H:%M")}<br>{e(meta.get("author") or "")}</div></header>
<div class="verdict {color}"><div class="dot"></div><div><b>{headline}</b>{e(sub)}</div></div>
{f'<p><b>Notiz:</b> {e(m["note"])}</p>' if m.get("note") else ""}
{ai_block}
{"".join(blocks)}
{ev_block}
<h2>Technische Angaben</h2><div class="facts">
<div><span>Messdauer</span>{duration_text(ended - started)}</div>
<div><span>Messwerte gespeichert</span>{m["counts"]["samples"] or m["counts"]["singles"]}</div>
<div><span>Speicherrate</span>{e(str(m["config"].get("store_rate_hz", "–")))} Werte/s</div>
<div><span>Messungs-ID</span>{e(m["id"])}</div></div>
<footer>Erzeugt mit Sensor Cockpit {__version__}. Grüne Fläche: Sollbereich, rote gestrichelte Linien: Grenzen,
rote Flächen: Zeiträume mit Auffälligkeiten, blasse Fläche um die Kurve: Minimum/Maximum je Speicherintervall.</footer>
</div></body></html>"""


def slide_summary(storage: Storage, mid: str, summary: dict[str, Any]) -> dict[str, Any]:
    """Kurzfassung für eine Präsentationsfolie (die Oberfläche zeichnet sie)."""
    m = storage.measurement(mid) or {}
    return {"name": m.get("name"), "verdict": summary.get("verdict"), "events": summary.get("events", 0),
            "duration": duration_text((m.get("ended") or time.time()) - (m.get("started") or time.time())),
            "series": summary.get("series", [])}
