"""Kennzahlen, die auch ohne Fachwissen verständlich sind."""

from __future__ import annotations

import math
from typing import Iterable, Optional


def summarize(values: Iterable[Optional[float]], low: Optional[float] = None,
              high: Optional[float] = None) -> dict[str, Optional[float]]:
    values = list(values)
    vals = [v for v in values if v is not None and math.isfinite(v)]
    total = len(values)
    invalid = total - len(vals)
    n = len(vals)
    if n == 0:
        return {"n": 0, "mean": None, "min": None, "max": None, "p2p": None, "std": None,
                "in_tolerance_pct": None, "cp": None, "cpk": None, "invalid_pct": 100.0 if total else None}
    mean = sum(vals) / n
    std = math.sqrt(sum((v - mean) ** 2 for v in vals) / (n - 1)) if n > 1 else 0.0
    lo, hi = min(vals), max(vals)
    out: dict[str, Optional[float]] = {"n": n, "mean": mean, "min": lo, "max": hi, "p2p": hi - lo, "std": std,
                                       "in_tolerance_pct": None, "cp": None, "cpk": None,
                                       "invalid_pct": (100.0 * invalid / total) if total else 0.0}
    if low is not None or high is not None:
        ok = sum(1 for v in vals if (low is None or v >= low) and (high is None or v <= high))
        out["in_tolerance_pct"] = 100.0 * ok / n
        if low is not None and high is not None and std > 0:
            out["cp"] = (high - low) / (6 * std)
            out["cpk"] = min(high - mean, mean - low) / (3 * std)
    return out


def _de(v: float, d: int = 1) -> str:
    return f"{v:.{d}f}".replace(".", ",")


def verdict(stats: dict[str, Optional[float]], events: int) -> tuple[str, str]:
    """Ampel für das Management: (green|yellow|red, Satz)."""
    pct = stats.get("in_tolerance_pct")
    if pct is None:
        return ("green" if events == 0 else "yellow",
                "Keine Auffälligkeiten." if events == 0 else f"{events} Auffälligkeit(en) während der Messung.")
    if pct >= 99.7 and events == 0:
        return "green", f"{_de(pct)} % der Werte im Sollbereich, keine Auffälligkeiten."
    if pct >= 95:
        return "yellow", f"{_de(pct)} % der Werte im Sollbereich, {events} Auffälligkeit(en)."
    return "red", f"Nur {_de(pct)} % der Werte im Sollbereich, {events} Auffälligkeit(en)."


def decimate_minmax(points: list[tuple[float, Optional[float]]], max_points: int) -> list[list]:
    """Für Diagramme: höchstens max_points Punkte, Spitzen bleiben erhalten."""
    if len(points) <= max_points:
        return [[t, v] for t, v in points]
    buckets = max(1, max_points // 2)
    size = len(points) / buckets
    out: list[list] = []
    for b in range(buckets):
        chunk = points[int(b * size):int((b + 1) * size)]
        valid = [p for p in chunk if p[1] is not None]
        if not valid:
            if chunk:
                out.append([chunk[0][0], None])
            continue
        lo = min(valid, key=lambda p: p[1])
        hi = max(valid, key=lambda p: p[1])
        for p in sorted({lo, hi}, key=lambda p: p[0]):
            out.append([p[0], p[1]])
    return out


# -- Prüfmittelfähigkeit (Messsystemanalyse Verfahren 1 / "MSA Typ 1") -----------------------

MSA_MIN_CG = 1.33


def msa_type1(values: Iterable[Optional[float]], reference: float, tolerance: float) -> dict:
    """Verfahren 1: ein Normal mit bekanntem Wert wird wiederholt gemessen.

    Cg  = 0,2·T / (6·s)                – Streuung des Messmittels im Verhältnis zur Toleranz
    Cgk = (0,1·T − |x̄ − xm|) / (3·s)   – zusätzlich die systematische Abweichung
    Beide ≥ 1,33 → Messmittel fähig. Üblich sind 25 bis 50 Messungen.
    """
    vals = [v for v in values if v is not None and math.isfinite(v)]
    n = len(vals)
    out: dict = {"n": n, "reference": reference, "tolerance": tolerance, "mean": None, "std": None,
                 "bias": None, "bias_pct": None, "cg": None, "cgk": None, "min": None, "max": None,
                 "capable": None, "band_low": reference - 0.1 * tolerance, "band_high": reference + 0.1 * tolerance}
    if n == 0 or tolerance <= 0:
        return out
    mean = sum(vals) / n
    std = math.sqrt(sum((v - mean) ** 2 for v in vals) / (n - 1)) if n > 1 else None
    bias = mean - reference
    out.update(mean=mean, std=std, bias=bias, bias_pct=100.0 * abs(bias) / tolerance, min=min(vals), max=max(vals))
    if std and std > 0:
        out["cg"] = 0.2 * tolerance / (6 * std)
        out["cgk"] = (0.1 * tolerance - abs(bias)) / (3 * std)
        out["capable"] = out["cg"] >= MSA_MIN_CG and out["cgk"] >= MSA_MIN_CG
    return out


def msa_sentence(r: dict, n_target: int) -> tuple[str, str]:
    """Ampel und Satz für die Fähigkeitsstudie."""
    n = r.get("n", 0)
    if n < 2 or r.get("cg") is None:
        return "yellow", f"Noch zu wenige Messungen ({n} von {n_target})."
    head = f"Cg {_de(r['cg'], 2)} und Cgk {_de(r['cgk'], 2)}"
    if n < n_target:
        return "yellow", f"Zwischenstand nach {n} von {n_target} Messungen: {head}."
    if r["capable"]:
        return "green", f"{head} – beide über dem Mindestwert 1,33."
    why = "zu große Streuung" if r["cg"] < MSA_MIN_CG else "zu große systematische Abweichung vom Normal"
    return "red", f"{head} – Mindestwert 1,33 nicht erreicht, {why}."
