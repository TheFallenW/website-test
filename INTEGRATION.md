# Messplatz mit anderer Software verbinden

Für Teampartner, die den Messplatz mit eigener Software kombinieren wollen. Es gibt vier Wege,
vom losesten zum engsten. Alle sind stabil versioniert (`api_version: 1` in `/api/status`).

| Weg | Wann sinnvoll | Aufwand |
|---|---|---|
| 1. Dateien (Export) | andere Software liest CSV/Excel/JSON | keiner |
| 2. REST-API + Live-Strom | andere Software (beliebige Sprache) steuert den Messplatz oder zeigt seine Daten | gering |
| 3. Webhook | andere Software soll bei Auffälligkeiten sofort reagieren | gering |
| 4. Python-Paket / Treiber | Code zusammenführen, eigene Sensoren anbinden | mittel |

## 1. Dateien

* `GET /api/measurements/{id}/export.json` – vollständige Messung, Format `messplatz-measurement`:
  `measurement` (Kopfdaten), `series` (Kanäle), `summary` (Kennzahlen, Ampel), `events`,
  `samples` (je Kanal `[t, mittel, min, max]`, t = Unix-Zeit in s) bzw. `singles`.
* CSV (`?sep=semicolon|comma|tab&decimal=comma|point`) und Excel (3 Blätter: Übersicht,
  Messwerte, Auffälligkeiten).
* Direkt aus der Datenbank `data/messplatz.db` (SQLite, Tabellen in `messplatz/storage.py` beschrieben).

## 2. REST-API und Live-Datenstrom

Basis `http://localhost:8080`, JSON. **Zugangsschlüssel:** Vom eigenen PC aus ohne Schlüssel. Aus dem Netz
oder aus einer anderen Web-App (fremder `Origin`) mit Kopfzeile `X-Token: <schlüssel>` oder `?t=<schlüssel>`
(Schlüssel: `access_token` in `data/config.json` bzw. im QR-Code unter *Linie → Handy*).
Liste aller Endpunkte: `GET /api`. Fehler kommen als `{"error": "lesbarer Text"}` mit HTTP-Status.

### Sensoren

| Methode | Pfad | Zweck |
|---|---|---|
| GET | `/api/devices` | alle Sensoren mit Status, Kanälen, aktuellen Werten (`live`), Aufbereitung |
| POST | `/api/devices/search` | sofort suchen |
| PATCH | `/api/devices/{id}` | `{"name": …}` umbenennen |
| POST | `/api/devices/{id}/processing` | `{"averaging": 16, "subsample": 1, "limits": {"distance": {"low": 9.9, "high": 10.3}}}` |
| POST | `/api/devices/{id}/zero` | Nullpunkt: `{"channel": "distance", "target": 0}`, aufheben mit `"clear": true` |
| POST | `/api/devices/{id}/settings` | Einstellung am Sensor, z. B. `{"key": "emissivity", "value": 0.95}` |
| GET | `/api/devices/{id}/live?channel=…&since=<t>&max=600` | Verlauf aus dem 10-Minuten-Puffer |
| POST | `/api/thermo` / DELETE `/api/thermo/{id}` | Thermo-Sensor eintragen/entfernen |

Gerät (Auszug):

```json
{"id": "ild5500-01425", "name": "optoNCDT 5500 (169.254.168.150)", "kind": "laser",
 "family": "optoNCDT 5500", "model": "ILD5500-25", "serial": "01425", "connection": "Ethernet 169.254.168.150",
 "driver": "medaqlib", "demo": false, "status": "verbunden", "rate_hz": 500,
 "channels": [{"id": "distance1", "name": "Abstand 1", "unit": "mm", "major": true, "decimals": 4}],
 "live": {"distance1": {"last": 10.1023, "min": 10.0981, "max": 10.1068, "mean": 10.1022, "p2p": 0.0087}}}
```

`kind` ist `laser`, `capacitive` oder `thermo`. `status`: `verbindet`, `verbunden`, `getrennt`, `fehler`.

### Messungen

| Methode | Pfad | Zweck |
|---|---|---|
| POST | `/api/single` | Einzelmessung: `{"device_id", "channels": [..], "duration_s": 1, "label", "series_id" oder "series_name"}` |
| POST | `/api/recordings` | Dauermessung starten (siehe unten) |
| POST | `/api/recordings/{id}/stop` | beenden |
| GET | `/api/recordings` | laufende Dauermessungen |
| GET | `/api/measurements?kind=continuous|single|msa&q=…` | Archiv |
| GET | `/api/measurements/{id}` | Details, Kennzahlen, Ereignisse, Einzelmessungen |
| GET | `/api/measurements/{id}/data?max=1500&t0=&t1=` | Diagrammdaten (ausgedünnt, Spitzen bleiben) |
| GET | `/api/measurements/{id}/report` | Management-Bericht (HTML, druckbar als PDF) |
| GET/POST/DELETE | `/api/templates` | Messprotokoll-Vorlagen |
| GET/POST | `/api/calc` | berechnete Kanäle lesen / anlegen oder ändern: `{"id"?, "name", "unit", "decimals", "formula": "28 - A - B", "sources": {"A": "geraet/kanal", …}}` |
| DELETE | `/api/calc/{id}` | berechneten Kanal löschen |
| POST | `/api/msa` | Fähigkeitsstudie anlegen: `{"device_id", "channel_id", "reference", "tolerance", "n": 25, "duration_s": 0.5}` → `{"id"}`; Messungen dann über `/api/single` mit `"series_id": id` |
| POST | `/api/measurements/{id}/ai` | Auswertung in Worten: `{}` = Zusammenfassung (wird gespeichert, erscheint im Bericht), `{"question": "…"}` = Frage (nur mit API-Schlüssel). Antwort `{"text", "source": "claude"|"regeln"}` |

Dauermessung mit Messprotokoll:

```json
{"name": "Langzeittest Spindel 3", "store_rate_hz": 10, "duration_s": 3600, "note": "…",
 "channels": [{"device_id": "ild5500-01425", "channel_id": "distance1", "rules": [
   {"type": "limit", "low": 10.0, "high": 10.2},
   {"type": "spike", "threshold": 0.3, "window_s": 1},
   {"type": "deviation", "threshold": 0.05, "baseline_s": 10},
   {"type": "signal", "seconds": 2}]}]}
```

### Live-Datenstrom (Server-Sent Events)

`GET /api/stream` liefert fortlaufend Ereignisse (`event:` + `data:` JSON):

| event | Inhalt |
|---|---|
| `live` | alle 0,25 s neue Messpunkte: `{"<device_id>": {"<channel_id>": [[t, v], …]}}`, v = null bei ungültig |
| `devices` | jede Sekunde die Geräteliste wie `/api/devices` |
| `recordings` | jede Sekunde die laufenden Dauermessungen |
| `device` | Sensor gefunden/verbunden/getrennt |
| `event` | Auffälligkeit aus einem Messprotokoll (`open: true` beim Beginn, `false` beim Ende) |
| `recording` | Dauermessung gestartet/beendet |

Beispiel Python (ohne Zusatzpakete):

```python
import json, urllib.request
with urllib.request.urlopen("http://localhost:8080/api/stream") as r:
    event = None
    for line in r:
        line = line.decode().strip()
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:") and event == "live":
            print(json.loads(line[5:]))
```

JavaScript: `new EventSource("http://localhost:8080/api/stream").addEventListener("live", e => …)`.

## 3. Webhook

Unter *Einstellungen → Webhook-URL* eine Adresse eintragen. Jede Auffälligkeit wird als JSON per
HTTP POST dorthin geschickt (Beginn und Ende), z. B.:

```json
{"measurement_id": "20261127-181646-4831d8", "measurement": "Langzeittest Spindel 3", "open": false,
 "device_id": "ild5500-01425", "channel_id": "distance1", "rule": "limit",
 "t_start": 1795803437.2, "t_end": 1795803438.0, "peak": 10.42,
 "message": "Abstand 1 lag für 0,8 s über der Obergrenze von 10,200 mm (Extremwert 10,420 mm)."}
```

## 4. Code zusammenführen

Der Kern ist ohne Weboberfläche nutzbar:

```python
from messplatz.config import Config
from messplatz.devices import DeviceManager
manager = DeviceManager(Config())
manager.listeners.append(lambda device_id, frames: print(device_id, frames[-1]))
manager.start()
```

* **Eigene Sensoren:** Klasse von `messplatz.drivers.base.Driver` ableiten (`discover`, `open`,
  `read`, `close`, optional `settings`/`apply_setting`) und in `drivers/__init__.py` eintragen.
  Live-Ansicht, Speichern, Messprotokolle und Exporte funktionieren dann automatisch.
* **Oberfläche einbinden:** Die Seiten sind über Hash-Adressen direkt aufrufbar
  (`/#/live/<id>`, `/#/messung/<id>`, `/#/einzel`) und lassen sich z. B. per `<iframe>` einbetten.
* **Andere Oberfläche, gleiche Daten:** Ein Frontend (React, Vue, Dashboard-Tool …) kann ausschließlich
  über die REST-API und `/api/stream` arbeiten; der Messplatz-Server übernimmt dann nur Sensoren und Speicher.
* **Port/Netz:** Standard nur lokal (`127.0.0.1`). Für andere Rechner `--host 0.0.0.0` – es gibt
  keine Anmeldung, also nur in vertrauenswürdigen Netzen.

## 5. Berechnete Kanäle aus anderer Software

Ein berechneter Kanal ist ein normales Gerät mit `kind: "calc"` und dem Kanal `value`.
Live-Werte, Grenzwerte, Aufnahmen und Exporte funktionieren also genau wie bei echten Sensoren.
Die Formel wird sicher übersetzt (eigener Parser, kein `eval`): erlaubt sind Zahlen, Variablen,
`+ - * / ^`, Klammern sowie `abs, min, max, sqrt, mean`.

## 6. Linienprüfung

| Methode | Pfad | Zweck |
|---|---|---|
| GET | `/api/line` | Zustand: `status` (`ok`/`warn`/`act`), Kennzahlen, Grenzen, Stichproben, offene Meldungen, Charge |
| GET/POST | `/api/line/recipes` | Bauteiltypen lesen / anlegen oder ändern (Toleranz, Sensor, Auslöseschwelle, n, Vorlauf, Charge, p0 …) |
| DELETE | `/api/line/recipes/{id}` | Bauteiltyp löschen |
| POST | `/api/line/start` | `{"recipe_id", "batch"?}` – Linie starten (automatischer Wechsel z. B. aus dem MES) |
| POST | `/api/line/stop` | stoppen, Ergebnis liegt im Archiv (`kind: "line"`) |
| POST | `/api/line/batch` | `{"name"}` neue Charge |
| POST | `/api/line/relimit` | Grenzen mit neuem Vorlauf neu berechnen |
| POST | `/api/line/alarms/{id}/ack` | `{"note", "by"}` quittieren |
| GET | `/api/measurements/{id}/report` | Chargenbericht (HTML/PDF) |
| GET | `/api/stream?topics=line` | schlanker Live-Strom nur mit `line` (jede Sekunde) und `line_alarm`, `line_part`, `line_batch`, `line_ack` |

Jede Meldung geht zusätzlich an den Webhook (`"type": "line_alarm"`) – damit lässt sich z. B. eine
Signalsäule oder eine SPS ansteuern.
