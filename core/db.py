"""Capa unificada de datos (PostgreSQL / Supabase + SQLite) del módulo Time Tracker.

Soporta de manera transparente:
  * **PostgreSQL / Supabase** mediante `psycopg` v3 (`prepare_threshold=None` para
    compatibilidad con Supavisor / PgBouncer transaction pooler y `autocommit=False`)
    cuando el parámetro `path` o `SUPABASE_DB_URL` inicia con `postgres://` o `postgresql://`.
  * **SQLite** (`sqlite3`) cuando se pasa `:memory:`, una ruta de archivo o `TT_DB`.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

try:
    from dotenv import load_dotenv

    load_dotenv(override=False)
    _ROOT_ENV = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".env"))
    if os.path.exists(_ROOT_ENV):
        load_dotenv(_ROOT_ENV, override=False)
except ImportError:  # pragma: no cover
    pass

DB_PATH = os.environ.get(
    "TT_DB",
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "timetracker.db")),
)

DEFAULT_SETTINGS: dict[str, str] = {
    "idle_threshold_minutes": "5",          # configurable 3-10
    "context_window_minutes": "5",          # Nivel 4: herencia temporal (1-5 min)
    "sample_seconds": "2",
    "dead_time_min_minutes": "10",          # Hueco mínimo para detectar tiempo muerto
    "max_recoverable_idle_minutes": "240",  # Máximo lapso recuperable (4 horas)
}

DEMO_USERS: list[tuple[int, str, str, str, str, float, int]] = [
    (1, "contador", "Ana López", "contador", "demo-ana", 180.0, 1),
    (2, "coordinador", "Carlos Ruiz", "coordinador", "demo-carlos", 220.0, 1),
    (3, "admin", "Administrador", "admin", "demo-admin", 0.0, 1),
]

# Login de demostración: correo -> contraseña DEMO_PASSWORD (se guarda con hash PBKDF2)
DEMO_PASSWORD = "NextTime123!"
DEMO_EMAILS: dict[int, str] = {
    1: "ana@despacho.mx",
    2: "carlos@despacho.mx",
    3: "admin@despacho.mx",
}
# Tarifa por hora que se cobra a cada cliente demo (para Rentabilidad)
DEMO_RATES: dict[int, float] = {1: 650.0, 2: 550.0, 3: 600.0, 4: 500.0}

DEMO_CLIENTS: list[tuple[int, str, str, str, list[str], list[str], list[str], int]] = [
    (
        1,
        "BS Ecológico",
        "BS ECOLOGICO SA DE CV",
        "BEC150312AB1",
        ["04"],
        [r"Z:\Despacho\Clientes\BS_ECOLOGICO"],
        ["BS", "BS Ecologico", "Ecologico"],
        1,
    ),
    (
        2,
        "Planeta Verde",
        "PLANETA VERDE DISTRIBUCIONES SA DE CV",
        "PVD180901QW3",
        ["07"],
        [r"Z:\Despacho\Clientes\PLANETA_VERDE"],
        ["Planeta", "PVD"],
        1,
    ),
    (
        3,
        "Renacido Construcciones",
        "RENACIDO CONSTRUCCIONES S DE RL DE CV",
        "RCO200115TT8",
        ["11"],
        [r"Z:\Despacho\Clientes\RENACIDO"],
        ["Renacido", "RCO"],
        1,
    ),
    (
        4,
        "Ferretera del Norte",
        "FERRETERA DEL NORTE SA DE CV",
        "FNO990707KL2",
        ["02"],
        [r"Z:\Despacho\Clientes\FERRETERA_NORTE", "/Volumes/Despacho/Clientes/FERRETERA_NORTE"],
        ["Ferretera", "FerreNorte"],
        1,
    ),
]

SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'contador',
    token TEXT UNIQUE NOT NULL,
    hourly_cost REAL NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    email TEXT,
    password_hash TEXT
);

CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    razon_social TEXT,
    rfc TEXT,
    aspel_empresas TEXT NOT NULL DEFAULT '[]',
    paths TEXT NOT NULL DEFAULT '[]',
    keywords TEXT NOT NULL DEFAULT '[]',
    active INTEGER NOT NULL DEFAULT 1,
    hourly_rate REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS blocks (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    day TEXT NOT NULL,
    client_id INTEGER REFERENCES clients(id),
    process TEXT NOT NULL,
    group_hint TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    origin TEXT NOT NULL DEFAULT 'auto',
    touched INTEGER NOT NULL DEFAULT 0,
    adjustment_seconds INTEGER NOT NULL DEFAULT 0,
    extra_tools TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    confirmed_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_blocks_user_day ON blocks(user_id, day);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    agent_event_id TEXT NOT NULL,
    day TEXT NOT NULL,
    start_ts TEXT NOT NULL,
    end_ts TEXT NOT NULL,
    seconds INTEGER NOT NULL,
    process_name TEXT NOT NULL DEFAULT '',
    window_title TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    rule_client_id INTEGER,
    rule_client_level INTEGER,
    rule_process TEXT,
    client_id INTEGER,
    client_level INTEGER,
    process TEXT,
    tool TEXT NOT NULL DEFAULT '',
    block_id INTEGER REFERENCES blocks(id),
    UNIQUE(user_id, agent_event_id)
);
CREATE INDEX IF NOT EXISTS ix_events_user_day ON events(user_id, day, start_ts);
CREATE INDEX IF NOT EXISTS ix_events_block_id ON events(block_id);

CREATE TABLE IF NOT EXISTS idle_periods (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    agent_idle_id TEXT NOT NULL,
    day TEXT NOT NULL,
    start_ts TEXT NOT NULL,
    end_ts TEXT NOT NULL,
    seconds INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    source TEXT NOT NULL DEFAULT 'agent',
    block_id INTEGER REFERENCES blocks(id),
    UNIQUE(user_id, agent_idle_id)
);
CREATE INDEX IF NOT EXISTS ix_idle_periods_user_day ON idle_periods(user_id, day);

CREATE TABLE IF NOT EXISTS learned_rules (
    id INTEGER PRIMARY KEY,
    signature_hash TEXT UNIQUE NOT NULL,
    signature_type TEXT NOT NULL,
    pattern_preview TEXT NOT NULL DEFAULT '',
    client_id INTEGER NOT NULL REFERENCES clients(id),
    process TEXT NOT NULL,
    confidence_hits INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER REFERENCES users(id),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_learned_rules_client ON learned_rules(client_id);

CREATE TABLE IF NOT EXISTS day_closures (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    day TEXT NOT NULL,
    closed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    closed_by INTEGER NOT NULL REFERENCES users(id),
    total_seconds INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    UNIQUE(user_id, day)
);
CREATE INDEX IF NOT EXISTS ix_day_closures_user_day ON day_closures(user_id, day);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    payload TEXT NOT NULL,
    ts TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_audit_log_user_ts ON audit_log(user_id, ts);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meetings (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    client_id INTEGER REFERENCES clients(id),
    process TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    start_ts TEXT NOT NULL,
    end_ts TEXT,
    block_id INTEGER REFERENCES blocks(id)
);
CREATE INDEX IF NOT EXISTS ix_meetings_user ON meetings(user_id, end_ts);
"""

POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'contador' CHECK (role IN ('admin', 'coordinador', 'contador')),
    token TEXT UNIQUE NOT NULL,
    hourly_cost DOUBLE PRECISION NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    email TEXT,
    password_hash TEXT
);

CREATE TABLE IF NOT EXISTS clients (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    razon_social TEXT,
    rfc TEXT,
    aspel_empresas TEXT NOT NULL DEFAULT '[]',
    paths TEXT NOT NULL DEFAULT '[]',
    keywords TEXT NOT NULL DEFAULT '[]',
    active INTEGER NOT NULL DEFAULT 1,
    hourly_rate DOUBLE PRECISION NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS blocks (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    day TEXT NOT NULL,
    client_id INTEGER REFERENCES clients(id),
    process TEXT NOT NULL,
    group_hint TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    origin TEXT NOT NULL DEFAULT 'auto',
    touched INTEGER NOT NULL DEFAULT 0,
    adjustment_seconds INTEGER NOT NULL DEFAULT 0,
    extra_tools TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
    updated_at TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
    confirmed_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_blocks_user_day ON blocks(user_id, day);

CREATE TABLE IF NOT EXISTS events (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    agent_event_id TEXT NOT NULL,
    day TEXT NOT NULL,
    start_ts TEXT NOT NULL,
    end_ts TEXT NOT NULL,
    seconds INTEGER NOT NULL,
    process_name TEXT NOT NULL DEFAULT '',
    window_title TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    rule_client_id INTEGER,
    rule_client_level INTEGER,
    rule_process TEXT,
    client_id INTEGER,
    client_level INTEGER,
    process TEXT,
    tool TEXT NOT NULL DEFAULT '',
    block_id INTEGER REFERENCES blocks(id),
    UNIQUE(user_id, agent_event_id)
);
CREATE INDEX IF NOT EXISTS ix_events_user_day ON events(user_id, day, start_ts);
CREATE INDEX IF NOT EXISTS ix_events_block_id ON events(block_id);

CREATE TABLE IF NOT EXISTS idle_periods (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    agent_idle_id TEXT NOT NULL,
    day TEXT NOT NULL,
    start_ts TEXT NOT NULL,
    end_ts TEXT NOT NULL,
    seconds INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    source TEXT NOT NULL DEFAULT 'agent',
    block_id INTEGER REFERENCES blocks(id),
    UNIQUE(user_id, agent_idle_id)
);
CREATE INDEX IF NOT EXISTS ix_idle_periods_user_day ON idle_periods(user_id, day);

CREATE TABLE IF NOT EXISTS learned_rules (
    id SERIAL PRIMARY KEY,
    signature_hash TEXT UNIQUE NOT NULL,
    signature_type TEXT NOT NULL,
    pattern_preview TEXT NOT NULL DEFAULT '',
    client_id INTEGER NOT NULL REFERENCES clients(id),
    process TEXT NOT NULL,
    confidence_hits INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER REFERENCES users(id),
    updated_at TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
);
CREATE INDEX IF NOT EXISTS ix_learned_rules_client ON learned_rules(client_id);

CREATE TABLE IF NOT EXISTS day_closures (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    day TEXT NOT NULL,
    closed_at TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
    closed_by INTEGER NOT NULL REFERENCES users(id),
    total_seconds INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    UNIQUE(user_id, day)
);
CREATE INDEX IF NOT EXISTS ix_day_closures_user_day ON day_closures(user_id, day);

CREATE TABLE IF NOT EXISTS audit_log (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    payload TEXT NOT NULL,
    ts TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
);
CREATE INDEX IF NOT EXISTS ix_audit_log_user_ts ON audit_log(user_id, ts);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meetings (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    client_id INTEGER REFERENCES clients(id),
    process TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    start_ts TEXT NOT NULL,
    end_ts TEXT,
    block_id INTEGER REFERENCES blocks(id)
);
CREATE INDEX IF NOT EXISTS ix_meetings_user ON meetings(user_id, end_ts);
"""

# Alias retrocompatible
SCHEMA = SQLITE_SCHEMA


def now_iso() -> str:
    """Devuelve marca de tiempo UTC en formato ISO-8601 con precisión de segundos."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def is_postgres_dsn(dsn_or_path: str | None) -> bool:
    if not dsn_or_path:
        return False
    val = dsn_or_path.strip().lower()
    return val.startswith("postgres://") or val.startswith("postgresql://")


class HybridRow:
    """Fila híbrida compatible con `sqlite3.Row` y diccionarios.

    Soporta acceso por nombre (`row["col"]`), por índice/slice (`row[0]`, `row[:2]`),
    conversión `dict(row)`, desempaquetado `a, b = row` y métodos `.get()`, `.keys()`,
    `.values()`, `.items()`.
    """

    __slots__ = ("_columns", "_values", "_index")

    def __init__(self, columns: Sequence[str], values: Sequence[Any]):
        self._columns: tuple[str, ...] = tuple(columns)
        self._values: tuple[Any, ...] = tuple(values)
        index: dict[str, int] = {}
        for i, col in enumerate(self._columns):
            if col not in index:
                index[col] = i
        self._index = index

    def __getitem__(self, key: int | slice | str) -> Any:
        if isinstance(key, (int, slice)):
            return self._values[key]
        if isinstance(key, str):
            idx = self._index.get(key)
            if idx is None:
                idx = self._index.get(key.lower())
            if idx is None:
                raise KeyError(key)
            return self._values[idx]
        raise TypeError(f"Índice de fila inválido: {type(key)!r}")

    def get(self, key: str, default: Any = None) -> Any:
        idx = self._index.get(key)
        if idx is None:
            idx = self._index.get(key.lower())
        return self._values[idx] if idx is not None else default

    def keys(self) -> list[str]:
        return list(self._columns)

    def values(self) -> list[Any]:
        return list(self._values)

    def items(self) -> list[tuple[str, Any]]:
        return list(zip(self._columns, self._values))

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and (key in self._index or key.lower() in self._index)

    def __len__(self) -> int:
        return len(self._values)

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, HybridRow):
            return self._columns == other._columns and self._values == other._values
        if isinstance(other, dict):
            return dict(self) == other
        if isinstance(other, tuple):
            return self._values == other
        return NotImplemented

    def __repr__(self) -> str:
        pairs = ", ".join(f"{k}={v!r}" for k, v in zip(self._columns, self._values))
        return f"HybridRow({pairs})"


def _extract_columns(description: Any) -> tuple[str, ...]:
    if not description:
        return ()
    cols: list[str] = []
    for col in description:
        if hasattr(col, "name"):
            cols.append(str(col.name))
        elif isinstance(col, (tuple, list)) and col:
            cols.append(str(col[0]))
        else:
            cols.append(str(col))
    return tuple(cols)


class DBCursor:
    """Cursor unificado que envuelve cursores de `sqlite3` o `psycopg` devolviendo `HybridRow`."""

    def __init__(self, raw_cursor: Any, backend: str):
        self._raw = raw_cursor
        self.backend = backend
        self._columns = _extract_columns(getattr(raw_cursor, "description", None))

    def _wrap(self, row: Any) -> HybridRow | None:
        if row is None:
            return None
        if isinstance(row, HybridRow):
            return row
        if isinstance(row, dict):
            return HybridRow(tuple(row.keys()), tuple(row.values()))
        if isinstance(row, sqlite3.Row):
            return HybridRow(row.keys(), tuple(row))
        cols = self._columns or _extract_columns(getattr(self._raw, "description", None))
        return HybridRow(cols, tuple(row))

    @property
    def description(self) -> Any:
        return getattr(self._raw, "description", None)

    @property
    def rowcount(self) -> int:
        rc = getattr(self._raw, "rowcount", -1)
        return 0 if rc is None or rc < 0 else int(rc)

    @property
    def lastrowid(self) -> int | None:
        return getattr(self._raw, "lastrowid", None)

    def fetchone(self) -> HybridRow | None:
        if self._raw is None:
            return None
        return self._wrap(self._raw.fetchone())

    def fetchall(self) -> list[HybridRow]:
        if self._raw is None:
            return []
        return [r for r in (self._wrap(x) for x in self._raw.fetchall()) if r is not None]

    def fetchmany(self, size: int | None = None) -> list[HybridRow]:
        if self._raw is None:
            return []
        rows = self._raw.fetchmany() if size is None else self._raw.fetchmany(size)
        return [r for r in (self._wrap(x) for x in rows) if r is not None]

    def __iter__(self) -> Iterator[HybridRow]:
        if self._raw is None:
            return
        for item in self._raw:
            wrapped = self._wrap(item)
            if wrapped is not None:
                yield wrapped

    def close(self) -> None:
        if self._raw is not None and hasattr(self._raw, "close"):
            self._raw.close()


_DOLLAR_TAG_RE = re.compile(r"^\$[A-Za-z0-9_]*\$")
_INSERT_OR_IGNORE_RE = re.compile(r"^(\s*(?:--[^\n]*\n|\s)*)INSERT\s+OR\s+IGNORE\s+INTO\b", re.IGNORECASE)
_RETURNING_TAIL_RE = re.compile(r"\bRETURNING\b[\s\S]*$", re.IGNORECASE)


def _rewrite_insert_or_ignore_for_postgres(sql: str) -> str:
    m = _INSERT_OR_IGNORE_RE.match(sql)
    if not m:
        return sql
    body = _INSERT_OR_IGNORE_RE.sub(r"\1INSERT INTO", sql, count=1)
    if re.search(r"\bON\s+CONFLICT\b", body, flags=re.IGNORECASE):
        return body
    stripped = body.rstrip()
    semi = ";" if stripped.endswith(";") else ""
    if semi:
        stripped = stripped[:-1].rstrip()
    ret_match = _RETURNING_TAIL_RE.search(stripped)
    if ret_match:
        prefix = stripped[: ret_match.start()].rstrip()
        returning_clause = stripped[ret_match.start() :]
        return f"{prefix} ON CONFLICT DO NOTHING {returning_clause}{semi}"
    return f"{stripped} ON CONFLICT DO NOTHING{semi}"


def translate_sql(sql: str, backend: str = "postgres", has_params: bool = True) -> str:
    """Traduce placeholders `?` (fuera de literales/comentarios) e `INSERT OR IGNORE` a PostgreSQL."""
    if backend != "postgres":
        return sql

    sql = _rewrite_insert_or_ignore_for_postgres(sql)
    out: list[str] = []
    i = 0
    n = len(sql)

    while i < n:
        ch = sql[i]

        # Comentario de línea -- ...
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            end = sql.find("\n", i + 2)
            seg = sql[i:] if end == -1 else sql[i : end + 1]
            if has_params:
                seg = re.sub(r"%(?!%)", "%%", seg)
            out.append(seg)
            if end == -1:
                break
            i = end + 1
            continue

        # Comentario de bloque /* ... */
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            end = sql.find("*/", i + 2)
            seg = sql[i:] if end == -1 else sql[i : end + 2]
            if has_params:
                seg = re.sub(r"%(?!%)", "%%", seg)
            out.append(seg)
            if end == -1:
                break
            i = end + 2
            continue

        # Literal de cadena '...'
        if ch == "'":
            out.append("'")
            i += 1
            while i < n:
                c = sql[i]
                if c == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        out.append("''")
                        i += 2
                        continue
                    out.append("'")
                    i += 1
                    break
                if c == "%" and has_params:
                    if i + 1 < n and sql[i + 1] == "%":
                        out.append("%%")
                        i += 2
                        continue
                    out.append("%%")
                    i += 1
                    continue
                out.append(c)
                i += 1
            continue

        # Identificador entre comillas dobles "..."
        if ch == '"':
            out.append('"')
            i += 1
            while i < n:
                c = sql[i]
                if c == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        out.append('""')
                        i += 2
                        continue
                    out.append('"')
                    i += 1
                    break
                out.append(c)
                i += 1
            continue

        # Bloques dollar-quoted $tag$...$tag$ en PostgreSQL
        if ch == "$":
            dm = _DOLLAR_TAG_RE.match(sql[i:])
            if dm:
                tag = dm.group(0)
                end = sql.find(tag, i + len(tag))
                if end != -1:
                    inner = sql[i + len(tag) : end]
                    if has_params:
                        inner = re.sub(r"%(?!%)", "%%", inner)
                    out.append(tag + inner + tag)
                    i = end + len(tag)
                    continue

        # Placeholder posicional ? -> %s
        if ch == "?":
            out.append("%s")
            i += 1
            continue

        # Operador % suelto cuando hay parámetros en psycopg
        if ch == "%" and has_params:
            nxt = sql[i + 1] if i + 1 < n else ""
            if nxt == "%":
                out.append("%%")
                i += 2
                continue
            if nxt in ("s", "b", "t", "("):
                out.append("%")
                i += 1
                continue
            out.append("%%")
            i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def split_sql_statements(script: str) -> list[str]:
    """Divide un script SQL multi-sentencia respetando comillas, bloques `$$` y comentarios."""
    statements: list[str] = []
    buf: list[str] = []
    has_code = False
    i = 0
    n = len(script)

    while i < n:
        ch = script[i]

        if ch == "-" and i + 1 < n and script[i + 1] == "-":
            end = script.find("\n", i + 2)
            if end == -1:
                buf.append(script[i:])
                break
            buf.append(script[i : end + 1])
            i = end + 1
            continue

        if ch == "/" and i + 1 < n and script[i + 1] == "*":
            end = script.find("*/", i + 2)
            if end == -1:
                buf.append(script[i:])
                break
            buf.append(script[i : end + 2])
            i = end + 2
            continue

        if ch == "'":
            has_code = True
            buf.append("'")
            i += 1
            while i < n:
                c = script[i]
                buf.append(c)
                i += 1
                if c == "'":
                    if i < n and script[i] == "'":
                        buf.append("'")
                        i += 1
                        continue
                    break
            continue

        if ch == '"':
            has_code = True
            buf.append('"')
            i += 1
            while i < n:
                c = script[i]
                buf.append(c)
                i += 1
                if c == '"':
                    if i < n and script[i] == '"':
                        buf.append('"')
                        i += 1
                        continue
                    break
            continue

        if ch == "$":
            dm = _DOLLAR_TAG_RE.match(script[i:])
            if dm:
                tag = dm.group(0)
                end = script.find(tag, i + len(tag))
                if end != -1:
                    has_code = True
                    buf.append(script[i : end + len(tag)])
                    i = end + len(tag)
                    continue

        if ch == ";":
            stmt = "".join(buf).strip()
            if stmt and has_code:
                statements.append(stmt)
            buf = []
            has_code = False
            i += 1
            continue

        if not ch.isspace():
            has_code = True
        buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail and has_code:
        statements.append(tail)
    return statements


class DBConnection:
    """Conexión unificada para PostgreSQL (`psycopg` v3) y SQLite (`sqlite3`)."""

    def __init__(self, raw_conn: Any, backend: str = "sqlite"):
        if backend not in ("postgres", "sqlite"):
            raise ValueError(f"Backend no soportado: {backend!r}")
        self.raw = raw_conn
        self.backend = backend
        self._tx_depth = 0

    def cursor(self) -> Any:
        return self.raw.cursor()

    def execute(self, sql: str, params: Sequence[Any] | None = ()) -> DBCursor:
        param_tuple = tuple(params) if params else ()
        has_params = len(param_tuple) > 0
        if self.backend == "postgres":
            pg_sql = translate_sql(sql, backend="postgres", has_params=has_params)
            cur = self.raw.cursor()
            if has_params:
                cur.execute(pg_sql, param_tuple)
            else:
                cur.execute(pg_sql)
            return DBCursor(cur, "postgres")
        cur = self.raw.execute(sql, param_tuple) if has_params else self.raw.execute(sql)
        return DBCursor(cur, "sqlite")

    def executemany(self, sql: str, seq_of_params: Iterable[Sequence[Any]]) -> DBCursor:
        items = [tuple(p) for p in seq_of_params]
        if not items:
            return DBCursor(None, self.backend)
        if self.backend == "postgres":
            pg_sql = translate_sql(sql, backend="postgres", has_params=True)
            cur = self.raw.cursor()
            cur.executemany(pg_sql, items)
            return DBCursor(cur, "postgres")
        cur = self.raw.executemany(sql, items)
        return DBCursor(cur, "sqlite")

    def executescript(self, sql: str) -> None:
        if self.backend == "postgres":
            cur = self.raw.cursor()
            for stmt in split_sql_statements(sql):
                upper = stmt.strip().upper()
                if upper in ("BEGIN", "BEGIN TRANSACTION", "COMMIT", "END"):
                    continue
                cur.execute(stmt)
            return
        self.raw.executescript(sql)

    def commit(self) -> None:
        self.raw.commit()

    def rollback(self) -> None:
        self.raw.rollback()

    def close(self) -> None:
        self.raw.close()

    @property
    def in_transaction(self) -> bool:
        return bool(getattr(self.raw, "in_transaction", False))

    def __enter__(self) -> DBConnection:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc_type is not None:
            self.rollback()
        else:
            self.commit()


def _resolve_target(path: str | None) -> str:
    if path is not None and str(path).strip() != "":
        return str(path).strip()
    supa = os.environ.get("SUPABASE_DB_URL", "").strip()
    if supa:
        return supa
    tt = os.environ.get("TT_DB", "").strip()
    if tt:
        return tt
    return DB_PATH


def connect(path: str | None = None) -> DBConnection:
    """Abre una conexión `DBConnection` hacia Supabase/PostgreSQL o SQLite."""
    if isinstance(path, DBConnection):
        return path
    target = _resolve_target(path)
    if is_postgres_dsn(target):
        import psycopg

        raw_pg = psycopg.connect(
            target,
            autocommit=False,
            prepare_threshold=None,
        )
        return DBConnection(raw_pg, backend="postgres")

    if target != ":memory:":
        parent = os.path.dirname(os.path.abspath(target))
        if parent:
            os.makedirs(parent, exist_ok=True)
    raw_sq = sqlite3.connect(target, check_same_thread=False)
    raw_sq.execute("PRAGMA foreign_keys = ON")
    if target != ":memory:":
        raw_sq.execute("PRAGMA journal_mode = WAL")
    return DBConnection(raw_sq, backend="sqlite")


@contextmanager
def tx(conn: DBConnection | sqlite3.Connection):
    """Contexto transaccional atómico compatible con PostgreSQL y SQLite (soporta anidación)."""
    if not isinstance(conn, DBConnection):
        # Compatibilidad directa si alguien pasa un sqlite3.Connection crudo
        in_tx = getattr(conn, "in_transaction", False)
        if in_tx:
            conn.execute("SAVEPOINT sp_raw")
            try:
                yield conn
                conn.execute("RELEASE SAVEPOINT sp_raw")
            except Exception:
                conn.execute("ROLLBACK TO SAVEPOINT sp_raw")
                conn.execute("RELEASE SAVEPOINT sp_raw")
                raise
        else:
            conn.execute("BEGIN")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return

    conn._tx_depth += 1
    depth = conn._tx_depth
    try:
        if depth > 1:
            sp = f"sp_{depth}"
            conn.execute(f"SAVEPOINT {sp}")
            try:
                yield conn
                conn.execute(f"RELEASE SAVEPOINT {sp}")
            except Exception:
                conn.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                conn.execute(f"RELEASE SAVEPOINT {sp}")
                raise
        elif conn.backend == "postgres":
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        else:
            if not conn.in_transaction:
                conn.raw.execute("BEGIN")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
    finally:
        conn._tx_depth -= 1


def insert_id(conn: DBConnection, sql: str, params: Sequence[Any] = ()) -> int:
    """Ejecuta un `INSERT` y devuelve el `id` autogenerado (`RETURNING id` en Postgres, `lastrowid` en SQLite)."""
    stripped = sql.rstrip()
    if stripped.endswith(";"):
        stripped = stripped[:-1].rstrip()
    has_returning = bool(_RETURNING_TAIL_RE.search(stripped))

    if getattr(conn, "backend", "sqlite") == "postgres":
        pg_sql = stripped if has_returning else f"{stripped} RETURNING id"
        cur = conn.execute(pg_sql, params)
        row = cur.fetchone()
        if row is None:
            raise RuntimeError("INSERT ... RETURNING id no devolvió fila")
        return int(row[0])

    cur = conn.execute(stripped, params)
    if has_returning:
        row = cur.fetchone()
        if row is None:
            raise RuntimeError("INSERT ... RETURNING id no devolvió fila")
        return int(row[0])
    if cur.lastrowid is None:
        raise RuntimeError("No se obtuvo lastrowid tras INSERT en SQLite")
    return int(cur.lastrowid)


def _migrate_existing_schema(conn: DBConnection) -> None:
    """Aplica migraciones seguras idempotentes sobre bases preexistentes."""
    if conn.backend == "sqlite":
        user_cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
        if user_cols:
            if "username" not in user_cols:
                conn.execute("ALTER TABLE users ADD COLUMN username TEXT")
                conn.execute(
                    """UPDATE users
                       SET username = CASE id
                           WHEN 1 THEN 'contador'
                           WHEN 2 THEN 'coordinador'
                           WHEN 3 THEN 'admin'
                           ELSE 'user_' || id
                       END
                       WHERE username IS NULL OR username = ''"""
                )
                conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_username ON users(username)")
            if "active" not in user_cols:
                conn.execute("ALTER TABLE users ADD COLUMN active INTEGER NOT NULL DEFAULT 1")

            for col, ddl in (("email", "TEXT"), ("password_hash", "TEXT")):
                if col not in user_cols:
                    conn.execute(f"ALTER TABLE users ADD COLUMN {col} {ddl}")
        client_cols = {r["name"] for r in conn.execute("PRAGMA table_info(clients)").fetchall()}
        if client_cols and "hourly_rate" not in client_cols:
            conn.execute("ALTER TABLE clients ADD COLUMN hourly_rate REAL NOT NULL DEFAULT 0")

        idle_cols = {r["name"] for r in conn.execute("PRAGMA table_info(idle_periods)").fetchall()}
        if idle_cols and "source" not in idle_cols:
            conn.execute("ALTER TABLE idle_periods ADD COLUMN source TEXT NOT NULL DEFAULT 'agent'")
    else:
        conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS username TEXT")
        conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS active INTEGER NOT NULL DEFAULT 1")
        conn.execute("ALTER TABLE idle_periods ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'agent'")
        conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS email TEXT")
        conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash TEXT")
        conn.execute("ALTER TABLE clients ADD COLUMN IF NOT EXISTS hourly_rate DOUBLE PRECISION NOT NULL DEFAULT 0")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email ON users(email)")


def _reset_postgres_sequences(conn: DBConnection) -> None:
    if conn.backend != "postgres":
        return
    for table in ("users", "clients"):
        conn.execute(
            f"""SELECT setval(
                    pg_get_serial_sequence('{table}', 'id'),
                    COALESCE((SELECT MAX(id) FROM {table}), 1),
                    (SELECT COUNT(*) > 0 FROM {table})
                )"""
        )


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Hash PBKDF2-SHA256 (200 000 iteraciones) en formato `pbkdf2$<iter>$<salt hex>$<hash hex>`."""
    salt = salt or os.urandom(16)
    iters = 200_000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)
    return f"pbkdf2${iters}${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str | None) -> bool:
    if not stored or not password:
        return False
    try:
        _, iters, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iters))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


def _seed_demo_login_and_rates(conn: DBConnection) -> None:
    """Completa correo/contraseña de usuarios demo y tarifas de clientes demo sin pisar datos reales."""
    demo_tokens = {u[0]: u[4] for u in DEMO_USERS}
    for uid, email in DEMO_EMAILS.items():
        # Solo toca al usuario demo original (mismo id y token demo), nunca a usuarios reales.
        conn.execute(
            "UPDATE users SET email = ? WHERE id = ? AND token = ? AND (email IS NULL OR email = '')",
            (email, uid, demo_tokens[uid]),
        )
        conn.execute(
            """UPDATE users SET password_hash = ?
               WHERE id = ? AND token = ? AND (password_hash IS NULL OR password_hash = '')""",
            (hash_password(DEMO_PASSWORD), uid, demo_tokens[uid]),
        )
    demo_rfcs = {c[0]: c[3] for c in DEMO_CLIENTS}
    for cid, rate in DEMO_RATES.items():
        conn.execute(
            "UPDATE clients SET hourly_rate = ? WHERE id = ? AND rfc = ? AND hourly_rate = 0",
            (rate, cid, demo_rfcs[cid]),
        )


def seed_demo(conn: DBConnection) -> None:
    """Siembra usuarios con los 3 roles (`contador`, `coordinador`, `admin`) y clientes demo."""
    for uid, username, name, role, token, hourly_cost, active in DEMO_USERS:
        conn.execute(
            """INSERT INTO users(id, username, name, role, token, hourly_cost, active)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT DO NOTHING""",
            (uid, username, name, role, token, hourly_cost, active),
        )
    for cid, name, rs, rfc, emp, paths, kws, active in DEMO_CLIENTS:
        conn.execute(
            """INSERT INTO clients(id, name, razon_social, rfc, aspel_empresas, paths, keywords, active)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT DO NOTHING""",
            (cid, name, rs, rfc, json.dumps(emp), json.dumps(paths), json.dumps(kws), active),
        )
    _seed_demo_login_and_rates(conn)
    _reset_postgres_sequences(conn)


def init_db(conn: DBConnection, seed: bool = True) -> None:
    """Inicializa esquema, aplica migraciones seguras y siembra configuración/catálogo base."""
    if conn.backend == "postgres":
        conn.executescript(POSTGRES_SCHEMA)
    else:
        conn.executescript(SQLITE_SCHEMA)
    _migrate_existing_schema(conn)
    for k, v in DEFAULT_SETTINGS.items():
        conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
            (k, v),
        )
    if seed and conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        seed_demo(conn)
    elif seed:
        _seed_demo_login_and_rates(conn)  # bases demo creadas antes de existir el login
    conn.commit()


def get_settings(conn: DBConnection) -> dict[str, str]:
    out = dict(DEFAULT_SETTINGS)
    for r in conn.execute("SELECT key, value FROM settings"):
        out[r["key"]] = r["value"]
    return out


def load_clients(conn: DBConnection, only_active: bool = True) -> list[dict]:
    q = "SELECT * FROM clients" + (" WHERE active = 1" if only_active else "") + " ORDER BY name"
    out: list[dict] = []
    for r in conn.execute(q):
        d = dict(r)
        for k in ("aspel_empresas", "paths", "keywords"):
            raw_val = d.get(k)
            if isinstance(raw_val, str):
                d[k] = json.loads(raw_val or "[]")
            elif isinstance(raw_val, list):
                d[k] = raw_val
            else:
                d[k] = []
        out.append(d)
    return out


def load_users(conn: DBConnection, only_active: bool = True) -> list[dict]:
    q = "SELECT * FROM users" + (" WHERE active = 1" if only_active else "") + " ORDER BY id"
    return [dict(r) for r in conn.execute(q)]


def get_user_by_token(conn: DBConnection, token: str) -> dict | None:
    if not token:
        return None
    row = conn.execute(
        "SELECT * FROM users WHERE token = ? AND active = 1",
        (token,),
    ).fetchone()
    return dict(row) if row else None


def get_user_by_id(conn: DBConnection, user_id: int) -> dict | None:
    if user_id is None:
        return None
    row = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
    return dict(row) if row else None


def load_learned_rules(conn: DBConnection) -> dict[str, dict]:
    """Carga el mapa `{signature_hash: rule_dict}` de reglas aprendidas (Etapa 2)."""
    out: dict[str, dict] = {}
    for r in conn.execute("SELECT * FROM learned_rules ORDER BY id"):
        d = dict(r)
        out[d["signature_hash"]] = d
    return out


def upsert_learned_rule(
    conn: DBConnection,
    signature_hash: str,
    signature_type: str,
    pattern_preview: str,
    client_id: int,
    process: str,
    created_by: int | None = None,
) -> dict:
    """Inserta o actualiza una regla aprendida incrementando `confidence_hits` si coincide el cliente."""
    ts = now_iso()
    conn.execute(
        """INSERT INTO learned_rules(
               signature_hash, signature_type, pattern_preview, client_id, process,
               confidence_hits, created_by, updated_at
           )
           VALUES (?, ?, ?, ?, ?, 1, ?, ?)
           ON CONFLICT(signature_hash) DO UPDATE SET
               signature_type = EXCLUDED.signature_type,
               pattern_preview = EXCLUDED.pattern_preview,
               confidence_hits = CASE
                   WHEN learned_rules.client_id = EXCLUDED.client_id
                   THEN learned_rules.confidence_hits + 1
                   ELSE 1
               END,
               client_id = EXCLUDED.client_id,
               process = EXCLUDED.process,
               created_by = COALESCE(EXCLUDED.created_by, learned_rules.created_by),
               updated_at = EXCLUDED.updated_at""",
        (signature_hash, signature_type, pattern_preview or "", int(client_id), process, created_by, ts),
    )
    row = conn.execute(
        "SELECT * FROM learned_rules WHERE signature_hash = ?",
        (signature_hash,),
    ).fetchone()
    return dict(row)


def is_day_closed(conn: DBConnection, user_id: int, day: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM day_closures WHERE user_id = ? AND day = ?",
        (int(user_id), day),
    ).fetchone()
    return row is not None


def get_day_closure(conn: DBConnection, user_id: int, day: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM day_closures WHERE user_id = ? AND day = ?",
        (int(user_id), day),
    ).fetchone()
    return dict(row) if row else None


def record_day_closure(
    conn: DBConnection,
    user_id: int,
    day: str,
    closed_by: int,
    total_seconds: int,
    notes: str = "",
) -> dict:
    ts = now_iso()
    conn.execute(
        """INSERT INTO day_closures(user_id, day, closed_at, closed_by, total_seconds, notes)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(user_id, day) DO UPDATE SET
               closed_at = EXCLUDED.closed_at,
               closed_by = EXCLUDED.closed_by,
               total_seconds = EXCLUDED.total_seconds,
               notes = EXCLUDED.notes""",
        (int(user_id), day, ts, int(closed_by), int(total_seconds), notes or ""),
    )
    row = conn.execute(
        "SELECT * FROM day_closures WHERE user_id = ? AND day = ?",
        (int(user_id), day),
    ).fetchone()
    return dict(row)


def audit(conn: DBConnection, user_id: int, action: str, payload: Any) -> None:
    conn.execute(
        "INSERT INTO audit_log(user_id, action, payload, ts) VALUES (?, ?, ?, ?)",
        (int(user_id), action, json.dumps(payload, ensure_ascii=False), now_iso()),
    )


__all__ = [
    "DB_PATH",
    "DEFAULT_SETTINGS",
    "DEMO_USERS",
    "DEMO_CLIENTS",
    "SCHEMA",
    "SQLITE_SCHEMA",
    "POSTGRES_SCHEMA",
    "HybridRow",
    "DBCursor",
    "DBConnection",
    "now_iso",
    "is_postgres_dsn",
    "translate_sql",
    "split_sql_statements",
    "connect",
    "tx",
    "insert_id",
    "init_db",
    "seed_demo",
    "get_settings",
    "load_clients",
    "load_users",
    "get_user_by_token",
    "get_user_by_id",
    "load_learned_rules",
    "upsert_learned_rule",
    "is_day_closed",
    "get_day_closure",
    "record_day_closure",
    "audit",
]
