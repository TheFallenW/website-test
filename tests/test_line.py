"""Linienprüfung: Teileerkennung, Regelkarte, p-Karte, Meldungen, Push, Zugangsschutz, QR-Code."""

from __future__ import annotations

import json
import math
import random
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from messplatz import inline, qr  # noqa: E402
from messplatz.drivers.demo import Conveyor  # noqa: E402
from messplatz.storage import Storage  # noqa: E402


class FakeConfig:
    def __init__(self, data=None):
        self.data = {"demo": True, "line": {"recipes": [], "ntfy_url": "", "push_level": "warn"}, "webhook_url": ""}
        self.data.update(data or {})

    def get(self, k, d=None):
        return json.loads(json.dumps(self.data.get(k, d)))

    def update(self, ch):
        self.data.update(ch)
        return self.data


class FakeDevices:
    def __init__(self):
        info = SimpleNamespace(id="demo-line", name="Förderband (Demo)", model="ILD5500-100", kind="laser",
                               channel=lambda cid: SimpleNamespace(id=cid, name="Abstand", unit="mm"))
        self.devices = {"demo-line": SimpleNamespace(info=info, status="verbunden")}
        self.listeners = []


def feed(lm, conv, t0, seconds, rate=200):
    """Simuliertes Förderband `seconds` lang in Blöcken an die Linie geben."""
    n = int(seconds * rate)
    block = []
    for i in range(n):
        t = t0 + i / rate
        block.append((t, {"distance": conv.sample(t)}))
        if len(block) >= 400:
            for fn in lm.devices.listeners:
                fn("demo-line", block)
            block = []
    for fn in lm.devices.listeners:
        fn("demo-line", block)
    return t0 + n / rate


class StatsTest(unittest.TestCase):
    def test_constants(self):
        self.assertAlmostEqual(inline.c4(5), 0.9400, places=4)
        b3, b4 = inline.b3_b4(5)
        self.assertAlmostEqual(b4, 2.089, places=3)
        self.assertEqual(b3, 0.0)

    def test_binomial(self):
        self.assertAlmostEqual(inline.binom_sf(1, 10, 0.1), 1 - 0.9 ** 10)
        self.assertLess(inline.binom_sf(5, 300, 0.005), inline.P_WARN)       # 5 NIO in 300 bei 0,5 % (erwartet 1,5): auffällig
        self.assertGreater(inline.binom_sf(5, 300, 0.005), inline.P_ACT)
        self.assertLess(inline.binom_sf(7, 300, 0.005), inline.P_ACT)        # 7 NIO: klar zu viel
        self.assertGreater(inline.binom_sf(2, 300, 0.005), inline.P_WARN)    # 2 NIO in 300: noch normal


class LineFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.tmp.name) / "t.db")
        self.events = []
        self.lm = inline.LineManager(FakeConfig(), self.storage, FakeDevices(),
                                     lambda k, d: self.events.append((k, d)))

    def tearDown(self):
        self.lm._stop.set()
        self.storage.db.close()
        self.tmp.cleanup()

    def test_full_run(self):
        lm = self.lm
        mid = lm.start("demo-bolzen", "C-4711")
        conv = Conveyor(random.Random(7))
        t = feed(lm, conv, time.time(), 75)                       # ~120 Teile: Vorlauf (20 x 5) abgeschlossen
        st = lm.state(full=True)
        self.assertGreater(st["kpis"]["parts"], 100)
        self.assertEqual(st["phase"], "regelung")
        L = st["limits"]
        self.assertAlmostEqual(L["center"], 12.0, delta=0.004)
        self.assertAlmostEqual(L["sigma"], 0.006, delta=0.0025)
        parts = self.storage.line_parts(mid)
        self.assertTrue(all(abs(p["value"] - 12.0) < 0.04 for p in parts))   # Kanten sauber abgeschnitten
        self.assertEqual(st["status"], "ok")
        # Werkzeugverschleiß: Höhe steigt -> erst gelb, dann rot
        conv.inject("drift", t)
        t = feed(lm, conv, t, 45)
        st = lm.state(full=True)
        rules = {c["rule"]: c["level"] for c in st["conditions"]}
        self.assertEqual(st["status"], "act")
        self.assertEqual(rules.get("lage_eg"), "act")
        alarms = self.storage.line_alarms(mid)
        self.assertTrue(any(a["rule"] == "lage_eg" for a in alarms))
        for rule in {a["rule"] for a in alarms}:                   # je Regel höchstens eine offene Meldung
            self.assertLessEqual(sum(a["rule"] == rule and a["ack_t"] is None for a in alarms), 1)
        self.assertTrue(any(k == "line_alarm" for k, _ in self.events))
        # Quittieren mit Maßnahme
        open_ = self.storage.line_alarms(mid, open_only=True)
        a = lm.ack(open_[0]["id"], "Werkzeug getauscht", "MK")
        self.assertEqual(a["ack_note"], "Werkzeug getauscht")
        self.assertEqual(len(self.storage.line_alarms(mid, open_only=True)), len(open_) - 1)
        # Charge wechselt nach 300 Teilen automatisch
        conv.inject("reset", t)
        lm.relimit()
        t = feed(lm, conv, t, 120)
        self.assertGreaterEqual(len(self.storage.line_batches(mid)), 1)
        self.assertEqual(self.storage.line_batches(mid)[0]["parts"], 300)
        lm.stop()
        summ = lm.summary(mid)
        self.assertEqual(summ["verdict"], "red")
        self.assertGreater(summ["parts"], 300)
        html = inline.report_html(self.storage, mid, summ, {"company": "Test"})
        self.assertIn("Qualitätsregelkarte", html)
        self.assertIn("Werkzeug getauscht", html)

    def test_nio_quote_and_in_row(self):
        lm = self.lm
        mid = lm.start("demo-bolzen")
        conv = Conveyor(random.Random(3))
        t = feed(lm, conv, time.time(), 20)
        conv.inject("nio", t, size=3)                              # 3 NIO direkt hintereinander
        t = feed(lm, conv, t, 5)
        st = lm.state()
        rules = {c["rule"]: c["level"] for c in st["conditions"]}
        alarms = {a["rule"]: a["level"] for a in self.storage.line_alarms(mid)}
        self.assertEqual(alarms.get("nio_folge"), "act")
        self.assertIn(rules.get("nio_quote"), ("warn", "act"))     # 3 von ~40 bei erlaubten 0,5 %
        self.assertEqual(st["status"], "act")                       # bleibt rot bis quittiert ...
        self.assertNotIn("nio_folge", rules)                        # ... obwohl wieder gute Teile kommen
        for a in self.storage.line_alarms(mid, open_only=True):
            lm.ack(a["id"], "Teile aussortiert")
        self.assertNotEqual(lm.state()["status"], "act") if "nio_quote" not in rules or rules["nio_quote"] != "act" else None
        self.assertEqual(sum(not p["ok"] for p in self.storage.line_parts(mid)), 3)

    def test_sensor_lost(self):
        lm = self.lm
        lm.start("demo-bolzen")
        lm.devices.devices["demo-line"].status = "getrennt"
        lm.tick()
        self.assertEqual(lm.state()["status"], "act")
        lm.devices.devices["demo-line"].status = "verbunden"
        lm.tick()
        self.assertNotIn("signal", [c["rule"] for c in lm.state()["conditions"]])

    def test_recipe_validation(self):
        with self.assertRaises(ValueError):
            inline.validate_recipe({"name": "X", "device_id": "d", "channel_id": "c", "lsl": 5, "usl": 4})
        r = inline.validate_recipe({"name": "Welle 20", "device_id": "d", "channel_id": "c", "lsl": "19,98",
                                    "usl": "20,02", "nominal": 20, "trigger_level": 10, "p0": "0,01"})
        self.assertEqual((r["id"], r["lsl"], r["p0"]), ("rz-welle-20", 19.98, 0.01))


class PushTest(unittest.TestCase):
    def test_ntfy_json(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        got = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                got.append((self.path, self.headers.get("Authorization"),
                            json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        tmp = tempfile.TemporaryDirectory()
        st = Storage(Path(tmp.name) / "t.db")
        cfg = FakeConfig({"line": {"ntfy_url": f"http://127.0.0.1:{srv.server_address[1]}/linie-3-abc",
                                   "ntfy_token": "tk", "push_level": "warn"}})
        lm = inline.LineManager(cfg, st, FakeDevices(), lambda k, d: None, lambda: "http://pc:8080/m?t=x")
        try:
            res = lm.test_alarm("act")
            self.assertIn("gesendet", res["push"])
            path, auth, body = got[-1]
            self.assertEqual((path, auth, body["topic"], body["priority"]), ("/", "Bearer tk", "linie-3-abc", 5))
            self.assertEqual(body["click"], "http://pc:8080/m?t=x")
            cfg.data["line"]["push_level"] = "act"
            self.assertIn("kein Push", lm.test_alarm("warn")["push"])      # gelb wird dann nicht gepusht
        finally:
            lm._stop.set()
            srv.shutdown()
            st.db.close()
            tmp.cleanup()


class QrTest(unittest.TestCase):
    def test_sizes(self):
        self.assertEqual(len(qr.matrix("http://a")), 21)
        self.assertEqual(len(qr.matrix("http://192.168.178.23:8080/m?t=" + "x" * 24)), 33)    # Version 4
        self.assertIn("<svg", qr.svg("test"))
        with self.assertRaises(ValueError):
            qr.matrix("x" * 400)


if __name__ == "__main__":
    unittest.main()
