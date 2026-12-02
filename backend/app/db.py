"""Thin, portable persistence layer.

* SQLite by default (zero setup, great for demos / kiosks).
* PostgreSQL when DATABASE_URL starts with postgres:// or postgresql:// (uses psycopg 3).

The in-memory digital twin is the hot path for simulation; every decision,
plan, approval, work order, notification and audit entry is persisted here.
"""
import glob
import json
import os
import re
import sqlite3
import sys
import threading
from typing import Any, Iterable

from .config import settings


def _import_psycopg():
    """Import psycopg 3. On Windows the bundled binary DLL can be blocked (e.g. Smart App Control);
    fall back to the pure-Python implementation using libpq.dll from a local PostgreSQL install."""
    try:
        import psycopg  # type: ignore
        return psycopg
    except ImportError:
        if sys.platform != "win32":
            raise
        for k in [m for m in sys.modules if m == "psycopg" or m.startswith("psycopg.")]:
            del sys.modules[k]
        bins = sorted(glob.glob(r"C:\Program Files\PostgreSQL\*\bin"), reverse=True)
        if os.getenv("PG_BIN"):
            bins.insert(0, os.environ["PG_BIN"])
        bins = [b for b in bins if os.path.exists(os.path.join(b, "libpq.dll"))]
        if not bins:
            raise ImportError("psycopg could not load libpq. Install PostgreSQL (or set PG_BIN to its bin folder), "
                              "or use DATABASE_URL=sqlite:///./aegis.db")
        os.environ["PATH"] = bins[0] + os.pathsep + os.environ.get("PATH", "")
        os.add_dll_directory(bins[0])
        os.environ["PSYCOPG_IMPL"] = "python"
        import psycopg  # type: ignore
        return psycopg

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS stations (id TEXT PRIMARY KEY, name TEXT, kind TEXT, lat DOUBLE PRECISION, lon DOUBLE PRECISION)""",
    """CREATE TABLE IF NOT EXISTS trips (id TEXT PRIMARY KEY, mode TEXT, number TEXT, name TEXT, origin TEXT, dest TEXT,
        sched_dep INTEGER, sched_arr INTEGER, vehicle TEXT, vtype TEXT, capacity INTEGER, crew_set TEXT, data TEXT)""",
    """CREATE TABLE IF NOT EXISTS crew (id TEXT PRIMARY KEY, crew_set TEXT, name TEXT, role TEXT, base TEXT,
        duty_start INTEGER, fdp_limit INTEGER)""",
    """CREATE TABLE IF NOT EXISTS passengers (id TEXT PRIMARY KEY, name TEXT, lang TEXT, tier TEXT, needs TEXT,
        phone TEXT, email TEXT, channel TEXT)""",
    """CREATE TABLE IF NOT EXISTS bookings (id TEXT PRIMARY KEY, pnr TEXT, pax_id TEXT, legs TEXT, origin TEXT, dest TEXT,
        cls TEXT)""",
    """CREATE TABLE IF NOT EXISTS assets (id TEXT PRIMARY KEY, name TEXT, kind TEXT, station TEXT, segment TEXT,
        metric TEXT, nominal DOUBLE PRECISION, unit TEXT, health DOUBLE PRECISION)""",
    """CREATE TABLE IF NOT EXISTS disruptions (id TEXT PRIMARY KEY, kind TEXT, title TEXT, station TEXT, severity TEXT,
        start_min DOUBLE PRECISION, est_duration DOUBLE PRECISION, confidence DOUBLE PRECISION, status TEXT, revision INTEGER, data TEXT, created_ts DOUBLE PRECISION)""",
    """CREATE TABLE IF NOT EXISTS plans (id TEXT PRIMARY KEY, disruption_id TEXT, revision INTEGER, label TEXT,
        strategy TEXT, title TEXT, confidence DOUBLE PRECISION, recommended INTEGER, status TEXT, kpis TEXT, explanation TEXT,
        data TEXT, created_ts DOUBLE PRECISION)""",
    """CREATE TABLE IF NOT EXISTS approvals (id TEXT PRIMARY KEY, disruption_id TEXT, plan_id TEXT, controller TEXT,
        decision TEXT, reason TEXT, data TEXT, ts DOUBLE PRECISION)""",
    """CREATE TABLE IF NOT EXISTS work_orders (id TEXT PRIMARY KEY, disruption_id TEXT, asset_id TEXT, fault TEXT,
        priority TEXT, status TEXT, p50_min DOUBLE PRECISION, p90_min DOUBLE PRECISION, crew_id TEXT, data TEXT, created_ts DOUBLE PRECISION)""",
    """CREATE TABLE IF NOT EXISTS notifications (id TEXT PRIMARY KEY, disruption_id TEXT, pax_id TEXT, pnr TEXT,
        channel TEXT, lang TEXT, category TEXT, content TEXT, status TEXT, priority INTEGER, ts DOUBLE PRECISION)""",
    """CREATE TABLE IF NOT EXISTS audit_log (id TEXT PRIMARY KEY, actor TEXT, action TEXT, disruption_id TEXT,
        payload TEXT, ts DOUBLE PRECISION)""",
    """CREATE TABLE IF NOT EXISTS llm_cache (k TEXT PRIMARY KEY, v TEXT, ts DOUBLE PRECISION)""",
]

RESET_TABLES = ["stations", "trips", "crew", "passengers", "bookings", "assets", "disruptions", "plans",
                "approvals", "work_orders", "notifications", "audit_log"]


class DB:
    def __init__(self, url: str) -> None:
        self.lock = threading.RLock()
        if url.startswith("postgres"):
            psycopg = _import_psycopg()
            self.kind = "pg"
            # accept SQLAlchemy-style URLs too (postgresql+psycopg2://, postgresql+psycopg://)
            conninfo = re.sub(r"^postgres(ql)?(\+\w+)?://", "postgresql://", url)
            self.conn = psycopg.connect(conninfo, autocommit=True)
        else:
            path = url.split("sqlite:///", 1)[-1] if url.startswith("sqlite") else url
            self.kind = "sqlite"
            self.conn = sqlite3.connect(path, check_same_thread=False)
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
        for ddl in SCHEMA:
            self.execute(ddl)

    def _q(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.kind == "pg" else sql

    def execute(self, sql: str, params: Iterable[Any] = ()):
        with self.lock:
            cur = self.conn.cursor()
            cur.execute(self._q(sql), tuple(params))
            if self.kind == "sqlite":
                self.conn.commit()
            return cur

    def executemany(self, sql: str, rows: list) -> None:
        if not rows:
            return
        with self.lock:
            cur = self.conn.cursor()
            cur.executemany(self._q(sql), rows)
            if self.kind == "sqlite":
                self.conn.commit()

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self.lock:
            cur = self.execute(sql, params)
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def upsert(self, table: str, row: dict, key: str = "id") -> None:
        row = {k: (json.dumps(v, default=str, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
               for k, v in row.items()}
        cols = list(row.keys())
        placeholders = ",".join("?" for _ in cols)
        updates = ",".join(f"{c}=excluded.{c}" for c in cols if c != key)
        sql = f"INSERT INTO {table} ({','.join(cols)}) VALUES ({placeholders}) ON CONFLICT ({key}) DO UPDATE SET {updates}"
        self.execute(sql, [row[c] for c in cols])

    def bulk_insert(self, table: str, rows: list[dict]) -> None:
        if not rows:
            return
        cols = list(rows[0].keys())
        sql = f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})"
        data = [[(json.dumps(r[c], default=str, ensure_ascii=False) if isinstance(r[c], (dict, list)) else r[c])
                 for c in cols] for r in rows]
        self.executemany(sql, data)

    def clear(self) -> None:
        for t in RESET_TABLES:
            self.execute(f"DELETE FROM {t}")


_db: DB | None = None
_db_lock = threading.Lock()


def get_db() -> DB:
    global _db
    with _db_lock:
        if _db is None:
            _db = DB(settings.database_url)
        return _db
