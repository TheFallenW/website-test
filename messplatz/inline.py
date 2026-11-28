"""Linienprüfung: Bauteile auf dem Förderband automatisch messen und den Prozess überwachen.

Ablauf
------
1. **Teileerkennung** aus dem Sensorsignal: Der Sensor sieht das Band; kommt ein Teil, ändert sich der
   Wert (bei einem Laser von oben: der Abstand wird kleiner). Liegt der Wert über der Auslöseschwelle,
   gilt ein Teil als erkannt. Der Messwert ist der Mittelwert (oder Maximum/Minimum) des mittleren
   Bereichs – die Kanten werden abgeschnitten.
2. **IO/NIO** je Teil gegen die Toleranz (USG/OSG).
3. **Qualitätsregelkarte (x̄-s-Karte, Shewhart, DIN ISO 7870-2):** je n aufeinanderfolgende Teile
   eine Stichprobe. Nach einem Vorlauf (z. B. 25 Stichproben) werden aus dem Prozess selbst die
   Grenzen berechnet: Warngrenzen ±2σ, Eingriffsgrenzen ±3σ des Stichprobenmittelwerts.
   Regeln: außerhalb Eingriffsgrenze, 2 von 3 außerhalb Warngrenze → eingreifen; außerhalb
   Warngrenze, Lauf (7 auf einer Seite), Trend (7 steigend/fallend) → warnen; Streuung über der
   Eingriffsgrenze der s-Karte → eingreifen.
4. **p-Karte je Charge:** Liegt der NIO-Anteil der laufenden Charge statistisch klar über der
   erlaubten Quote p0 (exakter Binomialtest, entspricht 2σ bzw. 3σ), wird gewarnt bzw. eingegriffen.
5. **Prozessleistung Ppk** über die letzten 125 Teile (gleitend) und **Trendprognose**.
6. **Eskalation:** gelb = Warnung, rot = Eingreifen. Jede Meldung geht an die Oberfläche, die
   Handy-Seite, optional als Push (ntfy) und an den Webhook; sie wird mit Kommentar quittiert.
"""

from __future__ import annotations

import html
import json
import logging
import math
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime
from typing import Any, Callable, Optional

from .storage import Storage

log = logging.getLogger("messplatz.linie")

LEVEL_RANK = {"ok": 0, "warn": 1, "act": 2}
PPK_WINDOW = 125
ENTER_SAMPLES = 3            # so viele Werte in Folge über/unter der Schwelle = Teil beginnt/endet
P_WARN = 0.02275             # einseitig 2σ
P_ACT = 0.00135              # einseitig 3σ

DEMO_RECIPE: dict[str, Any] = {
    "id": "demo-bolzen", "name": "Bolzen 12 mm (Demo)", "device_id": "demo-line", "channel_id": "distance",
    "measure": "height", "belt_distance": 60.0, "unit": "mm", "decimals": 3,
    "nominal": 12.0, "lsl": 11.95, "usl": 12.05, "trigger_level": 6.0, "trigger_above": True,
    "min_part_s": 0.08, "trim": 0.2, "feature": "mean",
    "subgroup_n": 5, "vorlauf": 20, "limits_mode": "vorlauf", "fixed_center": None, "fixed_sigma": None,
    "batch_mode": "count", "batch_size": 300, "batch_minutes": 60, "p0": 0.005,
    "nio_in_row": 3, "notify_each_nio": False, "ppk_min": 1.33, "prognosis_min": 10,
}

RECIPE_DEFAULTS: dict[str, Any] = {**DEMO_RECIPE, "id": "", "name": "", "device_id": "", "channel_id": "",
                                   "measure": "value", "belt_distance": None, "vorlauf": 25, "batch_size": 500}


# ---------------------------------------------------------------------------
# Statistik
# ---------------------------------------------------------------------------

def c4(n: int) -> float:
    return math.sqrt(2 / (n - 1)) * math.exp(math.lgamma(n / 2) - math.lgamma((n - 1) / 2))


def b3_b4(n: int) -> tuple[float, float]:
    c = c4(n)
    k = 3 * math.sqrt(1 - c * c) / c
    return max(0.0, 1 - k), 1 + k


def binom_sf(k: int, n: int, p: float) -> float:
    """P(X ≥ k) für X ~ Binomial(n, p) – wie wahrscheinlich so viele NIO-Teile rein zufällig sind."""
    if k <= 0:
        return 1.0
    if p <= 0:
        return 0.0
    if p >= 1:
        return 1.0
    lp, lq = math.log(p), math.log1p(-p)
    cdf = 0.0
    for i in range(min(k, n + 1)):
        cdf += math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq)
    return max(0.0, 1.0 - cdf)


def mean_std(vals: list[float]) -> tuple[Optional[float], Optional[float]]:
    if not vals:
        return None, None
    m = sum(vals) / len(vals)
    if len(vals) < 2:
        return m, None
    return m, math.sqrt(sum((v - m) ** 2 for v in vals) / (len(vals) - 1))


def capability(vals: list[float], lsl: float, usl: float, sigma: Optional[float] = None) -> Optional[float]:
    """Cpk/Ppk = Abstand des Mittelwerts zur näheren Grenze / 3σ."""
    m, s = mean_std(vals)
    s = sigma if sigma is not None else s
    if m is None or not s:
        return None
    return min(usl - m, m - lsl) / (3 * s)


def compute_limits(subgroups: list[dict[str, Any]], n: int) -> Optional[dict[str, Any]]:
    means = [g["mean"] for g in subgroups]
    sds = [g["s"] for g in subgroups if g["s"] is not None]
    if len(means) < 2 or not sds:
        return None
    center = sum(means) / len(means)
    sbar = sum(sds) / len(sds)
    return limits_from(center, sbar / c4(n), n, "vorlauf", sbar)


def limits_from(center: float, sigma: float, n: int, source: str, sbar: Optional[float] = None) -> dict[str, Any]:
    se = sigma / math.sqrt(n)
    sbar = sbar if sbar is not None else sigma * c4(n)
    b3, b4 = b3_b4(n)
    return {"center": center, "sigma": sigma, "n": n, "source": source,
            "ucl": center + 3 * se, "uwl": center + 2 * se, "lwl": center - 2 * se, "lcl": center - 3 * se,
            "s_center": sbar, "s_ucl": b4 * sbar, "s_lcl": b3 * sbar}


def make_subgroups(values: list[tuple[float, float]], n: int) -> list[dict[str, Any]]:
    """Aufeinanderfolgende Teile zu Stichproben je n zusammenfassen."""
    out = []
    for i in range(0, len(values) - n + 1, n):
        chunk = values[i:i + n]
        m, s = mean_std([v for _, v in chunk])
        out.append({"i": len(out) + 1, "t": chunk[-1][0], "mean": m, "s": s})
    return out


def _de(v: Optional[float], d: int = 3) -> str:
    return "–" if v is None else f"{v:.{d}f}".replace(".", ",")


def _clock(t: float) -> str:
    return datetime.fromtimestamp(t).strftime("%H:%M:%S")


# ---------------------------------------------------------------------------
# Ein laufender Linienlauf
# ---------------------------------------------------------------------------

class Run:
    def __init__(self, mid: str, recipe: dict[str, Any], batch_name: str) -> None:
        self.mid, self.r = mid, recipe
        now = time.time()
        self.started = now
        self.in_part, self.cnt_in, self.cnt_out = False, 0, 0
        self.buf: list[float] = []
        self.t_in = 0.0
        self.parts: deque = deque(maxlen=PPK_WINDOW * 8)        # (nr, t, value, ok, batch)
        self.n_parts = self.n_nio = self.nio_row = 0
        self.sg_buf: list[tuple[float, float]] = []
        self.subgroups: list[dict[str, Any]] = []
        self.vorlauf_from = 0                                     # ab dieser Stichprobe zählt der Vorlauf
        n = int(recipe["subgroup_n"])
        self.limits: Optional[dict[str, Any]] = None
        if recipe.get("limits_mode") == "fixed" and recipe.get("fixed_sigma"):
            center = recipe.get("fixed_center")
            center = float(center) if center not in (None, "") else float(recipe["nominal"])
            self.limits = limits_from(center, float(recipe["fixed_sigma"]), n, "fest")
        self.batch = self._new_batch(1, batch_name, now)
        self.cond: dict[str, dict[str, Any]] = {}
        self.prognosis: Optional[dict[str, Any]] = None
        self.last_part_t = now

    @staticmethod
    def _new_batch(idx: int, name: str, t: float) -> dict[str, Any]:
        return {"idx": idx, "name": name, "t_start": t, "parts": 0, "nio": 0, "values": []}


class LineManager:
    """Genau eine Linie (ein Sensor, ein Rezept) zur gleichen Zeit."""

    def __init__(self, config: Any, storage: Storage, devices: Any, publish: Callable[[str, Any], None],
                 phone_url: Callable[[], Optional[str]] = lambda: None) -> None:
        self.config, self.storage, self.devices, self.publish = config, storage, devices, publish
        self.phone_url = phone_url
        self.lock = threading.RLock()
        self.run: Optional[Run] = None
        self.notify_log: deque = deque(maxlen=20)
        self._stop = threading.Event()
        devices.listeners.append(self._on_frames)
        self._ticker = threading.Thread(target=self._tick_loop, name="linie", daemon=True)
        self._ticker.start()

    def shutdown(self) -> None:
        self._stop.set()
        if self.run:
            self.stop(status="aborted")

    # -- Rezepte (Bauteiltypen) --------------------------------------------------------

    def recipes(self) -> list[dict[str, Any]]:
        own = list((self.config.get("line") or {}).get("recipes") or [])
        if self.config.get("demo", True) and not any(r["id"] == DEMO_RECIPE["id"] for r in own):
            own.insert(0, dict(DEMO_RECIPE))
        return [{**RECIPE_DEFAULTS, **r} for r in own]

    def recipe(self, rid: str) -> dict[str, Any]:
        for r in self.recipes():
            if r["id"] == rid:
                return r
        raise KeyError(rid)

    def save_recipe(self, data: dict[str, Any]) -> dict[str, Any]:
        r = validate_recipe(data)
        line = dict(self.config.get("line") or {})
        recipes = [x for x in (line.get("recipes") or []) if x["id"] != r["id"]] + [r]
        line["recipes"] = recipes
        self.config.update({"line": line})
        return r

    def delete_recipe(self, rid: str) -> None:
        line = dict(self.config.get("line") or {})
        line["recipes"] = [x for x in (line.get("recipes") or []) if x["id"] != rid]
        self.config.update({"line": line})

    # -- Start / Stopp / Charge ------------------------------------------------------------

    def start(self, rid: str, batch_name: str = "", note: str = "") -> str:
        r = self.recipe(rid)
        st = self.devices.devices.get(r["device_id"])
        if st is None:
            raise ValueError(f"Sensor {r['device_id']} ist nicht vorhanden")
        ch = st.info.channel(r["channel_id"])
        with self.lock:
            if self.run:
                self.stop()
            name = f"Linie {r['name']} {time.strftime('%d.%m.%Y %H:%M')}"
            series = [{"device_id": st.info.id, "device_name": st.info.name, "device_model": st.info.model,
                       "device_kind": st.info.kind, "channel_id": ch.id,
                       "channel_name": "Höhe" if r["measure"] == "height" else ch.name,
                       "unit": r["unit"], "decimals": r["decimals"], "low": r["lsl"], "high": r["usl"]}]
            mid = self.storage.create_measurement("line", name, series, config={"recipe": r}, note=note)
            self.run = Run(mid, r, batch_name.strip() or self._batch_name(1))
            self.publish("line_run", {"event": "start", "id": mid, "name": name})
            return mid

    def stop(self, status: str = "done") -> Optional[str]:
        with self.lock:
            run = self.run
            if not run:
                return None
            self._close_batch(run, time.time(), reopen=False)
            self.run = None
            for rule in list(run.cond):
                self.storage.line_alarm_inactive(run.mid, rule)
            self.storage.finish_measurement(run.mid, status, self.summary(run.mid))
            self.publish("line_run", {"event": "stop", "id": run.mid})
            return run.mid

    def new_batch(self, name: str = "") -> dict[str, Any]:
        with self.lock:
            run = self._need_run()
            self._close_batch(run, time.time(), reopen=True, name=name.strip())
            return {"batch": run.batch["name"]}

    def relimit(self) -> None:
        """Nach einer Maßnahme (z. B. Werkzeugwechsel): Grenzen mit neuem Vorlauf neu berechnen."""
        with self.lock:
            run = self._need_run()
            if run.r.get("limits_mode") == "fixed":
                raise ValueError("Bei festen Grenzen gibt es keinen Vorlauf")
            run.limits = None
            run.vorlauf_from = len(run.subgroups)
            for rule in [k for k in run.cond if k not in ("nio_folge", "nio_quote", "signal")]:
                self._clear(run, rule)

    def _need_run(self) -> Run:
        if not self.run:
            raise ValueError("Die Linie läuft nicht")
        return self.run

    @staticmethod
    def _batch_name(idx: int) -> str:
        return f"{time.strftime('%y%m%d')}-{idx:02d}"

    # -- Messwerte -> Teile -----------------------------------------------------------------

    def _on_frames(self, device_id: str, frames: list) -> None:
        run = self.run
        if run is None or device_id != run.r["device_id"]:
            return
        r = run.r
        ch, level, above = r["channel_id"], float(r["trigger_level"]), bool(r["trigger_above"])
        height = r["measure"] == "height" and r.get("belt_distance") is not None
        belt = float(r["belt_distance"]) if height else 0.0
        with self.lock:
            if self.run is not run:
                return
            for t, vals in frames:
                x = vals.get(ch)
                if x is None:
                    continue
                y = belt - x if height else x
                present = y > level if above else y < level
                if not run.in_part:
                    run.cnt_in = run.cnt_in + 1 if present else 0
                    if run.cnt_in >= ENTER_SAMPLES:
                        run.in_part, run.cnt_out, run.t_in, run.buf = True, 0, t, []
                else:
                    run.buf.append(y)
                    run.cnt_out = run.cnt_out + 1 if not present else 0
                    if run.cnt_out >= ENTER_SAMPLES:
                        run.in_part, run.cnt_in = False, 0
                        core = run.buf[:-ENTER_SAMPLES]
                        dur = t - run.t_in
                        if dur >= float(r["min_part_s"]) and len(core) >= 3:
                            k = int(len(core) * float(r["trim"]))
                            core = core[k:len(core) - k] or core
                            v = {"max": max, "min": min}.get(r["feature"], lambda a: sum(a) / len(a))(core)
                            self._part(run, t, v, dur)

    def _part(self, run: Run, t: float, v: float, dur: float) -> None:
        r = run.r
        ok = float(r["lsl"]) <= v <= float(r["usl"])
        run.n_parts += 1
        run.last_part_t = t
        run.parts.append((run.n_parts, t, v, ok, run.batch["idx"]))
        self.storage.add_part(run.mid, run.n_parts, t, v, ok, run.batch["idx"], dur)
        b = run.batch
        b["parts"] += 1
        b["values"].append(v)
        if not ok:
            run.n_nio += 1
            b["nio"] += 1
        run.nio_row = 0 if ok else run.nio_row + 1
        d, u = int(r["decimals"]), r["unit"]
        self.publish("line_part", {"nr": run.n_parts, "t": t, "v": v, "ok": ok})
        if not ok and r.get("notify_each_nio"):
            self._raise_once(run, f"nio-{run.n_parts}", "warn",
                             f"NIO-Teil Nr. {run.n_parts}: {_de(v, d)} {u} (Toleranz {_de(r['lsl'], d)} … {_de(r['usl'], d)})", v)
        if run.nio_row >= int(r["nio_in_row"]):
            self._set(run, "nio_folge", "act", f"{run.nio_row} NIO-Teile hintereinander – Linie und Teile prüfen", v)
        else:
            self._clear(run, "nio_folge")
        # Stichprobe voll?
        run.sg_buf.append((t, v))
        if len(run.sg_buf) >= int(r["subgroup_n"]):
            self._subgroup(run)
        self._check_ppk(run)
        self._check_batch_quote(run)
        if r["batch_mode"] == "count" and b["parts"] >= int(r["batch_size"]):
            self._close_batch(run, t, reopen=True)

    def _subgroup(self, run: Run) -> None:
        r = run.r
        n = int(r["subgroup_n"])
        m, s = mean_std([v for _, v in run.sg_buf])
        g = {"i": len(run.subgroups) + 1, "t": run.sg_buf[-1][0], "mean": m, "s": s}
        run.sg_buf = []
        run.subgroups.append(g)
        if len(run.subgroups) > 5000:
            drop = len(run.subgroups) - 5000
            del run.subgroups[:drop]
            run.vorlauf_from = max(0, run.vorlauf_from - drop)
        if run.limits is None and r.get("limits_mode") != "fixed":
            pre = run.subgroups[run.vorlauf_from:]
            if len(pre) >= int(r["vorlauf"]):
                run.limits = compute_limits(pre, n)
                if run.limits:
                    run.limits["t"] = g["t"]
                    cfg = (self.storage.measurement(run.mid) or {}).get("config") or {}
                    self.storage.update_measurement(run.mid, config={**cfg, "limits": run.limits})
                    self.publish("line_limits", run.limits)
            return
        if run.limits:
            self._check_chart(run)
            self._update_prognosis(run)

    # -- Regeln ---------------------------------------------------------------------------

    def _check_chart(self, run: Run) -> None:
        L, r = run.limits, run.r
        d, u = int(r["decimals"]), r["unit"]
        sg = run.subgroups
        last = sg[-1]
        m = last["mean"]
        side = "oberen" if m > L["center"] else "unteren"
        if m > L["ucl"] or m < L["lcl"]:
            self._set(run, "lage_eg", "act", f"Stichprobe {last['i']}: Mittelwert {_de(m, d + 1)} {u} außerhalb der "
                      f"{side} Eingriffsgrenze ({_de(L['ucl'] if m > L['center'] else L['lcl'], d + 1)}) – eingreifen", m)
        else:
            self._clear(run, "lage_eg")
        last3 = [g["mean"] for g in sg[-3:]]
        hi = sum(x > L["uwl"] for x in last3)
        lo = sum(x < L["lwl"] for x in last3)
        if len(last3) == 3 and (hi >= 2 or lo >= 2):
            self._set(run, "lage_2v3", "act", f"2 von 3 Stichproben außerhalb der {'oberen' if hi >= 2 else 'unteren'} "
                      "Warngrenze – Prozesslage hat sich verschoben, eingreifen", m)
        else:
            self._clear(run, "lage_2v3")
        if (m > L["uwl"] or m < L["lwl"]) and "lage_eg" not in run.cond:
            self._set(run, "lage_wg", "warn", f"Stichprobe {last['i']}: Mittelwert {_de(m, d + 1)} {u} außerhalb der "
                      f"{side} Warngrenze – genauer beobachten", m)
        else:
            self._clear(run, "lage_wg")
        last7 = [g["mean"] for g in sg[-7:]]
        if len(last7) == 7 and (all(x > L["center"] for x in last7) or all(x < L["center"] for x in last7)):
            self._set(run, "lauf", "warn", f"Lauf: 7 Stichproben in Folge {'über' if last7[0] > L['center'] else 'unter'} "
                      "der Mittellinie – Prozesslage verschoben (z. B. Verschleiß, Einstellung)", m)
        else:
            self._clear(run, "lauf")
        if len(last7) == 7 and (all(b > a for a, b in zip(last7, last7[1:])) or all(b < a for a, b in zip(last7, last7[1:]))):
            self._set(run, "trend", "warn", f"Trend: 7 Stichproben in Folge {'steigend' if last7[-1] > last7[0] else 'fallend'}"
                      " – Ursache suchen, bevor die Grenze erreicht ist", m)
        else:
            self._clear(run, "trend")
        s = last["s"]
        if s is not None and s > L["s_ucl"]:
            self._set(run, "streuung", "act", f"Stichprobe {last['i']}: Streuung s = {_de(s, d + 1)} {u} über der "
                      f"Eingriffsgrenze ({_de(L['s_ucl'], d + 1)}) – Prozess streut zu stark", s)
        else:
            self._clear(run, "streuung")

    def _check_ppk(self, run: Run) -> None:
        r = run.r
        vals = [p[2] for p in list(run.parts)[-PPK_WINDOW:]]
        if len(vals) < 50:
            return
        ppk = capability(vals, float(r["lsl"]), float(r["usl"]))
        if ppk is None:
            return
        if ppk < 1.0:
            self._set(run, "ppk", "act", f"Prozessleistung Ppk {_de(ppk, 2)} unter 1,00 (letzte {len(vals)} Teile) – "
                      "mit NIO-Teilen ist zu rechnen", ppk)
        elif ppk < float(r["ppk_min"]):
            self._set(run, "ppk", "warn", f"Prozessleistung Ppk {_de(ppk, 2)} unter {_de(float(r['ppk_min']), 2)} "
                      f"(letzte {len(vals)} Teile)", ppk)
        else:
            self._clear(run, "ppk")

    def _check_batch_quote(self, run: Run) -> None:
        b, p0 = run.batch, float(run.r["p0"])
        n, k = b["parts"], b["nio"]
        if n < 20 or k < 2:
            self._clear(run, "nio_quote")
            return
        pv = binom_sf(k, n, p0)
        quote = f"Charge {b['name']}: {k} NIO von {n} Teilen ({_de(100 * k / n, 1)} %, erlaubt {_de(100 * p0, 1)} %)"
        if pv < P_ACT:
            self._set(run, "nio_quote", "act", quote + " – statistisch klar zu viele, eingreifen", 100 * k / n)
        elif pv < P_WARN:
            self._set(run, "nio_quote", "warn", quote + " – auffällig viele", 100 * k / n)
        else:
            self._clear(run, "nio_quote")

    def _update_prognosis(self, run: Run) -> None:
        L, r = run.limits, run.r
        pts = [(g["t"], g["mean"]) for g in run.subgroups[-10:]]
        run.prognosis = None
        if len(pts) < 6:
            return
        t0 = pts[0][0]
        xs = [t - t0 for t, _ in pts]
        ys = [y for _, y in pts]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        sxx = sum((x - mx) ** 2 for x in xs)
        if sxx <= 0:
            return
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
        ss_tot = sum((y - my) ** 2 for y in ys)
        r2 = 1 - sum((y - (my + slope * (x - mx))) ** 2 for x, y in zip(xs, ys)) / ss_tot if ss_tot > 0 else 0
        if r2 < 0.6 or slope == 0:
            self._clear(run, "prognose")
            return
        now_fit = my + slope * (xs[-1] - mx)
        up = slope > 0
        eg, tol = (L["ucl"], float(r["usl"])) if up else (L["lcl"], float(r["lsl"]))
        eta_eg = (eg - now_fit) / slope
        eta_tol = (tol - now_fit) / slope
        if eta_tol <= 0:
            return
        text = (f"Bei diesem Trend erreicht der Mittelwert die {'obere' if up else 'untere'} "
                + (f"Eingriffsgrenze in ca. {max(1, round(eta_eg / 60))} min und die " if eta_eg > 0 else "")
                + f"Toleranzgrenze in ca. {max(1, round(eta_tol / 60))} min.")
        run.prognosis = {"eta_eg_s": eta_eg if eta_eg > 0 else None, "eta_tol_s": eta_tol, "text": text,
                         "direction": "steigend" if up else "fallend", "r2": r2}
        lim = float(r.get("prognosis_min") or 0) * 60
        if lim and 0 < eta_tol < lim:
            self._set(run, "prognose", "warn", text, now_fit)
        else:
            self._clear(run, "prognose")

    # -- Chargen ------------------------------------------------------------------------------

    def _close_batch(self, run: Run, t: float, reopen: bool, name: str = "") -> None:
        b, r = run.batch, run.r
        if b["parts"] or not reopen:
            m, s = mean_std(b["values"])
            ppk = capability(b["values"], float(r["lsl"]), float(r["usl"])) if len(b["values"]) >= 10 else None
            pv = binom_sf(b["nio"], b["parts"], float(r["p0"])) if b["parts"] else 1.0
            levels = {a["level"] for a in self.storage.line_alarms(run.mid)
                      if b["t_start"] <= a["t"] <= t and a["rule"] != "test" and a.get("ack_by") != "System"}
            verdict = ("red" if pv < P_ACT or (ppk is not None and ppk < 1.0) or "act" in levels else
                       "yellow" if pv < P_WARN or (ppk is not None and ppk < float(r["ppk_min"])) or "warn" in levels
                       else "green")
            if b["parts"]:
                self.storage.add_batch(run.mid, b["idx"], b["name"], b["t_start"], t, b["parts"], b["nio"], m, s, ppk,
                                       verdict)
                self.publish("line_batch", {"idx": b["idx"], "name": b["name"], "verdict": verdict})
        if reopen:
            idx = b["idx"] + 1
            run.batch = Run._new_batch(idx, name or self._batch_name(idx), t)
            self._clear(run, "nio_quote")

    # -- Bedingungen und Meldungen ------------------------------------------------------------

    def _set(self, run: Run, rule: str, level: str, message: str, value: Optional[float] = None) -> None:
        c = run.cond.get(rule)
        now = time.time()
        if c is None:
            aid = self.storage.add_line_alarm(run.mid, now, level, rule, message, value)
            run.cond[rule] = {"level": level, "message": message, "since": now, "alarm_id": aid, "acked": False}
            self._notify(run, {"id": aid, "t": now, "level": level, "rule": rule, "message": message, "value": value})
            return
        c["message"] = message
        if LEVEL_RANK[level] > LEVEL_RANK[c["level"]]:      # Eskalation gelb -> rot: neu melden
            c["level"] = level
            if not c.get("acked"):                          # die gelbe Meldung ist damit erledigt
                self.storage.ack_line_alarm(c["alarm_id"], "eskaliert zu Eingreifen", "System")
            aid = self.storage.add_line_alarm(run.mid, now, level, rule, message, value)
            c.update(alarm_id=aid, acked=False, since=now)
            self._notify(run, {"id": aid, "t": now, "level": level, "rule": rule, "message": message, "value": value})
        else:
            self.storage.touch_line_alarm(c["alarm_id"], now, message)

    def _raise_once(self, run: Run, rule: str, level: str, message: str, value: Optional[float]) -> None:
        now = time.time()
        aid = self.storage.add_line_alarm(run.mid, now, level, rule, message, value, active=False)
        self._notify(run, {"id": aid, "t": now, "level": level, "rule": rule, "message": message, "value": value})

    def _clear(self, run: Run, rule: str) -> None:
        if run.cond.pop(rule, None) is not None:
            self.storage.line_alarm_inactive(run.mid, rule)

    def ack(self, alarm_id: int, note: str, by: str = "") -> dict[str, Any]:
        with self.lock:
            a = self.storage.ack_line_alarm(alarm_id, note.strip(), by.strip())
            if a is None:
                raise KeyError(alarm_id)
            if self.run:
                for c in self.run.cond.values():
                    if c["alarm_id"] == alarm_id:
                        c["acked"] = True
            self.publish("line_ack", a)
            return a

    def _notify(self, run: Run, alarm: dict[str, Any]) -> None:
        alarm = {**alarm, "measurement_id": run.mid, "recipe": run.r["name"], "batch": run.batch["name"]}
        self.publish("line_alarm", alarm)
        threading.Thread(target=self._send_push, args=(alarm,), daemon=True).start()

    def test_alarm(self, level: str) -> dict[str, Any]:
        alarm = {"id": 0, "t": time.time(), "level": level, "rule": "test", "test": True,
                 "message": "Testmeldung: So sieht eine " + ("Warnung" if level == "warn" else "Eingriffsmeldung") + " aus.",
                 "recipe": self.run.r["name"] if self.run else "", "batch": self.run.batch["name"] if self.run else ""}
        self.publish("line_alarm", alarm)
        return {"push": self._send_push(alarm), "alarm": alarm}

    def _send_push(self, alarm: dict[str, Any]) -> str:
        line = self.config.get("line") or {}
        results = []
        url = (line.get("ntfy_url") or "").strip()
        min_level = line.get("push_level", "warn")
        if url and LEVEL_RANK.get(alarm["level"], 0) >= LEVEL_RANK.get(min_level, 1):
            results.append(self._ntfy(url, (line.get("ntfy_token") or "").strip(), alarm))
        hook = (self.config.get("webhook_url") or "").strip()
        if hook:
            results.append(_post_json(hook, {"type": "line_alarm", **alarm}, {}))
        status = "; ".join(results) if results else "kein Push eingerichtet"
        self.notify_log.appendleft({"t": time.time(), "level": alarm["level"], "status": status})
        return status

    def _ntfy(self, url: str, token: str, alarm: dict[str, Any]) -> str:
        p = urllib.parse.urlparse(url)
        topic = p.path.strip("/")
        if not p.scheme or not topic:
            return "ntfy: Adresse unvollständig (z. B. https://ntfy.sh/mein-thema)"
        act = alarm["level"] == "act"
        body = {"topic": topic, "title": ("EINGREIFEN – " if act else "Warnung – ") + (alarm.get("recipe") or "Linie"),
                "message": alarm["message"] + (f"\nCharge {alarm['batch']}" if alarm.get("batch") else ""),
                "priority": 5 if act else 4, "tags": ["rotating_light" if act else "warning"]}
        phone = self.phone_url()
        if phone:
            body["click"] = phone
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return "ntfy: " + _post_json(f"{p.scheme}://{p.netloc}", body, headers)

    # -- Zeitgesteuert: Chargen nach Zeit, Sensor weg --------------------------------------------

    def _tick_loop(self) -> None:
        while not self._stop.wait(1.0):
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                log.exception("Linie")

    def tick(self) -> None:
        with self.lock:
            run = self.run
            if not run:
                return
            now = time.time()
            r = run.r
            if r["batch_mode"] == "time" and now - run.batch["t_start"] >= float(r["batch_minutes"]) * 60:
                self._close_batch(run, now, reopen=True)
            st = self.devices.devices.get(r["device_id"])
            if st is None or st.status != "verbunden":
                self._set(run, "signal", "act", f"Sensor {st.info.name if st else r['device_id']} liefert keine Werte "
                          "– Verbindung prüfen")
            else:
                self._clear(run, "signal")

    # -- Zustand für Oberfläche und Handy --------------------------------------------------------

    def state(self, full: bool = False) -> dict[str, Any]:
        with self.lock:
            run = self.run
            base = {"running": run is not None, "recipes": [{"id": r["id"], "name": r["name"]} for r in self.recipes()]}
            if not run:
                return {**base, "status": "off"}
            r = run.r
            vals = [p[2] for p in list(run.parts)[-PPK_WINDOW:]]
            ppk = capability(vals, float(r["lsl"]), float(r["usl"])) if len(vals) >= 30 else None
            cpk = (capability([g["mean"] for g in run.subgroups[run.vorlauf_from:]] or vals, float(r["lsl"]), float(r["usl"]),
                              sigma=run.limits["sigma"]) if run.limits else None)
            open_alarms = sorted(self.storage.line_alarms(run.mid, open_only=True),       # rot zuerst, dann neueste
                                 key=lambda a: (-LEVEL_RANK.get(a["level"], 0), -a["t"]))
            active = max((c["level"] for c in run.cond.values()), key=lambda x: LEVEL_RANK[x], default="ok")
            # Die Ampel bleibt stehen, bis die Meldung quittiert ist – ein kurzer NIO-Schub geht sonst unter
            pending = max((a["level"] for a in open_alarms), key=lambda x: LEVEL_RANK.get(x, 0), default="ok")
            level = max(active, pending, key=lambda x: LEVEL_RANK.get(x, 0))
            b = run.batch
            pre = len(run.subgroups) - run.vorlauf_from
            conds = sorted(({"rule": k, **{kk: vv for kk, vv in v.items()}} for k, v in run.cond.items()),
                           key=lambda c: -LEVEL_RANK[c["level"]])
            out = {**base, "status": level, "active_status": active, "id": run.mid, "started": run.started,
                   "recipe": {k: r[k] for k in ("id", "name", "unit", "decimals", "nominal", "lsl", "usl", "subgroup_n",
                                                "vorlauf", "p0", "batch_mode", "batch_size", "batch_minutes", "device_id")},
                   "phase": ("regelung" if run.limits else "vorlauf"),
                   "vorlauf_done": min(pre, int(r["vorlauf"])) if not run.limits else int(r["vorlauf"]),
                   "limits": run.limits, "conditions": conds,
                   "open_alarms": open_alarms,
                   "kpis": {"parts": run.n_parts, "nio": run.n_nio, "ppk": ppk, "cpk": cpk,
                            "last": run.parts[-1][2] if run.parts else None, "last_ok": run.parts[-1][3] if run.parts else None,
                            "since_last_part_s": time.time() - run.last_part_t},
                   "batch": {"idx": b["idx"], "name": b["name"], "parts": b["parts"], "nio": b["nio"],
                             "t_start": b["t_start"], "pct": 100 * b["nio"] / b["parts"] if b["parts"] else 0.0},
                   "prognosis": run.prognosis,
                   "subgroups": [[g["i"], g["t"], g["mean"], g["s"]] for g in run.subgroups[-80:]],
                   "parts": [[p[0], p[1], p[2], p[3]] for p in list(run.parts)[-40:]]}
            if full:
                out["batches"] = self.storage.line_batches(run.mid)
                out["notify_log"] = list(self.notify_log)
            return out

    # -- Auswertung einer (auch beendeten) Linienprüfung ------------------------------------------

    def summary(self, mid: str) -> dict[str, Any]:
        m = self.storage.measurement(mid) or {}
        r = {**RECIPE_DEFAULTS, **((m.get("config") or {}).get("recipe") or {})}
        parts = self.storage.line_parts(mid)
        vals = [p["value"] for p in parts]
        nio = sum(not p["ok"] for p in parts)
        alarms = self.storage.line_alarms(mid)
        acts = sum(a["level"] == "act" for a in alarms)
        warns = sum(a["level"] == "warn" for a in alarms)
        limits = (m.get("config") or {}).get("limits")
        ppk = capability(vals, float(r["lsl"]), float(r["usl"])) if len(vals) >= 10 else None
        cpk = capability(vals, float(r["lsl"]), float(r["usl"]), sigma=limits["sigma"]) if limits and vals else None
        verdict = "red" if acts or (ppk is not None and ppk < 1.0) else "yellow" if warns or (
            ppk is not None and ppk < float(r["ppk_min"])) else "green"
        return {"verdict": verdict, "parts": len(parts), "nio": nio, "nio_pct": 100 * nio / len(parts) if parts else 0.0,
                "ppk": ppk, "cpk": cpk, "alarms_act": acts, "alarms_warn": warns,
                "alarms_open": sum(a["ack_t"] is None for a in alarms), "batches": len(self.storage.line_batches(mid)),
                "series": [], "events": acts + warns}


def validate_recipe(data: dict[str, Any]) -> dict[str, Any]:
    r = {**RECIPE_DEFAULTS, **{k: v for k, v in data.items() if k in RECIPE_DEFAULTS}}
    r["name"] = str(r["name"]).strip()
    if not r["name"]:
        raise ValueError("Bitte einen Namen für den Bauteiltyp angeben")
    if not r["id"]:
        base = "rz-" + "".join(ch if ch.isalnum() else "-" for ch in r["name"].lower()).strip("-")
        r["id"] = base[:40]
    if not r["device_id"] or not r["channel_id"]:
        raise ValueError("Bitte Sensor und Messwert wählen")
    try:
        for k in ("nominal", "lsl", "usl", "trigger_level", "min_part_s", "trim", "p0", "ppk_min", "batch_minutes"):
            r[k] = float(str(r[k]).replace(",", "."))
        for k in ("subgroup_n", "vorlauf", "batch_size", "decimals", "nio_in_row"):
            r[k] = int(float(str(r[k]).replace(",", ".")))
        for k in ("belt_distance", "fixed_center", "fixed_sigma", "prognosis_min"):
            r[k] = None if r[k] in (None, "") else float(str(r[k]).replace(",", "."))
    except (TypeError, ValueError) as exc:
        raise ValueError("Bitte nur Zahlen in den Zahlenfeldern eintragen") from exc
    if not r["lsl"] < r["usl"]:
        raise ValueError("Die untere Toleranzgrenze muss kleiner als die obere sein")
    if not 2 <= r["subgroup_n"] <= 10:
        raise ValueError("Stichprobengröße bitte zwischen 2 und 10 (üblich: 5)")
    if not 5 <= r["vorlauf"] <= 100:
        raise ValueError("Vorlauf bitte zwischen 5 und 100 Stichproben (üblich: 20–25)")
    if not 0 < r["p0"] < 0.5:
        raise ValueError("Erlaubte NIO-Quote bitte als Anteil angeben, z. B. 0,005 für 0,5 %")
    if r["measure"] == "height" and r["belt_distance"] is None:
        raise ValueError("Für die Höhe über dem Band bitte den Abstand Sensor–Band angeben")
    if r["limits_mode"] == "fixed" and not r["fixed_sigma"]:
        raise ValueError("Für feste Grenzen bitte die Prozessstreuung σ angeben")
    r["trigger_above"] = bool(r["trigger_above"])
    r["notify_each_nio"] = bool(r["notify_each_nio"])
    if r["feature"] not in ("mean", "max", "min"):
        r["feature"] = "mean"
    if r["batch_mode"] not in ("count", "time", "manual"):
        r["batch_mode"] = "count"
    return r


def _post_json(url: str, body: dict[str, Any], headers: dict[str, str]) -> str:
    req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False, default=str).encode("utf-8"),
                                 method="POST", headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=6) as res:
            return f"gesendet ({res.status})"
    except urllib.error.HTTPError as exc:
        return f"Fehler {exc.code}"
    except (urllib.error.URLError, OSError) as exc:
        return f"nicht erreichbar ({getattr(exc, 'reason', exc)})"


# ---------------------------------------------------------------------------
# Chargenbericht (HTML, druckbar als PDF)
# ---------------------------------------------------------------------------

RULE_NAMES = {"lage_eg": "Eingriffsgrenze", "lage_2v3": "2 von 3 außerhalb Warngrenze", "lage_wg": "Warngrenze",
              "lauf": "Lauf", "trend": "Trend", "streuung": "Streuung", "ppk": "Prozessleistung", "nio_quote": "NIO-Quote Charge",
              "nio_folge": "NIO in Folge", "prognose": "Prognose", "signal": "Sensor", "test": "Test"}


def svg_control_chart(points: list[tuple[int, float]], lines: list[tuple[float, str, str, bool]], unit: str, d: int,
                      title: str, width: int = 900, height: int = 260, mark: Optional[Callable[[float], str]] = None,
                      floor: Optional[float] = None) -> str:
    if not points:
        return '<p class="muted">Noch keine Stichproben.</p>'
    ys = [v for _, v in points] + [y for y, *_ in lines]
    lo, hi = min(ys), max(ys)
    pad = (hi - lo) * 0.08 or 1e-3
    lo, hi = lo - pad, hi + pad
    if floor is not None:
        lo = max(lo, floor)
    L, T, W, H = 70, 18, width - 150, height - 46
    n = max(len(points), 2)
    x = lambda i: L + (i - 0.5) / n * W            # noqa: E731
    y = lambda v: T + (hi - v) / (hi - lo) * H     # noqa: E731
    parts = [f'<svg class="chart" viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" font-size="11" '
             'font-family="Inter, Segoe UI, sans-serif">', f'<text x="{L}" y="12" fill="#374151" font-weight="600">{html.escape(title)}</text>']
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        parts.append(f'<line x1="{L}" x2="{L + W}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="#f1f3f5"/>'
                     f'<text x="{L - 6}" y="{y(v) + 4:.1f}" text-anchor="end" fill="#6b7280">{_de(v, d + 1)}</text>')
    for val, label, color, dashed in lines:
        dash = ' stroke-dasharray="6 4"' if dashed else ""
        parts.append(f'<line x1="{L}" x2="{L + W}" y1="{y(val):.1f}" y2="{y(val):.1f}" stroke="{color}" stroke-width="1.3"'
                     f'{dash}/>'
                     f'<text x="{L + W + 6}" y="{y(val) + 4:.1f}" fill="{color}">{html.escape(label)} {_de(val, d + 1)}</text>')
    step = max(1, n // 12)
    for i, _ in points[::step]:
        parts.append(f'<text x="{x(i):.1f}" y="{height - 10}" text-anchor="middle" fill="#6b7280">{i}</text>')
    parts.append('<path d="' + " ".join(f"{'M' if k == 0 else 'L'}{x(i):.1f},{y(v):.1f}" for k, (i, v) in enumerate(points))
                 + '" fill="none" stroke="#5f6368" stroke-width="1"/>')
    for i, v in points:
        parts.append(f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="2.6" fill="{mark(v) if mark else "#c4161c"}"/>')
    parts.append(f'<text x="{L}" y="{height - 26}" fill="#9ca3af"> </text><text x="{L + W}" y="{height - 1}" text-anchor="end" '
                 f'fill="#9ca3af">Stichprobe Nr. · {html.escape(unit)}</text></svg>')
    return "".join(parts)


def report_html(storage: Storage, mid: str, summary: dict[str, Any], report_cfg: dict[str, Any]) -> str:
    m = storage.measurement(mid)
    if m is None:
        raise KeyError(mid)
    r = {**RECIPE_DEFAULTS, **((m.get("config") or {}).get("recipe") or {})}
    limits = (m.get("config") or {}).get("limits")
    d, u = int(r["decimals"]), r["unit"]
    parts = storage.line_parts(mid)
    sgs = make_subgroups([(p["t"], p["value"]) for p in parts], int(r["subgroup_n"]))
    batches = storage.line_batches(mid)
    alarms = storage.line_alarms(mid)
    e = html.escape
    color = summary["verdict"]
    headline = {"green": "Prozess stabil und fähig", "yellow": "Im Blick behalten", "red": "Eingriff war nötig"}[color]
    lines = [(float(r["usl"]), "OSG", "#111827", False), (float(r["lsl"]), "USG", "#111827", False)]
    if limits:
        lines = [(limits["ucl"], "OEG", "#c4161c", False), (limits["uwl"], "OWG", "#e8730c", True),
                 (limits["center"], "M", "#16a34a", True), (limits["lwl"], "UWG", "#e8730c", True),
                 (limits["lcl"], "UEG", "#c4161c", False)]

    def mark(v: float) -> str:
        if not limits:
            return "#5f6368"
        return "#c4161c" if v > limits["ucl"] or v < limits["lcl"] else "#e8730c" if v > limits["uwl"] or v < limits["lwl"] else "#16a34a"

    chart_x = svg_control_chart([(g["i"], g["mean"]) for g in sgs][-150:], lines, u, d, "Mittelwertkarte (x̄)", mark=mark)
    chart_s = ""
    if limits:
        chart_s = svg_control_chart([(g["i"], g["s"]) for g in sgs if g["s"] is not None][-150:],
                                    [(limits["s_ucl"], "OEG", "#c4161c", False), (limits["s_center"], "s̄", "#16a34a", True)],
                                    u, d, "Streuungskarte (s)", height=200,
                                    mark=lambda v: "#c4161c" if v > limits["s_ucl"] else "#16a34a", floor=0.0)
    kpis = [("Teile", str(summary["parts"])), ("davon NIO", f"{summary['nio']} ({_de(summary['nio_pct'], 2)} %)"),
            ("Ppk (Prozessleistung)", _de(summary["ppk"], 2)), ("Cpk (aus Regelkarte)", _de(summary["cpk"], 2)),
            ("Eingriffe", str(summary["alarms_act"])), ("Warnungen", str(summary["alarms_warn"]))]
    vstyle = {"green": "#16a34a", "yellow": "#d97706", "red": "#c4161c"}
    batch_rows = "".join(
        f'<tr><td>{e(b["name"])}</td><td>{datetime.fromtimestamp(b["t_start"]).strftime("%d.%m. %H:%M")} – {_clock(b["t_end"])}</td>'
        f'<td class="r">{b["parts"]}</td><td class="r">{b["nio"]}</td><td class="r">{_de(100 * b["nio"] / b["parts"], 2) if b["parts"] else "–"} %</td>'
        f'<td class="r">{_de(b["mean"], d + 1)}</td><td class="r">{_de(b["ppk"], 2)}</td>'
        f'<td><span class="dot" style="background:{vstyle[b["verdict"]]}"></span></td></tr>' for b in batches)
    alarm_rows = "".join(
        f'<tr><td>{_clock(a["t"])}</td><td><b style="color:{"#c4161c" if a["level"] == "act" else "#d97706"}">'
        f'{"Eingreifen" if a["level"] == "act" else "Warnung"}</b></td><td>{e(RULE_NAMES.get(a["rule"], a["rule"]))}</td>'
        f'<td>{e(a["message"])}</td><td>{(_clock(a["ack_t"]) + " " + e(a["ack_by"] or "") + ": " + e(a["ack_note"] or "")) if a["ack_t"] else "<i>nicht quittiert</i>"}</td></tr>'
        for a in alarms if a["rule"] != "test")
    lim_text = (f'Mittellinie {_de(limits["center"], d + 1)}, Warngrenzen {_de(limits["lwl"], d + 1)} / {_de(limits["uwl"], d + 1)}, '
                f'Eingriffsgrenzen {_de(limits["lcl"], d + 1)} / {_de(limits["ucl"], d + 1)} {e(u)} – '
                f'{"aus Vorlauf berechnet" if limits["source"] == "vorlauf" else "fest vorgegeben"}, σ = {_de(limits["sigma"], d + 2)}'
                if limits else "Grenzen noch nicht berechnet (Vorlauf nicht abgeschlossen).")
    company = e(report_cfg.get("company") or "")
    return f"""<!DOCTYPE html><html lang="de"><head><meta charset="utf-8"><title>{e(m['name'])}</title>
<style>
@page {{ size: A4 landscape; margin: 12mm; }}
body {{ font-family: Inter, "Segoe UI", Arial, sans-serif; color: #111827; margin: 0; font-size: 12px; }}
.toolbar {{ border-top: 4px solid #c4161c; padding: 10px 18px; display: flex; justify-content: space-between; align-items: center; background: #fafafa; }}
.toolbar b {{ color: #c4161c; }} main {{ padding: 14px 22px; }} h1 {{ font-size: 22px; margin: 6px 0 2px; }} h2 {{ font-size: 15px; margin: 18px 0 6px; }}
.muted {{ color: #6b7280; }} .verdict {{ display: flex; gap: 12px; align-items: center; border: 1px solid #e5e7eb; border-left: 6px solid {vstyle[color]}; padding: 10px 14px; border-radius: 6px; margin: 12px 0; }}
.verdict b {{ font-size: 18px; }} .kpis {{ display: grid; grid-template-columns: repeat(6, 1fr); gap: 8px; }}
.kpis div {{ border: 1px solid #e5e7eb; border-radius: 6px; padding: 8px 10px; }} .kpis span {{ display: block; color: #6b7280; font-size: 11px; }} .kpis b {{ font-size: 18px; }}
table {{ width: 100%; border-collapse: collapse; }} th, td {{ text-align: left; padding: 5px 6px; border-bottom: 1px solid #eef0f3; vertical-align: top; }}
th {{ font-size: 11px; color: #6b7280; font-weight: 600; }} .r {{ text-align: right; font-variant-numeric: tabular-nums; }}
.dot {{ display: inline-block; width: 10px; height: 10px; border-radius: 50%; }} svg.chart {{ width: 100%; height: auto; }}
@media print {{ .noprint {{ display: none; }} }}
</style></head><body>
<div class="toolbar"><span><b>Sensor Cockpit</b> · Chargenbericht Linienprüfung {('· ' + company) if company else ''}</span>
<button class="noprint" onclick="print()">Drucken / als PDF speichern</button></div>
<main>
<h1>{e(m['name'])}</h1>
<div class="muted">{e(r['name'])} · Nennmaß {_de(float(r['nominal']), d)} {e(u)} · Toleranz {_de(float(r['lsl']), d)} … {_de(float(r['usl']), d)} {e(u)}
 · {datetime.fromtimestamp(m['started']).strftime('%d.%m.%Y %H:%M')} – {_clock(m['ended']) if m.get('ended') else 'läuft'}</div>
<div class="verdict"><span class="dot" style="width:16px;height:16px;background:{vstyle[color]}"></span><div><b>{headline}</b><br>
{summary['parts']} Teile geprüft, {summary['nio']} NIO, {summary['alarms_act']} Eingriff(e), {summary['alarms_warn']} Warnung(en), {summary['batches']} Charge(n).</div></div>
<div class="kpis">{''.join(f'<div><span>{k}</span><b>{v}</b></div>' for k, v in kpis)}</div>
<h2>Qualitätsregelkarte</h2><p class="muted">Stichproben zu je {int(r['subgroup_n'])} Teilen. {lim_text}</p>
{chart_x}{chart_s}
<h2>Chargen</h2>
{f'<table><thead><tr><th>Charge</th><th>Zeitraum</th><th class="r">Teile</th><th class="r">NIO</th><th class="r">NIO-Quote</th><th class="r">Mittelwert</th><th class="r">Ppk</th><th>Bewertung</th></tr></thead><tbody>{batch_rows}</tbody></table>' if batch_rows else '<p class="muted">Keine abgeschlossene Charge.</p>'}
<p class="muted">Erlaubte NIO-Quote {_de(100 * float(r['p0']), 2)} %. Rot: NIO-Anteil statistisch klar über der erlaubten Quote (3σ) oder Ppk unter 1,00; gelb: auffällig (2σ) oder Ppk unter {_de(float(r['ppk_min']), 2)}.</p>
<h2>Meldungen und Maßnahmen</h2>
{f'<table><thead><tr><th>Zeit</th><th>Stufe</th><th>Regel</th><th>Meldung</th><th>Quittiert / Maßnahme</th></tr></thead><tbody>{alarm_rows}</tbody></table>' if alarm_rows else '<p class="muted">Keine Meldungen.</p>'}
<p class="muted" style="margin-top:18px">Regeln nach Shewhart (DIN ISO 7870-2): außerhalb Eingriffsgrenze (±3σ) oder 2 von 3 außerhalb Warngrenze (±2σ) → eingreifen;
außerhalb Warngrenze, 7 in Folge auf einer Seite (Lauf) oder 7 in Folge steigend/fallend (Trend) → warnen. Ppk über die letzten {PPK_WINDOW} Teile, Cpk mit σ aus der Regelkarte.
Erstellt {datetime.now().strftime('%d.%m.%Y %H:%M')}{(' von ' + e(report_cfg.get('author'))) if report_cfg.get('author') else ''}.</p>
</main></body></html>"""
