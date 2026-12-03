"""API del módulo Time Tracker (FastAPI).

Ejecutar:  uvicorn server.main:app --reload --port 8000
"""
from __future__ import annotations

import json
import os
from datetime import date
from typing import Any, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import classifier as C
from . import service as S
from .db import (
    connect,
    get_settings,
    get_user_by_token,
    init_db,
    insert_id,
    load_clients,
    load_learned_rules,
    load_users,
    tx,
)

WEB_DIR = os.path.join(os.path.dirname(__file__), "..", "web")
SPA_INDEX = os.path.join(WEB_DIR, "spa", "index.html")

app = FastAPI(title="Time Tracker – Despacho", version="2.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

conn: Any = None
_active_db_key: str | None = None


def get_db() -> Any:
    """Obtiene e inicializa la conexión activa (respeta cambios dinámicos de SUPABASE_DB_URL / TT_DB)."""
    global conn, _active_db_key
    target_key = os.environ.get("SUPABASE_DB_URL") or os.environ.get("TT_DB") or "__default__"
    if conn is None or _active_db_key != target_key:
        conn = connect()
        init_db(conn)
        _active_db_key = target_key
    return conn


@app.exception_handler(S.OpError)
async def op_error(_, exc: S.OpError):
    return JSONResponse(status_code=exc.status, content={"detail": str(exc)})


# ---------------------------------------------------------------- auth
def current_user(
    authorization: str = Header(default=""),
    x_user_token: str = Header(default=""),
    db=Depends(get_db),
):
    token = (authorization.removeprefix("Bearer ").strip() if authorization else "") or x_user_token
    u = S.user_by_session(db, token) or get_user_by_token(db, token)
    if not u:
        raise HTTPException(401, "Token inválido")
    return dict(u)


def admin_user(user=Depends(current_user)):
    if user["role"] != "admin":
        raise HTTPException(403, "Sólo administradores")
    return user


def manager_user(user=Depends(current_user)):
    if user["role"] not in ("coordinador", "admin"):
        raise HTTPException(403, "Sólo coordinadores o administradores")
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
    action: Optional[str] = None
    client_id: Optional[int] = None
    process: Optional[str] = None
    notes: Optional[str] = None
    resolve_only: bool = False


class IdsIn(BaseModel):
    ids: list[int]
    user_id: Optional[int] = None


class BlockPatch(BaseModel):
    client_id: Optional[int] = None
    process: Optional[str] = None
    total_seconds: Optional[int] = Field(default=None, ge=0)
    notes: Optional[str] = None
    phone: bool = False
    reassign: bool = False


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
    user_id: Optional[int] = None


class IdleResolve(BaseModel):
    action: str
    client_id: Optional[int] = None
    process: Optional[str] = None
    notes: Optional[str] = None


class CloseCutIn(BaseModel):
    notes: str = ""
    user_id: Optional[int] = None


class ClientIn(BaseModel):
    name: str
    razon_social: str = ""
    rfc: str = ""
    aspel_empresas: list[str] = []
    paths: list[str] = []
    keywords: list[str] = []
    active: bool = True
    hourly_rate: float = Field(default=0, ge=0)


class LoginIn(BaseModel):
    email: str
    password: str


class PasswordIn(BaseModel):
    new_password: str = Field(min_length=8)


class MeetingStart(BaseModel):
    client_id: Optional[int] = None
    process: str = C.LLAMADAS
    notes: str = ""


class MeetingStop(BaseModel):
    client_id: Optional[int] = None
    keep_client: bool = True
    notes: Optional[str] = None


class CostIn(BaseModel):
    hourly_cost: float = Field(ge=0)


class SettingsIn(BaseModel):
    idle_threshold_minutes: Optional[int] = Field(default=None, ge=3, le=10)
    context_window_minutes: Optional[int] = Field(default=None, ge=1, le=5)
    dead_time_min_minutes: Optional[int] = Field(default=None, ge=3, le=60)
    max_recoverable_idle_minutes: Optional[int] = Field(default=None, ge=30, le=720)


# ---------------------------------------------------------------- agente
@app.get("/api/agent/config")
def agent_config(user=Depends(current_user), db=Depends(get_db)):
    s = get_settings(db)
    return {
        "user": {"id": user["id"], "name": user["name"], "role": user["role"]},
        "idle_threshold_minutes": int(s.get("idle_threshold_minutes", 5)),
        "sample_seconds": int(s.get("sample_seconds", 2)),
        "dead_time_min_minutes": int(s.get("dead_time_min_minutes", 10)),
        "max_recoverable_idle_minutes": int(s.get("max_recoverable_idle_minutes", 240)),
    }


@app.post("/api/agent/events")
def agent_events(batch: EventBatch, user=Depends(current_user), db=Depends(get_db)):
    with tx(db):
        return S.ingest_events(db, user["id"], [e.model_dump() for e in batch.events])


@app.post("/api/agent/idle")
def agent_idle(idle: IdleIn, user=Depends(current_user), db=Depends(get_db)):
    with tx(db):
        if idle.resolve_only:
            row = db.execute(
                "SELECT id FROM idle_periods WHERE user_id = ? AND agent_idle_id = ?",
                (user["id"], idle.id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Periodo no encontrado")
            res = {"id": row["id"]}
        else:
            if not (idle.start and idle.end):
                raise HTTPException(422, "start y end son obligatorios")
            res = S.ingest_idle(db, user["id"], idle.model_dump())
        if idle.action:
            try:
                res["resolution"] = S.resolve_idle(
                    db,
                    user["id"],
                    res["id"],
                    idle.action,
                    idle.client_id,
                    idle.process,
                    idle.notes,
                    actor_user=user,
                )
            except S.OpError as exc:
                res["resolution"] = {"error": str(exc)}
        return res


# ---------------------------------------------------------------- catálogos
@app.get("/api/me")
def me(user=Depends(current_user)):
    out = {k: user[k] for k in ("id", "name", "role")}
    if user.get("email"):
        out["email"] = user["email"]
    if "username" in user:
        out["username"] = user["username"]
    return out


@app.get("/api/demo/users")
def demo_users(db=Depends(get_db)):
    return [
        {k: u[k] for k in ("id", "username", "name", "role", "token") if k in u}
        for u in load_users(db, only_active=True)
    ]


@app.get("/api/processes")
def processes():
    return C.PROCESSES


@app.get("/api/clients")
def clients(user=Depends(current_user), db=Depends(get_db)):
    return load_clients(db, only_active=False)


def _save_client(db: Any, c: ClientIn, client_id: int | None):
    vals = (
        c.name.strip(),
        c.razon_social,
        c.rfc.upper().strip(),
        json.dumps(c.aspel_empresas),
        json.dumps([p.strip() for p in c.paths if p.strip()]),
        json.dumps([k.strip() for k in c.keywords if k.strip()]),
        int(c.active),
        float(c.hourly_rate),
    )
    with tx(db):
        if client_id is None:
            client_id = insert_id(
                db,
                """INSERT INTO clients(name, razon_social, rfc, aspel_empresas, paths, keywords, active, hourly_rate)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                vals,
            )
        else:
            if not db.execute("SELECT 1 FROM clients WHERE id = ?", (client_id,)).fetchone():
                raise HTTPException(404, "Cliente no encontrado")
            db.execute(
                """UPDATE clients SET name = ?, razon_social = ?, rfc = ?, aspel_empresas = ?, paths = ?,
                   keywords = ?, active = ?, hourly_rate = ? WHERE id = ?""",
                vals + (client_id,),
            )
        n = S.reclassify_pending(db)
    return {"id": client_id, "reclassified_events": n}


@app.post("/api/clients")
def create_client(c: ClientIn, user=Depends(admin_user), db=Depends(get_db)):
    return _save_client(db, c, None)


@app.put("/api/clients/{client_id}")
def update_client(client_id: int, c: ClientIn, user=Depends(admin_user), db=Depends(get_db)):
    return _save_client(db, c, client_id)


@app.get("/api/settings")
def settings(user=Depends(current_user), db=Depends(get_db)):
    return get_settings(db)


@app.put("/api/settings")
def put_settings(s: SettingsIn, user=Depends(admin_user), db=Depends(get_db)):
    with tx(db):
        for k, v in s.model_dump(exclude_none=True).items():
            db.execute(
                """INSERT INTO settings(key, value) VALUES (?, ?)
                   ON CONFLICT(key) DO UPDATE SET value = EXCLUDED.value""",
                (k, str(v)),
            )
    return get_settings(db)


# ---------------------------------------------------------------- bandeja, Corte de Día y roles
@app.get("/api/day")
def day_summary(
    day: str = Query(default_factory=lambda: date.today().isoformat()),
    user_id: Optional[int] = Query(default=None),
    user=Depends(current_user),
    db=Depends(get_db),
):
    target_uid = user_id if user_id is not None else user["id"]
    with tx(db):
        return S.get_day_for_viewer(db, user, target_uid, day)


@app.get("/api/cuts/pending")
def pending_cuts(user=Depends(current_user), db=Depends(get_db)):
    return {"days": S.pending_cut_days(db, user["id"])}


@app.get("/api/day/{day}/cut")
def get_day_cut(
    day: str,
    user_id: Optional[int] = Query(default=None),
    user=Depends(current_user),
    db=Depends(get_db),
):
    target_uid = user_id if user_id is not None else user["id"]
    with tx(db):
        return S.get_day_for_viewer(db, user, target_uid, day)


@app.post("/api/day/{day}/close")
def close_day(
    day: str,
    body: Optional[CloseCutIn] = None,
    user=Depends(current_user),
    db=Depends(get_db),
):
    target_uid = (body.user_id if body and body.user_id is not None else None) or user["id"]
    notes = body.notes if body else ""
    with tx(db):
        return S.close_day_cut(db, user, target_uid, day, notes=notes)


@app.get("/api/team/day")
def team_day(
    day: str = Query(default_factory=lambda: date.today().isoformat()),
    user=Depends(current_user),
    db=Depends(get_db),
):
    return S.list_team_day_status(db, user, day)


@app.get("/api/team/users/{target_user_id}/day")
def team_user_day(
    target_user_id: int,
    day: str = Query(default_factory=lambda: date.today().isoformat()),
    user=Depends(current_user),
    db=Depends(get_db),
):
    with tx(db):
        return S.get_day_for_viewer(db, user, target_user_id, day)


@app.patch("/api/blocks/{block_id}")
def patch_block(block_id: int, p: BlockPatch, user=Depends(current_user), db=Depends(get_db)):
    with tx(db):
        b = db.execute("SELECT * FROM blocks WHERE id = ?", (block_id,)).fetchone()
        if not b:
            raise HTTPException(404, "Bloque no encontrado")
        target_uid = b["user_id"]
        bid = block_id
        if p.reassign or p.client_id is not None or p.process is not None:
            cid = p.client_id if (p.reassign or p.client_id is not None) else b["client_id"]
            bid = S.reassign(db, target_uid, block_id, cid, p.process or b["process"], actor_user=user)
        if p.total_seconds is not None:
            S.set_total(db, target_uid, bid, p.total_seconds, p.notes, p.phone, actor_user=user)
    return {"id": bid}


@app.post("/api/blocks/confirm")
def confirm_blocks(body: IdsIn, user=Depends(current_user), db=Depends(get_db)):
    with tx(db):
        target_uid = body.user_id or user["id"]
        if body.ids and body.user_id is None:
            first = db.execute("SELECT user_id FROM blocks WHERE id = ?", (body.ids[0],)).fetchone()
            if first:
                target_uid = first["user_id"]
        return S.confirm(db, target_uid, body.ids, actor_user=user)


@app.post("/api/day/{day}/confirm")
def confirm_day(
    day: str,
    user_id: Optional[int] = Query(default=None),
    user=Depends(current_user),
    db=Depends(get_db),
):
    target_uid = user_id if user_id is not None else user["id"]
    with tx(db):
        return S.confirm_day(db, target_uid, day, actor_user=user)


@app.post("/api/blocks/merge")
def merge_blocks(body: IdsIn, user=Depends(current_user), db=Depends(get_db)):
    with tx(db):
        target_uid = body.user_id or user["id"]
        if body.ids and body.user_id is None:
            first = db.execute("SELECT user_id FROM blocks WHERE id = ?", (body.ids[0],)).fetchone()
            if first:
                target_uid = first["user_id"]
        return {"id": S.merge(db, target_uid, body.ids, actor_user=user)}


@app.post("/api/blocks/{block_id}/split")
def split_block(block_id: int, body: SplitIn, user=Depends(current_user), db=Depends(get_db)):
    with tx(db):
        b = db.execute("SELECT user_id FROM blocks WHERE id = ?", (block_id,)).fetchone()
        if not b:
            raise HTTPException(404, "Bloque no encontrado")
        return {
            "id": S.split(
                db,
                b["user_id"],
                block_id,
                body.seconds,
                body.client_id,
                body.process,
                body.notes,
                actor_user=user,
            )
        }


@app.post("/api/blocks/discard")
def discard_blocks(body: IdsIn, user=Depends(current_user), db=Depends(get_db)):
    with tx(db):
        target_uid = body.user_id or user["id"]
        if body.ids and body.user_id is None:
            first = db.execute("SELECT user_id FROM blocks WHERE id = ?", (body.ids[0],)).fetchone()
            if first:
                target_uid = first["user_id"]
        S.discard(db, target_uid, body.ids, actor_user=user)
    return {"ok": True}


@app.post("/api/blocks/manual")
def manual_block(body: ManualIn, user=Depends(current_user), db=Depends(get_db)):
    target_uid = body.user_id if body.user_id is not None else user["id"]
    with tx(db):
        return {
            "id": S.add_manual(
                db,
                target_uid,
                body.day,
                body.client_id,
                body.process,
                body.seconds,
                body.notes,
                "Teléfono" if body.phone else "Manual",
                actor_user=user,
            )
        }


@app.post("/api/idle/{idle_id}/resolve")
def resolve_idle(idle_id: int, body: IdleResolve, user=Depends(current_user), db=Depends(get_db)):
    with tx(db):
        idle = db.execute("SELECT user_id FROM idle_periods WHERE id = ?", (idle_id,)).fetchone()
        if not idle:
            raise HTTPException(404, "Periodo de inactividad no encontrado")
        return S.resolve_idle(
            db,
            idle["user_id"],
            idle_id,
            body.action,
            body.client_id,
            body.process,
            body.notes,
            actor_user=user,
        )


# ---------------------------------------------------------------- login
@app.post("/api/login")
def login(body: LoginIn, db=Depends(get_db)):
    with tx(db):
        return S.login(db, body.email, body.password)


@app.post("/api/logout")
def logout(authorization: str = Header(default=""), db=Depends(get_db)):
    token = authorization.removeprefix("Bearer ").strip() if authorization else ""
    with tx(db):
        S.logout(db, token)
    return {"ok": True}


@app.put("/api/me/password")
def change_password(body: PasswordIn, user=Depends(current_user), db=Depends(get_db)):
    with tx(db):
        S.set_password(db, user["id"], body.new_password)
    return {"ok": True}


# ---------------------------------------------------------------- reuniones
@app.get("/api/meetings/current")
def meeting_current(user=Depends(current_user), db=Depends(get_db)):
    return {"meeting": S.running_meeting(db, user["id"])}


@app.post("/api/meetings/start")
def meeting_start(body: MeetingStart, user=Depends(current_user), db=Depends(get_db)):
    with tx(db):
        return {"meeting": S.start_meeting(db, user["id"], body.client_id, body.process, body.notes)}


@app.post("/api/meetings/stop")
def meeting_stop(body: MeetingStop, user=Depends(current_user), db=Depends(get_db)):
    with tx(db):
        if body.keep_client and body.client_id is None:
            return S.stop_meeting(db, user["id"], notes=body.notes)
        return S.stop_meeting(db, user["id"], client_id=body.client_id, notes=body.notes)


# ---------------------------------------------------------------- páginas y apps
@app.get("/api/sites")
def sites(
    date_from: str,
    date_to: str,
    user_id: Optional[int] = None,
    everyone: bool = False,
    user=Depends(current_user),
    db=Depends(get_db),
):
    return S.sites(db, user, date_from, date_to, user_id=user_id, everyone=everyone)


# ---------------------------------------------------------------- rentabilidad
@app.get("/api/reports/profitability")
def profitability(
    date_from: str, date_to: str, user_id: Optional[int] = None, user=Depends(admin_user), db=Depends(get_db)
):
    return S.profitability(db, date_from, date_to, user_id=user_id)


@app.get("/api/users")
def users(user=Depends(manager_user), db=Depends(get_db)):
    return [
        {k: u.get(k) for k in ("id", "name", "role", "email", "hourly_cost")}
        for u in load_users(db, only_active=True)
    ]


@app.put("/api/users/{user_id}/cost")
def set_cost(user_id: int, body: CostIn, user=Depends(admin_user), db=Depends(get_db)):
    with tx(db):
        db.execute("UPDATE users SET hourly_cost = ? WHERE id = ?", (body.hourly_cost, user_id))
    return {"ok": True}


@app.get("/api/reports/summary")
def report(date_from: str, date_to: str, user_id: Optional[int] = None, user=Depends(admin_user), db=Depends(get_db)):
    return S.report(db, date_from, date_to, user_id=user_id)


@app.get("/api/learned-rules")
def learned_rules(user=Depends(current_user), db=Depends(get_db)):
    rules = list(load_learned_rules(db).values())
    rules.sort(key=lambda r: (-int(r.get("confidence_hits", 0)), int(r.get("id", 0))))
    return rules


# ---------------------------------------------------------------- web
@app.get("/")
def index():
    if os.path.isfile(SPA_INDEX):
        return FileResponse(SPA_INDEX)
    return FileResponse(os.path.join(WEB_DIR, "index.html"))


if os.path.isdir(WEB_DIR):
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
