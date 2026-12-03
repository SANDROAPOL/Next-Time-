"""Cliente de sincronización del agente: directo a Supabase/BD o vía HTTP REST.

Soporta dos modos:
  * `"direct"`: usa `core.db` + `core.service` directamente contra `SUPABASE_DB_URL`
    (PostgreSQL en Supabase) o SQLite local sin requerir servidor web intermedio.
  * `"http"`: envía lotes JSON con `requests` a `server_url` (`/api/agent/*`).
  * `"auto"` (por defecto): elige `"direct"` si `database_url` o `SUPABASE_DB_URL`
    están configurados; `"http"` si `server_url` está definido; o `"direct"` local.
"""
from __future__ import annotations

import os
from typing import Callable

import requests


def resolve_sync_mode(cfg: dict) -> str:
    explicit = str(cfg.get("sync_mode") or "auto").strip().lower()
    if explicit in ("direct", "db", "supabase"):
        return "direct"
    if explicit == "http":
        return "http"
    if cfg.get("database_url") or os.environ.get("SUPABASE_DB_URL"):
        return "direct"
    if str(cfg.get("server_url") or "").strip():
        return "http"
    return "direct"


class SyncClient:
    def __init__(
        self,
        cfg: dict,
        headers: dict[str, str] | None = None,
        connect_fn: Callable[[str | None], object] | None = None,
    ):
        self.cfg = cfg
        self.token = str(cfg.get("token") or "").strip()
        self.server = str(cfg.get("server_url") or "").rstrip("/")
        self.headers = (
            headers
            if headers is not None
            else ({"Authorization": f"Bearer {self.token}"} if self.token else {})
        )
        self._connect_fn = connect_fn
        self._conn = None
        self._initialized = False

    @property
    def mode(self) -> str:
        return resolve_sync_mode(self.cfg)

    def _dsn(self) -> str | None:
        dsn = (
            str(self.cfg.get("database_url") or "").strip()
            or os.environ.get("SUPABASE_DB_URL", "").strip()
            or os.environ.get("TT_DB", "").strip()
        )
        return dsn or None

    def close(self) -> None:
        conn = self._conn
        self._conn = None
        self._initialized = False
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def _ensure_conn(self):
        from core import db as db_mod
        from core import service as svc_mod

        if self._conn is None:
            dsn = self._dsn()
            conn = self._connect_fn(dsn) if self._connect_fn is not None else db_mod.connect(dsn)
            try:
                if not self._initialized:
                    db_mod.init_db(conn)
                    self._initialized = True
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass
                raise
            self._conn = conn

        user = db_mod.get_user_by_token(self._conn, self.token) if self.token else None
        if user is None and not self.token:
            users = db_mod.load_users(self._conn, only_active=True)
            user = users[0] if users else None
        if user is None:
            raise RuntimeError(f"Token de agente inválido o inactivo: {self.token!r}")
        return self._conn, user, db_mod, svc_mod

    # ------------------------------------------------------------ envío de cola
    def send_events(self, events: list[dict]) -> dict:
        if not events:
            return {"received": 0, "inserted": 0}
        if self.mode == "http":
            r = requests.post(
                f"{self.server}/api/agent/events",
                json={"events": events},
                headers=self.headers,
                timeout=15,
            )
            r.raise_for_status()
            return r.json() if getattr(r, "content", None) else {"received": len(events)}

        conn, user, db_mod, svc_mod = self._ensure_conn()
        try:
            with db_mod.tx(conn):
                return svc_mod.ingest_events(conn, user["id"], events)
        except Exception:
            self.close()
            raise

    def send_idle(self, idle: dict) -> bool:
        """Sincroniza un periodo de inactividad. Devuelve True si puede borrarse de la cola."""
        if self.mode == "http":
            r = requests.post(
                f"{self.server}/api/agent/idle",
                json=idle,
                headers=self.headers,
                timeout=15,
            )
            if r.status_code >= 500:
                r.raise_for_status()
            return True

        conn, user, db_mod, svc_mod = self._ensure_conn()
        try:
            with db_mod.tx(conn):
                if idle.get("resolve_only"):
                    row = conn.execute(
                        "SELECT id FROM idle_periods WHERE user_id=? AND agent_idle_id=?",
                        (user["id"], idle["id"]),
                    ).fetchone()
                    if not row:
                        return True
                    idle_db_id = row["id"]
                else:
                    res = svc_mod.ingest_idle(conn, user["id"], idle)
                    idle_db_id = res["id"]

                if idle.get("action"):
                    try:
                        svc_mod.resolve_idle(
                            conn,
                            user["id"],
                            idle_db_id,
                            idle["action"],
                            idle.get("client_id"),
                            idle.get("process"),
                            idle.get("notes"),
                        )
                    except svc_mod.OpError:
                        pass
            return True
        except Exception:
            self.close()
            raise

    # ------------------------------------------------------------ configuración y corte
    def fetch_config_and_clients(self) -> tuple[dict, list[dict]]:
        if self.mode == "http":
            r = requests.get(f"{self.server}/api/agent/config", headers=self.headers, timeout=10)
            r.raise_for_status()
            cfg_data = r.json()
            clients_list: list[dict] = []
            rc = requests.get(f"{self.server}/api/clients", headers=self.headers, timeout=10)
            if rc.ok:
                clients_list = [
                    {"id": c["id"], "name": c["name"]}
                    for c in rc.json()
                    if c.get("active", 1)
                ]
            return cfg_data, clients_list

        conn, user, db_mod, _ = self._ensure_conn()
        try:
            s = db_mod.get_settings(conn)
            cfg_data = {
                "user": {"id": user["id"], "name": user["name"], "role": user.get("role", "contador")},
                "idle_threshold_minutes": int(s.get("idle_threshold_minutes", 5)),
                "sample_seconds": int(s.get("sample_seconds", 2)),
                "max_recoverable_idle_minutes": int(s.get("max_recoverable_idle_minutes", 240)),
            }
            clients_list = [
                {"id": c["id"], "name": c["name"]}
                for c in db_mod.load_clients(conn, only_active=True)
            ]
            return cfg_data, clients_list
        except Exception:
            self.close()
            raise

    def pending_cut_days(self, today: str | None = None) -> list[str]:
        if self.mode == "http":
            params = {"today": today} if today else None
            r = requests.get(
                f"{self.server}/api/cuts/pending",
                params=params,
                headers=self.headers,
                timeout=5,
            )
            if r.status_code == 404:
                return []
            r.raise_for_status()
            body = r.json()
            if isinstance(body, dict):
                return list(body.get("days", []))
            return list(body) if isinstance(body, list) else []

        conn, user, _, svc_mod = self._ensure_conn()
        try:
            if hasattr(svc_mod, "pending_cut_days"):
                return list(svc_mod.pending_cut_days(conn, user["id"], today=today))
            return []
        except Exception:
            self.close()
            raise
