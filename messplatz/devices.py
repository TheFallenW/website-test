"""Sensoren finden, verbinden, Messwerte aufbereiten und an alle Interessenten verteilen.

Ablauf je Sensor (eigener Thread): öffnen -> lesen -> aufbereiten -> Puffer + Zuhörer.
Bricht die Verbindung ab (Stecker gezogen), wird alle paar Sekunden neu verbunden.

Aufbereitung in Software (wie sensorTOOL "Signalverarbeitung"), für jeden Sensor gleich:
* Mittelung: gleitender Mittelwert über N Werte
* Unterabtastung: nur jeden N-ten Wert weitergeben
* Nullpunkt (Mastern): aktueller Wert wird zu 0 bzw. zu einem Sollwert
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from typing import Any, Callable, Optional

from .config import Config
from .drivers import DRIVERS, CalcDriver, DemoDriver, Driver, DriverError, MedaqlibDriver, ThermoCTDriver
from .drivers import medaqlib as medaqlib_mod
from .model import DeviceInfo
from .stats import decimate_minmax, summarize

log = logging.getLogger("messplatz.devices")

BUFFER_S = 600            # so viel Verlauf hält die Live-Ansicht im Speicher (10 min)
RECONNECT_S = 3.0

Listener = Callable[[str, list], None]     # (device_id, [(t, {ch: value})])


class EventBus:
    """Verteilt Nachrichten (Sensor gefunden, Ereignis, Messung fertig ...) an alle Browserfenster."""

    def __init__(self) -> None:
        self._subs: list[queue.Queue] = []
        self._lock = threading.Lock()

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=500)
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def publish(self, kind: str, data: Any) -> None:
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait({"type": kind, "data": data})
            except queue.Full:
                pass


class DeviceState:
    def __init__(self, info: DeviceInfo, driver: Driver, processing: dict[str, Any]) -> None:
        self.info = info
        self.driver = driver
        self.status = "verbindet"
        self.error: Optional[str] = None
        self.connected_since: Optional[float] = None
        self.last_data: Optional[float] = None
        self.stop = threading.Event()
        self.thread: Optional[threading.Thread] = None
        self.lock = threading.RLock()
        self.averaging = int(processing.get("averaging", 1) or 1)
        self.subsample = int(processing.get("subsample", 1) or 1)
        self.offsets: dict[str, float] = dict(processing.get("offsets") or {})
        self.targets: dict[str, float] = dict(processing.get("targets") or {})
        self.limits: dict[str, dict[str, Optional[float]]] = dict(processing.get("limits") or {})
        self.buffers: dict[str, deque] = {}
        self.stats: dict[str, dict[str, Any]] = {}
        self._avg: dict[str, deque] = {}
        self._sub_count = 0
        self.settings_cache: list[dict[str, Any]] = []
        self.reset_buffers()

    def reset_buffers(self) -> None:
        maxlen = int(max(self.info.rate_hz, 10) * BUFFER_S)
        with self.lock:
            self.buffers = {c.id: deque(maxlen=min(maxlen, 300_000)) for c in self.info.channels}
            self._avg = {c.id: deque(maxlen=max(1, self.averaging)) for c in self.info.channels}
            self.reset_stats()

    def reset_stats(self) -> None:
        with self.lock:
            self.stats = {c.id: {"min": None, "max": None, "sum": 0.0, "n": 0, "invalid": 0, "last": None,
                                 "since": time.time()} for c in self.info.channels}

    def processing(self) -> dict[str, Any]:
        return {"averaging": self.averaging, "subsample": self.subsample, "offsets": self.offsets,
                "targets": self.targets, "limits": self.limits}

    def process(self, frames: list) -> list:
        """Rohwerte -> aufbereitete Werte (Mittelung, Unterabtastung, Nullpunkt)."""
        out = []
        with self.lock:
            for t, values in frames:
                averaged: dict[str, Optional[float]] = {}
                for ch, v in values.items():
                    if ch not in self._avg:
                        continue
                    if v is None:
                        self._avg[ch].clear()
                        averaged[ch] = None
                        continue
                    self._avg[ch].append(v)
                    averaged[ch] = sum(self._avg[ch]) / len(self._avg[ch])
                self._sub_count += 1
                if self._sub_count < self.subsample:
                    continue
                self._sub_count = 0
                final: dict[str, Optional[float]] = {}
                for ch, v in averaged.items():
                    if v is not None and ch in self.offsets:
                        v = v - self.offsets[ch] + self.targets.get(ch, 0.0)
                    final[ch] = v
                    self.buffers[ch].append((t, v))
                    st = self.stats[ch]
                    st["last"] = v
                    if v is None:
                        st["invalid"] += 1
                        continue
                    st["n"] += 1
                    st["sum"] += v
                    st["min"] = v if st["min"] is None else min(st["min"], v)
                    st["max"] = v if st["max"] is None else max(st["max"], v)
                out.append((t, final))
        return out

    def public(self) -> dict[str, Any]:
        with self.lock:
            channels = {}
            for c in self.info.channels:
                st = self.stats.get(c.id, {})
                n = st.get("n", 0)
                channels[c.id] = {
                    "last": st.get("last"), "min": st.get("min"), "max": st.get("max"),
                    "mean": (st["sum"] / n) if n else None,
                    "p2p": (st["max"] - st["min"]) if n else None,
                    "invalid": st.get("invalid", 0), "n": n, "since": st.get("since"),
                    "zeroed": c.id in self.offsets,
                    "limits": self.limits.get(c.id) or {},
                }
            return {**self.info.public(), "status": self.status, "error": self.error,
                    "invalid_reason": self.driver.last_invalid_reason,
                    "connected_since": self.connected_since, "last_data": self.last_data,
                    "processing": self.processing(), "live": channels, "settings": self.settings_cache}


class DeviceManager:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.bus = EventBus()
        self.devices: dict[str, DeviceState] = {}
        self.listeners: list[Listener] = []
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._search_now = threading.Event()
        self.last_search: Optional[float] = None
        self.searching = False
        self.search_log: list[str] = []
        CalcDriver.manager = self

    # -- Lebenszyklus ---------------------------------------------------------------

    def start(self) -> None:
        threading.Thread(target=self._discovery_loop, name="sensorsuche", daemon=True).start()

    def shutdown(self) -> None:
        self._stop.set()
        with self._lock:
            states = list(self.devices.values())
        for st in states:
            st.stop.set()
        for st in states:
            if st.thread:
                st.thread.join(timeout=2)
            st.driver.close()

    def search_now(self) -> None:
        self._search_now.set()

    # -- Suche ------------------------------------------------------------------------

    def _discovery_loop(self) -> None:
        while not self._stop.is_set():
            self.search_once()
            self._search_now.wait(float(self.config.get("search_interval_s", 5)))
            self._search_now.clear()

    def search_once(self) -> list[DeviceInfo]:
        cfg = self.config.public()
        found: list[DeviceInfo] = []
        notes: list[str] = []
        self.searching = True
        self.bus.publish("search", {"running": True})
        try:
            found += list(DemoDriver.discover(cfg))
            try:
                with self._lock:
                    busy = {s.info.address.get("ip") for s in self.devices.values()
                            if s.info.driver == "medaqlib" and s.status == "verbunden"}
                found += [d for d in MedaqlibDriver.discover(cfg) if d.address.get("ip") not in busy]
            except DriverError as exc:
                notes.append(f"Laser/kapazitiv (MEDAQLib): {exc}")
            except Exception as exc:  # noqa: BLE001 - Suche darf nie abstürzen
                log.exception("MEDAQLib-Suche")
                notes.append(f"Laser/kapazitiv (MEDAQLib): {exc}")
            with self._lock:
                known_thermo = {s.info.id for s in self.devices.values() if s.info.driver == "thermo_ct"}
            found += [d for d in ThermoCTDriver.discover(
                {**cfg, "thermo_sensors": [e for e in cfg.get("thermo_sensors", [])
                                           if ThermoCTDriver.entry_info(e).id not in known_thermo]})]
            found += list(CalcDriver.discover(cfg))
            # eingetragene Thermo-Sensoren sind immer bekannt, auch wenn gerade nicht erreichbar
            for entry in cfg.get("thermo_sensors", []):
                info = ThermoCTDriver.entry_info(entry)
                if info.id not in {d.id for d in found} and info.id not in known_thermo:
                    found.append(info)
        finally:
            self.searching = False
        names = cfg.get("device_names") or {}
        for info in found:
            if info.id in names:
                info.name = names[info.id]
            self._add(info, cfg)
        if not cfg.get("demo", True):
            for dev_id in [d for d, s in self.devices.items() if s.info.demo]:
                self.remove(dev_id)
        self.last_search = time.time()
        self.search_log = notes
        self.bus.publish("search", {"running": False, "notes": notes, "t": self.last_search})
        return found

    def _add(self, info: DeviceInfo, cfg: dict[str, Any]) -> None:
        with self._lock:
            if info.id in self.devices:
                return
            driver = DRIVERS[info.driver](info)
            processing = (cfg.get("device_processing") or {}).get(info.id, {})
            st = DeviceState(info, driver, processing)
            self.devices[info.id] = st
            st.thread = threading.Thread(target=self._run, args=(st,), name=f"sensor-{info.id}", daemon=True)
            st.thread.start()
        log.info("Sensor gefunden: %s (%s)", info.name, info.connection)
        self.bus.publish("device", {"id": info.id, "event": "added", "name": info.name})

    def remove(self, dev_id: str) -> None:
        with self._lock:
            st = self.devices.pop(dev_id, None)
        if st is None:
            return
        st.stop.set()
        self.bus.publish("device", {"id": dev_id, "event": "removed", "name": st.info.name})

    # -- Erfassung ----------------------------------------------------------------------

    def _set_status(self, st: DeviceState, status: str, error: Optional[str] = None) -> None:
        changed = st.status != status
        st.status, st.error = status, error
        if changed:
            if status == "verbunden":
                st.connected_since = time.time()
            self.bus.publish("device", {"id": st.info.id, "event": status, "name": st.info.name, "error": error})

    def _run(self, st: DeviceState) -> None:
        while not st.stop.is_set():
            try:
                self._set_status(st, "verbindet")
                st.driver.open()
                st.reset_buffers()
                try:
                    st.settings_cache = [s.public() for s in st.driver.settings()]
                except DriverError:
                    st.settings_cache = []
                self._set_status(st, "verbunden")
                while not st.stop.is_set():
                    frames = st.driver.read()
                    if frames:
                        st.last_data = time.time()
                        processed = st.process(frames)
                        if processed:
                            for listener in list(self.listeners):
                                try:
                                    listener(st.info.id, processed)
                                except Exception:  # noqa: BLE001
                                    log.exception("Zuhörer-Fehler")
                    st.stop.wait(0.02)
            except DriverError as exc:
                self._set_status(st, "getrennt", str(exc))
            except Exception as exc:  # noqa: BLE001
                log.exception("Sensor %s", st.info.id)
                self._set_status(st, "fehler", str(exc))
            finally:
                st.driver.close()
            st.stop.wait(RECONNECT_S)
        st.driver.close()

    # -- Abfragen und Bedienung ----------------------------------------------------------

    def get(self, dev_id: str) -> DeviceState:
        with self._lock:
            if dev_id not in self.devices:
                raise KeyError(f"Sensor {dev_id} ist nicht bekannt")
            return self.devices[dev_id]

    def public(self) -> list[dict[str, Any]]:
        with self._lock:
            states = list(self.devices.values())
        order = {"laser": 0, "capacitive": 1, "thermo": 2, "calc": 3}
        return [s.public() for s in sorted(states, key=lambda s: (s.info.demo, order.get(s.info.kind, 9),
                                                                   s.info.name))]

    def status(self) -> dict[str, Any]:
        return {"searching": self.searching, "last_search": self.last_search, "notes": self.search_log,
                "medaqlib": medaqlib_mod.library_status()}

    def _save_processing(self, st: DeviceState) -> None:
        self.config.set_nested("device_processing", st.info.id, st.processing())

    def set_processing(self, dev_id: str, averaging: Optional[int] = None, subsample: Optional[int] = None,
                       limits: Optional[dict] = None) -> dict[str, Any]:
        st = self.get(dev_id)
        with st.lock:
            if averaging is not None:
                st.averaging = max(1, min(int(averaging), 10_000))
                st._avg = {c: deque(maxlen=st.averaging) for c in st._avg}
            if subsample is not None:
                st.subsample = max(1, min(int(subsample), 10_000))
            if limits is not None:
                for ch, lim in limits.items():
                    st.limits[ch] = {"low": _num(lim.get("low")), "high": _num(lim.get("high"))}
        self._save_processing(st)
        return st.public()

    def zero(self, dev_id: str, channel: Optional[str] = None, target: float = 0.0,
             clear: bool = False) -> dict[str, Any]:
        """Nullpunkt setzen (Mastern): der aktuelle Wert wird zu `target`."""
        st = self.get(dev_id)
        with st.lock:
            channels = [channel] if channel else [c.id for c in st.info.channels]
            for ch in channels:
                if clear:
                    st.offsets.pop(ch, None)
                    st.targets.pop(ch, None)
                    continue
                recent = [v for t, v in list(st.buffers.get(ch, []))[-50:] if v is not None]
                if not recent:
                    raise ValueError("Kein gültiger Messwert, Nullpunkt kann nicht gesetzt werden")
                current = sum(recent) / len(recent)
                raw = current + st.offsets.get(ch, 0.0) - st.targets.get(ch, 0.0)
                st.offsets[ch] = raw
                st.targets[ch] = float(target)
            st.reset_stats()
        self._save_processing(st)
        return st.public()

    def reset_stats(self, dev_id: str) -> None:
        self.get(dev_id).reset_stats()

    def rename(self, dev_id: str, name: str) -> None:
        st = self.get(dev_id)
        st.info.name = name.strip() or st.info.name
        self.config.set_nested("device_names", dev_id, st.info.name)

    def apply_setting(self, dev_id: str, key: str, value: Any) -> dict[str, Any]:
        st = self.get(dev_id)
        st.driver.apply_setting(key, value)
        try:
            st.settings_cache = [s.public() for s in st.driver.settings()]
        except DriverError:
            pass
        return st.public()

    def live(self, dev_id: str, channel: str, since: float, max_points: int = 200) -> list[list]:
        st = self.get(dev_id)
        with st.lock:
            buf = st.buffers.get(channel)
            if not buf:
                return []
            pts = [p for p in buf if p[0] > since] if since > 0 else list(buf)
        return decimate_minmax(pts, max_points)

    def capture(self, dev_id: str, channels: Optional[list[str]] = None, duration_s: float = 1.0) -> dict[str, Any]:
        """Einzelmessung: über duration_s mitteln, Kennzahlen je Kanal zurückgeben."""
        st = self.get(dev_id)
        if st.status != "verbunden":
            raise ValueError(f"{st.info.name} ist nicht verbunden")
        t0 = time.time()
        time.sleep(max(0.05, min(float(duration_s), 60.0)))
        t1 = time.time()
        out: dict[str, Any] = {}
        with st.lock:
            for c in st.info.channels:
                if channels and c.id not in channels:
                    continue
                vals = [v for t, v in st.buffers.get(c.id, []) if t0 <= t <= t1]
                lim = st.limits.get(c.id) or {}
                s = summarize(vals, lim.get("low"), lim.get("high"))
                s["ok"] = None
                if s["mean"] is not None and (lim.get("low") is not None or lim.get("high") is not None):
                    s["ok"] = ((lim.get("low") is None or s["mean"] >= lim["low"]) and
                               (lim.get("high") is None or s["mean"] <= lim["high"]))
                out[c.id] = {**s, "unit": c.unit, "name": c.name, "decimals": c.decimals,
                             "low": lim.get("low"), "high": lim.get("high")}
        return {"device_id": dev_id, "device_name": st.info.name, "t": t1, "duration_s": t1 - t0,
                "invalid_reason": st.driver.last_invalid_reason, "channels": out}

    def inject_demo(self, dev_id: str, kind: str, **params: Any) -> None:
        st = self.get(dev_id)
        if not isinstance(st.driver, DemoDriver):
            raise ValueError("Vorführ-Ereignisse gibt es nur bei Demo-Sensoren")
        st.driver.inject(kind, **params)


def _num(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    return float(value)
