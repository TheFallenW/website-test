"""A stand-in for MEDAQLib.dll: same functions, ctypes arguments and error codes.

Sensors "on the network or COM ports" are plain dicts; tests plug and unplug them.
"""

from __future__ import annotations

import ctypes
from typing import Any

ERR_WRONG_PARAMETER = -18
ERR_CANNOT_OPEN = -2
ERR_NOT_OPEN = -3
ERR_NO_SENSORDATA_AVAILABLE = -13

TYPE_IDS = {"ILD5500": 71, "ILD2300": 29, "ILD1900": 58, "ILD1420": 42, "DT62": 33, "MEBUS": 43}


def _set(ref: Any, value: Any) -> None:
    getattr(ref, "_obj", ref).value = value


class FakeMedaqlib:
    def __init__(self) -> None:
        self.sensors: list[dict[str, Any]] = []      # what is plugged in
        self.instances: dict[int, dict[str, Any]] = {}
        self.next_handle = 1
        self.calls: list[str] = []
        lib = self

        def CreateSensorInstByName(name: bytes) -> int:
            text = name.decode()
            base = next((t for t in TYPE_IDS if t in text.upper() or text.upper().startswith(t[:5])), None)
            if base is None:
                return 0
            handle = lib.next_handle
            lib.next_handle += 1
            lib.instances[handle] = {"type": base, "params": {}, "open": False, "found": [], "sensor": None,
                                     "error": ""}
            return handle

        def ReleaseSensorInstance(h: int) -> int:
            lib.instances.pop(h, None)
            return 0

        def _setp(h: int, name: bytes, value: Any) -> int:
            lib.instances[h]["params"][name.decode()] = value.decode() if isinstance(value, bytes) else value
            return 0

        def _getp(h: int, name: bytes, ref: Any) -> int:
            params = lib.instances[h]["params"]
            key = name.decode()
            if key not in params:
                return ERR_WRONG_PARAMETER
            _set(ref, params[key])
            return 0

        def GetParameterString(h: int, name: bytes, buf: Any, length: Any) -> int:
            params = lib.instances[h]["params"]
            key = name.decode()
            if key not in params:
                return ERR_WRONG_PARAMETER
            buf.value = str(params[key]).encode()
            return 0

        def ExecSCmd(h: int, cmd: bytes) -> int:
            inst = lib.instances[h]
            command = cmd.decode()
            lib.calls.append(f"{inst['type']}:{command}")
            p = inst["params"]
            if command == "Start_FindSensor":
                inst["found"] = [s for s in lib.sensors if s["type"] == inst["type"] and (
                    (s["interface"] == "TCP/IP" and p.get("IP_ScanHWTCPIP")) or
                    (s["interface"] == "RS232" and p.get("IP_ScanHWRS232")))]
                return 0
            if command == "Get_FindSensorProgress":
                p["IA_Progress"] = 100.0
                p["IA_Found"] = len(inst["found"])
                return 0
            if command == "Get_FoundSensor":
                s = inst["found"][p["IP_Index"]]
                p.update(IP_SensorTypeName=s.get("type_name", s["type"]), SA_Sensor=s["name"],
                         IP_Interface=s["interface"],
                         SA_SerialNumber=s["serial"], IP_SensorType=TYPE_IDS[s["type"]])
                for k in ("IP_RemoteAddr", "IP_Port", "IP_Baudrate", "IP_SensorAddress", "SA_LocalIPAddress",
                          "SA_NetworkBits"):
                    p.pop(k, None)
                if s["interface"] == "TCP/IP":
                    p.update(IP_RemoteAddr=s["ip"], SA_LocalIPAddress=s.get("local", "169.254.1.1"),
                             SA_NetworkBits=16)
                else:
                    p.update(IP_Port=s["port"], IP_Baudrate=s["baud"])
                    if "address" in s:
                        p["IP_SensorAddress"] = s["address"]
                return 0
            if command == "Abort_FindSensor":
                return 0
            return -14

        def OpenSensor(h: int) -> int:
            inst = lib.instances[h]
            p = inst["params"]
            for s in lib.sensors:
                where_ok = (s["interface"] == p.get("IP_Interface") and
                            (s.get("ip") == p.get("IP_RemoteAddr") if s["interface"] == "TCP/IP"
                             else s.get("port") == p.get("IP_Port")))
                if where_ok and s["type"] == inst["type"]:
                    inst["open"], inst["sensor"] = True, s
                    p.update(IA_ValuesPerFrame=3, IA_Samplerate=float(s.get("rate", 1000.0)),
                             IA_Scaled_Name1="Intensity", IA_Scaled_Unit1="%", IA_MajorSignal1=0,
                             IA_Scaled_Name2="Distance1", IA_Scaled_Unit2=s.get("unit", "mm"), IA_MajorSignal2=1,
                             IA_Scaled_RangeMin2=0.0, IA_Scaled_RangeMax2=100.0,
                             IA_Scaled_Name3="Counter", IA_Scaled_Unit3="", IA_MajorSignal3=0)
                    return 0
            inst["error"] = f"no {inst['type']} at {p.get('IP_RemoteAddr') or p.get('IP_Port')}"
            return ERR_CANNOT_OPEN

        def CloseSensor(h: int) -> int:
            inst = lib.instances.get(h)
            if inst is None or not inst["open"]:
                return ERR_NOT_OPEN
            inst["open"] = False
            return 0

        def DataAvail(h: int, ref: Any) -> int:
            inst = lib.instances[h]
            if not inst["open"] or inst["sensor"] not in lib.sensors:
                inst["error"] = "connection lost"
                return -7
            _set(ref, len(inst["sensor"].get("pending", [])))
            return 0

        def TransferData(h: int, raw: Any, scaled: Any, count: int, read: Any) -> int:
            inst = lib.instances[h]
            pending = inst["sensor"].get("pending", [])
            if not pending:
                return ERR_NO_SENSORDATA_AVAILABLE
            take = pending[:count]
            for i, v in enumerate(take):
                scaled[i] = v
            del pending[:len(take)]
            _set(read, len(take))
            return 0

        def GetError(h: int, buf: Any, n: int) -> int:
            buf.value = lib.instances.get(h, {}).get("error", "").encode()
            return 0

        def GetDLLVersion(buf: Any, n: int) -> int:
            buf.value = b"5.6.1.414 (fake)"
            return 0

        for name, fn in dict(CreateSensorInstByName=CreateSensorInstByName,
                             ReleaseSensorInstance=ReleaseSensorInstance,
                             SetParameterInt=_setp, SetParameterDouble=_setp, SetParameterString=_setp,
                             GetParameterInt=_getp, GetParameterDouble=_getp,
                             GetParameterString=GetParameterString, OpenSensor=OpenSensor,
                             CloseSensor=CloseSensor, DataAvail=DataAvail, TransferData=TransferData,
                             GetError=GetError, ExecSCmd=ExecSCmd, GetDLLVersion=GetDLLVersion).items():
            # copies, so argtypes/restype can be set on them like on ctypes functions
            clone = type(fn)(fn.__code__, fn.__globals__, name, fn.__defaults__, fn.__closure__)
            setattr(self, name, clone)

    def loader(self, _path: str) -> "FakeMedaqlib":
        return self

    # helpers for tests
    def plug(self, **sensor: Any) -> dict[str, Any]:
        sensor.setdefault("pending", [])
        self.sensors.append(sensor)
        return sensor

    def unplug(self, sensor: dict[str, Any]) -> None:
        self.sensors.remove(sensor)

    @staticmethod
    def frames(distances: list[float], intensity: float = 55.0) -> list[float]:
        out: list[float] = []
        for i, d in enumerate(distances):
            out += [intensity, d, float(i)]
        return out


_ = ctypes  # the fake receives real ctypes objects
