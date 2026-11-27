"""Die Schnittstelle, die jeder Sensortreiber erfüllt.

Einen neuen Sensortyp anbinden = eine Klasse mit diesen Methoden schreiben und in
``drivers/__init__.py`` eintragen. Der Rest (Live-Anzeige, Speichern, Protokolle,
Export) funktioniert dann ohne weitere Änderung.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from ..model import DeviceInfo, Setting

# Ein Block Messwerte: Liste von (Zeitstempel in s, {channel_id: Wert oder None})
# None = ungültig (z. B. kein Ziel); der Grund steht in Driver.last_invalid_reason.
Frames = list[tuple[float, dict[str, Optional[float]]]]


class DriverError(RuntimeError):
    """Etwas ging schief; die Nachricht ist für Menschen lesbar (Deutsch)."""


class Driver:
    name = "base"

    def __init__(self, info: DeviceInfo) -> None:
        self.info = info
        self.last_invalid_reason: Optional[str] = None

    # -- Finden ----------------------------------------------------------------

    @classmethod
    def discover(cls, config: dict[str, Any]) -> Iterable[DeviceInfo]:
        """Angeschlossene Sensoren dieses Typs. Darf blockieren (läuft im Suchthread)."""
        return []

    # -- Betrieb -----------------------------------------------------------------

    def open(self) -> None:
        """Verbindung aufbauen. Bei Fehler DriverError."""

    def close(self) -> None:
        """Verbindung schließen. Darf nie werfen."""

    def read(self) -> Frames:
        """Alle seit dem letzten Aufruf angekommenen Messwerte. Leere Liste = nichts Neues.
        Wirft DriverError, wenn die Verbindung weg ist."""
        raise NotImplementedError

    def settings(self) -> list[Setting]:
        """Einstellungen, die am Sensor selbst geändert werden können."""
        return []

    def apply_setting(self, key: str, value: Any) -> None:
        raise DriverError(f"Einstellung {key} wird von diesem Sensor nicht unterstützt")
