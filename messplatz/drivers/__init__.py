"""Alle Sensortreiber. Neuer Sensortyp: Klasse von Driver ableiten und hier eintragen."""

from __future__ import annotations

from .base import Driver, DriverError, Frames
from .calc import CalcDriver
from .demo import DemoDriver
from .medaqlib import MedaqlibDriver
from .thermo_ct import ThermoCTDriver

DRIVERS: dict[str, type[Driver]] = {
    DemoDriver.name: DemoDriver,
    MedaqlibDriver.name: MedaqlibDriver,
    ThermoCTDriver.name: ThermoCTDriver,
    CalcDriver.name: CalcDriver,
}

__all__ = ["Driver", "DriverError", "Frames", "DRIVERS", "DemoDriver", "MedaqlibDriver", "ThermoCTDriver", "CalcDriver"]
