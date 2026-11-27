"""Auswertung einer Messung in verständlichen Worten – für Management und Planung.

Zwei Wege:

* **Mit KI (Claude):** Ist ein API-Schlüssel hinterlegt (Einstellungen oder Umgebungsvariable
  ANTHROPIC_API_KEY), werden Kennzahlen, Auffälligkeiten und ein grober Kurvenverlauf an die
  Claude-API geschickt (keine Rohdaten, keine Sensor-IP-Adressen). Dann sind auch freie Fragen möglich
  („War die Messung stabil?“, „Was ist um 14 Uhr passiert?“).
* **Ohne KI:** Eine feste, regelbasierte Zusammenfassung aus denselben Kennzahlen. Funktioniert
  immer, auch ohne Internet – ist aber klar als „ohne KI“ gekennzeichnet.
"""

from __future__ import annotations

import json
import os
import ssl
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any, Optional

from .stats import decimate_minmax
from .storage import Storage

API_URL = "https://api.anthropic.com/v1/messages"
TIMEOUT_S = 60
RULE_LABEL = {"limit": "Grenzwert", "spike": "großer Ausschlag", "deviation": "Abweichung vom Startwert",
              "signal": "Signalverlust"}


class AiError(RuntimeError):
    pass


def _de(v: Optional[float], d: int = 3) -> str:
    return "–" if v is None else f"{v:.{d}f}".replace(".", ",")


def _t(t: Optional[float]) -> str:
    return datetime.fromtimestamp(t).strftime("%d.%m.%Y %H:%M:%S") if t else "–"


def _dur(s: float) -> str:
    s = int(max(0, s))
    h, r = divmod(s, 3600)
    m, x = divmod(r, 60)
    return f"{h} h {m} min" if h else f"{m} min {x} s" if m else f"{x} s"


# ---------------------------------------------------------------------------
# Was über eine Messung bekannt ist (für beide Wege gleich)
# ---------------------------------------------------------------------------

def context(storage: Storage, mid: str, summary: dict[str, Any]) -> dict[str, Any]:
    m = storage.measurement(mid)
    if m is None:
        raise KeyError(mid)
    ctx: dict[str, Any] = {
        "name": m["name"], "art": {"continuous": "Dauermessung", "single": "Einzelmessreihe",
                                   "msa": "Prüfmittelfähigkeit Verfahren 1"}.get(m["kind"], m["kind"]),
        "kind": m["kind"], "start": _t(m.get("started")), "ende": _t(m.get("ended")),
        "dauer_s": round((m.get("ended") or time.time()) - (m.get("started") or time.time())),
        "status": m["status"], "notiz": m.get("note") or "", "ampel": summary.get("verdict"),
    }
    if m["kind"] == "continuous":
        events = storage.events(mid)
        ctx["messwerte"] = []
        for s in m["series"]:
            st = next((x for x in summary.get("series", []) if x["idx"] == s["idx"]), {})
            rows = storage.samples(mid, s["idx"])
            vals = [r[1] for r in rows if r[1] is not None]
            trend = None
            if len(vals) >= 10:
                k = max(1, len(vals) // 5)
                trend = sum(vals[-k:]) / k - sum(vals[:k]) / k
            curve = decimate_minmax([(r[0], r[1]) for r in rows], 60)
            ctx["messwerte"].append({
                "sensor": s["device_name"], "modell": s["device_model"], "messwert": s["channel_name"],
                "einheit": s["unit"], "nachkommastellen": s["decimals"], "untergrenze": s["low"], "obergrenze": s["high"],
                "kennzahlen": {k: v for k, v in (st.get("stats") or {}).items() if v is not None},
                "trend_letztes_minus_erstes_fuenftel": trend, "bewertung": st.get("sentence"),
                "verlauf_grob": [[datetime.fromtimestamp(t).strftime("%H:%M:%S"), None if v is None else round(v, 6)]
                                 for t, v in curve],
            })
        ctx["auffaelligkeiten"] = [{
            "beginn": _t(e["t_start"]), "dauer_s": None if not e["t_end"] else round(e["t_end"] - e["t_start"], 1),
            "art": RULE_LABEL.get(e["rule"], e["rule"]), "text": e["message"]} for e in events[:40]]
        ctx["auffaelligkeiten_gesamt"] = len(events)
    else:
        singles = storage.singles(mid)
        ctx["einzelmessungen"] = [{
            "nr": n, "zeit": _t(x["t"]), "bezeichnung": x["label"], "notiz": x.get("note") or "",
            "werte": {c["name"]: {"mittel": c.get("mean"), "streuung": c.get("std"), "einheit": c["unit"],
                                  "in_ordnung": c.get("ok")} for c in (x["values"].get("channels") or {}).values()}}
            for n, x in enumerate(singles[-80:], max(1, len(singles) - 79))]
        ctx["anzahl"] = len(singles)
        ctx["ausserhalb_grenzen"] = summary.get("nok", 0)
        if summary.get("msa"):
            ctx["faehigkeit"] = {k: v for k, v in summary["msa"].items() if v is not None}
            ctx["faehigkeit"]["einheit"] = ((m.get("config") or {}).get("msa") or {}).get("unit", "")
    return ctx


# ---------------------------------------------------------------------------
# Ohne KI: feste Regeln
# ---------------------------------------------------------------------------

def rule_summary(ctx: dict[str, Any]) -> str:
    out: list[str] = []
    if ctx["kind"] == "msa":
        f = ctx.get("faehigkeit") or {}
        u = f.get("einheit", "")
        out.append(f.get("sentence") or "Die Fähigkeitsstudie hat noch keine Ergebnisse.")
        if f.get("std") is not None:
            out.append(f"Das Normal ({_de(f.get('reference'))} {u}) wurde {f.get('n')}-mal gemessen. Mittelwert "
                       f"{_de(f.get('mean'), 4)} {u}, also {_de(f.get('bias'), 4)} {u} Abweichung vom Normal "
                       f"({_de(f.get('bias_pct'), 1)} % der Toleranz). Streuung s = {_de(f.get('std'), 4)} {u}.")
        if f.get("capable") is False:
            out.append("Empfehlung: Messaufbau prüfen (Aufnahme des Normals, Schwingungen, Mittelung erhöhen) "
                       "bzw. bei großer Abweichung den Sensor nullen und die Studie wiederholen.")
        elif f.get("capable"):
            out.append("Empfehlung: Das Messmittel kann für diese Toleranz freigegeben werden.")
        return "\n".join(out)
    if ctx["kind"] == "single":
        n, nok = ctx.get("anzahl", 0), ctx.get("ausserhalb_grenzen", 0)
        out.append(f"{n} Einzelmessungen, davon {nok} außerhalb der Grenzen." if n else "Noch keine Einzelmessungen.")
        by_name: dict[str, list[float]] = {}
        unit: dict[str, str] = {}
        for x in ctx.get("einzelmessungen", []):
            for name, w in x["werte"].items():
                if w["mittel"] is not None:
                    by_name.setdefault(name, []).append(w["mittel"])
                    unit[name] = w["einheit"]
        for name, vals in by_name.items():
            out.append(f"{name}: von {_de(min(vals))} bis {_de(max(vals))} {unit[name]}, "
                       f"Mittel {_de(sum(vals) / len(vals))} {unit[name]}.")
        bad = [x["bezeichnung"] for x in ctx.get("einzelmessungen", [])
               if any(w["in_ordnung"] is False for w in x["werte"].values())]
        if bad:
            out.append("Nicht in Ordnung: " + ", ".join(bad[:10]) + (" …" if len(bad) > 10 else "") + ".")
        return "\n".join(out)
    # Dauermessung
    ev = ctx.get("auffaelligkeiten", [])
    head = {"green": "Die Messung verlief unauffällig.", "yellow": "Die Messung sollte im Blick behalten werden.",
            "red": "Bei dieser Messung besteht Handlungsbedarf."}.get(ctx.get("ampel"), "")
    out.append(f"{head} Dauer {_dur(ctx['dauer_s'])}, {ctx.get('auffaelligkeiten_gesamt', 0)} Auffälligkeit(en).")
    for s in ctx.get("messwerte", []):
        k, d, u = s["kennzahlen"], s["nachkommastellen"], s["einheit"]
        who = s["messwert"] if s["messwert"] == s["sensor"] else f"{s['messwert']} ({s['sensor']})"
        line = (f"{who}: Mittel {_de(k.get('mean'), d)} {u}, "
                f"Bereich {_de(k.get('min'), d)} bis {_de(k.get('max'), d)} {u}")
        if k.get("in_tolerance_pct") is not None:
            line += f", {_de(k['in_tolerance_pct'], 1)} % im Sollbereich"
        out.append(line + ".")
        tr, std = s.get("trend_letztes_minus_erstes_fuenftel"), k.get("std")
        if tr is not None and std:
            span = (s["obergrenze"] - s["untergrenze"]) if s["obergrenze"] is not None and s["untergrenze"] is not None else None
            if abs(tr) > 2 * std or (span and abs(tr) > 0.1 * span):
                out.append(f"Der Wert ist im Verlauf {'gestiegen' if tr > 0 else 'gesunken'} "
                           f"(um {_de(abs(tr), d)} {u}) – mögliche Drift, z. B. durch Erwärmung oder Verschleiß.")
    if ev:
        kinds: dict[str, int] = {}
        for e in ev:
            kinds[e["art"]] = kinds.get(e["art"], 0) + 1
        out.append("Auffälligkeiten: " + ", ".join(f"{n}× {k}" for k, n in kinds.items()) +
                   f"; erste {ev[0]['beginn'][-8:]}, letzte {ev[-1]['beginn'][-8:]}.")
    if ctx.get("ampel") == "red":
        out.append("Empfehlung: Ursache der Auffälligkeiten vor Ort klären, bevor weiter produziert wird.")
    elif ev:
        out.append("Empfehlung: Zeitpunkte der Auffälligkeiten mit dem Anlagenprotokoll abgleichen.")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Mit KI: Claude-API
# ---------------------------------------------------------------------------

SYSTEM = (
    "Du bist ein Assistent für Messtechnik in einer Software für Micro-Epsilon-Sensoren (Laser-Abstand, "
    "kapazitiv, Temperatur, berechnete Kanäle wie Dicke). Du bekommst Kennzahlen, Auffälligkeiten und einen groben "
    "Kurvenverlauf einer Messung als JSON. Antworte auf Deutsch, sachlich und so, dass auch Manager ohne "
    "Messtechnik-Wissen es verstehen. Nutze nur die gelieferten Daten; erfinde keine Ursachen, sondern nenne "
    "mögliche Ursachen ausdrücklich als Vermutung. Zahlen mit Dezimalkomma und Einheit. Kein Markdown, keine "
    "Aufzählungszeichen, nur kurze Absätze.")


def api_key(config: dict[str, Any]) -> str:
    return ((config.get("ai") or {}).get("api_key") or os.environ.get("ANTHROPIC_API_KEY") or "").strip()


def ask_claude(key: str, model: str, ctx: dict[str, Any], question: Optional[str] = None,
               url: str = API_URL) -> str:
    task = (f"Frage des Nutzers: {question.strip()}\nAntworte direkt und knapp (höchstens 6 Sätze)."
            if question else
            "Schreibe eine Zusammenfassung in 3 kurzen Absätzen: 1. Gesamturteil in einem Satz. "
            "2. Was die Kennzahlen und der Verlauf zeigen (Trend, Stabilität, Auffälligkeiten mit Uhrzeit). "
            "3. Eine Empfehlung, beginnend mit „Empfehlung:“.")
    body = {"model": model, "max_tokens": 700, "system": SYSTEM,
            "messages": [{"role": "user", "content": f"Messung:\n{json.dumps(ctx, ensure_ascii=False)}\n\n{task}"}]}
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST", headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S, context=ssl.create_default_context()) as res:
            data = json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("error", {}).get("message", "")
        except (ValueError, AttributeError):
            pass
        if exc.code == 401:
            raise AiError("Der API-Schlüssel wurde abgelehnt – bitte in den Einstellungen prüfen") from exc
        if exc.code == 429:
            raise AiError("Zu viele Anfragen an die KI – bitte kurz warten") from exc
        raise AiError(f"KI-Dienst meldet Fehler {exc.code}{': ' + detail if detail else ''}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AiError("KI-Dienst nicht erreichbar – besteht eine Internetverbindung?") from exc
    text = "".join(part.get("text", "") for part in data.get("content", []) if part.get("type") == "text").strip()
    if not text:
        raise AiError("Die KI hat keine Antwort geliefert")
    return text


def evaluate(storage: Storage, mid: str, summary: dict[str, Any], config: dict[str, Any],
             question: Optional[str] = None, url: str = API_URL) -> dict[str, Any]:
    ctx = context(storage, mid, summary)
    key = api_key(config)
    model = (config.get("ai") or {}).get("model") or "claude-sonnet-5-5"
    if key:
        return {"text": ask_claude(key, model, ctx, question, url), "source": "claude", "model": model,
                "t": time.time()}
    if question:
        raise AiError("Fragen beantworten geht nur mit KI. API-Schlüssel unter Einstellungen → KI-Auswertung "
                      "eintragen.")
    return {"text": rule_summary(ctx), "source": "regeln", "t": time.time()}
