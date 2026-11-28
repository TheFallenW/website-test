"""Demo-Sensoren: realistische Daten ohne Hardware (Laser, kapazitiv, Thermo).

Sie sind überall als "Demo" gekennzeichnet. Für Vorführungen lassen sich Ereignisse
auslösen (Ausschlag, Drift, Signalverlust), damit Messprotokolle etwas zu melden haben.
"""

from __future__ import annotations

import math
import random
import time
from typing import Any, Iterable, Optional

from ..model import Channel, DeviceInfo, Setting
from .base import Driver, DriverError, Frames

RATE_HZ = 200.0

DEMO_DEVICES = {
    "demo-laser": dict(name="Laser oben (Demo)", kind="laser", family="optoNCDT 5500", model="ILD5500-25",
                       serial="DEMO-5500", channels=[Channel("distance", "Abstand", "mm", True, 0.0, 25.0, 3)]),
    "demo-laser-b": dict(name="Laser unten (Demo)", kind="laser", family="optoNCDT 5500", model="ILD5500-25",
                         serial="DEMO-5500-B", channels=[Channel("distance", "Abstand", "mm", True, 0.0, 25.0, 3)]),
    "demo-line": dict(name="Förderband (Demo)", kind="laser", family="optoNCDT 5500", model="ILD5500-100",
                      serial="DEMO-5500-L", channels=[Channel("distance", "Abstand", "mm", True, 0.0, 100.0, 3)]),
    "demo-capa": dict(name="Kapazitiv (Demo)", kind="capacitive", family="capaNCDT 6200", model="DT6220 + CS05",
                      serial="DEMO-6220", channels=[Channel("distance", "Abstand", "µm", True, 0.0, 500.0, 2)]),
    "demo-thermo": dict(name="Thermo (Demo)", kind="thermo", family="thermoMETER CT", model="CT-SF22",
                        serial="DEMO-CT", channels=[
                            Channel("process", "Prozesstemperatur", "°C", True, -50.0, 975.0, 1),
                            Channel("head", "Sensorkopf-Temperatur", "°C", False, -20.0, 180.0, 1),
                            Channel("box", "Elektronik-Temperatur", "°C", False, 0.0, 85.0, 1)]),
}


# Beispiel Dickenmessung: zwei Laser gegenüber, Abstand der Laser zueinander 28 mm.
# Schwingt das Bauteil, ändern sich beide Abstände gegenläufig – die Dicke bleibt ruhig.
DEMO_CALC = {"id": "demo-dicke", "name": "Dicke (Demo)", "unit": "mm", "decimals": 3, "formula": "28 - A - B",
             "sources": {"A": "demo-laser/distance", "B": "demo-laser-b/distance"}}

class Conveyor:
    """Laser 60 mm über einem Förderband, Bolzen mit 12 mm Höhe fahren darunter durch (~1,6 Teile/s).

    Vorführung: "drift" = Werkzeugverschleiß (Höhe steigt langsam), "nio" = ein Ausreißerteil,
    "streuung" = Prozess streut stärker, "stop" = Band steht 20 s, "reset" = alles normal.
    """

    BELT, NOMINAL, SIGMA = 60.0, 12.0, 0.006

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.part: Optional[dict[str, float]] = None
        self.t_next = 0.0
        self.drift_t0: Optional[float] = None
        self.drift_size = 1.0
        self.nio_pending = 0
        self.scatter_until = 0.0
        self.stop_until = 0.0

    def inject(self, kind: str, now: float, size: float = 1.0) -> None:
        if kind == "reset":
            self.drift_t0, self.nio_pending, self.scatter_until, self.stop_until = None, 0, 0.0, 0.0
        elif kind in ("drift", "spike"):
            self.drift_t0, self.drift_size = now, size
        elif kind == "nio":
            self.nio_pending += max(1, int(size))
        elif kind == "streuung":
            self.scatter_until = now + 45
        elif kind in ("stop", "dropout"):
            self.stop_until = now + 20
        else:
            raise DriverError(f"Unbekanntes Demo-Ereignis {kind}")

    def _height(self, t: float) -> float:
        h = self.NOMINAL + self.rng.gauss(0, self.SIGMA * (3.5 if t < self.scatter_until else 1.0))
        if self.drift_t0 is not None:                       # Verschleiß: +0,05 mm in 90 s, dann bleibt es so
            h += 0.05 * self.drift_size * min((t - self.drift_t0) / 90.0, 1.0)
        if self.nio_pending:
            self.nio_pending -= 1
            h += self.rng.choice((-1, 1)) * self.rng.uniform(0.07, 0.12)
        return h

    def sample(self, t: float) -> float:
        g = self.rng.gauss
        if self.part and t > self.part["t1"]:
            self.part = None
        if self.part is None and t >= self.t_next and t >= self.stop_until:
            length = self.rng.uniform(0.28, 0.34)
            self.part = {"t0": t, "t1": t + length, "h": self._height(t)}
            self.t_next = t + length + self.rng.uniform(0.25, 0.4)
        if self.part:
            p = self.part
            frac = (t - p["t0"]) / (p["t1"] - p["t0"])
            edge = min(1.0, frac / 0.08, (1 - frac) / 0.08)    # Kanten: Übergang Band -> Teil
            return self.BELT - p["h"] * max(0.0, edge) + g(0, 0.002)
        return self.BELT + g(0, 0.004)                        # Bandoberfläche


# beide Demo-Laser sehen dasselbe Bauteil: gemeinsame Ereignisse (Stoß, Drift, Signalverlust)
_LASER_EVENTS: list[dict[str, Any]] = []


def demo_devices() -> list[DeviceInfo]:
    from .calc import entry_info
    out = []
    for dev_id, spec in DEMO_DEVICES.items():
        out.append(DeviceInfo(id=dev_id, driver="demo", demo=True, connection="Demo (simuliert)",
                              rate_hz=RATE_HZ, **{k: (list(v) if k == "channels" else v) for k, v in spec.items()}))
    out.append(entry_info(DEMO_CALC, demo=True))
    return out


class DemoDriver(Driver):
    name = "demo"

    def __init__(self, info: DeviceInfo) -> None:
        super().__init__(info)
        self._t_last: Optional[float] = None
        self._rng = random.Random(hash(info.id) & 0xFFFF)
        self._events: list[dict[str, Any]] = _LASER_EVENTS if info.id in ("demo-laser", "demo-laser-b") else []
        self._conveyor = Conveyor(self._rng) if info.id == "demo-line" else None
        self._next_auto = time.time() + self._rng.uniform(20, 40)
        self._values = {"emissivity": 0.95, "transmission": 1.0, "laser_power": "voll"}
        self._phase = self._rng.uniform(0, 6.28)
        self.opened = False

    @classmethod
    def discover(cls, config: dict[str, Any]) -> Iterable[DeviceInfo]:
        return demo_devices() if config.get("demo", True) else []

    def open(self) -> None:
        self.opened = True
        self._t_last = time.time()

    def close(self) -> None:
        self.opened = False

    # -- Vorführ-Ereignisse ---------------------------------------------------------

    def inject(self, kind: str, **params: Any) -> None:
        now = time.time()
        if self._conveyor is not None:
            self._conveyor.inject(kind, now, float(params.get("size", 1.0)))
            return
        if kind not in ("spike", "drift", "dropout", "reset"):
            raise DriverError(f"Unbekanntes Demo-Ereignis {kind}")
        if kind == "reset":
            self._events.clear()
            return
        duration = float(params.get("duration_s", {"spike": 1.5, "drift": 40.0, "dropout": 2.0}[kind]))
        self._events.append({"kind": kind, "t0": now, "t1": now + duration,
                             "size": float(params.get("size", 1.0))})

    def _event_effect(self, t: float, scale: float) -> tuple[float, bool]:
        offset, invalid = 0.0, False
        for ev in self._events:
            if not ev["t0"] <= t <= ev["t1"] + (600 if ev["kind"] == "drift" else 0):
                continue
            age = t - ev["t0"]
            if ev["kind"] == "spike" and t <= ev["t1"]:
                offset += scale * 6 * ev["size"] * math.exp(-age * 3) * math.sin(age * 2 * math.pi * 14)
            elif ev["kind"] == "drift":
                offset += scale * 0.8 * ev["size"] * min(age, ev["t1"] - ev["t0"]) / 10.0
            elif ev["kind"] == "dropout" and t <= ev["t1"]:
                invalid = True
        self._events[:] = [e for e in self._events if t <= e["t1"] + (600 if e["kind"] == "drift" else 5)]
        return offset, invalid

    # -- Messwerte ----------------------------------------------------------------

    def read(self) -> Frames:
        if not self.opened:
            raise DriverError("Demo-Sensor ist nicht geöffnet")
        now = time.time()
        t0 = self._t_last or now
        n = int((now - t0) * RATE_HZ)
        if n <= 0:
            return []
        if now > self._next_auto and self.info.id == "demo-laser":
            # wie in der Vorführung: ab und zu ein kurzer Stoß auf den Messaufbau
            self.inject("spike", size=self._rng.uniform(0.2, 0.5))
            self._next_auto = now + self._rng.uniform(25, 60)
        frames: Frames = []
        for i in range(n):
            t = t0 + (i + 1) / RATE_HZ
            frames.append((t, self._sample(t)))
        self._t_last = t0 + n / RATE_HZ
        return frames

    def _sample(self, t: float) -> dict[str, Optional[float]]:
        g, ph = self._rng.gauss, self._phase
        kind = self.info.kind
        if self._conveyor is not None:
            if self._values["laser_power"] == "aus":
                self.last_invalid_reason = "Laser ist ausgeschaltet"
                return {"distance": None}
            return {"distance": self._conveyor.sample(t)}
        if kind == "laser":
            off, invalid = self._event_effect(t, 0.5)
            if self._values["laser_power"] == "aus":
                self.last_invalid_reason = "Laser ist ausgeschaltet"
                return {"distance": None}
            if invalid:
                self.last_invalid_reason = "kein Ziel (Signal verloren)"
                return {"distance": None}
            position = 0.004 * math.sin(t / 7) + off          # Lage des Bauteils (für beide Laser gleich)
            if self.info.id == "demo-laser-b":
                thickness_change = 0.003 * math.sin(t / 45)    # das Bauteil selbst wird minimal dicker/dünner
                return {"distance": 8.10 - position - thickness_change + g(0, 0.0015)}
            return {"distance": 10.10 + position + g(0, 0.0015)}
        if kind == "capacitive":
            off, invalid = self._event_effect(t, 3.0)
            if invalid:
                self.last_invalid_reason = "außerhalb des Messbereichs"
                return {"distance": None}
            v = 250.0 + 1.5 * math.sin(t / 90 + ph) + g(0, 0.03) + off
            return {"distance": v}
        off, invalid = self._event_effect(t, 1.5)
        eps = float(self._values["emissivity"])
        process = 29.4 + 0.25 * math.sin(t / 25 + ph) + g(0, 0.06) + off + (0.95 - eps) * 8.0
        if invalid:
            self.last_invalid_reason = "Sensorkopf nicht erreichbar"
            return {"process": None, "head": None, "box": None}
        return {"process": process,
                "head": 30.2 + 0.1 * math.sin(t / 60) + g(0, 0.02),
                "box": 23.2 + 0.05 * math.sin(t / 120) + g(0, 0.01)}

    # -- Einstellungen am "Sensor" --------------------------------------------------

    def settings(self) -> list[Setting]:
        if self.info.kind == "thermo":
            return [Setting("emissivity", "Emissionsgrad", self._values["emissivity"], min=0.1, max=1.1, step=0.01,
                            on_device=True, help="Wie stark die Oberfläche Wärme abstrahlt. Matt/schwarz ≈ 0,95, "
                                                 "blankes Metall deutlich weniger."),
                    Setting("transmission", "Transmissionsgrad", self._values["transmission"], min=0.1, max=1.0,
                            step=0.01, on_device=True, help="Durchlässigkeit eines Schutzfensters vor dem Sensor.")]
        if self.info.kind == "laser":
            return [Setting("laser_power", "Laserleistung", self._values["laser_power"], type="select",
                            options=["voll", "reduziert", "aus"], on_device=True)]
        return []

    def apply_setting(self, key: str, value: Any) -> None:
        if key not in self._values:
            raise DriverError(f"Einstellung {key} gibt es bei diesem Sensor nicht")
        self._values[key] = value
