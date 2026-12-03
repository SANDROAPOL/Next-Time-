"""Casos de uso centrales: ingesta, clasificación con aprendizaje Etapa 2,
bandeja de conciliación, tiempos muertos, Corte de Día y control de acceso por roles.
"""
from __future__ import annotations

import json
import secrets
from collections import defaultdict
from datetime import date, datetime
from typing import Any

from . import classifier as C
from .consolidation import detect_dead_times, rebuild_day
from .db import (
    audit,
    check_password,
    get_day_closure,
    get_user_by_id,
    hash_password,
    insert_id,
    is_day_closed,
    load_clients,
    load_learned_rules,
    load_users,
    now_iso,
    record_day_closure,
    upsert_learned_rule,
)

ORIGIN_LABEL = {"auto": "Automático", "adjusted": "Ajustado", "manual": "Manual"}
LEVEL_LABEL = {
    0: "Asignado por usuario",
    1: "Ruta de carpeta",
    2: "Encabezado de sistema/portal",
    3: "Alias / palabra clave",
    4: "Herencia temporal",
    5: "Regla aprendida (historial)",
}

_UNSET = object()


class OpError(Exception):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


# ================================================================ usuarios y permisos (3 roles)
def _resolve_user(conn: Any, user_or_id: dict | int) -> dict:
    if isinstance(user_or_id, dict):
        return user_or_id
    u = get_user_by_id(conn, int(user_or_id))
    if not u:
        raise OpError("Usuario no encontrado", 404)
    return dict(u)


def authorize_access(
    conn: Any,
    viewer: dict | int,
    target_user_id: int,
    day: str,
    write: bool = False,
    today: str | None = None,
) -> dict:
    """Valida permisos de lectura/escritura bajo el modelo de 3 roles (contador, coordinador, admin)
    y la regla estricta de privacidad NO en tiempo real sobre otros usuarios.
    """
    v = _resolve_user(conn, viewer)
    today_str = today or date.today().isoformat()
    closed = is_day_closed(conn, target_user_id, day)

    if v["id"] == target_user_id:
        can_edit = (not closed) or (v["role"] == "admin")
        if write and not can_edit:
            raise OpError("El corte de este día ya fue cerrado", 403)
        return {"can_view": True, "can_edit": can_edit, "closed": closed}

    # Acceso al rastreo de OTRO usuario
    if v["role"] == "contador" or v["role"] not in ("coordinador", "admin"):
        raise OpError("El contador solo puede consultar su propio rastreo", 403)

    # Privacidad no en tiempo real: ni coordinador ni admin ven el día activo no cerrado de otro usuario
    if not closed and day >= today_str:
        raise OpError(
            "El rastreo de otros usuarios solo está disponible al final/cierre del día, no en tiempo real",
            403,
        )

    if v["role"] == "coordinador":
        if write:
            raise OpError("El coordinador solo tiene permiso de lectura sobre otros usuarios", 403)
        return {"can_view": True, "can_edit": False, "closed": closed}

    if v["role"] == "admin":
        return {"can_view": True, "can_edit": True, "closed": closed}

    raise OpError("Permisos insuficientes", 403)


def _authorize_write(
    conn: Any,
    target_user_id: int,
    day: str,
    actor_user: dict | int | None = None,
    today: str | None = None,
) -> dict:
    actor = _resolve_user(conn, actor_user if actor_user is not None else target_user_id)
    authorize_access(conn, actor, target_user_id, day, write=True, today=today)
    return actor


def _refresh_closure_if_closed(conn: Any, user_id: int, day: str, actor_id: int) -> None:
    closure = get_day_closure(conn, user_id, day)
    if not closure:
        return
    blocks = serialize_blocks(conn, user_id, day)
    total_confirmed = sum(b["total_seconds"] for b in blocks if b["status"] == "confirmed")
    record_day_closure(conn, user_id, day, actor_id, total_confirmed, closure.get("notes") or "")


# ================================================================ ingesta
def _seconds(start: str, end: str) -> int:
    return int(round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()))


def ingest_events(conn: Any, user_id: int, events: list[dict]) -> dict:
    catalog = C.compile_catalog(load_clients(conn))
    learned = load_learned_rules(conn)
    days, inserted = set(), 0
    for ev in events:
        secs = _seconds(ev["start"], ev["end"])
        if secs < 1:
            continue
        r = C.classify(
            ev.get("process_name", ""),
            ev.get("window_title", ""),
            ev.get("file_path", ""),
            ev.get("url", ""),
            catalog,
            learned_rules=learned,
        )
        day = ev["start"][:10]
        cur = conn.execute(
            """INSERT INTO events(
                   user_id, agent_event_id, day, start_ts, end_ts, seconds,
                   process_name, window_title, file_path, url,
                   rule_client_id, rule_client_level, rule_process, tool
               )
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(user_id, agent_event_id) DO NOTHING""",
            (
                user_id,
                ev["id"],
                day,
                ev["start"],
                ev["end"],
                secs,
                ev.get("process_name", ""),
                ev.get("window_title", ""),
                ev.get("file_path", ""),
                ev.get("url", ""),
                r.client_id,
                r.level,
                r.process,
                r.tool,
            ),
        )
        if cur.rowcount and cur.rowcount > 0:
            inserted += 1
            days.add(day)
    for d in sorted(days):
        rebuild_day(conn, user_id, d)
    return {"received": len(events), "inserted": inserted, "days": sorted(days)}


def reclassify_pending(conn: Any) -> int:
    """Tras cambiar el catálogo o aprender una regla (Etapa 2), reclasifica lo pendiente intacto."""
    catalog = C.compile_catalog(load_clients(conn))
    learned = load_learned_rules(conn)
    rows = conn.execute(
        """SELECT e.* FROM events e LEFT JOIN blocks b ON b.id = e.block_id
           WHERE e.block_id IS NULL OR (b.status = 'pending' AND b.touched = 0 AND b.origin = 'auto')"""
    ).fetchall()
    todo = set()
    for e in rows:
        r = C.classify(
            e["process_name"],
            e["window_title"],
            e["file_path"],
            e["url"],
            catalog,
            learned_rules=learned,
        )
        conn.execute(
            "UPDATE events SET rule_client_id = ?, rule_client_level = ?, rule_process = ?, tool = ? WHERE id = ?",
            (r.client_id, r.level, r.process, r.tool, e["id"]),
        )
        todo.add((e["user_id"], e["day"]))
    for uid, d in sorted(todo):
        rebuild_day(conn, uid, d)
    return len(rows)


def ingest_idle(conn: Any, user_id: int, idle: dict) -> dict:
    secs = _seconds(idle["start"], idle["end"])
    source = idle.get("source") or "agent"
    cur = conn.execute(
        """INSERT INTO idle_periods(user_id, agent_idle_id, day, start_ts, end_ts, seconds, source)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(user_id, agent_idle_id) DO NOTHING""",
        (user_id, idle["id"], idle["start"][:10], idle["start"], idle["end"], secs, source),
    )
    row = conn.execute(
        "SELECT id FROM idle_periods WHERE user_id = ? AND agent_idle_id = ?",
        (user_id, idle["id"]),
    ).fetchone()
    return {"id": row["id"], "inserted": bool(cur.rowcount and cur.rowcount > 0), "seconds": secs}


# ================================================================ lectura
def _client_names(conn: Any) -> dict:
    return {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM clients")}


def serialize_blocks(conn: Any, user_id: int, day: str) -> list[dict]:
    names = _client_names(conn)
    blocks = conn.execute(
        "SELECT * FROM blocks WHERE user_id = ? AND day = ? AND status != 'merged' ORDER BY id",
        (user_id, day),
    ).fetchall()
    evs = defaultdict(list)
    for e in conn.execute("SELECT * FROM events WHERE user_id = ? AND day = ? ORDER BY start_ts", (user_id, day)):
        if e["block_id"]:
            evs[e["block_id"]].append(e)
    out = []
    for b in blocks:
        items = evs.get(b["id"], [])
        auto = sum(e["seconds"] for e in items)
        tool_secs, files, levels = defaultdict(int), {}, defaultdict(int)
        for e in items:
            tool_secs[e["tool"]] += e["seconds"]
            if e["client_level"] is not None:
                levels[e["client_level"]] += e["seconds"]
            label = (
                e["file_path"].replace("\\", "/").rsplit("/", 1)[-1]
                if e["file_path"]
                else e["window_title"] or e["url"] or e["process_name"]
            )
            k = (e["tool"], label)
            f = files.setdefault(
                k,
                {
                    "tool": e["tool"],
                    "label": label,
                    "path": e["file_path"],
                    "url": e["url"],
                    "seconds": 0,
                },
            )
            f["seconds"] += e["seconds"]
        tools = [t for t, _ in sorted(tool_secs.items(), key=lambda kv: -kv[1])]
        for t in json.loads(b["extra_tools"] or "[]"):
            if t not in tools:
                tools.append(t)
        main_level = max(levels, key=levels.get) if levels else None
        out.append(
            {
                "id": b["id"],
                "user_id": b["user_id"],
                "day": b["day"],
                "client_id": b["client_id"],
                "client_name": names.get(b["client_id"]) if b["client_id"] else None,
                "process": b["process"],
                "status": b["status"],
                "origin": b["origin"],
                "origin_label": ORIGIN_LABEL[b["origin"]],
                "auto_seconds": auto,
                "adjustment_seconds": b["adjustment_seconds"],
                "total_seconds": max(0, auto + b["adjustment_seconds"]),
                "tools": tools,
                "files": sorted(files.values(), key=lambda f: -f["seconds"]),
                "detection": LEVEL_LABEL.get(main_level) if b["client_id"] else None,
                "first_start": items[0]["start_ts"] if items else None,
                "last_end": items[-1]["end_ts"] if items else None,
                "event_count": len(items),
                "notes": b["notes"],
            }
        )
    out.sort(key=lambda x: (x["first_start"] is None, x["first_start"] or "", x["id"]))
    return out


def pending_idles(conn: Any, user_id: int, day: str | None = None) -> list[dict]:
    q = "SELECT * FROM idle_periods WHERE user_id = ? AND status = 'pending'"
    args: list[Any] = [user_id]
    if day:
        q += " AND day = ?"
        args.append(day)
    return [dict(r) for r in conn.execute(q + " ORDER BY start_ts, id", tuple(args))]


# ================================================================ Corte de Día y vistas por rol
def pending_cut_days(conn: Any, user_id: int, today: str | None = None) -> list[str]:
    """Días anteriores a `today` donde `user_id` tiene actividad o pendientes sin cerrar su Corte de Día."""
    today_str = today or date.today().isoformat()
    rows = conn.execute(
        """SELECT DISTINCT day FROM (
               SELECT day FROM events WHERE user_id = ? AND day < ?
               UNION
               SELECT day FROM blocks WHERE user_id = ? AND day < ? AND status = 'pending'
               UNION
               SELECT day FROM idle_periods WHERE user_id = ? AND day < ? AND status = 'pending'
           ) d
           ORDER BY day""",
        (user_id, today_str, user_id, today_str, user_id, today_str),
    ).fetchall()
    return [r["day"] for r in rows if not is_day_closed(conn, user_id, r["day"])]


def day_cut_status(conn: Any, user_id: int, day: str) -> dict:
    """Evalúa el estado del Corte de Día, detectando primero huecos/tiempos muertos."""
    closed = is_day_closed(conn, user_id, day)
    if not closed:
        detect_dead_times(conn, user_id, day)
    blocks = serialize_blocks(conn, user_id, day)
    dead_times = pending_idles(conn, user_id, day)
    unclassified = [b for b in blocks if b["status"] == "pending" and b["client_id"] is None]
    closure = get_day_closure(conn, user_id, day)

    blocking_reasons: list[str] = []
    if dead_times:
        blocking_reasons.append(
            f"Existen {len(dead_times)} tiempo(s) muerto(s) pendiente(s) por justificar o descartar"
        )
    if unclassified:
        blocking_reasons.append(
            f"Existen {len(unclassified)} bloque(s) sin clasificar pendiente(s)"
        )

    live = [b for b in blocks if b["status"] != "discarded"]
    totals = {
        "tracked": sum(b["total_seconds"] for b in live),
        "confirmed": sum(b["total_seconds"] for b in live if b["status"] == "confirmed"),
        "pending": sum(b["total_seconds"] for b in live if b["status"] == "pending"),
        "unclassified": sum(b["total_seconds"] for b in live if b["client_id"] is None),
    }

    return {
        "user_id": user_id,
        "day": day,
        "blocks": blocks,
        "dead_times": dead_times,
        "idle": dead_times,
        "unclassified": unclassified,
        "closed": closed,
        "closure": closure,
        "blocking_reasons": blocking_reasons,
        "can_close": (not closed) and len(blocking_reasons) == 0,
        "totals": totals,
    }


def close_day_cut(
    conn: Any,
    actor: dict | int,
    target_user_id: int,
    day: str,
    notes: str = "",
    today: str | None = None,
) -> dict:
    """Ejecuta el Corte de Día: valida cero tiempos muertos y cero bloques sin clasificar,
    confirma todos los bloques pendientes del día y registra el cierre formal.
    """
    act = _resolve_user(conn, actor)
    if act["id"] != target_user_id and act["role"] != "admin":
        raise OpError("Solo el propio usuario o un administrador puede cerrar el corte del día", 403)
    if act["id"] != target_user_id:
        authorize_access(conn, act, target_user_id, day, write=True, today=today)

    status = day_cut_status(conn, target_user_id, day)
    if not status["can_close"] and not status["closed"]:
        reason = "; ".join(status["blocking_reasons"]) or "El día no cumple condiciones para cerrarse"
        raise OpError(reason, 400)
    if status["blocking_reasons"]:
        raise OpError("; ".join(status["blocking_reasons"]), 400)

    confirm_day(conn, target_user_id, day, actor_user=act, today=today)
    final_blocks = serialize_blocks(conn, target_user_id, day)
    total_seconds = sum(b["total_seconds"] for b in final_blocks if b["status"] == "confirmed")

    closure = record_day_closure(conn, target_user_id, day, act["id"], total_seconds, notes or "")
    audit(
        conn,
        act["id"],
        "close_day_cut",
        {
            "target_user_id": target_user_id,
            "day": day,
            "total_seconds": total_seconds,
            "notes": notes or "",
        },
    )
    out = dict(closure) if isinstance(closure, dict) else {}
    out.update(
        {
            "user_id": target_user_id,
            "day": day,
            "closed": True,
            "total_seconds": total_seconds,
            "notes": notes or "",
            "closure": closure,
        }
    )
    return out


def get_day_for_viewer(
    conn: Any,
    viewer: dict | int,
    target_user_id: int,
    day: str,
    today: str | None = None,
) -> dict:
    """Consulta el resumen y estado de corte de un día aplicando control de acceso de 3 roles."""
    perm = authorize_access(conn, viewer, target_user_id, day, write=False, today=today)
    target_user = _resolve_user(conn, target_user_id)
    status = day_cut_status(conn, target_user_id, day)
    return {
        **status,
        "user": {k: target_user[k] for k in ("id", "username", "name", "role") if k in target_user},
        "can_view": perm["can_view"],
        "can_edit": perm["can_edit"],
        "permissions": perm,
    }


def list_team_day_status(
    conn: Any,
    viewer: dict | int,
    day: str,
    today: str | None = None,
) -> list[dict]:
    """Lista el estado de cierre del equipo para `day` (solo coordinador y admin).
    Oculta estrictamente las horas en vivo cuando el día activo aún no ha sido cerrado.
    """
    v = _resolve_user(conn, viewer)
    if v["role"] not in ("coordinador", "admin"):
        raise OpError("Solo coordinadores y administradores pueden consultar el estado del equipo", 403)

    today_str = today or date.today().isoformat()
    users = load_users(conn, only_active=True)
    out = []
    for u in users:
        uid = u["id"]
        closed = is_day_closed(conn, uid, day)
        closure = get_day_closure(conn, uid, day) if closed else None
        can_inspect = bool(closed or (day < today_str) or (uid == v["id"]))
        can_edit = False
        if can_inspect:
            if uid == v["id"]:
                can_edit = (not closed) or (v["role"] == "admin")
            elif v["role"] == "admin":
                can_edit = True

        total_seconds: int | None = None
        confirmed_seconds: int | None = None
        if can_inspect:
            blocks = serialize_blocks(conn, uid, day)
            live = [b for b in blocks if b["status"] != "discarded"]
            total_seconds = sum(b["total_seconds"] for b in live)
            confirmed_seconds = sum(b["total_seconds"] for b in live if b["status"] == "confirmed")

        out.append(
            {
                "user_id": uid,
                "username": u.get("username", ""),
                "name": u["name"],
                "role": u["role"],
                "day": day,
                "closed": closed,
                "closed_at": closure["closed_at"] if closure else None,
                "can_inspect": can_inspect,
                "can_edit": can_edit,
                "total_seconds": total_seconds,
                "confirmed_seconds": confirmed_seconds,
            }
        )
    return out


# ================================================================ helpers de bloques
def _get_block(
    conn: Any,
    user_id: int,
    block_id: int,
    editable: bool = True,
    allow_confirmed: bool = False,
) -> Any:
    b = conn.execute("SELECT * FROM blocks WHERE id = ?", (block_id,)).fetchone()
    if not b or b["user_id"] != user_id:
        raise OpError("Bloque no encontrado", 404)
    if editable:
        allowed = ("pending", "confirmed") if allow_confirmed else ("pending",)
        if b["status"] not in allowed:
            raise OpError("El bloque ya fue confirmado o descartado")
    return b


def _auto_seconds(conn: Any, block_id: int) -> int:
    return conn.execute(
        "SELECT COALESCE(SUM(seconds), 0) FROM events WHERE block_id = ?",
        (block_id,),
    ).fetchone()[0]


def _check_client(conn: Any, client_id: int | None) -> None:
    if client_id is not None and not conn.execute("SELECT 1 FROM clients WHERE id = ?", (client_id,)).fetchone():
        raise OpError("Cliente inexistente")


def _check_process(process: str) -> None:
    if process not in C.PROCESSES:
        raise OpError(f"Proceso inválido: {process}")


def _append_note(old: str, new: str | None) -> str:
    if not new:
        return old or ""
    return f"{old} | {new}" if old else new


def _merge_into(conn: Any, target_id: int, source_ids: list[int]) -> None:
    t = conn.execute("SELECT * FROM blocks WHERE id = ?", (target_id,)).fetchone()
    adj, notes, extra = t["adjustment_seconds"], t["notes"], json.loads(t["extra_tools"] or "[]")
    origins = {t["origin"]}
    for sid in source_ids:
        s = conn.execute("SELECT * FROM blocks WHERE id = ?", (sid,)).fetchone()
        adj += s["adjustment_seconds"]
        notes = _append_note(notes, s["notes"])
        extra += [x for x in json.loads(s["extra_tools"] or "[]") if x not in extra]
        origins.add(s["origin"])
        conn.execute("UPDATE events SET block_id = ? WHERE block_id = ?", (target_id, sid))
        conn.execute("UPDATE idle_periods SET block_id = ? WHERE block_id = ?", (target_id, sid))
        conn.execute("DELETE FROM blocks WHERE id = ?", (sid,))
    has_events = _auto_seconds(conn, target_id) > 0
    origin = "manual" if not has_events else ("adjusted" if (adj or origins - {"auto"}) else "auto")
    conn.execute(
        """UPDATE blocks SET adjustment_seconds = ?, notes = ?, extra_tools = ?, origin = ?,
           touched = 1, group_hint = '', updated_at = ? WHERE id = ?""",
        (adj, notes, json.dumps(extra), origin, now_iso(), target_id),
    )


# ================================================================ acciones de la bandeja
def reassign(
    conn: Any,
    user_id: int,
    block_id: int,
    client_id: int | None,
    process: str,
    actor_user: dict | int | None = None,
    today: str | None = None,
) -> int:
    b0 = _get_block(conn, user_id, block_id, editable=False)
    actor = _authorize_write(conn, user_id, b0["day"], actor_user=actor_user, today=today)
    b = _get_block(conn, user_id, block_id, editable=True, allow_confirmed=(actor["role"] == "admin"))
    _check_client(conn, client_id)
    _check_process(process)

    block_events = [
        dict(e) for e in conn.execute("SELECT * FROM events WHERE block_id = ?", (block_id,)).fetchall()
    ]

    conn.execute(
        """UPDATE blocks SET client_id = ?, process = ?, group_hint = '', touched = 1, updated_at = ?
           WHERE id = ?""",
        (client_id, process, now_iso(), block_id),
    )
    conn.execute(
        "UPDATE events SET client_id = ?, process = ? WHERE block_id = ?",
        (client_id, process, block_id),
    )

    audit(
        conn,
        actor["id"],
        "reassign",
        {
            "target_user_id": user_id,
            "block_id": block_id,
            "from": [b["client_id"], b["process"]],
            "to": [client_id, process],
            "samples": [
                dict(file_path=e["file_path"], title=e["window_title"], url=e["url"], tool=e["tool"])
                for e in block_events[:20]
            ],
        },
    )

    result_id = block_id
    if client_id is not None:
        twin = conn.execute(
            """SELECT id FROM blocks WHERE user_id = ? AND day = ? AND status = ? AND id != ?
               AND client_id = ? AND process = ? AND origin != 'manual' AND group_hint = ''
               ORDER BY id LIMIT 1""",
            (user_id, b["day"], b["status"], block_id, client_id, process),
        ).fetchone()
        if twin:
            _merge_into(conn, twin["id"], [block_id])
            result_id = twin["id"]

        # Etapa 2: aprendizaje automático por firmas específicas (excluyendo ventanas genéricas)
        seen_sigs: set[str] = set()
        learned_any = False
        for e in block_events:
            sig = C.signature_for_event(
                e["process_name"], e["window_title"], e["file_path"], e["url"]
            )
            if sig is not None and sig[0] not in seen_sigs:
                seen_sigs.add(sig[0])
                upsert_learned_rule(
                    conn,
                    sig[0],
                    sig[1],
                    sig[2],
                    client_id,
                    process,
                    created_by=actor["id"],
                )
                learned_any = True
        if learned_any:
            reclassify_pending(conn)

    _refresh_closure_if_closed(conn, user_id, b["day"], actor["id"])
    return result_id


def set_total(
    conn: Any,
    user_id: int,
    block_id: int,
    total_seconds: int,
    notes: str | None,
    phone: bool = False,
    actor_user: dict | int | None = None,
    today: str | None = None,
) -> None:
    b0 = _get_block(conn, user_id, block_id, editable=False)
    actor = _authorize_write(conn, user_id, b0["day"], actor_user=actor_user, today=today)
    b = _get_block(conn, user_id, block_id, editable=True, allow_confirmed=(actor["role"] == "admin"))
    if total_seconds < 0:
        raise OpError("El tiempo no puede ser negativo")
    auto = _auto_seconds(conn, block_id)
    adj = total_seconds - auto
    origin = b["origin"] if b["origin"] == "manual" else ("adjusted" if adj else "auto")
    extra = json.loads(b["extra_tools"] or "[]")
    if phone and "Teléfono" not in extra:
        extra.append("Teléfono")
    conn.execute(
        """UPDATE blocks SET adjustment_seconds = ?, origin = ?, notes = ?, extra_tools = ?,
           touched = 1, updated_at = ? WHERE id = ?""",
        (adj, origin, _append_note(b["notes"], notes), json.dumps(extra), now_iso(), block_id),
    )
    audit(
        conn,
        actor["id"],
        "set_total",
        {"target_user_id": user_id, "block_id": block_id, "total": total_seconds, "auto": auto, "notes": notes},
    )
    _refresh_closure_if_closed(conn, user_id, b["day"], actor["id"])


def merge(
    conn: Any,
    user_id: int,
    block_ids: list[int],
    actor_user: dict | int | None = None,
    today: str | None = None,
) -> int:
    ids = list(dict.fromkeys(block_ids))
    if len(ids) < 2:
        raise OpError("Selecciona al menos dos bloques para fusionar")
    raw_blocks = [_get_block(conn, user_id, i, editable=False) for i in ids]
    if len({b["day"] for b in raw_blocks}) > 1:
        raise OpError("Sólo se pueden fusionar bloques del mismo día")
    day = raw_blocks[0]["day"]
    actor = _authorize_write(conn, user_id, day, actor_user=actor_user, today=today)
    blocks = [_get_block(conn, user_id, i, editable=True, allow_confirmed=(actor["role"] == "admin")) for i in ids]
    target = next((b for b in blocks if b["client_id"] is not None), blocks[0])
    _merge_into(conn, target["id"], [b["id"] for b in blocks if b["id"] != target["id"]])
    audit(conn, actor["id"], "merge", {"target_user_id": user_id, "target": target["id"], "sources": ids})
    _refresh_closure_if_closed(conn, user_id, day, actor["id"])
    return target["id"]


def split(
    conn: Any,
    user_id: int,
    block_id: int,
    seconds: int,
    client_id: int | None,
    process: str,
    notes: str | None,
    actor_user: dict | int | None = None,
    today: str | None = None,
) -> int:
    b0 = _get_block(conn, user_id, block_id, editable=False)
    actor = _authorize_write(conn, user_id, b0["day"], actor_user=actor_user, today=today)
    b = _get_block(conn, user_id, block_id, editable=True, allow_confirmed=(actor["role"] == "admin"))
    _check_client(conn, client_id)
    _check_process(process)
    total = _auto_seconds(conn, block_id) + b["adjustment_seconds"]
    if seconds <= 0 or seconds >= total:
        raise OpError("La fracción debe ser mayor a 0 y menor al tiempo total del bloque")
    origin = "manual" if b["origin"] == "manual" else "adjusted"
    ts = now_iso()
    conn.execute(
        """UPDATE blocks SET adjustment_seconds = adjustment_seconds - ?, origin = ?, touched = 1,
           notes = ?, updated_at = ? WHERE id = ?""",
        (seconds, origin, _append_note(b["notes"], f"Dividido: {seconds // 60} min a otro registro"), ts, block_id),
    )
    new_status = "confirmed" if (b["status"] == "confirmed" and client_id is not None) else "pending"
    confirmed_at = ts if new_status == "confirmed" else None
    new_id = insert_id(
        conn,
        """INSERT INTO blocks(
               user_id, day, client_id, process, status, origin, touched,
               adjustment_seconds, notes, extra_tools, created_at, updated_at, confirmed_at
           )
           VALUES (?, ?, ?, ?, ?, 'manual', 1, ?, ?, ?, ?, ?, ?)""",
        (
            user_id,
            b["day"],
            client_id,
            process,
            new_status,
            seconds,
            _append_note(f"Dividido del bloque #{block_id}", notes),
            b["extra_tools"],
            ts,
            ts,
            confirmed_at,
        ),
    )
    audit(
        conn,
        actor["id"],
        "split",
        {"target_user_id": user_id, "block_id": block_id, "new": new_id, "seconds": seconds},
    )
    _refresh_closure_if_closed(conn, user_id, b["day"], actor["id"])
    return new_id


def discard(
    conn: Any,
    user_id: int,
    block_ids: list[int],
    actor_user: dict | int | None = None,
    today: str | None = None,
) -> None:
    if not block_ids:
        return
    affected_days: set[str] = set()
    actor = None
    for i in block_ids:
        b0 = _get_block(conn, user_id, i, editable=False)
        actor = _authorize_write(conn, user_id, b0["day"], actor_user=actor_user, today=today)
        _get_block(conn, user_id, i, editable=True, allow_confirmed=(actor["role"] == "admin"))
        conn.execute(
            "UPDATE blocks SET status = 'discarded', touched = 1, updated_at = ? WHERE id = ?",
            (now_iso(), i),
        )
        affected_days.add(b0["day"])
    if actor is not None:
        audit(conn, actor["id"], "discard", {"target_user_id": user_id, "blocks": block_ids})
        for d in affected_days:
            _refresh_closure_if_closed(conn, user_id, d, actor["id"])


def confirm(
    conn: Any,
    user_id: int,
    block_ids: list[int],
    actor_user: dict | int | None = None,
    today: str | None = None,
) -> dict:
    done, skipped = [], []
    affected_days: set[str] = set()
    actor = _resolve_user(conn, actor_user if actor_user is not None else user_id)
    ts = now_iso()
    for i in block_ids:
        b = _get_block(conn, user_id, i, editable=False)
        authorize_access(conn, actor, user_id, b["day"], write=True, today=today)
        if b["status"] != "pending":
            continue
        if b["client_id"] is None:
            skipped.append(i)
            continue
        conn.execute(
            """UPDATE blocks SET status = 'confirmed', touched = 1, confirmed_at = ?,
               updated_at = ? WHERE id = ?""",
            (ts, ts, i),
        )
        done.append(i)
        affected_days.add(b["day"])
    audit(conn, actor["id"], "confirm", {"target_user_id": user_id, "blocks": done})
    for d in affected_days:
        _refresh_closure_if_closed(conn, user_id, d, actor["id"])
    return {"confirmed": done, "skipped_unclassified": skipped}


def confirm_day(
    conn: Any,
    user_id: int,
    day: str,
    actor_user: dict | int | None = None,
    today: str | None = None,
) -> dict:
    actor = _authorize_write(conn, user_id, day, actor_user=actor_user, today=today)
    ids = [
        r["id"]
        for r in conn.execute(
            "SELECT id FROM blocks WHERE user_id = ? AND day = ? AND status = 'pending'",
            (user_id, day),
        )
    ]
    return confirm(conn, user_id, ids, actor_user=actor, today=today)


def add_manual(
    conn: Any,
    user_id: int,
    day: str,
    client_id: int | None,
    process: str,
    seconds: int,
    notes: str,
    tool: str = "Manual",
    actor_user: dict | int | None = None,
    today: str | None = None,
) -> int:
    actor = _authorize_write(conn, user_id, day, actor_user=actor_user, today=today)
    _check_client(conn, client_id)
    _check_process(process)
    if seconds <= 0:
        raise OpError("La duración debe ser mayor a cero")
    ts = now_iso()
    closed = is_day_closed(conn, user_id, day)
    status = "confirmed" if (closed and client_id is not None) else "pending"
    confirmed_at = ts if status == "confirmed" else None
    bid = insert_id(
        conn,
        """INSERT INTO blocks(
               user_id, day, client_id, process, status, origin, touched,
               adjustment_seconds, notes, extra_tools, created_at, updated_at, confirmed_at
           )
           VALUES (?, ?, ?, ?, ?, 'manual', 1, ?, ?, ?, ?, ?, ?)""",
        (user_id, day, client_id, process, status, seconds, notes or "", json.dumps([tool]), ts, ts, confirmed_at),
    )
    audit(conn, actor["id"], "manual", {"target_user_id": user_id, "block_id": bid, "seconds": seconds})
    _refresh_closure_if_closed(conn, user_id, day, actor["id"])
    return bid


def admin_reassign_or_adjust(
    conn: Any,
    actor: dict | int,
    target_user_id: int,
    block_id: int,
    client_id: Any = _UNSET,
    process: str | None = None,
    total_seconds: int | None = None,
    notes: str | None = None,
    phone: bool = False,
    today: str | None = None,
) -> dict:
    """Permite al administrador auditar y corregir bloques (cliente, proceso, tiempo) de otro usuario
    sobre días ya cerrados o pasados, bloqueando estrictamente a coordinadores y contadores.
    """
    b = _get_block(conn, target_user_id, block_id, editable=False)
    act = _authorize_write(conn, target_user_id, b["day"], actor_user=actor, today=today)
    cur_id = block_id
    if client_id is not _UNSET or process is not None:
        new_cid = b["client_id"] if client_id is _UNSET else client_id
        new_proc = process if process is not None else b["process"]
        cur_id = reassign(conn, target_user_id, cur_id, new_cid, new_proc, actor_user=act, today=today)
    if total_seconds is not None:
        set_total(conn, target_user_id, cur_id, total_seconds, notes, phone=phone, actor_user=act, today=today)
    updated = next((x for x in serialize_blocks(conn, target_user_id, b["day"]) if x["id"] == cur_id), None)
    return {"id": cur_id, "block": updated}


# ================================================================ inactividad y tiempos muertos
def resolve_idle(
    conn: Any,
    user_id: int,
    idle_id: int,
    action: str,
    client_id: int | None = None,
    process: str | None = None,
    notes: str | None = None,
    actor_user: dict | int | None = None,
    today: str | None = None,
) -> dict:
    idle = conn.execute(
        "SELECT * FROM idle_periods WHERE id = ? AND user_id = ?",
        (idle_id, user_id),
    ).fetchone()
    if not idle:
        raise OpError("Periodo de inactividad no encontrado", 404)
    actor = _authorize_write(conn, user_id, idle["day"], actor_user=actor_user, today=today)
    if idle["status"] != "pending":
        raise OpError("Este periodo ya fue resuelto")
    secs = idle["seconds"]

    if action == "discard":
        conn.execute("UPDATE idle_periods SET status = 'discarded' WHERE id = ?", (idle_id,))
        audit(conn, actor["id"], "resolve_idle", {"idle_id": idle_id, "action": "discard"})
        return {"status": "discarded"}

    if action == "keep":
        prev = conn.execute(
            """SELECT e.block_id FROM events e JOIN blocks b ON b.id = e.block_id
               WHERE e.user_id = ? AND e.end_ts <= ? ORDER BY e.end_ts DESC LIMIT 1""",
            (user_id, idle["start_ts"]),
        ).fetchone()
        b = conn.execute("SELECT * FROM blocks WHERE id = ?", (prev["block_id"],)).fetchone() if prev else None
        if b and b["status"] == "pending":
            conn.execute(
                """UPDATE blocks SET adjustment_seconds = adjustment_seconds + ?,
                   origin = CASE origin WHEN 'manual' THEN 'manual' ELSE 'adjusted' END,
                   touched = 1, notes = ?, updated_at = ? WHERE id = ?""",
                (secs, _append_note(b["notes"], f"+{secs // 60} min de trabajo fuera de pantalla"), now_iso(), b["id"]),
            )
            bid = b["id"]
        elif b:
            bid = add_manual(
                conn,
                user_id,
                idle["day"],
                b["client_id"],
                b["process"],
                secs,
                "Trabajo fuera de pantalla (inactividad mantenida)",
                actor_user=actor,
                today=today,
            )
        else:
            raise OpError("No hay una actividad previa a la cual sumar este tiempo")
        conn.execute("UPDATE idle_periods SET status = 'kept', block_id = ? WHERE id = ?", (bid, idle_id))
        audit(conn, actor["id"], "resolve_idle", {"idle_id": idle_id, "action": "keep", "block_id": bid})
        _refresh_closure_if_closed(conn, user_id, idle["day"], actor["id"])
        return {"status": "kept", "block_id": bid}

    if action == "reassign":
        bid = add_manual(
            conn,
            user_id,
            idle["day"],
            client_id,
            process or C.LLAMADAS,
            secs,
            notes or "Llamada / reunión registrada desde inactividad",
            tool="Teléfono",
            actor_user=actor,
            today=today,
        )
        conn.execute("UPDATE idle_periods SET status = 'reassigned', block_id = ? WHERE id = ?", (bid, idle_id))
        audit(
            conn,
            actor["id"],
            "resolve_idle",
            {"idle_id": idle_id, "action": "reassign", "block_id": bid, "client_id": client_id},
        )
        return {"status": "reassigned", "block_id": bid}

    raise OpError("Acción inválida (discard | keep | reassign)")


# ================================================================ reporte (sólo confirmado)
def report(conn: Any, date_from: str, date_to: str, user_id: int | None = None) -> list[dict]:
    sql = """SELECT b.*, u.name AS user_name, u.hourly_cost, c.name AS client_name,
                    COALESCE((SELECT SUM(seconds) FROM events e WHERE e.block_id = b.id), 0) AS auto
             FROM blocks b
             JOIN users u ON u.id = b.user_id
             LEFT JOIN clients c ON c.id = b.client_id
             WHERE b.status = 'confirmed' AND b.day BETWEEN ? AND ?"""
    params: list[Any] = [date_from, date_to]
    if user_id is not None:
        sql += " AND b.user_id = ?"
        params.append(user_id)
    rows = conn.execute(sql, tuple(params)).fetchall()
    agg = defaultdict(lambda: {"seconds": 0, "cost": 0.0})
    for r in rows:
        secs = max(0, r["auto"] + r["adjustment_seconds"])
        k = (r["client_name"], r["process"])
        agg[k]["seconds"] += secs
        agg[k]["cost"] += secs / 3600 * r["hourly_cost"]
    return [
        {"client": c, "process": p, "seconds": v["seconds"], "cost": round(v["cost"], 2)}
        for (c, p), v in sorted(agg.items(), key=lambda kv: (kv[0][0] or "", kv[0][1]))
    ]


# ================================================================ login con correo y contraseña
def login(conn: Any, email: str, password: str) -> dict:
    """Valida correo/contraseña y abre una sesión. Devuelve `{token, user}`."""
    row = conn.execute(
        "SELECT * FROM users WHERE lower(email) = lower(?) AND active = 1",
        ((email or "").strip(),),
    ).fetchone()
    if not row or not check_password(password or "", row["password_hash"]):
        raise OpError("Correo o contraseña incorrectos", 401)
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO sessions(token, user_id, created_at) VALUES (?, ?, ?)",
        (token, row["id"], now_iso()),
    )
    audit(conn, row["id"], "login", {})
    user = {k: row[k] for k in ("id", "name", "role", "email")}
    return {"token": token, "user": user}


def logout(conn: Any, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def user_by_session(conn: Any, token: str) -> dict | None:
    if not token:
        return None
    row = conn.execute(
        """SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id
           WHERE s.token = ? AND u.active = 1""",
        (token,),
    ).fetchone()
    return dict(row) if row else None


def set_password(conn: Any, user_id: int, new_password: str) -> None:
    if len(new_password or "") < 8:
        raise OpError("La contraseña debe tener al menos 8 caracteres")
    conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new_password), user_id))
    conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


# ================================================================ reuniones (temporizador)
def _local_now() -> datetime:
    return datetime.now().astimezone()


def running_meeting(conn: Any, user_id: int) -> dict | None:
    row = conn.execute(
        "SELECT * FROM meetings WHERE user_id = ? AND end_ts IS NULL ORDER BY id DESC LIMIT 1",
        (user_id,),
    ).fetchone()
    return dict(row) if row else None


def start_meeting(
    conn: Any,
    user_id: int,
    client_id: int | None,
    process: str = C.LLAMADAS,
    notes: str = "",
    now: datetime | None = None,
) -> dict:
    """Inicia el temporizador de una reunión o llamada (para no olvidarse de anotarla)."""
    if running_meeting(conn, user_id):
        raise OpError("Ya tienes una reunión en curso; detenla antes de iniciar otra", 409)
    _check_client(conn, client_id)
    _check_process(process)
    start = (now or _local_now()).isoformat(timespec="seconds")
    mid = insert_id(
        conn,
        "INSERT INTO meetings(user_id, client_id, process, notes, start_ts) VALUES (?, ?, ?, ?, ?)",
        (user_id, client_id, process, notes or "", start),
    )
    audit(conn, user_id, "meeting_start", {"meeting_id": mid})
    return running_meeting(conn, user_id)  # type: ignore[return-value]


def stop_meeting(
    conn: Any,
    user_id: int,
    client_id: Any = _UNSET,
    notes: str | None = None,
    now: datetime | None = None,
) -> dict:
    """Detiene la reunión en curso y la registra como bloque manual del día en que empezó."""
    m = running_meeting(conn, user_id)
    if not m:
        raise OpError("No hay ninguna reunión en curso", 404)
    end = now or _local_now()
    start = datetime.fromisoformat(m["start_ts"])
    if start.tzinfo is None:
        start = start.astimezone()
    seconds = max(60, int((end - start).total_seconds()))  # mínimo 1 minuto
    cid = m["client_id"] if client_id is _UNSET else client_id
    note_txt = notes if notes is not None else m["notes"]
    label = "Reunión " + start.strftime("%H:%M") + "–" + end.astimezone(start.tzinfo).strftime("%H:%M")
    bid = add_manual(
        conn,
        user_id,
        start.date().isoformat(),
        cid,
        m["process"],
        seconds,
        f"{label}. {note_txt}".strip().rstrip("."),
        tool="Reunión",
        actor_user=user_id,
    )
    conn.execute(
        "UPDATE meetings SET end_ts = ?, client_id = ?, notes = ?, block_id = ? WHERE id = ?",
        (end.isoformat(timespec="seconds"), cid, note_txt or "", bid, m["id"]),
    )
    return {"meeting_id": m["id"], "block_id": bid, "seconds": seconds}


# ================================================================ páginas y apps por cliente
SITE_LABELS = {  # dominio -> nombre legible
    "sat.gob.mx": "Portal SAT",
    "idse.imss.gob.mx": "IMSS IDSE",
    "imss.gob.mx": "IMSS",
    "infonavit.org.mx": "INFONAVIT",
    "web.whatsapp.com": "WhatsApp Web",
    "mail.google.com": "Gmail",
    "outlook.office.com": "Outlook Web",
    "outlook.live.com": "Outlook Web",
    "teams.microsoft.com": "Teams Web",
}


def site_label(tool: str, process_name: str, url: str) -> tuple[str, str]:
    """Devuelve (etiqueta, tipo) para un evento: tipo 'web' si hay URL, si no 'app'."""
    host, _ = C.url_host_path(url)
    if host:
        for dom, label in SITE_LABELS.items():
            if host == dom or host.endswith("." + dom):
                return label, "web"
        return host.removeprefix("www."), "web"
    return tool or C.tool_for(process_name) or "Otro", "app"


def _visible_days_filter(viewer: dict, target_id: int, day: str, closed: bool, today: str) -> bool:
    if viewer["id"] == target_id:
        return True
    if viewer["role"] not in ("coordinador", "admin"):
        return False
    return closed or day < today  # nunca en tiempo real


def sites(
    conn: Any,
    viewer: dict,
    date_from: str,
    date_to: str,
    user_id: int | None = None,
    everyone: bool = False,
    today: str | None = None,
) -> list[dict]:
    """Minutos por página web o aplicación, agrupados por cliente.

    Respeta la privacidad del equipo: los demás usuarios solo se ven en días pasados o cerrados.
    """
    today_str = today or date.today().isoformat()
    if everyone or (user_id is not None and user_id != viewer["id"]):
        if viewer["role"] not in ("coordinador", "admin"):
            raise OpError("El contador solo puede consultar su propio rastreo", 403)
    sql = """SELECT e.user_id, e.day, e.seconds, e.tool, e.process_name, e.url, e.window_title,
                    COALESCE(b.client_id, e.client_id) AS cid
             FROM events e LEFT JOIN blocks b ON b.id = e.block_id
             WHERE e.day BETWEEN ? AND ? AND (b.id IS NULL OR b.status != 'discarded')"""
    params: list[Any] = [date_from, date_to]
    if not everyone:
        sql += " AND e.user_id = ?"
        params.append(user_id if user_id is not None else viewer["id"])
    rows = conn.execute(sql, tuple(params)).fetchall()

    closed_cache: dict[tuple[int, str], bool] = {}
    names = _client_names(conn)
    agg: dict[tuple, dict] = {}
    for r in rows:
        key_c = (r["user_id"], r["day"])
        if key_c not in closed_cache:
            closed_cache[key_c] = is_day_closed(conn, r["user_id"], r["day"])
        if not _visible_days_filter(viewer, r["user_id"], r["day"], closed_cache[key_c], today_str):
            continue
        label, kind = site_label(r["tool"], r["process_name"], r["url"])
        client = names.get(r["cid"]) if r["cid"] else None
        k = (client or "Sin cliente", label, kind)
        a = agg.setdefault(k, {"client": k[0], "label": label, "kind": kind, "seconds": 0, "titles": defaultdict(int)})
        a["seconds"] += int(r["seconds"] or 0)
        title = (r["window_title"] or "").strip()
        if title:
            a["titles"][title[:120]] += int(r["seconds"] or 0)
    out = []
    for a in agg.values():
        top = sorted(a.pop("titles").items(), key=lambda kv: -kv[1])[:3]
        a["top"] = [{"title": t, "seconds": s} for t, s in top]
        out.append(a)
    out.sort(key=lambda x: (x["client"] == "Sin cliente", x["client"], -x["seconds"]))
    return out


# ================================================================ rentabilidad por cliente
def profitability(conn: Any, date_from: str, date_to: str, user_id: int | None = None) -> list[dict]:
    """Horas confirmadas por cliente: ingreso (horas × tarifa del cliente), costo (horas × costo del
    contador) y margen."""
    sql = """SELECT b.*, u.hourly_cost, c.name AS client_name, c.hourly_rate,
                    COALESCE((SELECT SUM(seconds) FROM events e WHERE e.block_id = b.id), 0) AS auto
             FROM blocks b
             JOIN users u ON u.id = b.user_id
             LEFT JOIN clients c ON c.id = b.client_id
             WHERE b.status = 'confirmed' AND b.day BETWEEN ? AND ?"""
    params: list[Any] = [date_from, date_to]
    if user_id is not None:
        sql += " AND b.user_id = ?"
        params.append(user_id)
    agg: dict[str, dict] = {}
    for r in conn.execute(sql, tuple(params)).fetchall():
        secs = max(0, r["auto"] + r["adjustment_seconds"])
        name = r["client_name"] or "Sin cliente"
        a = agg.setdefault(name, {"client": name, "seconds": 0, "revenue": 0.0, "cost": 0.0})
        a["seconds"] += secs
        a["revenue"] += secs / 3600 * float(r["hourly_rate"] or 0)
        a["cost"] += secs / 3600 * float(r["hourly_cost"] or 0)
    out = []
    for a in sorted(agg.values(), key=lambda x: -x["revenue"]):
        margin = a["revenue"] - a["cost"]
        out.append({
            "client": a["client"],
            "seconds": a["seconds"],
            "hours": round(a["seconds"] / 3600, 2),
            "revenue": round(a["revenue"], 2),
            "cost": round(a["cost"], 2),
            "margin": round(margin, 2),
            "margin_pct": round(margin / a["revenue"] * 100, 1) if a["revenue"] else None,
        })
    return out
