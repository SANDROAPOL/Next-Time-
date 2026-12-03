"""Capa de datos (SQLite) del módulo Time Tracker.

El "sistema principal" (usuarios, roles, catálogo de clientes) se simula aquí
con tablas mínimas. En producción estas tablas se sustituyen por las del
sistema existente: el motor sólo necesita leer clientes + rutas + alias.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager

DB_PATH = os.environ.get("TT_DB", os.path.join(os.path.dirname(__file__), "..", "timetracker.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'colaborador',
    token TEXT UNIQUE NOT NULL,
    hourly_cost REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    razon_social TEXT,
    rfc TEXT,
    aspel_empresas TEXT NOT NULL DEFAULT '[]',   -- JSON: números de empresa en Aspel
    paths TEXT NOT NULL DEFAULT '[]',            -- JSON: rutas raíz (Nivel 1)
    keywords TEXT NOT NULL DEFAULT '[]',         -- JSON: alias / palabras clave (Nivel 3)
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Bloques consolidados ("englobe"): lo que ve el usuario en la bandeja.
CREATE TABLE IF NOT EXISTS blocks (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    day TEXT NOT NULL,                       -- YYYY-MM-DD
    client_id INTEGER REFERENCES clients(id),
    process TEXT NOT NULL,
    group_hint TEXT NOT NULL DEFAULT '',     -- sub-agrupación de lo no clasificado
    status TEXT NOT NULL DEFAULT 'pending',  -- pending | confirmed | discarded
    origin TEXT NOT NULL DEFAULT 'auto',     -- auto | adjusted | manual
    touched INTEGER NOT NULL DEFAULT 0,      -- 1 = el usuario ya lo modificó (no se reconstruye)
    adjustment_seconds INTEGER NOT NULL DEFAULT 0,
    extra_tools TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    confirmed_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_blocks_user_day ON blocks(user_id, day);

-- Eventos crudos enviados por el agente (sólo metadatos de ventana).
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    agent_event_id TEXT NOT NULL,            -- idempotencia de la sincronización
    day TEXT NOT NULL,
    start_ts TEXT NOT NULL,
    end_ts TEXT NOT NULL,
    seconds INTEGER NOT NULL,
    process_name TEXT NOT NULL DEFAULT '',
    window_title TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    -- clasificación por reglas (niveles 1-3) calculada al recibir
    rule_client_id INTEGER,
    rule_client_level INTEGER,
    rule_process TEXT,
    -- clasificación efectiva tras contexto (nivel 4 / herencia de proceso)
    client_id INTEGER,
    client_level INTEGER,
    process TEXT,
    tool TEXT NOT NULL DEFAULT '',
    block_id INTEGER REFERENCES blocks(id),
    UNIQUE(user_id, agent_event_id)
);
CREATE INDEX IF NOT EXISTS ix_events_user_day ON events(user_id, day, start_ts);

CREATE TABLE IF NOT EXISTS idle_periods (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    agent_idle_id TEXT NOT NULL,
    day TEXT NOT NULL,
    start_ts TEXT NOT NULL,
    end_ts TEXT NOT NULL,
    seconds INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',  -- pending | discarded | kept | reassigned
    block_id INTEGER REFERENCES blocks(id),
    UNIQUE(user_id, agent_idle_id)
);

-- Bitácora de cambios hechos en la bandeja (auditoría y base para Etapa 2).
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    payload TEXT NOT NULL,
    ts TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

DEFAULT_SETTINGS = {
    "idle_threshold_minutes": "5",     # configurable 3-10
    "context_window_minutes": "5",     # Nivel 4: herencia temporal (1-5 min)
    "sample_seconds": "2",
}


def connect(path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(path or os.environ.get("TT_DB", DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def tx(conn: sqlite3.Connection):
    try:
        conn.execute("BEGIN")
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def init_db(conn: sqlite3.Connection, seed: bool = True) -> None:
    conn.executescript(SCHEMA)
    for k, v in DEFAULT_SETTINGS.items():
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))
    if seed and conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        seed_demo(conn)
    conn.commit()


def seed_demo(conn: sqlite3.Connection) -> None:
    """Catálogo simulado del sistema principal."""
    users = [
        (1, "Ana López", "colaborador", "demo-ana", 180.0),
        (2, "Carlos Ruiz", "colaborador", "demo-carlos", 160.0),
        (3, "Administrador", "admin", "demo-admin", 0.0),
    ]
    conn.executemany("INSERT INTO users(id, name, role, token, hourly_cost) VALUES (?,?,?,?,?)", users)
    clients = [
        ("BS Ecológico", "BS ECOLOGICO SA DE CV", "BEC150312AB1", ["04"],
         [r"Z:\Despacho\Clientes\BS_ECOLOGICO"], ["BS", "BS Ecologico", "Ecologico"]),
        ("Planeta Verde", "PLANETA VERDE DISTRIBUCIONES SA DE CV", "PVD180901QW3", ["07"],
         [r"Z:\Despacho\Clientes\PLANETA_VERDE"], ["Planeta", "PVD"]),
        ("Renacido Construcciones", "RENACIDO CONSTRUCCIONES S DE RL DE CV", "RCO200115TT8", ["11"],
         [r"Z:\Despacho\Clientes\RENACIDO"], ["Renacido", "RCO"]),
        ("Ferretera del Norte", "FERRETERA DEL NORTE SA DE CV", "FNO990707KL2", ["02"],
         [r"Z:\Despacho\Clientes\FERRETERA_NORTE", "/Volumes/Despacho/Clientes/FERRETERA_NORTE"],
         ["Ferretera", "FerreNorte"]),
    ]
    for name, rs, rfc, emp, paths, kws in clients:
        conn.execute(
            "INSERT INTO clients(name, razon_social, rfc, aspel_empresas, paths, keywords) VALUES (?,?,?,?,?,?)",
            (name, rs, rfc, json.dumps(emp), json.dumps(paths), json.dumps(kws)),
        )


def get_settings(conn: sqlite3.Connection) -> dict:
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}


def load_clients(conn: sqlite3.Connection, only_active: bool = True) -> list[dict]:
    q = "SELECT * FROM clients" + (" WHERE active = 1" if only_active else "") + " ORDER BY name"
    out = []
    for r in conn.execute(q):
        d = dict(r)
        for k in ("aspel_empresas", "paths", "keywords"):
            d[k] = json.loads(d[k] or "[]")
        out.append(d)
    return out


def audit(conn: sqlite3.Connection, user_id: int, action: str, payload: dict) -> None:
    conn.execute(
        "INSERT INTO audit_log(user_id, action, payload) VALUES (?,?,?)",
        (user_id, action, json.dumps(payload, ensure_ascii=False)),
    )
