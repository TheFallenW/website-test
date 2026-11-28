# Sensor Cockpit – Weboberfläche für Micro-Epsilon-Sensoren

Moderne, einfache Oberfläche für **Laser-Abstandssensoren (optoNCDT)**, **kapazitive Sensoren
(capaNCDT)** und **Pyrometer (thermoMETER)** per Ethernet. Läuft lokal im Browser
(`http://localhost:8080`), braucht keine Internetverbindung und nur Python – keine Zusatzpakete.

Was es kann:

| Bereich | Funktion |
|---|---|
| Sensorwahl | oben links: Bild, Name und Status des aktuellen Sensors; Klick öffnet die Auswahl. Neu angesteckte echte Sensoren werden automatisch gewählt |
| Datenaufnahme (Startseite) | läuft sofort live wie im sensorTOOL: großer Wert, Diagramm, Kanaltabelle mit Farbe, Min, Max, Peak-to-peak, Mastering, Nachkommastellen; bei Thermo-Sensoren mehrere farbige Kanäle. Aufnahme starten/stoppen mit Export direkt danach. Seltener gebrauchte Einstellungen sind links aufklappbar |
| Live-Funktionen | Verlauf (10 s bis 10 min), Zoomen, Min/Max/Spanne/Mittel, Mittelung, Unterabtastung, Nullpunkt (Mastern), Grenzwerte, Einstellungen am Sensor (z. B. Emissionsgrad) |
| Einzelmessung | ein Klick (oder Leertaste): Wert über 0,2–10 s mitteln, bewerten (i.O./n.i.O.), in einer Messreihe speichern |
| Dauermessung | läuft im Hintergrund, auch ohne offenen Browser; speichert je Intervall Mittel, Min und Max |
| Messprotokoll | Regeln je Messwert: Grenzwert, großer Ausschlag, Abweichung vom Startwert, Signalverlust – jede Auffälligkeit mit Uhrzeit und verständlichem Satz; als Vorlage speicherbar |
| Archiv & Export | alle Messungen bleiben gespeichert; **Bericht (PDF)** mit Ampel für das Management, **Präsentationsfolie** (PNG, 16:9), **Excel**, **CSV** (Trennzeichen wählbar), **JSON**, Diagramm als Bild |
| Berechnete Kanäle | „virtueller Sensor“ aus anderen Sensoren, z. B. **Dicke = Abstand der Laser − A − B** (zwei Laser gegenüber); Abstand per Normal bestimmbar. Verhält sich wie jeder Sensor (Live, Grenzwerte, Einzelwert, Dauermessung, Export). Anlegen über das Sensormenü oben links |
| Prüfmittelfähigkeit | Seite *Einzelwert* → Umschalter **Prüfmittelfähigkeit (Cg/Cgk)**: Normal 10/25/50-mal messen (von Hand oder automatisch), Cg und Cgk nach Verfahren 1, Ampel, Bericht |
| Auswertung in Worten | bei jeder Messung im Archiv: kurzer Text mit Gesamturteil, Trend, Auffälligkeiten und Empfehlung – erscheint auch im Bericht. Ohne Schlüssel nach festen Regeln, mit API-Schlüssel von Anthropic schreibt **Claude** den Text und beantwortet Fragen zur Messung |
| **Linienprüfung** | Sensor über dem Förderband: **jedes Teil wird automatisch erkannt und gemessen** (IO/NIO). Dazu **Qualitätsregelkarte** (x̄-s) mit Warn- und Eingriffsgrenzen aus dem Vorlauf, Regeln für Lauf und Trend, **p-Karte je Charge** (NIO-Quote statistisch geprüft), Live-**Ppk**, **Trendprognose**, **Eskalation gelb/rot**, **Quittierung mit Maßnahme**, **Chargenbericht**, Bauteiltypen (Rezepte) – siehe unten |
| Handy & Push | Handy per **QR-Code** koppeln: Linienstatus, gelber/roter **Vollbild-Alarm** mit Ton und Vibration, Quittieren am Handy. **Push** auch bei gesperrtem Handy über die App **ntfy** |
| Anbindung | REST-API, Live-Datenstrom, Webhook – siehe [INTEGRATION.md](INTEGRATION.md) |

Zum Ausprobieren laufen **Demo-Sensoren** (in den Einstellungen abschaltbar): zwei Laser
(oben/unten an einem Bauteil), ein kapazitiver Sensor, ein Pyrometer und die daraus berechnete
**Dicke (Demo)**. Unter *Vorführung* lässt sich ein Stoß auslösen: beide Laser schwingen, die Dicke bleibt ruhig. Echte und
Demo-Sensoren sind überall klar gekennzeichnet.

Reiter oben: **Datenaufnahme · Einzelwert · Dauermessung · Linie · Archiv & Export · Einstellungen · Info**.

Für die Linienprüfung gibt es den Demo-Sensor **Förderband (Demo)**: Bolzen mit 12 mm Höhe fahren unter
einem Laser durch (~1,6 Teile/s). Unter *Linie → Vorführung* lassen sich Werkzeugverschleiß, ein NIO-Teil,
mehr Streuung oder ein stehendes Band auslösen.

### Aussehen und Branding

Die Farben lehnen sich an Micro-Epsilon an (Rot als Akzent). Der Farbton steht in
`web/app.css` ganz oben (`--brand`) und kann auf den offiziellen Wert gesetzt werden.
Offizielles Logo und Produktfotos sind **nicht** enthalten (Marken- und Bildrechte). Wer sie
nutzen darf, legt sie in `web/brand/` ab – sie werden automatisch verwendet:
`logo.svg` (oder `.png`), `sensor-laser.png`, `sensor-capacitive.png`, `sensor-thermo.png`
(auch `.jpg`/`.svg`). Ohne diese Dateien erscheinen eigene schlichte Sensor-Zeichnungen.

## Start

### Windows (mit echten Sensoren)

1. **Python 3.9 oder neuer** installieren: <https://www.python.org/downloads/> – beim Installieren
   den Haken **„Add python.exe to PATH“** setzen.
2. Für Laser- und kapazitive Sensoren: **MEDAQLib** von Micro-Epsilon installieren
   (Setup `MEDAQLib-…-Setup.exe`). Der Messplatz findet die DLL danach selbst.
3. Ordner `messplatz` vom USB-Stick auf den PC kopieren (z. B. nach `Dokumente`).
4. **`start_windows.bat` doppelklicken.** Der Browser öffnet sich mit dem Messplatz.
   Das schwarze Fenster offen lassen – schließen beendet den Messplatz.

### Mac (Demo und Entwicklung)

Im Terminal im Ordner `messplatz`: `python3 -m messplatz` (oder `start_mac.command`
doppelklicken). Am Mac gibt es keine MEDAQLib – dort laufen die Demo-Sensoren.

Optionen: `--port 8090` (anderer Port), `--no-browser`, `--no-demo`, `--host 0.0.0.0`
(auch von anderen Rechnern im Netz erreichbar – nur in vertrauenswürdigen Netzen, es gibt keine Anmeldung).

## Sensoren anschließen

**Laser und kapazitiv (per MEDAQLib):** Sensor per Ethernet-Kabel an den PC. Der Messplatz sucht
alle 5 Sekunden mit der Sensorsuche der MEDAQLib (optoNCDT 5500/2300/1900, capaNCDT 62xx/65xx;
weitere Typen unter *Einstellungen*). Wichtig: PC und Sensor müssen im selben Netz sein. Die
Werksadresse vieler Sensoren ist `169.254.168.150`; ein PC ohne Router bekommt meist automatisch
eine Adresse `169.254.x.x` und passt dann.

**Thermo (thermoMETER CT/CTL mit Ethernet-Adapter):** Diese Pyrometer melden sich nicht von
selbst und laufen nicht über MEDAQLib. Einmal unter *Einstellungen → Thermo-Sensoren*
IP-Adresse und Port eintragen (stehen in der Weboberfläche des Adapters; Adapter auf **TCP/IP**,
nicht Modbus TCP stellen). Danach verbindet sich der Messplatz automatisch, wenn er erreichbar ist.
Gelesen werden Prozess-, Sensorkopf- und Elektroniktemperatur sowie Emissions-/Transmissionsgrad.

**Abziehen:** Oben beim Sensor steht „Getrennt“, der Messplatz verbindet sich beim Wiedereinstecken
selbst. Eine laufende Dauermessung notiert die Lücke (Regel „Signalverlust“).

## Linienprüfung (Teile auf dem Förderband)

**Einrichten:** *Linie → Neuer Bauteiltyp*: Nennmaß und Toleranz (USG/OSG), Sensor, „Höhe über dem Band“
(Abstand Sensor–Band einmal bei leerem Band messen) und die Auslöseschwelle (etwa halbe Teilehöhe).
Dann *Linie starten*.

**So bewertet die Software** (Shewhart-Regelkarte nach DIN ISO 7870-2):

| Schritt | Was passiert | Standard |
|---|---|---|
| Teileerkennung | Wert über der Auslöseschwelle = Teil unter dem Sensor; gemessen wird der mittlere Bereich (Kanten abgeschnitten) | 20 % je Seite |
| IO/NIO | jedes Teil gegen USG/OSG | – |
| Stichprobe | n aufeinanderfolgende Teile → Mittelwert x̄ und Streuung s | n = 5 |
| Vorlauf | aus den ersten Stichproben werden Mittellinie und σ berechnet → Warngrenzen ±2σ/√n, Eingriffsgrenzen ±3σ/√n | 20–25 Stichproben |
| Gelb – warnen | x̄ außerhalb Warngrenze · 7 in Folge auf einer Seite (Lauf) · 7 in Folge steigend/fallend (Trend) · Ppk < Mindestwert · NIO-Quote auffällig (2σ) · Prognose: Toleranz in < 10 min erreicht | |
| Rot – eingreifen | x̄ außerhalb Eingriffsgrenze · 2 von 3 außerhalb Warngrenze · s über Eingriffsgrenze · Ppk < 1,00 · NIO-Quote der Charge statistisch klar zu hoch (3σ) · 3 NIO in Folge · Sensor liefert nichts | |
| Charge | nach Anzahl, Zeit oder von Hand; je Charge NIO-Quote, Mittelwert, Ppk, Ampel | 500 Teile |

* **NIO-Quote je Charge (p-Karte):** Ein einzelnes NIO-Teil löst keinen Alarm aus. Gemeldet wird erst,
  wenn die Zahl der NIO-Teile bei der erlaubten Quote (z. B. 0,5 %) rein zufällig kaum vorkommen kann
  (exakter Binomialtest). Beispiel 300 Teile bei 0,5 %: erwartet 1,5 NIO – ab 5 gelb, ab 7 rot.
* **Ppk vs. Cpk:** Ppk („Prozessleistung“) nimmt die tatsächliche Gesamtstreuung der letzten 125 Teile,
  Cpk die Streuung innerhalb der Stichproben (aus der Regelkarte). Üblich: ≥ 1,33, in der Automobilindustrie
  oft ≥ 1,67. Der Ppk sinkt, bevor NIO-Teile entstehen.
* **Ampel bleibt stehen, bis quittiert:** Auch wenn danach wieder gute Teile kommen, bleibt Gelb/Rot, bis
  jemand die Meldung mit einer Maßnahme („Werkzeug getauscht“) quittiert. Alles steht im **Chargenbericht**.
* Nach einer Maßnahme, die den Prozess bewusst verändert: *Regelgrenzen → Grenzen neu berechnen*.

**Handy:** *Linie → Handy* → *Netzzugang einschalten* → QR-Code mit der Kamera scannen (Handy im selben
WLAN). Windows fragt beim ersten Mal, ob Python im Netzwerk kommunizieren darf: **Private Netzwerke**
erlauben. Die Seite zeigt den Linienstatus; bei einer Meldung wird der Bildschirm gelb/rot, mit Ton und
Vibration (Vibration nur Android). Die **Taschenlampe** kann ein Browser nur über HTTPS und nur unter
Android einschalten – im normalen WLAN-Betrieb (HTTP) also nicht; dafür blinkt der ganze Bildschirm.

**Push bei gesperrtem Handy:** App **ntfy** (kostenlos, iPhone/Android) installieren, im Dialog mit
*Zufällig* ein Thema erzeugen, in der App dasselbe Thema abonnieren, *Test Eingreifen*. Rot kommt mit
höchster Priorität. Achtung: Auf dem öffentlichen ntfy.sh kann jeder mitlesen, der den Themennamen kennt –
deshalb einen zufälligen Namen nehmen (oder einen eigenen ntfy-Server mit Zugangstoken).

**Sicherheit:** Ohne Netzzugang ist das Cockpit nur am eigenen PC erreichbar. Mit Netzzugang braucht jeder
Zugriff aus dem Netz den **Zugangsschlüssel** aus dem QR-Code (*Schlüssel erneuern* meldet alle Handys ab).
Auch Webseiten, die im Browser des Mess-PCs geöffnet sind, kommen ohne Schlüssel nicht an die Daten.
Die Verbindung im WLAN ist unverschlüsselt (HTTP) – nur in vertrauenswürdigen Netzen verwenden.

## KI-Auswertung einrichten (optional)

1. API-Schlüssel bei Anthropic anlegen (console.anthropic.com, kostenpflichtig nach Verbrauch).
2. *Einstellungen → KI-Auswertung* → Schlüssel eintragen → *Speichern*. Alternativ die
   Umgebungsvariable `ANTHROPIC_API_KEY` setzen, dann steht der Schlüssel in keiner Datei.
3. Im Archiv bei einer Messung *Auswertung in Worten → Jetzt auswerten*; darunter lassen sich Fragen stellen.

Übertragen werden nur Kennzahlen, Auffälligkeiten und ein grober Kurvenverlauf (rund 60 Punkte je
Messwert) – keine Rohdaten, keine IP-Adressen. Der Schlüssel wird nie an den Browser gegeben.
**Achtung:** Er steht im Klartext in `data/config.json` – diese Datei also nicht weitergeben
und den Ordner `data` nicht in Git einchecken (ist in `.gitignore` bereits ausgeschlossen).

## Daten

Alles liegt im Unterordner `data/`:
`messplatz.db` (alle Messungen, SQLite) und `config.json` (Einstellungen, ggf. mit API-Schlüssel).
Zum Sichern oder Mitnehmen einfach den Ordner `data` kopieren.

## Prüfen, ob alles läuft

```
python -m unittest discover -s tests
```

Testet Kennzahlen, Messprotokolle, Exporte, Thermo-Protokoll, die MEDAQLib-Anbindung (mit
nachgebauter DLL), die Linienprüfung (simuliertes Förderband), Push, Zugangsschutz, QR-Code und die API –
ohne Hardware.

## Was noch am echten Gerät zu prüfen ist

* **thermoMETER:** Befehlscodes des Binärprotokolls (Standard 0x01/0x02/0x03 für Prozess/Kopf/Box,
  Antwort 2 Byte, (Wert − 1000) / 10 °C) und der Port des Ethernet-Adapters. Codes sind je Sensor
  in `data/config.json` unter `thermo_sensors[].commands` änderbar.
* **capaNCDT:** Die Suche nutzt die MEDAQLib-Namen `DT62`/`DT65`; bei einem anderen Controller den
  Namen unter *Einstellungen → Gesuchte Sensortypen* ergänzen.
* **Dicke mit echten Lasern:** Die beiden Sensoren sollten synchron messen (Sync-Kabel bzw.
  gleiche Messrate). Die Software rechnet beide Werte auf denselben Zeitpunkt (lineare Interpolation),
  das gleicht kleine Zeitversätze aus – bei schnellen Schwingungen bleibt Synchronisation besser.
* **KI-Auswertung:** braucht Internet am Mess-PC; im Firmennetz ggf. Proxy/Firewall freigeben.
* **Linienprüfung mit echtem Band:** Auslöseschwelle und Kantenabschnitt an Teileform und
  Bandgeschwindigkeit anpassen (bei sehr kurzen Teilen ggf. Messrate erhöhen). Noch nicht eingebaut:
  Maschinenstopp/Signalsäule über SPS (OPC UA), Foto je NIO-Teil, MES/ERP- und QDAS-Anbindung,
  Schicht- und Linienvergleich. Eine Signalsäule lässt sich schon jetzt über den Webhook ansteuern.
* **Einstellungen am Sensor** (Messrate, Belichtung …) für Laser/kapazitiv sind noch nicht
  eingebaut; Mittelung, Unterabtastung und Nullpunkt laufen in der Software und gelten für alle Sensoren.

## Aufbau

```
messplatz/
  start_windows.bat, start_mac.command   Starten
  messplatz/                Programm (Python, nur Standardbibliothek)
    __main__.py             Start, Browser öffnen
    server.py               Webserver, REST-API, Live-Datenstrom
    devices.py              Sensoren finden, verbinden, Werte aufbereiten
    recordings.py           Dauermessungen und Messprotokolle
    storage.py              Speicher (SQLite)
    exports.py              CSV, Excel, JSON, Bericht
    stats.py                Kennzahlen, Ampel, Prüfmittelfähigkeit (Cg/Cgk)
    ai.py                   Auswertung in Worten (Regeln oder Claude-API)
    inline.py               Linienprüfung: Teileerkennung, Regelkarte, p-Karte, Meldungen, Chargenbericht
    qr.py                   QR-Code für die Handy-Kopplung (ohne Zusatzpakete)
    drivers/                demo.py, medaqlib.py (Laser/kapazitiv), thermo_ct.py (Pyrometer),
                            calc.py (berechnete Kanäle, sichere Formelauswertung ohne eval)
  web/                      Oberfläche (HTML, CSS, JavaScript – ohne Build-Schritt), m.html = Handy-Seite
  tests/                    Tests ohne Hardware
  data/                     entsteht beim ersten Start
```
