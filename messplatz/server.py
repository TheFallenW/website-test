"""Webserver: liefert die Oberfläche aus und stellt die REST-API + Live-Stream bereit.

Nur Standardbibliothek (http.server). Live-Daten kommen als Server-Sent Events über
/api/stream: einfach zu nutzen, auch aus anderer Software (siehe INTEGRATION.md).
"""

from __future__ import annotations

import json
import logging
import mimetypes
import hmac
import queue
import socket
import re
import threading
import time
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, urlparse

from . import API_VERSION, __version__, ai, exports, inline, qr
from .config import WEB_DIR, Config
from .devices import DeviceManager
from .drivers import DriverError
from .drivers.calc import FormulaError
from .drivers.calc import entry_info as calc_entry_info
from .drivers.thermo_ct import ThermoCTDriver
from .recordings import RecordingManager
from .stats import decimate_minmax
from .storage import Storage

log = logging.getLogger("messplatz.server")


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class App:
    """Alles zusammen: Einstellungen, Speicher, Sensoren, Dauermessungen."""

    def __init__(self, config: Config, storage: Storage) -> None:
        self.config = config
        self.storage = storage
        self.devices = DeviceManager(config)
        self.recordings = RecordingManager(self.devices, storage, config)
        self.line = inline.LineManager(config, storage, self.devices, self.devices.bus.publish, self.phone_url)
        self.recordings.line_summary = self.line.summary
        self.host, self.port, self.httpd = "127.0.0.1", 0, None     # setzt serve()
        self.started = time.time()
        self.ai_url = ai.API_URL
        self.routes: list[tuple[str, re.Pattern, Callable]] = []
        self._register()

    def start(self) -> None:
        self.devices.start()

    # -- Netz / Handy ----------------------------------------------------------------------------

    @property
    def lan(self) -> bool:
        return self.host not in ("127.0.0.1", "localhost", "::1")

    def phone_url(self) -> Optional[str]:
        if not self.lan or not self.port:
            return None
        return f"http://{lan_ip()}:{self.port}/m?t={self.config.get('access_token')}"

    def set_lan(self, enabled: bool) -> None:
        """Netzzugang ein/aus: Webserver auf allen Netzwerkkarten (0.0.0.0) oder nur lokal neu starten."""
        self.config.update({"lan_access": bool(enabled)})
        host = "0.0.0.0" if enabled else "127.0.0.1"
        if host == self.host or self.httpd is None:
            return
        old = self.httpd

        def swap() -> None:
            time.sleep(0.4)                   # Antwort auf diese Anfrage noch zustellen
            old.shutdown()
            old.server_close()
            serve(self, host, self.port)
        threading.Thread(target=swap, daemon=True).start()

    def shutdown(self) -> None:
        self.line.shutdown()
        for rec in self.recordings.running():
            try:
                self.recordings.stop(rec["id"], status="aborted")
            except KeyError:
                pass
        self.devices.shutdown()

    # -- Routen -------------------------------------------------------------------------

    def route(self, method: str, pattern: str) -> Callable:
        regex = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern) + "$")

        def deco(fn: Callable) -> Callable:
            self.routes.append((method, regex, fn))
            return fn
        return deco

    def _register(self) -> None:  # noqa: C901 - eine Liste aller Endpunkte, bewusst an einem Ort
        r = self.route
        dev = self.devices
        rec = self.recordings
        st = self.storage

        @r("GET", "/api")
        def index(q, body):
            return {"name": "Messplatz API", "version": __version__, "api_version": API_VERSION,
                    "endpoints": sorted({f"{m} {p.pattern[1:-1]}" for m, p, _ in self.routes}),
                    "docs": "INTEGRATION.md"}

        @r("GET", "/api/status")
        def status(q, body):
            devs = dev.public()
            return {"version": __version__, "api_version": API_VERSION, "uptime_s": time.time() - self.started,
                    "demo": self.config.get("demo", True), "search": dev.status(),
                    "devices": {"total": len(devs), "connected": sum(d["status"] == "verbunden" for d in devs),
                                "real_connected": sum(d["status"] == "verbunden" and not d["demo"] for d in devs)},
                    "recordings": rec.running()}

        # Sensoren -------------------------------------------------------------------
        @r("GET", "/api/devices")
        def devices(q, body):
            return {"devices": dev.public()}

        @r("POST", "/api/devices/search")
        def search(q, body):
            dev.search_now()
            return {"ok": True}

        @r("GET", "/api/devices/{did}")
        def device(q, body, did):
            return self._dev(did).public()

        @r("PATCH", "/api/devices/{did}")
        def rename(q, body, did):
            self._dev(did)
            if "name" in body:
                dev.rename(did, str(body["name"]))
            return self._dev(did).public()

        @r("DELETE", "/api/devices/{did}")
        def forget(q, body, did):
            self._dev(did)
            dev.remove(did)
            return {"ok": True}

        @r("POST", "/api/devices/{did}/processing")
        def processing(q, body, did):
            self._dev(did)
            return dev.set_processing(did, body.get("averaging"), body.get("subsample"), body.get("limits"))

        @r("POST", "/api/devices/{did}/zero")
        def zero(q, body, did):
            self._dev(did)
            try:
                return dev.zero(did, body.get("channel"), float(body.get("target") or 0), bool(body.get("clear")))
            except ValueError as exc:
                raise ApiError(409, str(exc)) from exc

        @r("POST", "/api/devices/{did}/reset-stats")
        def reset_stats(q, body, did):
            self._dev(did)
            dev.reset_stats(did)
            return {"ok": True}

        @r("POST", "/api/devices/{did}/settings")
        def device_setting(q, body, did):
            self._dev(did)
            try:
                return dev.apply_setting(did, body["key"], body["value"])
            except DriverError as exc:
                raise ApiError(409, str(exc)) from exc

        @r("GET", "/api/devices/{did}/live")
        def live(q, body, did):
            self._dev(did)
            return {"points": dev.live(did, q.get("channel", ""), float(q.get("since", 0)),
                                       int(q.get("max", 600)))}

        @r("POST", "/api/devices/{did}/demo")
        def demo_event(q, body, did):
            self._dev(did)
            try:
                dev.inject_demo(did, body.get("kind", "spike"), **{k: v for k, v in body.items() if k != "kind"})
            except (ValueError, DriverError) as exc:
                raise ApiError(409, str(exc)) from exc
            return {"ok": True}

        @r("POST", "/api/thermo")
        def add_thermo(q, body):
            try:
                entry = {"name": str(body.get("name") or "").strip(), "ip": str(body["ip"]).strip(),
                         "port": int(body["port"]), "model": str(body.get("model") or "CT")}
                info = ThermoCTDriver.entry_info(entry)
            except (KeyError, ValueError) as exc:
                raise ApiError(400, "Bitte IP-Adresse und Port angeben") from exc
            entry["id"] = info.id
            entries = [e for e in self.config.get("thermo_sensors", []) if e.get("id") != info.id]
            self.config.update({"thermo_sensors": entries + [entry]})
            dev.search_now()
            return {"ok": True, "id": info.id}

        @r("DELETE", "/api/thermo/{tid}")
        def remove_thermo(q, body, tid):
            entries = [e for e in self.config.get("thermo_sensors", []) if e.get("id") != tid]
            self.config.update({"thermo_sensors": entries})
            dev.remove(tid)
            return {"ok": True}

        # Berechnete Kanäle -------------------------------------------------------------------
        @r("GET", "/api/calc")
        def calc_list(q, body):
            return {"calc_channels": self.config.get("calc_channels", [])}

        @r("POST", "/api/calc")
        def calc_save(q, body):
            name = str(body.get("name") or "").strip()
            if not name:
                raise ApiError(400, "Bitte einen Namen angeben, z. B. Dicke")
            sources = {str(k).strip().upper(): str(v) for k, v in (body.get("sources") or {}).items() if v}
            if not sources:
                raise ApiError(400, "Bitte mindestens eine Quelle (A) wählen")
            for ref in sources.values():
                did, _, ch = ref.partition("/")
                if did not in dev.devices or ch not in [c.id for c in dev.devices[did].info.channels]:
                    raise ApiError(400, f"Quelle {ref} ist nicht verfügbar")
            entries = self.config.get("calc_channels", [])
            cid = str(body.get("id") or "") or "calc-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
            if not body.get("id"):
                base, k = cid, 2
                while any(e["id"] == cid for e in entries) or cid in dev.devices:
                    cid, k = f"{base}-{k}", k + 1
            entry = {"id": cid, "name": name, "unit": str(body.get("unit") or "").strip(),
                     "decimals": max(0, min(int(body.get("decimals") or 3), 6)),
                     "formula": str(body.get("formula") or "").strip(), "sources": sources}
            try:
                calc_entry_info(entry)
            except FormulaError as exc:
                raise ApiError(400, str(exc)) from exc
            self.config.update({"calc_channels": [e for e in entries if e["id"] != cid] + [entry]})
            dev.remove(cid)
            info = calc_entry_info(entry)
            names = self.config.get("device_names") or {}
            info.name = names.get(cid, info.name)
            dev._add(info, self.config.public())
            return {"ok": True, "id": cid}

        @r("DELETE", "/api/calc/{cid}")
        def calc_delete(q, body, cid):
            self.config.update({"calc_channels": [e for e in self.config.get("calc_channels", []) if e["id"] != cid]})
            dev.remove(cid)
            return {"ok": True}

        # Prüfmittelfähigkeit (MSA Verfahren 1) -------------------------------------------
        @r("POST", "/api/msa")
        def msa_start(q, body):
            did = body.get("device_id")
            d = self._dev(did)
            try:
                ch = d.info.channel(str(body.get("channel_id") or d.info.major().id))
                ref, tol, n = float(body["reference"]), float(body["tolerance"]), int(body.get("n") or 25)
            except (KeyError, ValueError, TypeError) as exc:
                raise ApiError(400, "Bitte Referenzwert des Normals und Toleranz angeben") from exc
            if tol <= 0 or not 5 <= n <= 200:
                raise ApiError(400, "Toleranz muss größer 0 sein, Anzahl zwischen 5 und 200")
            name = (body.get("name") or "").strip() or f"Fähigkeit {d.info.name} {time.strftime('%d.%m.%Y %H:%M')}"
            cfg = {"msa": {"device_id": d.info.id, "device_name": d.info.name, "device_model": d.info.model,
                           "channel_id": ch.id, "channel_name": ch.name, "unit": ch.unit, "decimals": ch.decimals,
                           "reference": ref, "tolerance": tol, "n": n,
                           "duration_s": float(body.get("duration_s") or 0.5)}}
            mid = st.create_measurement("msa", name, [], config=cfg, note=str(body.get("note") or ""), status="done")
            st.update_measurement(mid, summary=rec.summary(mid))
            return {"id": mid}

        # KI-Auswertung ------------------------------------------------------------------------
        @r("POST", "/api/measurements/{mid}/ai")
        def ai_eval(q, body, mid):
            m = self._meas(mid)
            question = (body.get("question") or "").strip() or None
            try:
                res = ai.evaluate(st, mid, rec.summary(mid), self.config.public(), question, self.ai_url)
            except ai.AiError as exc:
                raise ApiError(409, str(exc)) from exc
            if not question:
                st.update_measurement(mid, config={**(m.get("config") or {}), "ai": res})
            return res

        # Einzelmessung --------------------------------------------------------------------
        @r("POST", "/api/single")
        def single(q, body):
            did = body.get("device_id")
            self._dev(did)
            try:
                result = dev.capture(did, body.get("channels"), float(body.get("duration_s") or 1.0))
            except ValueError as exc:
                raise ApiError(409, str(exc)) from exc
            mid = body.get("series_id")
            if not mid or st.measurement(mid) is None:
                name = (body.get("series_name") or "").strip() or time.strftime("Einzelmessungen %d.%m.%Y %H:%M")
                mid = st.create_measurement("single", name, [], status="done")
            label = (body.get("label") or "").strip() or f"Messung {st.measurement(mid)['counts']['singles'] + 1}"
            sid = st.add_single(mid, label, result, body.get("note", ""))
            summary = rec.summary(mid)
            st.update_measurement(mid, summary=summary)
            return {"series_id": mid, "single_id": sid, "label": label, "result": result}

        # Messungen (Archiv) --------------------------------------------------------------
        @r("GET", "/api/measurements")
        def measurements(q, body):
            return {"measurements": st.list_measurements(q.get("kind") or None, q.get("q", ""))}

        @r("GET", "/api/measurements/{mid}")
        def measurement(q, body, mid):
            m = self._meas(mid)
            running = rec.status(mid) if mid in rec.active else None
            summary = m["summary"] if (m["summary"] and not running) else rec.summary(mid)
            out = {**m, "summary": summary, "events": st.events(mid), "running": running,
                   "singles": st.singles(mid) if m["kind"] in ("single", "msa") else []}
            if m["kind"] == "line":
                parts = st.line_parts(mid)
                rcp = {**inline.RECIPE_DEFAULTS, **((m.get("config") or {}).get("recipe") or {})}
                out["line"] = {"batches": st.line_batches(mid), "alarms": st.line_alarms(mid),
                               "subgroups": [[g["i"], g["t"], g["mean"], g["s"]] for g in
                                             inline.make_subgroups([(p["t"], p["value"]) for p in parts], int(rcp["subgroup_n"]))],
                               "parts": [[p["nr"], p["t"], p["value"], p["ok"]] for p in parts[-500:]],
                               "running": self.line.run is not None and self.line.run.mid == mid}
            return out

        @r("PATCH", "/api/measurements/{mid}")
        def edit_measurement(q, body, mid):
            self._meas(mid)
            st.update_measurement(mid, **{k: body[k] for k in ("name", "note", "tags") if k in body})
            return self._meas(mid)

        @r("DELETE", "/api/measurements/{mid}")
        def delete_measurement(q, body, mid):
            self._meas(mid)
            if mid in rec.active:
                rec.stop(mid, status="aborted")
            st.delete_measurement(mid)
            return {"ok": True}

        @r("DELETE", "/api/measurements/{mid}/singles/{sid}")
        def delete_single(q, body, mid, sid):
            self._meas(mid)
            st.delete_single(mid, int(sid))
            st.update_measurement(mid, summary=rec.summary(mid))
            return {"ok": True}

        @r("GET", "/api/measurements/{mid}/data")
        def measurement_data(q, body, mid):
            m = self._meas(mid)
            max_points = int(q.get("max", 1500))
            t0 = float(q["t0"]) if q.get("t0") else None
            t1 = float(q["t1"]) if q.get("t1") else None
            out = []
            for s in m["series"]:
                rows = st.samples(mid, s["idx"], t0, t1)
                pts = decimate_minmax([(r[0], r[1]) for r in rows], max_points)
                env = []
                if rows:
                    step = max(1, len(rows) // max(1, max_points // 2))
                    for b in range(0, len(rows), step):
                        chunk = rows[b:b + step]
                        mins = [r[2] for r in chunk if r[2] is not None]
                        maxs = [r[3] for r in chunk if r[3] is not None]
                        env.append([chunk[0][0], min(mins) if mins else None, max(maxs) if maxs else None])
                out.append({**s, "points": pts, "envelope": env})
            return {"series": out}

        @r("GET", "/api/measurements/{mid}/export.csv")
        def export_csv(q, body, mid):
            self._meas(mid)
            csv_cfg = self.config.get("csv", {})
            sep = {"semicolon": ";", "comma": ",", "tab": "\t"}.get(q.get("sep", ""), csv_cfg.get("separator", ";"))
            decimal = {"comma": ",", "point": "."}.get(q.get("decimal", ""), csv_cfg.get("decimal", ","))
            return Raw(exports.to_csv(st, mid, sep, decimal), "text/csv; charset=utf-8", self._fname(mid, "csv"))

        @r("GET", "/api/measurements/{mid}/export.xlsx")
        def export_xlsx(q, body, mid):
            self._meas(mid)
            return Raw(exports.to_xlsx(st, mid, rec.summary(mid)),
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", self._fname(mid, "xlsx"))

        @r("GET", "/api/measurements/{mid}/export.json")
        def export_json(q, body, mid):
            self._meas(mid)
            return Raw(exports.to_json(st, mid, rec.summary(mid)), "application/json", self._fname(mid, "json"))

        @r("GET", "/api/measurements/{mid}/report")
        def report(q, body, mid):
            m = self._meas(mid)
            if m["kind"] == "line":
                html = inline.report_html(st, mid, rec.summary(mid), self.config.get("report", {}))
                return Raw(html.encode("utf-8"), "text/html; charset=utf-8")
            html = exports.report_html(st, mid, rec.summary(mid), self.config.get("report", {}))
            return Raw(html.encode("utf-8"), "text/html; charset=utf-8")

        # Linienprüfung ------------------------------------------------------------------------
        line = self.line

        def lerr(fn: Callable[[], Any]) -> Any:
            try:
                return fn()
            except KeyError as exc:
                raise ApiError(404, f"Nicht gefunden: {exc}") from exc
            except ValueError as exc:
                raise ApiError(400, str(exc)) from exc

        @r("GET", "/api/line")
        def line_state(q, body):
            return line.state(full=True)

        @r("GET", "/api/line/recipes")
        def line_recipes(q, body):
            return {"recipes": line.recipes()}

        @r("POST", "/api/line/recipes")
        def line_recipe_save(q, body):
            did = body.get("device_id")
            if did not in dev.devices:
                raise ApiError(400, "Bitte einen vorhandenen Sensor wählen")
            return lerr(lambda: line.save_recipe(body))

        @r("DELETE", "/api/line/recipes/{rid}")
        def line_recipe_delete(q, body, rid):
            if line.run and line.run.r["id"] == rid:
                raise ApiError(409, "Dieser Bauteiltyp läuft gerade – erst die Linie stoppen")
            line.delete_recipe(rid)
            return {"ok": True}

        @r("POST", "/api/line/start")
        def line_start(q, body):
            return {"id": lerr(lambda: line.start(str(body.get("recipe_id") or ""), str(body.get("batch") or ""),
                                                  str(body.get("note") or "")))}

        @r("POST", "/api/line/stop")
        def line_stop(q, body):
            return {"id": line.stop()}

        @r("POST", "/api/line/batch")
        def line_batch(q, body):
            return lerr(lambda: line.new_batch(str(body.get("name") or "")))

        @r("POST", "/api/line/relimit")
        def line_relimit(q, body):
            lerr(line.relimit)
            return {"ok": True}

        @r("POST", "/api/line/alarms/{aid}/ack")
        def line_ack(q, body, aid):
            note = str(body.get("note") or "").strip()
            if not note:
                raise ApiError(400, "Bitte kurz eintragen, was getan wurde (z. B. „Werkzeug getauscht“)")
            return lerr(lambda: line.ack(int(aid), note, str(body.get("by") or "")))

        @r("POST", "/api/line/test")
        def line_test(q, body):
            return line.test_alarm("act" if body.get("level") == "act" else "warn")

        @r("GET", "/api/line/pair")
        def line_pair(q, body):
            url = self.phone_url() or f"http://{lan_ip()}:{self.port}/m?t={self.config.get('access_token')}"
            return {"lan": self.lan, "ip": lan_ip(), "port": self.port, "url": url, "qr_svg": qr.svg(url, scale=5)}

        @r("POST", "/api/line/lan")
        def line_lan(q, body):
            self.set_lan(bool(body.get("enabled")))
            return {"ok": True, "lan": bool(body.get("enabled"))}

        @r("POST", "/api/line/token/renew")
        def line_token_renew(q, body):
            import secrets
            self.config.update({"access_token": secrets.token_urlsafe(18)})
            return {"ok": True}

        # Dauermessungen -------------------------------------------------------------------
        @r("GET", "/api/recordings")
        def recordings(q, body):
            return {"running": rec.running()}

        @r("POST", "/api/recordings")
        def start_recording(q, body):
            try:
                return rec.start(body)
            except (KeyError, ValueError) as exc:
                raise ApiError(400, str(exc).strip("'")) from exc

        @r("POST", "/api/recordings/{mid}/stop")
        def stop_recording(q, body, mid):
            try:
                return rec.stop(mid)
            except KeyError as exc:
                raise ApiError(404, "Diese Messung läuft nicht") from exc

        # Vorlagen ------------------------------------------------------------------------------
        @r("GET", "/api/templates")
        def templates(q, body):
            return {"templates": st.templates()}

        @r("POST", "/api/templates")
        def save_template(q, body):
            name = (body.get("name") or "").strip()
            if not name:
                raise ApiError(400, "Bitte einen Namen für die Vorlage angeben")
            return {"id": st.save_template(name, body.get("config") or {}, body.get("id"))}

        @r("DELETE", "/api/templates/{tid}")
        def delete_template(q, body, tid):
            st.delete_template(tid)
            return {"ok": True}

        # Einstellungen ------------------------------------------------------------------------
        @r("GET", "/api/config")
        def get_config(q, body):
            return self.config.client()

        @r("PATCH", "/api/config")
        def set_config(q, body):
            if "ai" in body:
                # Schlüssel nur ändern, wenn ein neuer eingegeben oder ausdrücklich gelöscht wird
                old = self.config.get("ai", {}) or {}
                new = {"model": str((body["ai"] or {}).get("model") or old.get("model") or "claude-sonnet-5-5"),
                       "api_key": old.get("api_key", "")}
                if (body["ai"] or {}).get("api_key"):
                    new["api_key"] = str(body["ai"]["api_key"]).strip()
                if (body["ai"] or {}).get("api_key_clear"):
                    new["api_key"] = ""
                body = {**body, "ai": new}
            if "line" in body:
                old = self.config.get("line", {}) or {}
                new = {**old, **{k: v for k, v in (body["line"] or {}).items() if k in ("ntfy_url", "push_level")}}
                if (body["line"] or {}).get("ntfy_token"):
                    new["ntfy_token"] = str(body["line"]["ntfy_token"]).strip()
                if (body["line"] or {}).get("ntfy_token_clear"):
                    new["ntfy_token"] = ""
                body = {**body, "line": new}
            for key in ("calc_channels", "access_token", "lan_access"):
                body.pop(key, None)
            self.config.update(body)
            data = self.config.client()
            if "demo" in body or "medaqlib_dll" in body or "medaqlib_types" in body:
                if "medaqlib_dll" in body:
                    from .drivers import medaqlib
                    medaqlib.reset_library()
                dev.search_now()
            return data

    # -- Helfer --------------------------------------------------------------------------

    def _dev(self, did: Optional[str]):
        try:
            return self.devices.get(str(did))
        except KeyError as exc:
            raise ApiError(404, "Sensor nicht gefunden") from exc

    def _meas(self, mid: str) -> dict[str, Any]:
        m = self.storage.measurement(mid)
        if m is None:
            raise ApiError(404, "Messung nicht gefunden")
        return m

    def _fname(self, mid: str, ext: str) -> str:
        m = self.storage.measurement(mid) or {}
        name = re.sub(r"[^\w\-. ]+", "_", m.get("name", mid)).strip().replace(" ", "_")
        return f"{name}.{ext}"

    def dispatch(self, method: str, path: str, query: dict[str, str], body: Any) -> Any:
        for m, regex, fn in self.routes:
            if m != method:
                continue
            match = regex.match(path)
            if match:
                return fn(query, body, **match.groupdict())
        raise ApiError(404, f"Unbekannter Endpunkt {method} {path}")

    # -- Live-Stream ---------------------------------------------------------------------------

    def stream(self, write: Callable[[str], None], alive: Callable[[], bool], topics: str = "") -> None:
        """topics=line: nur Linienzustand und Meldungen (leichter Strom für das Handy)."""
        only_line = topics == "line"
        sub = self.devices.bus.subscribe()
        last_t: dict[tuple[str, str], float] = {}
        last_status = 0.0
        try:
            write(_sse("hello", {"version": __version__, "api_version": API_VERSION}))
            while alive():
                deadline = time.time() + 0.25
                while True:
                    try:
                        msg = sub.get(timeout=max(0.0, deadline - time.time()))
                        if not only_line or msg["type"].startswith("line"):
                            write(_sse(msg["type"], msg["data"]))
                    except queue.Empty:
                        break
                now = time.time()
                if only_line:
                    if now - last_status >= 1.0:
                        last_status = now
                        write(_sse("line", self.line.state()))
                    continue
                live: dict[str, Any] = {}
                for d in list(self.devices.devices.values()):
                    if d.status != "verbunden":
                        continue
                    chans = {}
                    with d.lock:
                        for c in d.info.channels:
                            buf = d.buffers.get(c.id)
                            if not buf:
                                continue
                            key = (d.info.id, c.id)
                            since = last_t.get(key, time.time() - 30)
                            pts = []
                            for p in reversed(buf):
                                if p[0] <= since:
                                    break
                                pts.append(p)
                            pts.reverse()
                            if pts:
                                last_t[key] = pts[-1][0]
                                chans[c.id] = decimate_minmax(pts, 80)
                    if chans:
                        live[d.info.id] = chans
                if live:
                    write(_sse("live", live))
                now = time.time()
                if now - last_status >= 1.0:
                    last_status = now
                    write(_sse("devices", self.devices.public()))
                    write(_sse("recordings", self.recordings.running()))
                    write(_sse("line", self.line.state()))
        finally:
            self.devices.bus.unsubscribe(sub)


class Raw:
    def __init__(self, data: bytes, content_type: str, filename: Optional[str] = None) -> None:
        self.data, self.content_type, self.filename = data, content_type, filename


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str, allow_nan=False)}\n\n"


def make_handler(app: App) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = f"Messplatz/{__version__}"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:  # leiser Server
            log.debug(fmt, *args)

        def _cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Token")

        def _authorized(self, query: dict[str, str]) -> bool:
            """Ohne Schlüssel nur vom eigenen PC aus und nur von der eigenen Seite.

            Aus dem Netz (Handy, anderer PC) oder von einer fremden Webseite (die im Browser dieses PCs
            läuft und sonst still auf die API zugreifen könnte) ist der Zugangsschlüssel nötig."""
            ip = self.client_address[0]
            local = ip in ("127.0.0.1", "::1") or ip.startswith("::ffff:127.")
            origin = self.headers.get("Origin")
            same_origin = origin is None or urlparse(origin).netloc == (self.headers.get("Host") or "")
            if local and same_origin:
                return True
            token = str(app.config.get("access_token") or "")
            given = self.headers.get("X-Token") or query.get("t") or ""
            return bool(token) and hmac.compare_digest(given.encode(), token.encode())

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            self._cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            self._handle("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._handle("POST")

        def do_PATCH(self) -> None:  # noqa: N802
            self._handle("PATCH")

        def do_DELETE(self) -> None:  # noqa: N802
            self._handle("DELETE")

        def do_HEAD(self) -> None:  # noqa: N802
            self._static(urlparse(self.path).path)

        def _send(self, status: int, data: bytes, content_type: str, filename: Optional[str] = None,
                  cache: bool = False) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=60" if cache else "no-store")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self._cors()
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _handle(self, method: str) -> None:
            url = urlparse(self.path)
            path = url.path.rstrip("/") or "/"
            query = {k: v[-1] for k, v in parse_qs(url.query).items()}
            if path.startswith("/api") and method != "OPTIONS" and not self._authorized(query):
                return self._send(401, json.dumps({"error": "Kein Zugang: Diese Adresse braucht den Zugangsschlüssel. "
                                                            "Im Cockpit unter Linie → Handy koppeln den QR-Code scannen."},
                                                  ensure_ascii=False).encode(), "application/json; charset=utf-8")
            if path == "/api/stream" and method == "GET":
                return self._stream(query.get("topics", ""))
            if not path.startswith("/api"):
                return self._static(path)
            try:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw) if raw else {}
                result = app.dispatch(method, path, query, body)
                if isinstance(result, Raw):
                    return self._send(200, result.data, result.content_type, result.filename)
                data = json.dumps(result, ensure_ascii=False, default=str, allow_nan=False).encode("utf-8")
                self._send(200, data, "application/json; charset=utf-8")
            except ApiError as exc:
                self._send(exc.status, json.dumps({"error": str(exc)}, ensure_ascii=False).encode(),
                           "application/json; charset=utf-8")
            except json.JSONDecodeError:
                self._send(400, b'{"error": "Ungueltiges JSON"}', "application/json")
            except Exception as exc:  # noqa: BLE001
                log.error("Fehler bei %s %s: %s\n%s", method, path, exc, traceback.format_exc())
                self._send(500, json.dumps({"error": f"Interner Fehler: {exc}"}, ensure_ascii=False).encode(),
                           "application/json; charset=utf-8")

        def _static(self, path: str) -> None:
            rel = "index.html" if path in ("/", "") else "m.html" if path in ("/m", "/m/") else path.lstrip("/")
            file = (WEB_DIR / rel).resolve()
            inside = WEB_DIR.resolve() in file.parents
            if not inside or not file.is_file():
                if "." in rel.rsplit("/", 1)[-1]:     # fehlende Datei (z. B. optionales Logo): 404
                    return self._send(404, b"Nicht gefunden", "text/plain; charset=utf-8")
                file = WEB_DIR / "index.html"        # Single-Page-App: unbekannte Pfade -> Startseite
            ctype = mimetypes.guess_type(str(file))[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript",):
                ctype += "; charset=utf-8"
            self._send(200, file.read_bytes(), ctype)

        def _stream(self, topics: str = "") -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self._cors()
            self.end_headers()
            alive = {"ok": True}

            def write(text: str) -> None:
                try:
                    self.wfile.write(text.encode("utf-8"))
                    self.wfile.flush()
                except OSError:
                    alive["ok"] = False

            app.stream(write, lambda: alive["ok"], topics)
            self.close_connection = True

    return Handler


def lan_ip() -> str:
    """IP-Adresse dieses PCs im lokalen Netz (es wird nichts gesendet)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.254.254.254", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def serve(app: App, host: str, port: int) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    app.host, app.port, app.httpd = host, port, httpd
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, name="http", daemon=True).start()
    return httpd


mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")
_ = Path
