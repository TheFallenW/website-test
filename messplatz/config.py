"""Einstellungen: data/config.json (wird beim ersten Start angelegt, über die Oberfläche änderbar)."""

from __future__ import annotations

import copy
import json
import os
import secrets
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("MESSPLATZ_DATA", ROOT / "data"))
WEB_DIR = ROOT / "web"

DEFAULTS: dict[str, Any] = {
    "port": 8080,
    "open_browser": True,
    "demo": True,                         # Demo-Sensoren anzeigen
    "search_interval_s": 5,               # wie oft nach neuen Sensoren gesucht wird
    "medaqlib_dll": "",                   # leer = automatisch suchen
    "medaqlib_types": ["ILD5500", "ILD2300", "ILD1900", "DT62", "DT65"],
    "thermo_sensors": [],                 # [{"name": ..., "ip": ..., "port": ...}]
    "store_rate_hz": 10,                  # Speicherrate für Dauermessungen (Werte pro Sekunde)
    "csv": {"separator": ";", "decimal": ",", "layout": "wide"},
    "report": {"company": "", "site": "", "author": ""},
    "webhook_url": "",                    # optional: Ereignisse per HTTP POST an eine andere Software
    "device_names": {},                   # eigene Namen für Sensoren
    "device_processing": {},              # Mittelung, Unterabtastung, Nullpunkt je Sensor
    "calc_channels": [],                  # berechnete Kanäle, z. B. Dicke = 28 - A - B (siehe drivers/calc.py)
    "ai": {"api_key": "", "model": "claude-sonnet-5-5"},   # KI-Auswertung (optional, sonst ohne KI)
    # Linienprüfung: Rezepte (Bauteiltypen) und Benachrichtigung (ntfy-Push, ab welcher Stufe)
    "line": {"recipes": [], "ntfy_url": "", "ntfy_token": "", "push_level": "warn"},
    "lan_access": False,                  # True = auch im Netz erreichbar (Handy), gilt nach Neustart
    "access_token": "",                   # Schlüssel für Zugriffe aus dem Netz (wird automatisch erzeugt)
}

SECRET_KEYS = {("ai", "api_key"), ("line", "ntfy_token")}
HIDDEN_KEYS = {"access_token"}


class Config:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or DATA_DIR / "config.json"
        self._lock = threading.RLock()
        self.data: dict[str, Any] = copy.deepcopy(DEFAULTS)
        if self.path.exists():
            try:
                stored = json.loads(self.path.read_text(encoding="utf-8"))
                self.data.update(stored)
            except (OSError, ValueError):
                pass
        else:
            self.save()
        if not self.data.get("access_token"):
            self.data["access_token"] = secrets.token_urlsafe(18)
            self.save()

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return copy.deepcopy(self.data.get(key, default))

    def update(self, changes: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            for key, value in changes.items():
                if key in DEFAULTS:
                    self.data[key] = value
            self.save()
            return copy.deepcopy(self.data)

    def set_nested(self, key: str, sub: str, value: Any) -> None:
        with self._lock:
            section = dict(self.data.get(key) or {})
            if value is None:
                section.pop(sub, None)
            else:
                section[sub] = value
            self.data[key] = section
            self.save()

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)

    def public(self) -> dict[str, Any]:
        """Vollständige Einstellungen für das Programm selbst (inkl. Schlüssel)."""
        with self._lock:
            return copy.deepcopy(self.data)

    def client(self) -> dict[str, Any]:
        """Für Browser und API: geheime Werte werden nie herausgegeben, nur ob sie gesetzt sind."""
        data = self.public()
        for section, key in SECRET_KEYS:
            sec = dict(data.get(section) or {})
            env = bool(os.environ.get("ANTHROPIC_API_KEY")) if (section, key) == ("ai", "api_key") else False
            sec[key + "_set"] = bool(sec.get(key)) or env
            sec.pop(key, None)
            data[section] = sec
        for key in HIDDEN_KEYS:
            data.pop(key, None)
        return data
