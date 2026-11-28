"""Dauermessungen und Messprotokolle.

Eine Dauermessung läuft im Hintergrund weiter, auch wenn kein Browser offen ist. Sie
speichert je Speicherintervall Mittelwert, Minimum und Maximum, damit kurze Spitzen
in der Datei nicht verloren gehen.

Ein Messprotokoll prüft dabei jeden einzelnen Messwert (volle Rate) gegen Regeln:

* limit     Grenzwert unten/oben verlassen
* spike     großer Ausschlag: Spanne (Max - Min) innerhalb eines Zeitfensters zu groß
* deviation Abweichung vom Startwert (Mittel der ersten Sekunden) zu groß
* signal    kein gültiges Signal länger als n Sekunden

Jede Auffälligkeit wird mit Beginn, Ende, Spitzenwert und einem verständlichen Satz
gespeichert, live gemeldet und optional per HTTP (Webhook) an eine andere Software geschickt.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request
from collections import deque
from typing import Any, Optional

from .devices import DeviceManager
from .stats import msa_sentence, msa_type1, summarize, verdict
from .storage import Storage

log = logging.getLogger("messplatz.recordings")

CLEAR_AFTER_S = 1.0          # eine Auffälligkeit gilt als beendet, wenn sie so lange weg ist
MERGE_S = 5.0                # kommt sie innerhalb dieser Zeit wieder, ist es dieselbe (kein Meldungsgewitter)
MIN_DURATION_S = 0.05        # kürzere Überschreitungen zählen nicht (Rauschen)


def fmt(v: Optional[float], unit: str, decimals: int = 3) -> str:
    if v is None:
        return "–"
    return f"{v:.{decimals}f}".replace(".", ",") + f" {unit}"


class RuleState:
    def __init__(self, rule: dict[str, Any]) -> None:
        self.rule = rule
        self.active = False
        self.event_id: Optional[int] = None
        self.t_start = 0.0
        self.t_last_true = 0.0
        self.peak: Optional[float] = None
        self.window: deque = deque()
        self.baseline: list[float] = []
        self.baseline_value: Optional[float] = None
        self.invalid_since: Optional[float] = None
        self.closed_id: Optional[int] = None      # zuletzt beendete Auffälligkeit (zum Zusammenführen)
        self.closed_t = 0.0
        self.closed_start = 0.0
        self.closed_peak: Optional[float] = None


class Series:
    """Ein Kanal in einer Dauermessung."""

    def __init__(self, idx: int, device_id: str, channel: dict[str, Any], rules: list[dict[str, Any]]) -> None:
        self.idx = idx
        self.device_id = device_id
        self.channel_id = channel["id"]
        self.name = channel["name"]
        self.unit = channel["unit"]
        self.decimals = int(channel.get("decimals", 3))
        self.rules = [RuleState(r) for r in rules]
        self.bucket: list[Optional[float]] = []
        self.bucket_end: Optional[float] = None
        self.all_mean_sum = 0.0
        self.count = 0


class Recording:
    def __init__(self, mid: str, name: str, series: list[Series], store_rate_hz: float,
                 duration_s: Optional[float], webhook: str) -> None:
        self.id = mid
        self.name = name
        self.series = series
        self.interval = 1.0 / max(0.01, min(float(store_rate_hz), 1000.0))
        self.started = time.time()
        self.ends = self.started + duration_s if duration_s else None
        self.rows: list[tuple] = []
        self.lock = threading.Lock()
        self.webhook = webhook
        self.open_events = 0
        self.event_total = 0
        self.samples_total = 0


class RecordingManager:
    def __init__(self, devices: DeviceManager, storage: Storage, config: Any) -> None:
        self.devices = devices
        self.storage = storage
        self.config = config
        self.active: dict[str, Recording] = {}
        self._lock = threading.RLock()
        devices.listeners.append(self._on_frames)
        threading.Thread(target=self._flush_loop, name="speichern", daemon=True).start()

    # -- Starten / Stoppen ---------------------------------------------------------------

    def start(self, spec: dict[str, Any]) -> dict[str, Any]:
        """spec: {name, note, store_rate_hz, duration_s, channels: [{device_id, channel_id, rules: [...]}]}"""
        chans = spec.get("channels") or []
        if not chans:
            raise ValueError("Bitte mindestens einen Messwert auswählen")
        series_rows, series = [], []
        for i, c in enumerate(chans):
            st = self.devices.get(c["device_id"])
            ch = st.info.channel(c["channel_id"])
            rules = [r for r in (c.get("rules") or []) if r.get("enabled", True)]
            low = next((r.get("low") for r in rules if r.get("type") == "limit"), None)
            high = next((r.get("high") for r in rules if r.get("type") == "limit"), None)
            series_rows.append({"device_id": st.info.id, "device_name": st.info.name, "device_model": st.info.model,
                                "device_kind": st.info.kind, "channel_id": ch.id, "channel_name": ch.name,
                                "unit": ch.unit, "decimals": ch.decimals, "low": low, "high": high})
            series.append(Series(i, st.info.id, ch.public(), rules))
        name = (spec.get("name") or "").strip() or time.strftime("Dauermessung %d.%m.%Y %H:%M")
        rate = float(spec.get("store_rate_hz") or self.config.get("store_rate_hz", 10))
        duration = float(spec["duration_s"]) if spec.get("duration_s") else None
        mid = self.storage.create_measurement("continuous", name, series_rows, note=spec.get("note", ""),
                                              config={"store_rate_hz": rate, "duration_s": duration,
                                                      "channels": chans, "template": spec.get("template")})
        rec = Recording(mid, name, series, rate, duration, self.config.get("webhook_url", ""))
        with self._lock:
            self.active[mid] = rec
        self.devices.bus.publish("recording", {"id": mid, "event": "started", "name": name})
        log.info("Dauermessung gestartet: %s", name)
        return self.status(mid)

    def stop(self, mid: str, status: str = "done") -> dict[str, Any]:
        with self._lock:
            rec = self.active.pop(mid, None)
        if rec is None:
            raise KeyError("Diese Messung läuft nicht")
        now = time.time()
        with rec.lock:
            for s in rec.series:
                self._flush_bucket(rec, s, force=True)
                for rs in s.rules:
                    if rs.active:
                        self._close_event(rec, s, rs, now)
            rows, rec.rows = rec.rows, []
        if rows:
            self.storage.add_samples(mid, rows)
        summary = self.summary(mid)
        self.storage.finish_measurement(mid, status, summary)
        self.devices.bus.publish("recording", {"id": mid, "event": "stopped", "name": rec.name})
        return {"id": mid, "status": status, "summary": summary}

    def status(self, mid: str) -> dict[str, Any]:
        rec = self.active.get(mid)
        if rec is None:
            return {"id": mid, "running": False}
        return {"id": mid, "running": True, "name": rec.name, "started": rec.started, "ends": rec.ends,
                "samples": rec.samples_total, "events": rec.event_total, "open_events": rec.open_events,
                "series": [{"device_id": s.device_id, "channel_id": s.channel_id, "name": s.name, "unit": s.unit}
                           for s in rec.series]}

    def running(self) -> list[dict[str, Any]]:
        with self._lock:
            ids = list(self.active)
        return [self.status(i) for i in ids]

    # -- Daten verarbeiten -----------------------------------------------------------------

    def _on_frames(self, device_id: str, frames: list) -> None:
        with self._lock:
            recs = list(self.active.values())
        for rec in recs:
            relevant = [s for s in rec.series if s.device_id == device_id]
            if not relevant:
                continue
            with rec.lock:
                for t, values in frames:
                    for s in relevant:
                        if s.channel_id not in values:
                            continue
                        v = values[s.channel_id]
                        if s.bucket_end is None:
                            s.bucket_end = t + rec.interval
                        if t >= s.bucket_end:
                            self._flush_bucket(rec, s)
                            s.bucket_end = t + rec.interval
                        s.bucket.append(v)
                        for rs in s.rules:
                            self._check_rule(rec, s, rs, t, v)

    def _flush_bucket(self, rec: Recording, s: Series, force: bool = False) -> None:
        if not s.bucket:
            return
        valid = [v for v in s.bucket if v is not None]
        t = (s.bucket_end or time.time()) - rec.interval / 2
        if valid:
            row = (s.idx, t, sum(valid) / len(valid), min(valid), max(valid))
        else:
            row = (s.idx, t, None, None, None)
        rec.rows.append(row)
        rec.samples_total += 1
        s.bucket = []

    def _flush_loop(self) -> None:
        while True:
            time.sleep(1.0)
            with self._lock:
                recs = list(self.active.values())
            for rec in recs:
                with rec.lock:
                    rows, rec.rows = rec.rows, []
                if rows:
                    try:
                        self.storage.add_samples(rec.id, rows)
                    except Exception:  # noqa: BLE001
                        log.exception("Speichern")
                if rec.ends and time.time() >= rec.ends:
                    try:
                        self.stop(rec.id)
                    except KeyError:
                        pass

    # -- Regeln -------------------------------------------------------------------------------

    def _check_rule(self, rec: Recording, s: Series, rs: RuleState, t: float, v: Optional[float]) -> None:
        r = rs.rule
        kind = r.get("type")
        hit, peak, limit = False, None, None
        if kind == "signal":
            if v is None:
                rs.invalid_since = rs.invalid_since or t
                hit = t - rs.invalid_since >= float(r.get("seconds", 2))
            else:
                rs.invalid_since = None
        elif v is None:
            return
        elif kind == "limit":
            low, high = _f(r.get("low")), _f(r.get("high"))
            if high is not None and v > high:
                hit, peak, limit = True, v, high
            elif low is not None and v < low:
                hit, peak, limit = True, v, low
        elif kind == "spike":
            window = float(r.get("window_s", 1.0))
            rs.window.append((t, v))
            while rs.window and rs.window[0][0] < t - window:
                rs.window.popleft()
            lo = min(p[1] for p in rs.window)
            hi = max(p[1] for p in rs.window)
            if hi - lo > float(r.get("threshold", 1.0)):
                hit, peak, limit = True, hi - lo, float(r.get("threshold", 1.0))
        elif kind == "deviation":
            if rs.baseline_value is None:
                rs.baseline.append(v)
                if t - rec.started >= float(r.get("baseline_s", 5)):
                    rs.baseline_value = sum(rs.baseline) / len(rs.baseline)
                return
            dev = v - rs.baseline_value
            if abs(dev) > float(r.get("threshold", 1.0)):
                hit, peak, limit = True, dev, float(r.get("threshold", 1.0))
        if hit:
            rs.t_last_true = t
            merge = float(r.get("merge_s", MERGE_S))
            if not rs.active and rs.closed_id is not None and t - rs.closed_t <= merge:
                # dieselbe Auffälligkeit kehrt zurück: wieder öffnen statt neu melden
                rs.active, rs.event_id, rs.t_start = True, rs.closed_id, rs.closed_start
                rs.peak = rs.closed_peak if (rs.closed_peak is not None and (peak is None or abs(rs.closed_peak) >= abs(peak))) else peak
                rs.limit = limit  # type: ignore[attr-defined]
                rs.closed_id = None
                self.storage.reopen_event(rs.event_id)
                rec.open_events += 1
            elif not rs.active:
                rs.active, rs.t_start, rs.peak = True, t, peak
                rs.limit = limit  # type: ignore[attr-defined]
                self._open_event(rec, s, rs, t)
            elif peak is not None and (rs.peak is None or abs(peak) > abs(rs.peak)):
                rs.peak = peak
        elif rs.active and t - rs.t_last_true >= CLEAR_AFTER_S:
            self._close_event(rec, s, rs, rs.t_last_true)

    def _message(self, s: Series, rs: RuleState, ended: bool, t_end: Optional[float] = None) -> str:
        r = rs.rule
        kind = r.get("type")
        u, d = s.unit, s.decimals
        dur = f" für {max(t_end - rs.t_start, 0):.1f} s".replace(".", ",") if ended and t_end else ""
        if kind == "limit":
            above = rs.peak is not None and getattr(rs, "limit", None) is not None and rs.peak > rs.limit
            word = "über der Obergrenze" if above else "unter der Untergrenze"
            return (f"{s.name} lag{dur} {word} von {fmt(getattr(rs, 'limit', None), u, d)}"
                    f" (Extremwert {fmt(rs.peak, u, d)}).")
        if kind == "spike":
            return (f"Großer Ausschlag bei {s.name}: Schwankung von {fmt(rs.peak, u, d)} innerhalb "
                    f"{float(r.get('window_s', 1)):.1f} s".replace(".", ",") +
                    f" (erlaubt {fmt(_f(r.get('threshold')), u, d)}){dur}.")
        if kind == "deviation":
            return (f"{s.name} wich{dur} um {fmt(rs.peak, u, d)} vom Startwert ab "
                    f"(erlaubt ±{fmt(_f(r.get('threshold')), u, d)}).")
        if kind == "signal":
            return f"Kein gültiges Signal von {s.name}{dur or ''}."
        return f"Auffälligkeit bei {s.name}."

    def _open_event(self, rec: Recording, s: Series, rs: RuleState, t: float) -> None:
        severity = rs.rule.get("severity", "warning")
        ev = {"idx": s.idx, "rule": rs.rule.get("type"), "severity": severity, "t_start": t, "peak": rs.peak,
              "limit": getattr(rs, "limit", None), "message": self._message(s, rs, ended=False)}
        rs.event_id = self.storage.add_event(rec.id, ev)
        rec.open_events += 1
        rec.event_total += 1
        payload = {"measurement_id": rec.id, "measurement": rec.name, "event_id": rs.event_id, "open": True,
                   "device_id": s.device_id, "channel_id": s.channel_id, **ev}
        self.devices.bus.publish("event", payload)
        self._webhook(rec, payload)

    def _close_event(self, rec: Recording, s: Series, rs: RuleState, t_end: float) -> None:
        msg = self._message(s, rs, ended=True, t_end=t_end)
        if rs.event_id is not None:
            self.storage.close_event(rs.event_id, t_end, rs.peak, msg)
        rec.open_events = max(0, rec.open_events - 1)
        payload = {"measurement_id": rec.id, "measurement": rec.name, "event_id": rs.event_id, "open": False,
                   "device_id": s.device_id, "channel_id": s.channel_id, "rule": rs.rule.get("type"),
                   "t_start": rs.t_start, "t_end": t_end, "peak": rs.peak, "message": msg}
        self.devices.bus.publish("event", payload)
        self._webhook(rec, payload)
        rs.closed_id, rs.closed_t, rs.closed_start, rs.closed_peak = rs.event_id, t_end, rs.t_start, rs.peak
        rs.active, rs.event_id, rs.peak = False, None, None
        rs.window.clear()

    def _webhook(self, rec: Recording, payload: dict[str, Any]) -> None:
        url = rec.webhook
        if not url:
            return

        def send() -> None:
            try:
                req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                             headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=3).close()
            except Exception as exc:  # noqa: BLE001
                log.warning("Webhook %s: %s", url, exc)
        threading.Thread(target=send, daemon=True).start()

    # -- Zusammenfassung ---------------------------------------------------------------------

    line_summary: Any = None        # wird von der App gesetzt (Linienprüfung)

    def summary(self, mid: str) -> dict[str, Any]:
        m = self.storage.measurement(mid)
        if m is None:
            raise KeyError(mid)
        if m["kind"] == "line" and self.line_summary:
            return self.line_summary(mid)
        events = self.storage.events(mid)
        per_series = []
        worst = "green"
        rank = {"green": 0, "yellow": 1, "red": 2}
        for s in m["series"]:
            rows = self.storage.samples(mid, s["idx"])
            st = summarize([r[1] for r in rows], s["low"], s["high"])
            mins = [r[2] for r in rows if r[2] is not None]
            maxs = [r[3] for r in rows if r[3] is not None]
            if mins:
                st["min"], st["max"] = min(mins), max(maxs)
                st["p2p"] = st["max"] - st["min"]
            n_ev = sum(1 for e in events if e["idx"] == s["idx"])
            color, sentence = verdict(st, n_ev)
            worst = color if rank[color] > rank[worst] else worst
            per_series.append({"idx": s["idx"], "stats": st, "events": n_ev, "verdict": color,
                               "sentence": sentence})
        if m["kind"] == "msa":
            cfg = (m.get("config") or {}).get("msa") or {}
            singles = self.storage.singles(mid)
            vals = [((x["values"].get("channels") or {}).get(cfg.get("channel_id")) or {}).get("mean") for x in singles]
            res = msa_type1(vals, float(cfg.get("reference", 0)), float(cfg.get("tolerance", 0) or 0))
            color, sentence = msa_sentence(res, int(cfg.get("n", 25)))
            return {"verdict": color, "series": [], "singles": len(singles), "nok": 0, "events": 0,
                    "msa": {**res, "n_target": int(cfg.get("n", 25)), "sentence": sentence}}
        if m["kind"] == "single":
            singles = self.storage.singles(mid)
            nok = sum(1 for x in singles for c in x["values"].get("channels", {}).values() if c.get("ok") is False)
            worst = "green" if not nok else ("yellow" if nok <= max(1, len(singles) // 20) else "red")
            return {"verdict": worst, "series": per_series, "singles": len(singles), "nok": nok,
                    "events": len(events)}
        return {"verdict": worst, "series": per_series, "events": len(events),
                "duration_s": (m.get("ended") or time.time()) - (m.get("started") or time.time())}


def _f(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    return float(value)
