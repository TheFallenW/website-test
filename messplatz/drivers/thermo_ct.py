"""thermoMETER CT / CTL (Pyrometer) über den Ethernet-Adapter, Binärprotokoll per TCP.

MEDAQLib kennt diese Sensoren nicht; sensorTOOL spricht sie direkt an. Das tun wir auch:

* Werte als 2 Byte, Temperatur = (Rohwert - 1000) / 10 in °C, Emissions-/Transmissionsgrad = Rohwert / 1000
* Lesebefehle (Standard, in den Einstellungen änderbar, am Sensor prüfen):
  0x01 Prozess-/Objekttemperatur, 0x02 Sensorkopf, 0x03 Elektronikbox, 0x04 Emissionsgrad,
  0x05 Transmissionsgrad; Setzen = Lesebefehl + 0x80 (0x84 Emissionsgrad, 0x85 Transmission)
* Der Ethernet-Adapter muss auf "TCP/IP" (nicht Modbus TCP) stehen. IP-Adresse und Port
  stehen in der Weboberfläche des Adapters; sie werden einmal im Messplatz eingetragen.

Weil es keine automatische Suche gibt, versucht der Messplatz die eingetragenen Thermo-
Sensoren regelmäßig zu erreichen: Stecker rein = verbunden, Stecker raus = getrennt.
"""

from __future__ import annotations

import socket
import time
from typing import Any, Iterable, Optional

from ..model import Channel, DeviceInfo, Setting
from .base import Driver, DriverError, Frames

DEFAULT_COMMANDS = {"process": 0x01, "head": 0x02, "box": 0x03, "emissivity": 0x04, "transmission": 0x05}
POLL_HZ = 10.0


def thermo_channels() -> list[Channel]:
    return [Channel("process", "Prozesstemperatur", "°C", True, -50.0, 975.0, 1),
            Channel("head", "Sensorkopf-Temperatur", "°C", False, -20.0, 180.0, 1),
            Channel("box", "Elektronik-Temperatur", "°C", False, 0.0, 85.0, 1)]


def decode_temp(raw: bytes) -> Optional[float]:
    if len(raw) != 2:
        return None
    return ((raw[0] << 8 | raw[1]) - 1000) / 10.0


def encode_fraction(value: float) -> bytes:
    raw = int(round(float(value) * 1000))
    return bytes([(raw >> 8) & 0xFF, raw & 0xFF])


class ThermoCTDriver(Driver):
    name = "thermo_ct"

    def __init__(self, info: DeviceInfo) -> None:
        super().__init__(info)
        self._sock: Optional[socket.socket] = None
        self._next = 0.0
        self.commands = {**DEFAULT_COMMANDS, **(info.address.get("commands") or {})}
        self._cache: dict[str, Any] = {}

    @staticmethod
    def entry_info(entry: dict[str, Any]) -> DeviceInfo:
        ip, port = str(entry["ip"]), int(entry["port"])
        return DeviceInfo(id=str(entry.get("id") or f"thermo-{ip.replace('.', '-')}"),
                          name=str(entry.get("name") or f"thermoMETER ({ip})"), kind="thermo",
                          family="thermoMETER CT", model=str(entry.get("model") or "CT"),
                          connection=f"Ethernet {ip}:{port}", driver="thermo_ct", rate_hz=POLL_HZ,
                          channels=thermo_channels(), address={"ip": ip, "port": port,
                                                               "commands": entry.get("commands") or {}})

    @classmethod
    def discover(cls, config: dict[str, Any]) -> Iterable[DeviceInfo]:
        out = []
        for entry in config.get("thermo_sensors") or []:
            try:
                info = cls.entry_info(entry)
            except (KeyError, ValueError):
                continue
            drv = cls(info)
            try:
                drv.open()
                if drv._ask(drv.commands["process"]) is not None:
                    out.append(info)
            except DriverError:
                pass
            finally:
                drv.close()
        return out

    # -- Verbindung ---------------------------------------------------------------

    def open(self) -> None:
        addr = (self.info.address["ip"], int(self.info.address["port"]))
        try:
            self._sock = socket.create_connection(addr, timeout=1.0)
            self._sock.settimeout(0.5)
        except OSError as exc:
            raise DriverError(f"Thermo-Sensor {addr[0]}:{addr[1]} nicht erreichbar ({exc})") from exc

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _ask(self, command: int, payload: bytes = b"", answer: int = 2) -> Optional[bytes]:
        if self._sock is None:
            raise DriverError("Thermo-Sensor ist nicht verbunden")
        try:
            self._sock.sendall(bytes([command]) + payload)
            data = b""
            while len(data) < answer:
                chunk = self._sock.recv(answer - len(data))
                if not chunk:
                    raise DriverError("Thermo-Sensor hat die Verbindung beendet")
                data += chunk
            return data
        except socket.timeout:
            return None
        except OSError as exc:
            raise DriverError(f"Verbindung zum Thermo-Sensor verloren ({exc})") from exc

    # -- Messwerte ----------------------------------------------------------------

    def read(self) -> Frames:
        now = time.time()
        if now < self._next:
            return []
        self._next = now + 1.0 / POLL_HZ
        values: dict[str, Optional[float]] = {}
        for ch in ("process", "head", "box"):
            raw = self._ask(self.commands[ch])
            values[ch] = decode_temp(raw) if raw else None
        if values["process"] is None:
            self.last_invalid_reason = "keine Antwort vom Sensor"
        return [(now, values)]

    def settings(self) -> list[Setting]:
        out = []
        for key, label in (("emissivity", "Emissionsgrad"), ("transmission", "Transmissionsgrad")):
            if key not in self._cache:
                raw = self._ask(self.commands[key]) if self._sock else None
                self._cache[key] = round((raw[0] << 8 | raw[1]) / 1000.0, 3) if raw else None
            out.append(Setting(key, label, self._cache[key], min=0.1, max=1.1, step=0.01, on_device=True))
        return out

    def apply_setting(self, key: str, value: Any) -> None:
        if key not in ("emissivity", "transmission"):
            raise DriverError(f"Einstellung {key} gibt es bei diesem Sensor nicht")
        self._ask(self.commands[key] + 0x80, encode_fraction(float(value)))
        self._cache[key] = float(value)
