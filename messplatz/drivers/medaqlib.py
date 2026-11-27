"""Laser- und kapazitive Sensoren über Micro-Epsilons MEDAQLib (Windows, per Ethernet).

Geprüft gegen MEDAQLib.h und das MEDAQLib-Handbuch V5.6.1:

* Suche: ``Start_FindSensor`` / ``Get_FindSensorProgress`` / ``Get_FoundSensor``
  (Handbuch Kap. 8.3), nur TCP/IP, liefert Typ, IP-Adresse und Seriennummer.
* Öffnen: ``CreateSensorInstByName``, ``IP_Interface = TCP/IP``, ``IP_RemoteAddr``, ``OpenSensor``.
* Was ein Messwert-Paket enthält: ``IA_ValuesPerFrame`` und je Wert ``IA_Scaled_Name<n>``,
  ``IA_Scaled_Unit<n>``, ``IA_MajorSignal<n>`` (1 = Hauptwert, z. B. Abstand), ``IA_Samplerate``.
* Ungültige Werte: mit ``IP_ScaleErrorValues = 3`` kommen sie als -1e10 - Fehlercode.

MEDAQLib wird separat installiert (Setup von Micro-Epsilon). Die DLL wird gesucht in:
``dll_path`` aus den Einstellungen, Umgebungsvariable ``MEDAQLIB_DLL``, sonst
``C:\\Program Files\\MEDAQLib*\\Release-x64\\MEDAQLib.dll`` (64-Bit-Python) bzw. ``Release``.
"""

from __future__ import annotations

import ctypes
import glob
import logging
import os
import re
import struct
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Optional

from ..model import Channel, DeviceInfo
from .base import Driver, DriverError, Frames

log = logging.getLogger("messplatz.medaqlib")

ERR_NO_SENSORDATA_AVAILABLE = -13
OK_CODES = (0, -26, -27)                      # ERR_NOERROR, ERR_WARNING, ERR_SENSOR_ANSWER_WARNING
ERR_NAMES = {-1: "Funktion nicht unterstützt", -2: "kann nicht geöffnet werden", -3: "nicht geöffnet",
             -7: "Kommunikationsfehler", -8: "Zeitüberschreitung", -9: "Lesefehler",
             -12: "Schnittstelle kann nicht erstellt werden", -18: "falscher Parameter",
             -20: "keine Antwort vom Sensor", -25: "nicht gefunden"}
ERROR_REASONS = {1: "RS422-Unterlauf", 2: "RS422-Überlauf", 3: "zu viele Daten für die Baudrate",
                 4: "kein Ziel (kein Peak)", 5: "Ziel vor dem Messbereich", 6: "Ziel hinter dem Messbereich",
                 7: "Messwert nicht berechenbar", 8: "Messwert nicht auswertbar", 9: "Peak zu breit",
                 10: "Laser ist aus"}
NEG_ERR = -1e10
MAX_OUT_HZ = 500.0                             # mehr braucht die Anzeige nicht; schneller wird blockweise gemittelt

# Sensortypen, die per Ethernet gesucht werden (MEDAQLib-Namen laut Handbuch)
DEFAULT_TYPES = ["ILD5500", "ILD2300", "ILD1900", "DT62", "DT65"]


def kind_of(type_name: str) -> str:
    return "capacitive" if re.match(r"(DT6|DL6|CAPA)", type_name.upper()) else "laser"


def family_of(type_name: str) -> str:
    t = type_name.upper()
    m = re.match(r"ILD\s?(\d{4})", t)
    if m:
        return f"optoNCDT {m.group(1)}"
    m = re.match(r"D[TL]\s?(6\d)", t)
    if m:
        return f"capaNCDT {m.group(1)}00"
    return type_name


# ---------------------------------------------------------------------------
# DLL laden
# ---------------------------------------------------------------------------

_lib: Any = None
_lib_error: Optional[str] = None
_lib_lock = threading.Lock()


def dll_candidates(configured: str = "") -> list[str]:
    release = "Release-x64" if struct.calcsize("P") == 8 else "Release"
    out = [p for p in (configured, os.environ.get("MEDAQLIB_DLL", "")) if p]
    for root in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
        out += sorted(glob.glob(os.path.join(root, "MEDAQLib*", release, "MEDAQLib.dll")), reverse=True)
        out += sorted(glob.glob(os.path.join(root, "MICRO-EPSILON", "MEDAQLib*", release, "MEDAQLib.dll")),
                      reverse=True)
    return out


def load_library(configured: str = "", loader: Any = None) -> Any:
    """Die DLL einmal laden. loader ersetzt ctypes.WinDLL in Tests."""
    global _lib, _lib_error
    with _lib_lock:
        if _lib is not None:
            return _lib
        if loader is not None:
            lib = loader("fake")
        else:
            if not hasattr(ctypes, "WinDLL"):
                _lib_error = "MEDAQLib gibt es nur unter Windows"
                raise DriverError(_lib_error)
            path = next((p for p in dll_candidates(configured) if Path(p).is_file()), None)
            if path is None:
                _lib_error = ("MEDAQLib.dll nicht gefunden. MEDAQLib installieren oder den Pfad unter "
                              "Einstellungen eintragen.")
                raise DriverError(_lib_error)
            try:
                lib = ctypes.WinDLL(path)  # type: ignore[attr-defined]
            except OSError as exc:
                bits = struct.calcsize("P") * 8
                _lib_error = f"{path} lässt sich nicht laden ({exc}). Python ist {bits}-Bit, die DLL muss passen."
                raise DriverError(_lib_error) from exc
            log.info("MEDAQLib geladen: %s", path)
        _bind(lib)
        _lib, _lib_error = lib, None
        return lib


def reset_library() -> None:
    global _lib, _lib_error
    with _lib_lock:
        _lib, _lib_error = None, None


def library_status() -> dict[str, Any]:
    return {"loaded": _lib is not None, "error": _lib_error}


def _bind(lib: Any) -> None:
    u32, i32, dbl, cstr = ctypes.c_uint32, ctypes.c_int32, ctypes.c_double, ctypes.c_char_p
    sigs = {
        "CreateSensorInstByName": ([cstr], u32), "ReleaseSensorInstance": ([u32], i32),
        "SetParameterInt": ([u32, cstr, i32], i32), "SetParameterString": ([u32, cstr, cstr], i32),
        "GetParameterInt": ([u32, cstr, ctypes.POINTER(i32)], i32),
        "GetParameterDouble": ([u32, cstr, ctypes.POINTER(dbl)], i32),
        "GetParameterString": ([u32, cstr, ctypes.c_char_p, ctypes.POINTER(u32)], i32),
        "OpenSensor": ([u32], i32), "CloseSensor": ([u32], i32),
        "DataAvail": ([u32, ctypes.POINTER(i32)], i32),
        "TransferData": ([u32, ctypes.POINTER(i32), ctypes.POINTER(dbl), i32, ctypes.POINTER(i32)], i32),
        "GetError": ([u32, ctypes.c_char_p, u32], i32), "ExecSCmd": ([u32, cstr], i32),
    }
    for name, (args, res) in sigs.items():
        fn = getattr(lib, name)
        fn.argtypes, fn.restype = args, res


class _Inst:
    """Eine MEDAQLib-Instanz mit lesbaren Fehlermeldungen."""

    def __init__(self, lib: Any, name: str) -> None:
        self.lib, self.name = lib, name
        self.h = int(lib.CreateSensorInstByName(name.encode("latin-1")))
        if not self.h:
            raise DriverError(f"MEDAQLib kennt den Sensortyp {name} nicht")

    def err(self, code: int, what: str) -> None:
        if code in OK_CODES:
            return
        buf = ctypes.create_string_buffer(1024)
        try:
            self.lib.GetError(self.h, buf, len(buf))
        except Exception:  # noqa: BLE001
            pass
        text = buf.value.decode("latin-1", "ignore").strip()
        raise DriverError(f"{what}: {ERR_NAMES.get(code, f'Fehler {code}')}" + (f" ({text})" if text else ""))

    def set(self, key: str, value: Any) -> None:
        k = key.encode("latin-1")
        if isinstance(value, (int, bool)):
            self.err(self.lib.SetParameterInt(self.h, k, int(value)), key)
        else:
            self.err(self.lib.SetParameterString(self.h, k, str(value).encode("latin-1")), key)

    def get_int(self, key: str) -> Optional[int]:
        v = ctypes.c_int32(0)
        return int(v.value) if self.lib.GetParameterInt(self.h, key.encode(), ctypes.byref(v)) in OK_CODES else None

    def get_double(self, key: str) -> Optional[float]:
        v = ctypes.c_double(0)
        return float(v.value) if self.lib.GetParameterDouble(self.h, key.encode(), ctypes.byref(v)) in OK_CODES \
            else None

    def get_str(self, key: str) -> Optional[str]:
        buf, n = ctypes.create_string_buffer(1024), ctypes.c_uint32(1024)
        if self.lib.GetParameterString(self.h, key.encode(), buf, ctypes.byref(n)) not in OK_CODES:
            return None
        return buf.value.decode("cp1252", "ignore")

    def cmd(self, name: str) -> None:
        self.err(self.lib.ExecSCmd(self.h, name.encode()), name)

    def release(self) -> None:
        if self.h:
            try:
                self.lib.CloseSensor(self.h)
            finally:
                self.lib.ReleaseSensorInstance(self.h)
                self.h = 0


# ---------------------------------------------------------------------------
# Treiber
# ---------------------------------------------------------------------------


class MedaqlibDriver(Driver):
    name = "medaqlib"
    loader: Any = None            # Tests setzen hier eine nachgebaute DLL ein

    def __init__(self, info: DeviceInfo) -> None:
        super().__init__(info)
        self._inst: Optional[_Inst] = None
        self._per_frame = 1
        self._names: list[str] = []
        self._rest: list[float] = []
        self._block = 1

    @classmethod
    def discover(cls, config: dict[str, Any]) -> Iterable[DeviceInfo]:
        lib = load_library(config.get("medaqlib_dll", ""), loader=cls.loader)
        found: dict[str, DeviceInfo] = {}
        searches: list[_Inst] = []
        try:
            for type_name in config.get("medaqlib_types") or DEFAULT_TYPES:
                try:
                    inst = _Inst(lib, type_name)
                    for key, on in (("IP_ScanHWTCPIP", 1), ("IP_ScanHWRS232", 0), ("IP_ScanHWIF2004_USB", 0),
                                    ("IP_ScanHWIF2008", 0), ("IP_ScanHWIF2008_ETH", 0), ("IP_ScanHWWinUSB", 0)):
                        inst.set(key, on)
                    inst.cmd("Start_FindSensor")
                    searches.append(inst)
                except DriverError as exc:
                    log.debug("Suche %s: %s", type_name, exc)
            deadline = time.monotonic() + 8.0
            pending = list(searches)
            while pending and time.monotonic() < deadline:
                still = []
                for inst in pending:
                    try:
                        inst.cmd("Get_FindSensorProgress")
                        if (inst.get_double("IA_Progress") or 0) < 100:
                            still.append(inst)
                    except DriverError:
                        pass
                pending = still
                if pending:
                    time.sleep(0.1)
            for inst in searches:
                try:
                    inst.cmd("Get_FindSensorProgress")
                    count = inst.get_int("IA_Found") or 0
                except DriverError:
                    continue
                for i in range(count):
                    try:
                        inst.set("IP_Index", i)
                        inst.cmd("Get_FoundSensor")
                    except DriverError:
                        continue
                    if (inst.get_str("IP_Interface") or "TCP/IP") != "TCP/IP":
                        continue
                    ip = inst.get_str("IP_RemoteAddr") or ""
                    type_name = inst.get_str("IP_SensorTypeName") or inst.name
                    model = inst.get_str("SA_Sensor") or type_name
                    serial = inst.get_str("SA_SerialNumber") or ""
                    dev_id = re.sub(r"[^a-z0-9]+", "-", f"{type_name}-{serial or ip}".lower()).strip("-")
                    found[dev_id] = DeviceInfo(
                        id=dev_id, name=f"{family_of(type_name)} ({ip})", kind=kind_of(type_name),
                        family=family_of(type_name), model=model, serial=serial, connection=f"Ethernet {ip}",
                        driver="medaqlib", address={"type": type_name, "ip": ip})
        finally:
            for inst in searches:
                try:
                    inst.cmd("Abort_FindSensor")
                except DriverError:
                    pass
                inst.release()
        return list(found.values())

    def open(self) -> None:
        lib = load_library(loader=self.loader)
        inst = _Inst(lib, self.info.address["type"])
        try:
            inst.set("IP_Interface", "TCP/IP")
            inst.set("IP_RemoteAddr", self.info.address["ip"])
            inst.set("IP_ScaleErrorValues", 3)
            inst.err(lib.OpenSensor(inst.h), f"Sensor {self.info.address['ip']} öffnen")
        except DriverError:
            inst.release()
            raise
        self._inst = inst
        n = inst.get_int("IA_ValuesPerFrame") or 1
        channels = []
        for i in range(1, n + 1):
            name = inst.get_str(f"IA_Scaled_Name{i}") or f"Wert {i}"
            unit = inst.get_str(f"IA_Scaled_Unit{i}") or ""
            cid = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or f"v{i}"
            channels.append(Channel(cid, _german(name), unit, bool(inst.get_int(f"IA_MajorSignal{i}") or 0),
                                    inst.get_double(f"IA_Scaled_RangeMin{i}"),
                                    inst.get_double(f"IA_Scaled_RangeMax{i}"), 4 if unit == "mm" else 2))
        if channels and not any(c.major for c in channels):
            channels[0].major = True
        self.info.channels = channels or [Channel("distance", "Abstand", "mm")]
        self._names = [c.id for c in self.info.channels]
        self._per_frame = max(1, n)
        rate = inst.get_double("IA_Samplerate") or inst.get_double("IA_Datarate") or 1000.0
        self._block = max(1, int(round(rate / MAX_OUT_HZ)))
        self.info.rate_hz = rate / self._block

    def close(self) -> None:
        if self._inst is not None:
            try:
                self._inst.release()
            except Exception:  # noqa: BLE001
                pass
            self._inst = None

    def read(self) -> Frames:
        inst = self._inst
        if inst is None:
            raise DriverError("Sensor ist nicht geöffnet")
        avail = ctypes.c_int32(0)
        inst.err(inst.lib.DataAvail(inst.h, ctypes.byref(avail)), "Datenabfrage")
        count = min(int(avail.value), 1 << 16)
        if count <= 0:
            return []
        raw = (ctypes.c_int32 * count)()
        scaled = (ctypes.c_double * count)()
        read = ctypes.c_int32(0)
        code = inst.lib.TransferData(inst.h, raw, scaled, count, ctypes.byref(read))
        if code == ERR_NO_SENSORDATA_AVAILABLE:
            return []
        inst.err(code, "Daten holen")
        data = self._rest + list(scaled[: int(read.value)])
        per = self._per_frame
        frames_n = len(data) // per
        self._rest = data[frames_n * per:]
        blocks = frames_n // self._block
        if blocks == 0:
            self._rest = data
            return []
        used = blocks * self._block * per
        self._rest = data[used:]
        now = time.time()
        out: Frames = []
        for b in range(blocks):
            sums = [0.0] * per
            counts = [0] * per
            for f in range(self._block):
                base = (b * self._block + f) * per
                for c in range(per):
                    v = data[base + c]
                    if v < NEG_ERR / 10:
                        code_v = int(round(NEG_ERR - v))
                        self.last_invalid_reason = ERROR_REASONS.get(code_v, f"Sensorfehler {code_v}")
                        continue
                    sums[c] += v
                    counts[c] += 1
            t = now - (blocks - 1 - b) / max(self.info.rate_hz, 1.0)
            out.append((t, {self._names[c]: (sums[c] / counts[c] if counts[c] else None) for c in range(per)}))
        return out


def _german(name: str) -> str:
    """MEDAQLib-Kanalnamen verständlich machen."""
    table = {"distance": "Abstand", "intensity": "Intensität", "counter": "Zähler", "timestamp": "Zeitstempel",
             "encoder": "Encoder", "thickness": "Dicke"}
    m = re.match(r"([A-Za-z]+)\s*(\d*)", name)
    if m and m.group(1).lower() in table:
        return table[m.group(1).lower()] + (f" {m.group(2)}" if m.group(2) else "")
    return name
