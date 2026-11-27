"""Das gemeinsame Datenmodell. Alles, was Sensoren liefern, landet in diesen Formen.

Für Teampartner: Diese Strukturen gehen 1:1 als JSON über die API (siehe INTEGRATION.md).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional

KINDS = {
    "laser": "Laser-Abstandssensor",
    "capacitive": "Kapazitiver Sensor",
    "thermo": "Temperatursensor (Pyrometer)",
    "calc": "Berechneter Kanal",
}


@dataclass
class Channel:
    """Ein Messwert, den ein Sensor liefert, z. B. Abstand oder Prozesstemperatur."""

    id: str                      # stabil, z. B. "distance", "process"
    name: str                    # für Menschen, z. B. "Abstand"
    unit: str                    # "mm", "µm", "°C"
    major: bool = True           # Hauptwert (groß angezeigt, Standard für Messungen)
    range_min: Optional[float] = None
    range_max: Optional[float] = None
    decimals: int = 3

    def public(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Setting:
    """Eine einstellbare Größe, z. B. Mittelung oder Emissionsgrad."""

    key: str
    label: str
    value: Any
    type: str = "number"         # number | select | bool
    options: Optional[list] = None
    min: Optional[float] = None
    max: Optional[float] = None
    step: Optional[float] = None
    help: str = ""
    on_device: bool = False      # True: wird an den Sensor geschickt; False: Software-Verarbeitung

    def public(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DeviceInfo:
    id: str                      # eindeutig und stabil, z. B. "ild5500-01425"
    name: str                    # Anzeigename, änderbar
    kind: str                    # laser | capacitive | thermo | calc
    family: str                  # z. B. "optoNCDT 5500"
    model: str                   # z. B. "ILD5500-100"
    serial: str = ""
    connection: str = ""         # z. B. "Ethernet 169.254.168.150" oder "Demo"
    driver: str = ""             # demo | medaqlib | thermo_ct
    demo: bool = False
    rate_hz: float = 0.0
    channels: list[Channel] = field(default_factory=list)
    address: dict[str, Any] = field(default_factory=dict)   # was der Treiber zum Öffnen braucht

    def public(self) -> dict[str, Any]:
        data = asdict(self)
        data["kind_label"] = KINDS.get(self.kind, self.kind)
        return data

    def channel(self, channel_id: str) -> Channel:
        for ch in self.channels:
            if ch.id == channel_id:
                return ch
        raise KeyError(channel_id)

    def major(self) -> Channel:
        return next((c for c in self.channels if c.major), self.channels[0])
