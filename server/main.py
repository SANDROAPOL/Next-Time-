"""API del módulo Time Tracker (FastAPI).

Ejecutar:  uvicorn server.main:app --reload --port 8000
"""
from __future__ import annotations

import json
import os
from datetime import date
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import classifier as C
from . import service as S
from .db import connect, get_settings, init_db, load_clients, tx

WEB_DIR = os.path.join(os.path.dirname(__file__), "..", "web")

app = FastAPI(title="Time Tracker – Despacho", version="1.0.0")
conn = connect()
init_db(conn)


@app.exception_handler(S.OpError)
async def op_error(_, exc: S.OpError):
    return JSONResponse(status_code=exc.status, content={"detail": str(exc)})


# ---------------------------------------------------------------- auth simulada
def current_user(authorization: str = Header(default=""), x_user_token: str = Header(default="")):
    token = (authorization.removeprefix("Bearer ").strip() if authorization else "") or x_user_token
    u = conn.execute("SELECT * FROM users WHERE token=?", (token,)).fetchone()
    if not u:
        raise HTTPException(401, "Token inválido")
    return dict(u)


def admin_user(user=Depends(current_user)):
    if user["role"] != "admin":
        raise HTTPException(403, "Sólo administradores")
    return user


# ---------------------------------------------------------------- modelos
class AgentEvent(BaseModel):
    id: str
    start: str
    end: str
    process_name: str = ""
    window_title: str = ""
    file_path: str = ""
    url: str = ""


class EventBatch(BaseModel):
    events: list[AgentEvent]


class IdleIn(BaseModel):
    id: str
    start: Optional[str] = None
    end: Optional[str] = None
    # decisión tomada en la ventana emergente del agente (opcional)
    action: Optional[str] = None
    client_id: Optional[int] = None
    process: Optional[str] = None
    notes: Optional[str] = None
    resolve_only: bool = False


class IdsIn(BaseModel):
    ids: list[int]


class BlockPatch(BaseModel):
    client_id: Optional[int] = None
    process: Optional[str] = None
    total_seconds: Optional[int] = Field(default=None, ge=0)
    notes: Optional[str] = None
    phone: bool = False
    reassign: bool = False  # true = aplicar client_id/process (permite client_id null explícito)


class SplitIn(BaseModel):
    seconds: int = Field(gt=0)
    client_id: Optional[int] = None
    process: str
    notes: Optional[str] = None


class ManualIn(BaseModel):
    day: str
    client_id: Optional[int] = None
    process: str
    seconds: int = Field(gt=0)
    notes: str = ""
    phone: bool = False


class IdleResolve(BaseModel):
    action: str
    client_id: Optional[int] = None
    process: Optional[str] = None
    notes: Optional[str] = None


class ClientIn(BaseModel):
    name: str
    razon_social: str = ""
    rfc: str = ""
    aspel_empresas: list[str] = []
    paths: list[str] = []
    keywords: list[str] = []
    active: bool = True


class SettingsIn(BaseModel):
    idle_threshold_minutes: Optional[int] = Field(default=None, ge=3, le=10)
    context_window_minutes: Optional[int] = Field(default=None, ge=1, le=5)


# ---------------------------------------------------------------- agente
@app.get("/api/agent/config")
def agent_config(user=Depends(current_user)):
    s = get_settings(conn)
    return {"user": {"id": user["id"], "name": user["name"]},
            "idle_threshold_minutes": int(s["idle_threshold_minutes"]),
            "sample_seconds": int(s["sample_seconds"])}


@app.post("/api/agent/events")
def agent_events(batch: EventBatch, user=Depends(current_user)):
    with tx(conn):
        return S.ingest_events(conn, user["id"], [e.model_dump() for e in batch.events])


@app.post("/api/agent/idle")
def agent_idle(idle: IdleIn, user=Depends(current_user)):
    with tx(conn):
        if idle.resolve_only:
            row = conn.execute("SELECT id FROM idle_periods WHERE user_id=? AND agent_idle_id=?",
                               (user["id"], idle.id)).fetchone()
            if not row:
                raise HTTPException(404, "Periodo no encontrado")
            res = {"id": row["id"]}
        else:
            if not (idle.start and idle.end):
                raise HTTPException(422, "start y end son obligatorios")
            res = S.ingest_idle(conn, user["id"], idle.model_dump())
        if idle.action:
            try:
                res["resolution"] = S.resolve_idle(conn, user["id"], res["id"], idle.action,
                                                   idle.client_id, idle.process, idle.notes)
            except S.OpError as exc:  # p. ej. ya resuelto desde la web: queda como está
                res["resolution"] = {"error": str(exc)}
        return res


# ---------------------------------------------------------------- catálogos
@app.get("/api/me")
def me(user=Depends(current_user)):
    return {k: user[k] for k in ("id", "name", "role")}


@app.get("/api/demo/users")
def demo_users():
    """Sólo para la demo: en producción el login viene del sistema principal."""
    return [dict(r) for r in conn.execute("SELECT id, name, role, token FROM users ORDER BY id")]


@app.get("/api/processes")
def processes():
    return C.PROCESSES


@app.get("/api/clients")
def clients(user=Depends(current_user)):
    return load_clients(conn, only_active=False)


def _save_client(c: ClientIn, client_id: int | None):
    vals = (c.name.strip(), c.razon_social, c.rfc.upper().strip(), json.dumps(c.aspel_empresas),
            json.dumps([p.strip() for p in c.paths if p.strip()]),
            json.dumps([k.strip() for k in c.keywords if k.strip()]), int(c.active))
    with tx(conn):
        if client_id is None:
            client_id = conn.execute(
                """INSERT INTO clients(name, razon_social, rfc, aspel_empresas, paths, keywords, active)
                   VALUES (?,?,?,?,?,?,?)""", vals).lastrowid
        else:
            if not conn.execute("SELECT 1 FROM clients WHERE id=?", (client_id,)).fetchone():
                raise HTTPException(404, "Cliente no encontrado")
            conn.execute("""UPDATE clients SET name=?, razon_social=?, rfc=?, aspel_empresas=?, paths=?,
                            keywords=?, active=? WHERE id=?""", vals + (client_id,))
        n = S.reclassify_pending(conn)
    return {"id": client_id, "reclassified_events": n}


@app.post("/api/clients")
def create_client(c: ClientIn, user=Depends(admin_user)):
    return _save_client(c, None)


@app.put("/api/clients/{client_id}")
def update_client(client_id: int, c: ClientIn, user=Depends(admin_user)):
    return _save_client(c, client_id)


@app.get("/api/settings")
def settings(user=Depends(current_user)):
    return get_settings(conn)


@app.put("/api/settings")
def put_settings(s: SettingsIn, user=Depends(admin_user)):
    with tx(conn):
        for k, v in s.model_dump(exclude_none=True).items():
            conn.execute("UPDATE settings SET value=? WHERE key=?", (str(v), k))
    return get_settings(conn)


# ---------------------------------------------------------------- bandeja de conciliación
@app.get("/api/day")
def day_summary(day: str = Query(default_factory=lambda: date.today().isoformat()), user=Depends(current_user)):
    blocks = S.serialize_blocks(conn, user["id"], day)
    live = [b for b in blocks if b["status"] != "discarded"]
    return {
        "day": day,
        "blocks": blocks,
        "idle": S.pending_idles(conn, user["id"], day),
        "totals": {
            "tracked": sum(b["total_seconds"] for b in live),
            "confirmed": sum(b["total_seconds"] for b in live if b["status"] == "confirmed"),
            "pending": sum(b["total_seconds"] for b in live if b["status"] == "pending"),
            "unclassified": sum(b["total_seconds"] for b in live if b["client_id"] is None),
        },
    }


@app.patch("/api/blocks/{block_id}")
def patch_block(block_id: int, p: BlockPatch, user=Depends(current_user)):
    with tx(conn):
        bid = block_id
        if p.reassign or p.client_id is not None or p.process is not None:
            b = conn.execute("SELECT * FROM blocks WHERE id=?", (block_id,)).fetchone()
            if not b:
                raise HTTPException(404, "Bloque no encontrado")
            cid = p.client_id if (p.reassign or p.client_id is not None) else b["client_id"]
            bid = S.reassign(conn, user["id"], block_id, cid, p.process or b["process"])
        if p.total_seconds is not None:
            S.set_total(conn, user["id"], bid, p.total_seconds, p.notes, p.phone)
    return {"id": bid}


@app.post("/api/blocks/confirm")
def confirm_blocks(body: IdsIn, user=Depends(current_user)):
    with tx(conn):
        return S.confirm(conn, user["id"], body.ids)


@app.post("/api/day/{day}/confirm")
def confirm_day(day: str, user=Depends(current_user)):
    with tx(conn):
        return S.confirm_day(conn, user["id"], day)


@app.post("/api/blocks/merge")
def merge_blocks(body: IdsIn, user=Depends(current_user)):
    with tx(conn):
        return {"id": S.merge(conn, user["id"], body.ids)}


@app.post("/api/blocks/{block_id}/split")
def split_block(block_id: int, body: SplitIn, user=Depends(current_user)):
    with tx(conn):
        return {"id": S.split(conn, user["id"], block_id, body.seconds, body.client_id, body.process, body.notes)}


@app.post("/api/blocks/discard")
def discard_blocks(body: IdsIn, user=Depends(current_user)):
    with tx(conn):
        S.discard(conn, user["id"], body.ids)
    return {"ok": True}


@app.post("/api/blocks/manual")
def manual_block(body: ManualIn, user=Depends(current_user)):
    with tx(conn):
        return {"id": S.add_manual(conn, user["id"], body.day, body.client_id, body.process, body.seconds,
                                   body.notes, "Teléfono" if body.phone else "Manual")}


@app.post("/api/idle/{idle_id}/resolve")
def resolve_idle(idle_id: int, body: IdleResolve, user=Depends(current_user)):
    with tx(conn):
        return S.resolve_idle(conn, user["id"], idle_id, body.action, body.client_id, body.process, body.notes)


@app.get("/api/reports/summary")
def report(date_from: str, date_to: str, user=Depends(admin_user)):
    return S.report(conn, date_from, date_to)


# ---------------------------------------------------------------- web
@app.get("/")
def index():
    return FileResponse(os.path.join(WEB_DIR, "index.html"))


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
