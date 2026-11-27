"""Berechnete Kanäle: ein "virtueller Sensor", der aus Messwerten anderer Sensoren rechnet.

Typisch: Dicke aus zwei gegenüberliegenden Lasern, ``Dicke = Spalt - A - B``. Der virtuelle
Sensor verhält sich wie jeder andere (Live-Anzeige, Grenzwerte, Einzelmessung, Dauermessung,
Export). Formeln erlauben + - * / ^, Klammern, Zahlen, die Variablen A, B, C … sowie
abs(), min(), max(), sqrt(), mean().

Konfiguration (config.json, Schlüssel ``calc_channels``)::

    {"id": "calc-dicke", "name": "Dicke", "unit": "mm", "decimals": 3,
     "formula": "28 - A - B",
     "sources": {"A": "demo-laser/distance", "B": "demo-laser-b/distance"}}
"""

from __future__ import annotations

import ast
import math
import operator
import re
import time
from typing import Any, Callable, Iterable, Optional

from ..model import Channel, DeviceInfo
from .base import Driver, DriverError, Frames

RATE_HZ = 50.0
MAX_AGE_S = 0.5          # Quellwert älter als das: zählt als fehlend
DELAY_S = 0.1            # so weit zurück wird gerechnet, damit alle Quellen schon Werte haben

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow}
_FUNCS: dict[str, Callable[..., float]] = {
    "abs": abs, "min": min, "max": max, "sqrt": math.sqrt, "mean": lambda *a: sum(a) / len(a),
}


class FormulaError(ValueError):
    pass


def normalize(formula: str) -> str:
    """Deutsche Schreibweise erlauben: 28,5 -> 28.5; Semikolon trennt Funktionsargumente."""
    f = re.sub(r"(\d),(\d)", r"\1.\2", formula.strip())
    return f.replace(";", ",").replace("^", "**").replace("×", "*").replace("÷", "/").replace("−", "-")


def compile_formula(formula: str, variables: Iterable[str]) -> Callable[[dict[str, float]], float]:
    """Formel sicher übersetzen (kein eval). Unbekanntes führt zu einer verständlichen Meldung."""
    allowed = set(variables)
    try:
        tree = ast.parse(normalize(formula), mode="eval")
    except SyntaxError as exc:
        raise FormulaError("Die Formel ist unvollständig oder enthält ein unbekanntes Zeichen") from exc

    def build(node: ast.AST) -> Callable[[dict[str, float]], float]:
        if isinstance(node, ast.Expression):
            return build(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            value = float(node.value)
            return lambda env: value
        if isinstance(node, ast.Name):
            name = node.id
            if name not in allowed:
                raise FormulaError(f"„{name}“ ist keine Variable dieser Formel (erlaubt: {', '.join(sorted(allowed)) or '–'})")
            return lambda env: env[name]
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
            op, left, right = _BIN[type(node.op)], build(node.left), build(node.right)
            return lambda env: op(left(env), right(env))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            inner = build(node.operand)
            sign = -1.0 if isinstance(node.op, ast.USub) else 1.0
            return lambda env: sign * inner(env)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS
                and not node.keywords and node.args):
            fn, args = _FUNCS[node.func.id], [build(a) for a in node.args]
            return lambda env: fn(*[a(env) for a in args])
        raise FormulaError("Erlaubt sind Zahlen, A, B, C …, + - * / ^, Klammern und abs, min, max, sqrt, mean")

    fn = build(tree)
    try:  # Probelauf, damit offensichtliche Fehler sofort auffallen
        fn({v: 1.0 for v in allowed})
    except ZeroDivisionError:
        pass
    except (ValueError, TypeError) as exc:
        raise FormulaError(f"Die Formel lässt sich nicht berechnen: {exc}") from exc
    return fn


def entry_info(entry: dict[str, Any], demo: bool = False) -> DeviceInfo:
    sources = entry.get("sources") or {}
    compile_formula(entry.get("formula", ""), sources.keys())
    return DeviceInfo(
        id=str(entry["id"]), name=str(entry.get("name") or "Berechnet"), kind="calc", family="Berechneter Kanal",
        model=str(entry.get("formula", "")), connection="berechnet aus " + ", ".join(
            f"{k} = {v}" for k, v in sorted(sources.items())),
        driver="calc", demo=demo, rate_hz=RATE_HZ,
        channels=[Channel("value", str(entry.get("name") or "Wert"), str(entry.get("unit") or ""), True,
                          None, None, int(entry.get("decimals", 3)))],
        address={"formula": entry.get("formula", ""), "sources": dict(sources)})


class CalcDriver(Driver):
    name = "calc"
    manager: Any = None          # wird vom DeviceManager gesetzt (liefert die Quellwerte)

    def __init__(self, info: DeviceInfo) -> None:
        super().__init__(info)
        self.sources: dict[str, str] = dict(info.address.get("sources") or {})
        self.fn = compile_formula(info.address.get("formula", ""), self.sources.keys())
        self._next = 0.0
        self.opened = False

    @classmethod
    def discover(cls, config: dict[str, Any]) -> Iterable[DeviceInfo]:
        out = []
        for entry in config.get("calc_channels") or []:
            try:
                out.append(entry_info(entry))
            except (FormulaError, KeyError):
                continue
        return out

    def open(self) -> None:
        if self.manager is None:
            raise DriverError("Berechnete Kanäle brauchen den Gerätemanager")
        self.opened = True
        self._next = time.time()

    def close(self) -> None:
        self.opened = False

    def _source(self, ref: str, tq: float) -> tuple[Optional[float], Optional[str]]:
        """Wert der Quelle zum Zeitpunkt tq (linear zwischen zwei Messwerten interpoliert).

        Alle Quellen werden zum selben Zeitpunkt abgefragt, damit z. B. bei einer schwingenden
        Platte beide Laser zusammenpassen und die Dicke ruhig bleibt."""
        dev_id, _, ch = ref.partition("/")
        st = self.manager.devices.get(dev_id)
        if st is None:
            return None, f"Quelle {dev_id} nicht vorhanden"
        if st.status != "verbunden":
            return None, f"{st.info.name} ist nicht verbunden"
        with st.lock:
            buf = st.buffers.get(ch)
            if not buf:
                return None, f"{st.info.name}: noch kein Wert"
            newer = None
            older = None
            for i in range(len(buf) - 1, -1, -1):
                t, v = buf[i]
                if t <= tq:
                    older = (t, v)
                    break
                newer = (t, v)
        if older is None or tq - older[0] > MAX_AGE_S:
            return None, f"{st.info.name}: kein aktueller Wert"
        if older[1] is None or (newer is not None and newer[1] is None):
            return None, f"{st.info.name}: ungültiger Wert"
        if newer is None or newer[0] == older[0]:
            return older[1], None
        w = (tq - older[0]) / (newer[0] - older[0])
        return older[1] + w * (newer[1] - older[1]), None

    def read(self) -> Frames:
        if not self.opened:
            raise DriverError("Berechneter Kanal ist nicht geöffnet")
        now = time.time()
        if now < self._next:
            return []
        self._next = max(self._next + 1 / RATE_HZ, now - 1.0)
        tq = now - DELAY_S
        env: dict[str, float] = {}
        for var, ref in self.sources.items():
            value, reason = self._source(ref, tq)
            if value is None:
                self.last_invalid_reason = reason
                return [(tq, {"value": None})]
            env[var] = value
        try:
            result = float(self.fn(env))
        except (ZeroDivisionError, ValueError, OverflowError):
            self.last_invalid_reason = "Rechnung nicht möglich (z. B. Division durch 0)"
            return [(tq, {"value": None})]
        if not math.isfinite(result):
            self.last_invalid_reason = "Ergebnis ungültig"
            return [(tq, {"value": None})]
        self.last_invalid_reason = None
        return [(tq, {"value": result})]
