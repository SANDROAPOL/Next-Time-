from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg._queries import PostgresQuery
from psycopg.adapt import Transformer

import core.db as cdb
import server.db as sdb

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_SQL_PATH = ROOT / "supabase" / "schema.sql"


# ---------------------------------------------------------------------------
# Mock psycopg infrastructure for unit-testing Supabase / PostgreSQL mode
# ---------------------------------------------------------------------------
class FakePgColumn:
    def __init__(self, name: str):
        self.name = name


class FakePgCursor:
    def __init__(self, conn: "FakePgConnection"):
        self.conn = conn
        self.description: list[FakePgColumn] | None = None
        self.rowcount: int = 0
        self._rows: list[tuple[Any, ...]] = []
        self._idx: int = 0

    def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> "FakePgCursor":
        # Validate with real psycopg3 query parser when params are passed!
        if params is not None:
            pq = PostgresQuery(Transformer())
            pq.convert(sql, params)
        self.conn.executed.append((sql, params))
        upper = sql.strip().upper()
        if "RETURNING ID" in upper:
            self.description = [FakePgColumn("id")]
            self._rows = [(42,)]
            self.rowcount = 1
        elif upper.startswith("SELECT COUNT(*) FROM USERS"):
            self.description = [FakePgColumn("count")]
            self._rows = [(0,)]
            self.rowcount = 1
        elif upper.startswith("SELECT ID, USERNAME, NAME, ROLE"):
            self.description = [
                FakePgColumn("id"),
                FakePgColumn("username"),
                FakePgColumn("name"),
                FakePgColumn("role"),
            ]
            self._rows = [(1, "contador", "Ana López", "contador")]
            self.rowcount = 1
        else:
            self.description = None
            self._rows = []
            self.rowcount = 1
        self._idx = 0
        return self

    def executemany(self, sql: str, seq_params: list[tuple[Any, ...]]) -> "FakePgCursor":
        for p in seq_params:
            pq = PostgresQuery(Transformer())
            pq.convert(sql, p)
        self.conn.executed.append((sql, list(seq_params)))
        self.rowcount = len(seq_params)
        self.description = None
        self._rows = []
        self._idx = 0
        return self

    def fetchone(self) -> tuple[Any, ...] | None:
        if self._idx >= len(self._rows):
            return None
        row = self._rows[self._idx]
        self._idx += 1
        return row

    def fetchall(self) -> list[tuple[Any, ...]]:
        rem = self._rows[self._idx :]
        self._idx = len(self._rows)
        return rem

    def fetchmany(self, size: int = 1) -> list[tuple[Any, ...]]:
        chunk = self._rows[self._idx : self._idx + size]
        self._idx += len(chunk)
        return chunk

    def __iter__(self):
        while self._idx < len(self._rows):
            yield self._rows[self._idx]
            self._idx += 1

    def close(self) -> None:
        pass


class FakePgConnection:
    def __init__(self, dsn: str, **kwargs: Any):
        self.dsn = dsn
        self.kwargs = kwargs
        self.executed: list[tuple[str, Any]] = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def cursor(self) -> FakePgCursor:
        return FakePgCursor(self)

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        self.closed = True


# ---------------------------------------------------------------------------
# 1. SQLite `:memory:` + Re-export Compatibility + HybridRow
# ---------------------------------------------------------------------------
def test_sqlite_memory_init_and_reexport():
    conn = sdb.connect(":memory:")
    assert conn.backend == "sqlite"
    sdb.init_db(conn)
    # Idempotencia al ejecutar init_db por segunda vez
    cdb.init_db(conn)

    settings = cdb.get_settings(conn)
    assert settings["idle_threshold_minutes"] == "5"
    assert settings["context_window_minutes"] == "5"
    assert settings["sample_seconds"] == "2"
    assert settings["dead_time_min_minutes"] == "10"
    assert settings["max_recoverable_idle_minutes"] == "240"

    users = cdb.load_users(conn)
    assert len(users) == 3
    by_id = {u["id"]: u for u in users}
    assert by_id[1]["username"] == "contador" and by_id[1]["role"] == "contador" and by_id[1]["hourly_cost"] == 180.0
    assert by_id[2]["username"] == "coordinador" and by_id[2]["role"] == "coordinador" and by_id[2]["hourly_cost"] == 220.0
    assert by_id[3]["username"] == "admin" and by_id[3]["role"] == "admin" and by_id[3]["hourly_cost"] == 0.0

    ana = cdb.get_user_by_token(conn, "demo-ana")
    assert ana is not None and ana["id"] == 1 and ana["role"] == "contador"
    assert cdb.get_user_by_token(conn, "inexistente") is None
    assert cdb.get_user_by_token(conn, "") is None
    assert cdb.get_user_by_id(conn, 2)["username"] == "coordinador"
    assert cdb.get_user_by_id(conn, 999) is None

    clients = cdb.load_clients(conn)
    assert len(clients) == 4
    bs = next(c for c in clients if c["id"] == 1)
    assert bs["aspel_empresas"] == ["04"]
    assert bs["paths"] == [r"Z:\Despacho\Clientes\BS_ECOLOGICO"]
    assert "BS" in bs["keywords"]
    conn.close()


def test_hybrid_row_access_modes():
    conn = cdb.connect(":memory:")
    cdb.init_db(conn)
    row = conn.execute("SELECT id, username, role FROM users WHERE id = ?", (1,)).fetchone()
    assert row is not None
    # Acceso por columna, índice entero, slice, dict(), get(), in, desempaquetado
    assert row["id"] == 1
    assert row["username"] == "contador"
    assert row[0] == 1
    assert row[1] == "contador"
    assert row[-1] == "contador"
    assert row[:2] == (1, "contador")
    assert dict(row) == {"id": 1, "username": "contador", "role": "contador"}
    assert row.get("role") == "contador"
    assert row.get("missing", "fallback") == "fallback"
    assert "username" in row and "missing" not in row
    uid, uname, urole = row
    assert (uid, uname, urole) == (1, "contador", "contador")
    with pytest.raises(KeyError):
        _ = row["no_existe"]
    conn.close()


def test_sqlite_migrations_from_legacy_schema():
    raw = sqlite3.connect(":memory:")
    raw.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'colaborador',
            token TEXT UNIQUE NOT NULL,
            hourly_cost REAL NOT NULL DEFAULT 0
        );
        INSERT INTO users(id, name, role, token, hourly_cost) VALUES
            (1, 'Ana López', 'contador', 'demo-ana', 180.0),
            (2, 'Carlos Ruiz', 'coordinador', 'demo-carlos', 220.0),
            (3, 'Administrador', 'admin', 'demo-admin', 0.0);

        CREATE TABLE idle_periods (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL,
            agent_idle_id TEXT NOT NULL,
            day TEXT NOT NULL,
            start_ts TEXT NOT NULL,
            end_ts TEXT NOT NULL,
            seconds INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            block_id INTEGER,
            UNIQUE(user_id, agent_idle_id)
        );
        """
    )
    conn = cdb.DBConnection(raw, backend="sqlite")
    cdb.init_db(conn, seed=True)

    u1 = cdb.get_user_by_id(conn, 1)
    assert u1["username"] == "contador"
    assert u1["active"] == 1

    idle_cols = {r["name"] for r in conn.execute("PRAGMA table_info(idle_periods)").fetchall()}
    assert "source" in idle_cols
    conn.close()


def test_tx_commit_rollback_and_nested_savepoints():
    conn = cdb.connect(":memory:")
    cdb.init_db(conn)

    with cdb.tx(conn):
        bid = cdb.insert_id(
            conn,
            "INSERT INTO blocks(user_id, day, client_id, process, created_at, updated_at) VALUES (?,?,?,?,?,?)",
            (1, "2026-11-24", 1, "Nóminas y Seguridad Social", cdb.now_iso(), cdb.now_iso()),
        )
        assert isinstance(bid, int) and bid >= 1

        # Savepoint anidado que falla y se revierte sin perder la transacción exterior
        with pytest.raises(RuntimeError):
            with cdb.tx(conn):
                cdb.audit(conn, 1, "should_rollback", {"x": 1})
                raise RuntimeError("fallo parcial")

    assert conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 0

    # Transacción exterior fallida se revierte completa
    with pytest.raises(ValueError):
        with cdb.tx(conn):
            cdb.audit(conn, 1, "outer_fail", {"x": 2})
            raise ValueError("abortar")

    assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 0
    conn.close()


# ---------------------------------------------------------------------------
# 2. Etapa 2 `learned_rules` y `day_closures`
# ---------------------------------------------------------------------------
def test_learned_rules_crud_and_confidence():
    conn = cdb.connect(":memory:")
    cdb.init_db(conn)

    assert cdb.load_learned_rules(conn) == {}

    r1 = cdb.upsert_learned_rule(
        conn,
        signature_hash="sig_abc123",
        signature_type="file_path",
        pattern_preview="prenomina_especial.xlsx",
        client_id=1,
        process="Nóminas y Seguridad Social",
        created_by=1,
    )
    assert r1["confidence_hits"] == 1
    assert r1["client_id"] == 1

    # Misma firma + mismo cliente incrementa confidence_hits
    r2 = cdb.upsert_learned_rule(
        conn,
        signature_hash="sig_abc123",
        signature_type="file_path",
        pattern_preview="prenomina_especial.xlsx",
        client_id=1,
        process="Nóminas y Seguridad Social",
        created_by=1,
    )
    assert r2["confidence_hits"] == 2

    # Si se corrige a otro cliente, actualiza cliente y reinicia confidence_hits a 1
    r3 = cdb.upsert_learned_rule(
        conn,
        signature_hash="sig_abc123",
        signature_type="file_path",
        pattern_preview="prenomina_especial.xlsx",
        client_id=2,
        process="Facturación",
        created_by=3,
    )
    assert r3["client_id"] == 2
    assert r3["process"] == "Facturación"
    assert r3["confidence_hits"] == 1
    assert r3["created_by"] == 3

    rules_map = cdb.load_learned_rules(conn)
    assert "sig_abc123" in rules_map
    assert rules_map["sig_abc123"]["client_id"] == 2
    conn.close()


def test_day_closures_lifecycle():
    conn = cdb.connect(":memory:")
    cdb.init_db(conn)
    day = "2026-11-24"

    assert cdb.is_day_closed(conn, 1, day) is False
    assert cdb.get_day_closure(conn, 1, day) is None

    closed = cdb.record_day_closure(conn, user_id=1, day=day, closed_by=1, total_seconds=28800, notes="Jornada completa")
    assert closed["user_id"] == 1
    assert closed["day"] == day
    assert closed["closed_by"] == 1
    assert closed["total_seconds"] == 28800
    assert closed["notes"] == "Jornada completa"
    assert cdb.is_day_closed(conn, 1, day) is True

    # Re-cierre por admin actualiza idempotentemente
    updated = cdb.record_day_closure(conn, user_id=1, day=day, closed_by=3, total_seconds=30600, notes="Ajuste admin")
    assert updated["closed_by"] == 3
    assert updated["total_seconds"] == 30600
    assert cdb.get_day_closure(conn, 1, day)["notes"] == "Ajuste admin"
    conn.close()


# ---------------------------------------------------------------------------
# 3. PostgreSQL / Supabase SQL Translation + Mock psycopg Connection
# ---------------------------------------------------------------------------
def test_postgres_sql_translation_edge_cases():
    # ? fuera de comillas pasa a %s; ? dentro de comillas simples, comentarios o identificadores se preserva
    sql = (
        "SELECT * FROM events -- comentario con ?\n"
        "/* bloque ? con % */ "
        "WHERE url = 'https://sat.gob.mx/consulta?rfc=BEC150312AB1&tipo=1' "
        "AND window_title LIKE '%Planeta%' "
        "AND notes = 'It''s 100%? Sí' "
        "AND user_id = ? AND day = ?"
    )
    pg_sql = cdb.translate_sql(sql, backend="postgres", has_params=True)
    assert "url = 'https://sat.gob.mx/consulta?rfc=BEC150312AB1&tipo=1'" in pg_sql
    assert "LIKE '%%Planeta%%'" in pg_sql
    assert "notes = 'It''s 100%%? Sí'" in pg_sql
    assert pg_sql.endswith("AND user_id = %s AND day = %s")

    # Verificar que el parser real de psycopg v3 convierte la consulta sin errores
    pq = PostgresQuery(Transformer())
    pq.convert(pg_sql, (1, "2026-11-24"))
    wire = pq.query.decode("utf-8")
    assert "LIKE '%Planeta%'" in wire
    assert "https://sat.gob.mx/consulta?rfc=BEC150312AB1&tipo=1" in wire
    assert "$1" in wire and "$2" in wire

    # INSERT OR IGNORE se traduce limpiamente a INSERT INTO ... ON CONFLICT DO NOTHING
    ign = "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?);"
    assert (
        cdb.translate_sql(ign, backend="postgres", has_params=True)
        == "INSERT INTO settings(key, value) VALUES (%s, %s) ON CONFLICT DO NOTHING;"
    )


def test_postgres_connect_supavisor_and_mock_execution(monkeypatch):
    created: list[FakePgConnection] = []

    def fake_connect(dsn: str, **kwargs: Any) -> FakePgConnection:
        c = FakePgConnection(dsn, **kwargs)
        created.append(c)
        return c

    monkeypatch.setattr(psycopg, "connect", fake_connect)
    dsn = "postgresql://postgres.demo:secret@aws-0-us-west-1.pooler.supabase.com:6543/postgres?sslmode=require"
    monkeypatch.setenv("SUPABASE_DB_URL", dsn)

    # connect() sin argumentos usa SUPABASE_DB_URL con prepare_threshold=None y autocommit=False
    pg_conn = cdb.connect()
    assert pg_conn.backend == "postgres"
    assert len(created) == 1
    assert created[0].dsn == dsn
    assert created[0].kwargs.get("prepare_threshold") is None
    assert created[0].kwargs.get("autocommit") is False

    # connect(":memory:") explícito sigue usando SQLite aunque SUPABASE_DB_URL exista
    sq_conn = cdb.connect(":memory:")
    assert sq_conn.backend == "sqlite"
    sq_conn.close()

    # HybridRow sobre cursor de Postgres
    row = pg_conn.execute(
        "SELECT id, username, name, role FROM users WHERE token = ? AND name LIKE '%Ana%'",
        ("demo-ana",),
    ).fetchone()
    assert row is not None
    assert row["username"] == "contador"
    assert row[0] == 1
    assert dict(row)["name"] == "Ana López"

    # insert_id agrega RETURNING id automáticamente en modo Postgres
    new_id = cdb.insert_id(
        pg_conn,
        "INSERT INTO blocks(user_id, day, client_id, process) VALUES (?, ?, ?, ?)",
        (1, "2026-11-24", 1, "Facturación"),
    )
    assert new_id == 42
    last_sql, last_params = created[0].executed[-1]
    assert last_sql.endswith("RETURNING id")
    assert last_params == (1, "2026-11-24", 1, "Facturación")

    # init_db en Postgres ejecuta DDL, semillas y setval de secuencias
    cdb.init_db(pg_conn, seed=True)
    executed_sqls = "\n".join(s for s, _ in created[0].executed)
    assert "pg_get_serial_sequence('users', 'id')" in executed_sqls
    assert "pg_get_serial_sequence('clients', 'id')" in executed_sqls
    assert created[0].commits >= 1

    # tx() en Postgres hace commit o rollback según resultado
    commits_before = created[0].commits
    with cdb.tx(pg_conn):
        pg_conn.execute("UPDATE settings SET value = ? WHERE key = ?", ("6", "idle_threshold_minutes"))
    assert created[0].commits == commits_before + 1

    rollbacks_before = created[0].rollbacks
    with pytest.raises(RuntimeError):
        with cdb.tx(pg_conn):
            pg_conn.execute("UPDATE settings SET value = ? WHERE key = ?", ("9", "idle_threshold_minutes"))
            raise RuntimeError("error simulado")
    assert created[0].rollbacks == rollbacks_before + 1

    pg_conn.close()
    assert created[0].closed is True


# ---------------------------------------------------------------------------
# 4. Integridad de `supabase/schema.sql`
# ---------------------------------------------------------------------------
def test_supabase_schema_sql_integrity():
    assert SCHEMA_SQL_PATH.exists(), "Falta supabase/schema.sql"
    content = SCHEMA_SQL_PATH.read_text(encoding="utf-8")
    upper = content.upper()

    # Cero SQLite-ismos
    assert "AUTOINCREMENT" not in upper
    assert "DATETIME('NOW')" not in upper
    assert "INSERT OR IGNORE" not in upper
    assert "PRAGMA " not in upper

    # Todas las tablas requeridas presentes con SERIAL PRIMARY KEY / PRIMARY KEY
    required_tables = [
        "users",
        "clients",
        "settings",
        "blocks",
        "events",
        "idle_periods",
        "learned_rules",
        "day_closures",
        "audit_log",
    ]
    for tbl in required_tables:
        assert re.search(rf"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+{tbl}\b", content, re.IGNORECASE), f"Falta tabla {tbl}"

    # Roles exactos requeridos
    for role in ("'admin'", "'coordinador'", "'contador'"):
        assert role in content

    # Semillas requeridas + ON CONFLICT DO NOTHING + setval
    for key in (
        "idle_threshold_minutes",
        "context_window_minutes",
        "sample_seconds",
        "dead_time_min_minutes",
        "max_recoverable_idle_minutes",
    ):
        assert key in content

    for token in ("demo-ana", "demo-carlos", "demo-admin"):
        assert token in content

    for rfc in ("BEC150312AB1", "PVD180901QW3", "RCO200115TT8", "FNO990707KL2"):
        assert rfc in content

    assert "ON CONFLICT" in upper and "DO NOTHING" in upper
    assert "pg_get_serial_sequence('users', 'id')" in content
    assert "pg_get_serial_sequence('clients', 'id')" in content

    # Verificar que todas las sentencias dividen limpiamente con paréntesis balanceados
    stmts = cdb.split_sql_statements(content)
    assert len(stmts) >= 20
    for stmt in stmts:
        # Eliminar literales de cadena antes de contar paréntesis
        stripped = re.sub(r"'(?:''|[^'])*'", "''", stmt)
        assert stripped.count("(") == stripped.count(")"), f"Paréntesis desbalanceados en: {stmt[:80]}"
