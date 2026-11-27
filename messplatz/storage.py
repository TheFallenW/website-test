"""Alle Messungen dauerhaft in data/messplatz.db (SQLite, eine Datei, nichts zu installieren).

Tabellen (auch für Teampartner direkt lesbar, z. B. mit DB Browser for SQLite):

* measurements  eine Zeile je Messung (Dauermessung oder Einzelmessreihe)
* series        welche Kanäle (Sensor + Messwert) in einer Messung stecken
* samples       Messwerte der Dauermessungen: Mittelwert, Min und Max je Speicherintervall
* singles       Einzelmessungen (je Messung ein Eintrag mit Bezeichnung)
* events        Auffälligkeiten aus Messprotokollen
* templates     gespeicherte Messprotokoll-Vorlagen
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterable, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS measurements (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, note TEXT DEFAULT '',
    tags TEXT DEFAULT '', status TEXT NOT NULL, created REAL NOT NULL, started REAL, ended REAL,
    config TEXT DEFAULT '{}', summary TEXT DEFAULT '{}');
CREATE TABLE IF NOT EXISTS series (
    measurement_id TEXT NOT NULL, idx INTEGER NOT NULL, device_id TEXT NOT NULL, device_name TEXT,
    device_model TEXT, device_kind TEXT, channel_id TEXT NOT NULL, channel_name TEXT, unit TEXT,
    decimals INTEGER DEFAULT 3, low REAL, high REAL, PRIMARY KEY (measurement_id, idx));
CREATE TABLE IF NOT EXISTS samples (
    measurement_id TEXT NOT NULL, idx INTEGER NOT NULL, t REAL NOT NULL, v REAL, vmin REAL, vmax REAL);
CREATE INDEX IF NOT EXISTS samples_by_series ON samples (measurement_id, idx, t);
CREATE TABLE IF NOT EXISTS singles (
    id INTEGER PRIMARY KEY AUTOINCREMENT, measurement_id TEXT NOT NULL, t REAL NOT NULL,
    label TEXT DEFAULT '', note TEXT DEFAULT '', values_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, measurement_id TEXT NOT NULL, idx INTEGER, rule TEXT,
    severity TEXT, t_start REAL NOT NULL, t_end REAL, peak REAL, limit_value REAL, message TEXT);
CREATE TABLE IF NOT EXISTS templates (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, config TEXT NOT NULL, created REAL NOT NULL);
"""


def new_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]


class Storage:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.RLock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self._lock:
            self.db.executescript(SCHEMA)
            self.db.execute("PRAGMA journal_mode=WAL")
            # Messungen, die beim letzten Beenden noch liefen, sind abgebrochen
            self.db.execute("UPDATE measurements SET status='aborted', ended=COALESCE(ended, "
                            "(SELECT MAX(t) FROM samples WHERE samples.measurement_id=measurements.id), started) "
                            "WHERE status='running'")
            self.db.commit()

    # -- Messungen ------------------------------------------------------------------

    def create_measurement(self, kind: str, name: str, series: list[dict[str, Any]],
                           config: Optional[dict] = None, note: str = "", status: str = "running") -> str:
        mid = new_id()
        now = time.time()
        with self._lock:
            self.db.execute("INSERT INTO measurements (id, kind, name, note, status, created, started, config) "
                            "VALUES (?,?,?,?,?,?,?,?)",
                            (mid, kind, name, note, status, now, now, json.dumps(config or {})))
            for i, s in enumerate(series):
                self.db.execute("INSERT INTO series VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                                (mid, i, s["device_id"], s.get("device_name"), s.get("device_model"),
                                 s.get("device_kind"), s["channel_id"], s.get("channel_name"), s.get("unit"),
                                 s.get("decimals", 3), s.get("low"), s.get("high")))
            self.db.commit()
        return mid

    def finish_measurement(self, mid: str, status: str = "done", summary: Optional[dict] = None) -> None:
        with self._lock:
            self.db.execute("UPDATE measurements SET status=?, ended=?, summary=? WHERE id=?",
                            (status, time.time(), json.dumps(summary or {}), mid))
            self.db.commit()

    def update_measurement(self, mid: str, **fields: Any) -> None:
        allowed = {k: v for k, v in fields.items() if k in ("name", "note", "tags", "summary", "config")}
        if not allowed:
            return
        sets = ", ".join(f"{k}=?" for k in allowed)
        values = [json.dumps(v) if k in ("summary", "config") else v for k, v in allowed.items()]
        with self._lock:
            self.db.execute(f"UPDATE measurements SET {sets} WHERE id=?", (*values, mid))
            self.db.commit()

    def delete_measurement(self, mid: str) -> None:
        with self._lock:
            for table in ("samples", "singles", "events", "series"):
                self.db.execute(f"DELETE FROM {table} WHERE measurement_id=?", (mid,))
            self.db.execute("DELETE FROM measurements WHERE id=?", (mid,))
            self.db.commit()

    def measurement(self, mid: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self.db.execute("SELECT * FROM measurements WHERE id=?", (mid,)).fetchone()
            if row is None:
                return None
            out = _row(row)
            out["series"] = [dict(r) for r in self.db.execute(
                "SELECT * FROM series WHERE measurement_id=? ORDER BY idx", (mid,))]
            out["counts"] = {
                "samples": self.db.execute("SELECT COUNT(*) FROM samples WHERE measurement_id=?", (mid,)).fetchone()[0],
                "singles": self.db.execute("SELECT COUNT(*) FROM singles WHERE measurement_id=?", (mid,)).fetchone()[0],
                "events": self.db.execute("SELECT COUNT(*) FROM events WHERE measurement_id=?", (mid,)).fetchone()[0],
            }
            return out

    def list_measurements(self, kind: Optional[str] = None, query: str = "") -> list[dict[str, Any]]:
        sql = "SELECT * FROM measurements"
        args: list[Any] = []
        where = []
        if kind:
            where.append("kind=?")
            args.append(kind)
        if query:
            where.append("(name LIKE ? OR note LIKE ? OR tags LIKE ?)")
            args += [f"%{query}%"] * 3
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created DESC"
        with self._lock:
            rows = [_row(r) for r in self.db.execute(sql, args)]
            for r in rows:
                r["series"] = [dict(s) for s in self.db.execute(
                    "SELECT device_name, device_kind, channel_name, unit FROM series WHERE measurement_id=? "
                    "ORDER BY idx", (r["id"],))]
                r["event_count"] = self.db.execute("SELECT COUNT(*) FROM events WHERE measurement_id=?",
                                                   (r["id"],)).fetchone()[0]
                r["single_count"] = self.db.execute("SELECT COUNT(*) FROM singles WHERE measurement_id=?",
                                                    (r["id"],)).fetchone()[0]
            return rows

    # -- Messwerte --------------------------------------------------------------------

    def add_samples(self, mid: str, rows: Iterable[tuple[int, float, Optional[float], Optional[float],
                                                            Optional[float]]]) -> None:
        with self._lock:
            self.db.executemany("INSERT INTO samples (measurement_id, idx, t, v, vmin, vmax) VALUES (?,?,?,?,?,?)",
                                [(mid, *r) for r in rows])
            self.db.commit()

    def samples(self, mid: str, idx: int, t0: Optional[float] = None,
                t1: Optional[float] = None) -> list[tuple[float, Optional[float], Optional[float], Optional[float]]]:
        sql = "SELECT t, v, vmin, vmax FROM samples WHERE measurement_id=? AND idx=?"
        args: list[Any] = [mid, idx]
        if t0 is not None:
            sql += " AND t>=?"
            args.append(t0)
        if t1 is not None:
            sql += " AND t<=?"
            args.append(t1)
        with self._lock:
            return [tuple(r) for r in self.db.execute(sql + " ORDER BY t", args)]

    # -- Einzelmessungen ------------------------------------------------------------------

    def add_single(self, mid: str, label: str, values: dict[str, Any], note: str = "") -> int:
        with self._lock:
            cur = self.db.execute("INSERT INTO singles (measurement_id, t, label, note, values_json) VALUES (?,?,?,?,?)",
                                  (mid, time.time(), label, note, json.dumps(values)))
            self.db.execute("UPDATE measurements SET ended=? WHERE id=?", (time.time(), mid))
            self.db.commit()
            return int(cur.lastrowid)

    def singles(self, mid: str) -> list[dict[str, Any]]:
        with self._lock:
            return [{**dict(r), "values": json.loads(r["values_json"])} for r in self.db.execute(
                "SELECT id, t, label, note, values_json FROM singles WHERE measurement_id=? ORDER BY t", (mid,))]

    def delete_single(self, mid: str, single_id: int) -> None:
        with self._lock:
            self.db.execute("DELETE FROM singles WHERE measurement_id=? AND id=?", (mid, single_id))
            self.db.commit()

    # -- Ereignisse --------------------------------------------------------------------

    def add_event(self, mid: str, ev: dict[str, Any]) -> int:
        with self._lock:
            cur = self.db.execute("INSERT INTO events (measurement_id, idx, rule, severity, t_start, t_end, peak, "
                                  "limit_value, message) VALUES (?,?,?,?,?,?,?,?,?)",
                                  (mid, ev.get("idx"), ev.get("rule"), ev.get("severity"), ev["t_start"],
                                   ev.get("t_end"), ev.get("peak"), ev.get("limit"), ev.get("message")))
            self.db.commit()
            return int(cur.lastrowid)

    def close_event(self, event_id: int, t_end: float, peak: Optional[float], message: str) -> None:
        with self._lock:
            self.db.execute("UPDATE events SET t_end=?, peak=?, message=? WHERE id=?", (t_end, peak, message, event_id))
            self.db.commit()

    def reopen_event(self, event_id: int) -> None:
        with self._lock:
            self.db.execute("UPDATE events SET t_end=NULL WHERE id=?", (event_id,))
            self.db.commit()

    def events(self, mid: str) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.db.execute(
                "SELECT * FROM events WHERE measurement_id=? ORDER BY t_start", (mid,))]

    # -- Vorlagen ------------------------------------------------------------------------

    def save_template(self, name: str, config: dict[str, Any], template_id: Optional[str] = None) -> str:
        tid = template_id or new_id()
        with self._lock:
            self.db.execute("INSERT OR REPLACE INTO templates VALUES (?,?,?,?)",
                            (tid, name, json.dumps(config), time.time()))
            self.db.commit()
        return tid

    def templates(self) -> list[dict[str, Any]]:
        with self._lock:
            return [{"id": r["id"], "name": r["name"], "config": json.loads(r["config"]), "created": r["created"]}
                    for r in self.db.execute("SELECT * FROM templates ORDER BY name")]

    def delete_template(self, tid: str) -> None:
        with self._lock:
            self.db.execute("DELETE FROM templates WHERE id=?", (tid,))
            self.db.commit()


def _row(row: sqlite3.Row) -> dict[str, Any]:
    out = dict(row)
    for key in ("config", "summary"):
        try:
            out[key] = json.loads(out.get(key) or "{}")
        except ValueError:
            out[key] = {}
    return out
