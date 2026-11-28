"""Tests ohne Hardware: Kennzahlen, Messprotokolle, Exporte, Treiber (nachgebaute DLL / TCP), API.

Ausführen im Programmordner:  python -m pytest -q   (oder: python -m unittest discover tests)
"""

from __future__ import annotations

import json
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from messplatz import ai, exports  # noqa: E402
from messplatz.config import Config  # noqa: E402
from messplatz.devices import DeviceManager, DeviceState  # noqa: E402
from messplatz.drivers import medaqlib as medaqlib_mod  # noqa: E402
from messplatz.drivers.demo import DemoDriver, demo_devices  # noqa: E402
from messplatz.drivers.medaqlib import MedaqlibDriver  # noqa: E402
from messplatz.drivers.thermo_ct import ThermoCTDriver, decode_temp, encode_fraction  # noqa: E402
from messplatz.recordings import RecordingManager  # noqa: E402
from messplatz.server import App, serve  # noqa: E402
from messplatz.stats import summarize, verdict  # noqa: E402
from messplatz.storage import Storage  # noqa: E402

from fake_medaqlib import FakeMedaqlib  # noqa: E402


def make_env(tmp: str):
    config = Config(Path(tmp) / "config.json")
    config.update({"demo": False})
    storage = Storage(Path(tmp) / "test.db")
    devices = DeviceManager(config)
    info = [d for d in demo_devices() if d.id == "demo-laser"][0]
    st = DeviceState(info, DemoDriver(info), {})
    st.status = "verbunden"
    devices.devices[info.id] = st
    rec = RecordingManager(devices, storage, config)
    return config, storage, devices, rec


class StatsTest(unittest.TestCase):
    def test_summary_and_tolerance(self):
        s = summarize([1.0, 2.0, 3.0, None], low=1.5, high=3.5)
        self.assertEqual(s["n"], 3)
        self.assertAlmostEqual(s["mean"], 2.0)
        self.assertAlmostEqual(s["in_tolerance_pct"], 200 / 3)
        self.assertAlmostEqual(s["invalid_pct"], 25.0)
        self.assertIsNotNone(s["cpk"])

    def test_verdict_traffic_light(self):
        self.assertEqual(verdict({"in_tolerance_pct": 100.0}, 0)[0], "green")
        self.assertEqual(verdict({"in_tolerance_pct": 97.0}, 2)[0], "yellow")
        self.assertEqual(verdict({"in_tolerance_pct": 60.0}, 5)[0], "red")
        self.assertIn("99,5", verdict({"in_tolerance_pct": 99.5}, 1)[1])


class RecordingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config, self.storage, self.devices, self.rec = make_env(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _feed(self, values, t0=1000.0, rate=100.0):
        frames = [(t0 + i / rate, {"distance": v}) for i, v in enumerate(values)]
        self.devices.listeners[0]("demo-laser", frames)
        return t0 + len(values) / rate

    def test_rules_events_and_merging(self):
        r = self.rec.start({"name": "Prüfung", "store_rate_hz": 10, "channels": [{
            "device_id": "demo-laser", "channel_id": "distance",
            "rules": [{"type": "limit", "low": 9.0, "high": 11.0},
                      {"type": "signal", "seconds": 0.5},
                      {"type": "spike", "threshold": 0.5, "window_s": 0.2}]}]})
        mid = r["id"]
        rec = self.rec.active[mid]
        rec.started = 1000.0
        t = self._feed([10.0] * 200)                                  # ruhig
        t = self._feed([12.0] * 50, t0=t)                              # über Grenze (+ Sprung)
        t = self._feed([10.0] * 150, t0=t)                             # wieder gut (> 1 s)
        t = self._feed([12.0] * 10 + [10.0] * 200, t0=t + 2)           # kehrt nach 2 s zurück: zusammenführen
        t = self._feed([None] * 100, t0=t)                             # 1 s kein Signal
        t = self._feed([10.0] * 200, t0=t)
        result = self.rec.stop(mid)
        events = self.storage.events(mid)
        kinds = [e["rule"] for e in events]
        self.assertEqual(kinds.count("limit"), 1, kinds)               # zusammengeführt, nicht zweimal
        self.assertIn("signal", kinds)
        self.assertIn("spike", kinds)
        limit = next(e for e in events if e["rule"] == "limit")
        self.assertIn("über der Obergrenze von 11,000 mm", limit["message"])
        self.assertAlmostEqual(limit["peak"], 12.0)
        rows = self.storage.samples(mid, 0)
        self.assertGreater(len(rows), 50)
        self.assertTrue(any(r[3] == 12.0 for r in rows))               # Max je Intervall bleibt erhalten
        self.assertEqual(result["summary"]["series"][0]["stats"]["max"], 12.0)

    def test_deviation_from_start(self):
        r = self.rec.start({"name": "Drift", "channels": [{"device_id": "demo-laser", "channel_id": "distance",
                                                           "rules": [{"type": "deviation", "threshold": 0.3,
                                                                      "baseline_s": 1}]}]})
        self.rec.active[r["id"]].started = 1000.0
        t = self._feed([10.0] * 150)
        self._feed([10.5] * 100, t0=t)
        self.rec.stop(r["id"])
        ev = self.storage.events(r["id"])
        self.assertEqual(len(ev), 1)
        self.assertIn("vom Startwert", ev[0]["message"])

    def test_exports(self):
        r = self.rec.start({"name": "Export Test", "note": "Notiz <b>", "channels": [{
            "device_id": "demo-laser", "channel_id": "distance", "rules": [{"type": "limit", "high": 10.5}]}]})
        t = self._feed([10.0 + (i % 10) / 10 for i in range(300)], t0=time.time())
        mid = r["id"]
        self.rec.stop(mid)
        summary = self.rec.summary(mid)
        csv = exports.to_csv(self.storage, mid, ";", ",").decode("utf-8-sig")
        self.assertIn("Laser oben (Demo) Abstand [mm]", csv)
        self.assertRegex(csv, r"\d+,\d+")                              # deutsches Dezimalkomma
        xlsx = exports.to_xlsx(self.storage, mid, summary)
        z = zipfile.ZipFile(__import__("io").BytesIO(xlsx))
        self.assertIn("xl/worksheets/sheet3.xml", z.namelist())
        self.assertIn("Auffälligkeiten", z.read("xl/workbook.xml").decode())
        doc = json.loads(exports.to_json(self.storage, mid, summary))
        self.assertEqual(doc["format"], "messplatz-measurement")
        self.assertTrue(doc["samples"]["0"])
        html = exports.report_html(self.storage, mid, summary, {"company": "Firma"})
        self.assertIn("Notiz &lt;b&gt;", html)                          # Text wird sicher eingebettet
        self.assertIn("<svg", html)
        self.assertIn("Als PDF speichern", html)


class ThermoDriverTest(unittest.TestCase):
    def setUp(self):
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen()
        self.port = self.srv.getsockname()[1]
        self.received: list[bytes] = []
        self.emissivity = 950
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn):
        with conn:
            while True:
                cmd = conn.recv(1)
                if not cmd:
                    return
                c = cmd[0]
                raw = {0x01: 1294, 0x02: 1302, 0x03: 1232, 0x04: self.emissivity, 0x05: 1000}.get(c)
                if c == 0x84:
                    data = conn.recv(2)
                    self.emissivity = data[0] << 8 | data[1]
                    raw = self.emissivity
                self.received.append(cmd)
                conn.sendall(bytes([raw >> 8, raw & 0xFF]))

    def tearDown(self):
        self.srv.close()

    def test_decode(self):
        self.assertAlmostEqual(decode_temp(bytes([0x05, 0x0E])), 29.4)   # 1294 -> 29,4 °C
        self.assertEqual(encode_fraction(0.95), bytes([0x03, 0xB6]))

    def test_discover_read_and_set(self):
        cfg = {"thermo_sensors": [{"name": "Ofen", "ip": "127.0.0.1", "port": self.port}]}
        found = list(ThermoCTDriver.discover(cfg))
        self.assertEqual(len(found), 1)
        drv = ThermoCTDriver(found[0])
        drv.open()
        frames = drv.read()
        self.assertEqual(frames[0][1], {"process": 29.4, "head": 30.2, "box": 23.2})
        self.assertEqual(drv.settings()[0].value, 0.95)
        drv.apply_setting("emissivity", 0.9)
        self.assertEqual(self.emissivity, 900)
        drv.close()


class MedaqlibDriverTest(unittest.TestCase):
    def setUp(self):
        medaqlib_mod.reset_library()
        self.fake = FakeMedaqlib()
        MedaqlibDriver.loader = self.fake.loader

    def tearDown(self):
        MedaqlibDriver.loader = None
        medaqlib_mod.reset_library()

    def test_discover_open_read(self):
        sensor = self.fake.plug(type="ILD5500", name="ILD5500-25", interface="TCP/IP", ip="169.254.168.150",
                                serial="01425", rate=500.0)
        self.fake.plug(type="DT62", type_name="DT6220", name="DT6220", interface="TCP/IP", ip="169.254.168.151",
                       serial="777", unit="µm")
        found = {d.id: d for d in MedaqlibDriver.discover({"medaqlib_types": ["ILD5500", "DT62"]})}
        self.assertEqual(set(found), {"ild5500-01425", "dt6220-777"})
        self.assertEqual(found["dt6220-777"].kind, "capacitive")
        self.assertEqual(found["ild5500-01425"].family, "optoNCDT 5500")
        drv = MedaqlibDriver(found["ild5500-01425"])
        drv.open()
        self.assertEqual([c.id for c in drv.info.channels], ["intensity", "distance1", "counter"])
        self.assertTrue(drv.info.channel("distance1").major)
        self.assertEqual(drv.info.channel("distance1").name, "Abstand 1")
        sensor["pending"] += FakeMedaqlib.frames([10.1, 10.2, -1e10 - 4, 10.3])
        frames = drv.read()
        self.assertEqual([round(f[1]["distance1"], 3) if f[1]["distance1"] else None for f in frames],
                         [10.1, 10.2, None, 10.3])
        self.assertEqual(drv.last_invalid_reason, "kein Ziel (kein Peak)")
        self.fake.unplug(sensor)
        with self.assertRaises(Exception):
            drv.read()
        drv.close()
        self.assertFalse(self.fake.instances)


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        config = Config(Path(cls.tmp.name) / "config.json")
        config.update({"demo": True, "search_interval_s": 60})
        cls.app = App(config, Storage(Path(cls.tmp.name) / "api.db"))
        cls.app.start()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        cls.httpd = serve(cls.app, "127.0.0.1", port)
        cls.base = f"http://127.0.0.1:{port}"
        deadline = time.time() + 10
        while time.time() < deadline:
            devs = cls.call("GET", "/api/devices")["devices"]
            if len(devs) == 6 and all(d["status"] == "verbunden" for d in devs):
                break
            time.sleep(0.2)
        time.sleep(1.0)

    @classmethod
    def tearDownClass(cls):
        cls.app.shutdown()
        cls.httpd.shutdown()
        cls.tmp.cleanup()

    @classmethod
    def call(cls, method, path, body=None, raw=False):
        req = urllib.request.Request(cls.base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = r.read()
            return (data, r.headers) if raw else json.loads(data)

    def test_status_and_index(self):
        st = self.call("GET", "/api/status")
        self.assertEqual(st["devices"]["connected"], 6)   # 5 Demo-Sensoren + Demo-Dicke
        self.assertIn("GET /api/devices", self.call("GET", "/api")["endpoints"])

    def test_single_measurement_series(self):
        self.call("POST", "/api/devices/demo-thermo/processing", {"limits": {"process": {"low": 20, "high": 40}}})
        a = self.call("POST", "/api/single", {"device_id": "demo-thermo", "duration_s": 0.3, "series_name": "Reihe"})
        b = self.call("POST", "/api/single", {"device_id": "demo-thermo", "duration_s": 0.3,
                                              "series_id": a["series_id"], "label": "Teil 2"})
        self.assertEqual(a["series_id"], b["series_id"])
        self.assertTrue(b["result"]["channels"]["process"]["ok"])
        m = self.call("GET", f"/api/measurements/{a['series_id']}")
        self.assertEqual([s["label"] for s in m["singles"]], ["Messung 1", "Teil 2"])
        data, headers = self.call("GET", f"/api/measurements/{a['series_id']}/export.xlsx", raw=True)
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertTrue(data.startswith(b"PK"))

    def test_recording_via_api(self):
        r = self.call("POST", "/api/recordings", {"name": "API", "store_rate_hz": 20, "channels": [
            {"device_id": "demo-capa", "channel_id": "distance", "rules": [{"type": "signal", "seconds": 1}]}]})
        time.sleep(1.5)
        self.assertEqual(len(self.call("GET", "/api/recordings")["running"]), 1)
        done = self.call("POST", f"/api/recordings/{r['id']}/stop")
        self.assertEqual(done["status"], "done")
        data = self.call("GET", f"/api/measurements/{r['id']}/data?max=200")
        self.assertGreater(len(data["series"][0]["points"]), 10)
        csv, _ = self.call("GET", f"/api/measurements/{r['id']}/export.csv?sep=comma&decimal=point", raw=True)
        self.assertIn(b"Kapazitiv (Demo) Abstand", csv)
        report, _ = self.call("GET", f"/api/measurements/{r['id']}/report", raw=True)
        self.assertIn(b"Messbericht", report)

    def test_errors_are_readable(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.call("POST", "/api/single", {"device_id": "gibt-es-nicht"})
        self.assertEqual(ctx.exception.code, 404)
        self.assertIn("Sensor nicht gefunden", json.loads(ctx.exception.read())["error"])

    def test_stream_delivers_live_data(self):
        with urllib.request.urlopen(self.base + "/api/stream", timeout=5) as r:
            text = b""
            deadline = time.time() + 3
            while b"event: live" not in text and time.time() < deadline:
                text += r.read1(65536)
        self.assertIn(b"event: hello", text)
        self.assertIn(b"event: live", text)


if __name__ == "__main__":
    unittest.main()


class CalcFormulaTest(unittest.TestCase):
    def test_formula(self):
        from messplatz.drivers.calc import FormulaError, compile_formula
        f = compile_formula("28,5 - A - B", ["A", "B"])
        self.assertAlmostEqual(f({"A": 10.0, "B": 8.0}), 10.5)
        self.assertAlmostEqual(compile_formula("mean(A; B) ^ 2", ["A", "B"])({"A": 1, "B": 3}), 4.0)
        for bad in ("__import__('os')", "A.real", "C + 1", "A +"):
            with self.assertRaises(FormulaError):
                compile_formula(bad, ["A", "B"])


class MsaStatsTest(unittest.TestCase):
    def test_cg_cgk(self):
        from messplatz.stats import msa_type1
        vals = [10.0 + (0.001 if i % 2 else -0.001) for i in range(50)]
        r = msa_type1(vals, 10.0, 0.1)
        self.assertAlmostEqual(r["bias"], 0.0, places=9)
        s = r["std"]
        self.assertAlmostEqual(r["cg"], 0.02 / (6 * s))
        self.assertAlmostEqual(r["cgk"], (0.01 - 0) / (3 * s))
        self.assertTrue(r["capable"])
        self.assertFalse(msa_type1([v + 0.009 for v in vals], 10.0, 0.1)["capable"])   # zu große Abweichung


class _FakeClaude(threading.Thread):
    """Ersetzt die Claude-API im Test: prüft Kopfzeilen und liefert eine feste Antwort."""

    def __init__(self):
        super().__init__(daemon=True)
        from http.server import BaseHTTPRequestHandler, HTTPServer
        outer = self
        self.requests = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.headers, body))
                ok = self.headers.get("x-api-key") == "test-key"
                data = ({"content": [{"type": "text", "text": "Die Messung war stabil."}]} if ok
                        else {"error": {"message": "invalid x-api-key"}})
                raw = json.dumps(data).encode()
                self.send_response(200 if ok else 401)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1/messages"

    def run(self):
        self.httpd.serve_forever()


class NewFeaturesApiTest(ApiTest):
    """Berechnete Kanäle, Fähigkeitsstudie, KI-Auswertung – über die echte API."""

    def test_status_and_index(self):  # bereits in ApiTest
        pass

    test_single_measurement_series = test_recording_via_api = test_status_and_index

    def test_demo_thickness_is_calm_while_part_moves(self):
        d = self.call("GET", "/api/devices/demo-dicke")
        self.assertEqual(d["kind"], "calc")
        self.call("POST", "/api/devices/demo-laser/demo", {"kind": "spike", "size": 1.0})
        time.sleep(1.2)
        a = self.call("GET", "/api/devices/demo-laser/live?channel=distance&since=0")["points"]
        t = self.call("GET", "/api/devices/demo-dicke/live?channel=value&since=0")["points"]
        span = lambda pts: max(p[1] for p in pts[-150:] if p[1] is not None) - min(p[1] for p in pts[-150:] if p[1] is not None)
        self.assertGreater(span(a), 0.3)          # Laser sieht den Stoß
        self.assertLess(span(t), 0.1)             # Dicke bleibt ruhig
        self.assertAlmostEqual(t[-1][1], 9.80, delta=0.02)

    def test_calc_crud(self):
        r = self.call("POST", "/api/calc", {"name": "Summe", "unit": "mm", "formula": "A + B",
                                            "sources": {"A": "demo-laser/distance", "B": "demo-laser-b/distance"}})
        time.sleep(0.6)
        d = self.call("GET", f"/api/devices/{r['id']}")
        self.assertEqual(d["status"], "verbunden")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.call("POST", "/api/calc", {"name": "X", "formula": "A + Z", "sources": {"A": "demo-laser/distance"}})
        self.assertEqual(ctx.exception.code, 400)
        self.call("DELETE", f"/api/calc/{r['id']}")
        self.assertNotIn(r["id"], [x["id"] for x in self.call("GET", "/api/devices")["devices"]])

    def test_msa_flow_and_report(self):
        m = self.call("POST", "/api/msa", {"device_id": "demo-dicke", "reference": 9.8, "tolerance": 0.2, "n": 5})
        for _ in range(5):
            self.call("POST", "/api/single", {"device_id": "demo-dicke", "channels": ["value"], "duration_s": 0.2,
                                              "series_id": m["id"]})
        full = self.call("GET", f"/api/measurements/{m['id']}")
        self.assertEqual(full["kind"], "msa")
        self.assertEqual(full["summary"]["msa"]["n"], 5)
        self.assertIsNotNone(full["summary"]["msa"]["cg"])
        report, _ = self.call("GET", f"/api/measurements/{m['id']}/report", raw=True)
        self.assertIn("Prüfmittelfähigkeit".encode(), report)

    def test_ai_without_and_with_key(self):
        m = self.call("POST", "/api/msa", {"device_id": "demo-dicke", "reference": 9.8, "tolerance": 0.2, "n": 5})
        self.call("POST", "/api/single", {"device_id": "demo-dicke", "duration_s": 0.2, "series_id": m["id"]})
        self.call("POST", "/api/single", {"device_id": "demo-dicke", "duration_s": 0.2, "series_id": m["id"]})
        r = self.call("POST", f"/api/measurements/{m['id']}/ai", {})
        self.assertEqual(r["source"], "regeln")
        with self.assertRaises(urllib.error.HTTPError):
            self.call("POST", f"/api/measurements/{m['id']}/ai", {"question": "Stabil?"})
        fake = _FakeClaude()
        fake.start()
        self.app.ai_url = fake.url
        try:
            cfg = self.call("PATCH", "/api/config", {"ai": {"api_key": "test-key"}})
            self.assertTrue(cfg["ai"]["api_key_set"])
            self.assertNotIn("api_key", cfg["ai"])                       # Schlüssel verlässt nie den Server
            self.assertNotIn("test-key", json.dumps(self.call("GET", "/api/config")))
            r = self.call("POST", f"/api/measurements/{m['id']}/ai", {"question": "Stabil?"})
            self.assertEqual((r["source"], r["text"]), ("claude", "Die Messung war stabil."))
            headers, body = fake.requests[-1]
            self.assertEqual(headers.get("anthropic-version"), "2023-06-01")
            self.assertIn("Stabil?", body["messages"][0]["content"])
            self.call("PATCH", "/api/config", {"ai": {"model": "claude-sonnet-5-5"}})   # leer = Schlüssel bleibt
            self.assertTrue(self.call("GET", "/api/config")["ai"]["api_key_set"])
        finally:
            self.call("PATCH", "/api/config", {"ai": {"api_key_clear": True}})
            self.app.ai_url = ai.API_URL
            fake.httpd.shutdown()


class AccessTest(ApiTest):
    """Zugangsschutz: fremde Webseiten und Zugriffe aus dem Netz brauchen den Schlüssel."""

    def test_status_and_index(self):  # bereits in ApiTest
        pass

    test_single_measurement_series = test_recording_via_api = test_status_and_index

    def _status(self, headers):
        req = urllib.request.Request(self.base + "/api/status", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as exc:
            return exc.code

    def test_foreign_origin_needs_token(self):
        token = self.app.config.get("access_token")
        self.assertTrue(token)
        self.assertEqual(self._status({}), 200)
        self.assertEqual(self._status({"Origin": self.base}), 200)                       # eigene Seite
        self.assertEqual(self._status({"Origin": "http://evil.example"}), 401)          # fremde Webseite
        self.assertEqual(self._status({"Origin": "http://evil.example", "X-Token": "x"}), 401)
        self.assertEqual(self._status({"Origin": "http://evil.example", "X-Token": token}), 200)
        self.assertNotIn(token, json.dumps(self.call("GET", "/api/config")))           # nie an den Browser

    def test_line_api_flow(self):
        r = self.call("POST", "/api/line/start", {"recipe_id": "demo-bolzen", "batch": "T-1"})
        time.sleep(3)
        st = self.call("GET", "/api/line")
        self.assertTrue(st["running"])
        self.assertGreater(st["kpis"]["parts"], 2)
        pair = self.call("GET", "/api/line/pair")
        self.assertIn("<svg", pair["qr_svg"])
        self.call("POST", "/api/line/stop")
        m = self.call("GET", f"/api/measurements/{r['id']}")
        self.assertEqual(m["kind"], "line")
        self.assertGreater(len(m["line"]["parts"]), 2)
        report, _ = self.call("GET", f"/api/measurements/{r['id']}/report", raw=True)
        self.assertIn("Chargenbericht".encode(), report)
        csv, _ = self.call("GET", f"/api/measurements/{r['id']}/export.csv", raw=True)
        self.assertIn("i.O.".encode(), csv)
