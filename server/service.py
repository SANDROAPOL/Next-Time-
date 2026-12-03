"""Casos de uso: ingesta del agente, bandeja de conciliación e inactividad."""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import datetime

from . import classifier as C
from .consolidation import rebuild_day
from .db import audit, load_clients

ORIGIN_LABEL = {"auto": "Automático", "adjusted": "Ajustado", "manual": "Manual"}
LEVEL_LABEL = {0: "Asignado por usuario", 1: "Ruta de carpeta", 2: "Encabezado de sistema/portal",
               3: "Alias / palabra clave", 4: "Herencia temporal"}


class OpError(Exception):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


# ================================================================ ingesta
def _seconds(start: str, end: str) -> int:
    return int(round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()))


def ingest_events(conn: sqlite3.Connection, user_id: int, events: list[dict]) -> dict:
    catalog = C.compile_catalog(load_clients(conn))
    days, inserted = set(), 0
    for ev in events:
        secs = _seconds(ev["start"], ev["end"])
        if secs < 1:
            continue
        r = C.classify(ev.get("process_name", ""), ev.get("window_title", ""),
                       ev.get("file_path", ""), ev.get("url", ""), catalog)
        day = ev["start"][:10]
        cur = conn.execute(
            """INSERT OR IGNORE INTO events(user_id, agent_event_id, day, start_ts, end_ts, seconds,
                 process_name, window_title, file_path, url, rule_client_id, rule_client_level,
                 rule_process, tool)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (user_id, ev["id"], day, ev["start"], ev["end"], secs, ev.get("process_name", ""),
             ev.get("window_title", ""), ev.get("file_path", ""), ev.get("url", ""),
             r.client_id, r.level, r.process, r.tool),
        )
        if cur.rowcount:
            inserted += 1
            days.add(day)
    for d in sorted(days):
        rebuild_day(conn, user_id, d)
    return {"received": len(events), "inserted": inserted, "days": sorted(days)}


def reclassify_pending(conn: sqlite3.Connection) -> int:
    """Tras cambiar el catálogo (rutas/alias), reclasifica lo que aún no se revisa."""
    catalog = C.compile_catalog(load_clients(conn))
    rows = conn.execute(
        """SELECT e.* FROM events e LEFT JOIN blocks b ON b.id = e.block_id
           WHERE e.block_id IS NULL OR (b.status='pending' AND b.touched=0 AND b.origin='auto')"""
    ).fetchall()
    todo = set()
    for e in rows:
        r = C.classify(e["process_name"], e["window_title"], e["file_path"], e["url"], catalog)
        conn.execute("UPDATE events SET rule_client_id=?, rule_client_level=?, rule_process=?, tool=? WHERE id=?",
                     (r.client_id, r.level, r.process, r.tool, e["id"]))
        todo.add((e["user_id"], e["day"]))
    for uid, d in todo:
        rebuild_day(conn, uid, d)
    return len(rows)


def ingest_idle(conn: sqlite3.Connection, user_id: int, idle: dict) -> dict:
    secs = _seconds(idle["start"], idle["end"])
    cur = conn.execute(
        """INSERT OR IGNORE INTO idle_periods(user_id, agent_idle_id, day, start_ts, end_ts, seconds)
           VALUES (?,?,?,?,?,?)""",
        (user_id, idle["id"], idle["start"][:10], idle["start"], idle["end"], secs),
    )
    row = conn.execute("SELECT id FROM idle_periods WHERE user_id=? AND agent_idle_id=?",
                       (user_id, idle["id"])).fetchone()
    return {"id": row["id"], "inserted": bool(cur.rowcount), "seconds": secs}


# ================================================================ lectura
def _client_names(conn) -> dict:
    return {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM clients")}


def serialize_blocks(conn: sqlite3.Connection, user_id: int, day: str) -> list[dict]:
    names = _client_names(conn)
    blocks = conn.execute(
        "SELECT * FROM blocks WHERE user_id=? AND day=? AND status != 'merged' ORDER BY id",
        (user_id, day)).fetchall()
    evs = defaultdict(list)
    for e in conn.execute("SELECT * FROM events WHERE user_id=? AND day=? ORDER BY start_ts", (user_id, day)):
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
            label = (e["file_path"].replace("\\", "/").rsplit("/", 1)[-1] if e["file_path"]
                     else e["window_title"] or e["url"] or e["process_name"])
            k = (e["tool"], label)
            f = files.setdefault(k, {"tool": e["tool"], "label": label, "path": e["file_path"],
                                     "url": e["url"], "seconds": 0})
            f["seconds"] += e["seconds"]
        tools = [t for t, _ in sorted(tool_secs.items(), key=lambda kv: -kv[1])]
        for t in json.loads(b["extra_tools"] or "[]"):
            if t not in tools:
                tools.append(t)
        main_level = max(levels, key=levels.get) if levels else None
        out.append({
            "id": b["id"], "day": b["day"], "client_id": b["client_id"],
            "client_name": names.get(b["client_id"]) if b["client_id"] else None,
            "process": b["process"], "status": b["status"], "origin": b["origin"],
            "origin_label": ORIGIN_LABEL[b["origin"]],
            "auto_seconds": auto, "adjustment_seconds": b["adjustment_seconds"],
            "total_seconds": max(0, auto + b["adjustment_seconds"]),
            "tools": tools,
            "files": sorted(files.values(), key=lambda f: -f["seconds"]),
            "detection": LEVEL_LABEL.get(main_level) if b["client_id"] else None,
            "first_start": items[0]["start_ts"] if items else None,
            "last_end": items[-1]["end_ts"] if items else None,
            "event_count": len(items), "notes": b["notes"],
        })
    # orden de la bandeja: cronológico por primer evento, manuales al final
    out.sort(key=lambda x: (x["first_start"] is None, x["first_start"] or "", x["id"]))
    return out


def pending_idles(conn, user_id: int, day: str | None = None) -> list[dict]:
    q = "SELECT * FROM idle_periods WHERE user_id=? AND status='pending'"
    args = [user_id]
    if day:
        q += " AND day=?"
        args.append(day)
    return [dict(r) for r in conn.execute(q + " ORDER BY start_ts", args)]


# ================================================================ helpers de bloques
def _get_block(conn, user_id: int, block_id: int, editable: bool = True) -> sqlite3.Row:
    b = conn.execute("SELECT * FROM blocks WHERE id=?", (block_id,)).fetchone()
    if not b or b["user_id"] != user_id:
        raise OpError("Bloque no encontrado", 404)
    if editable and b["status"] != "pending":
        raise OpError("El bloque ya fue confirmado o descartado")
    return b


def _auto_seconds(conn, block_id: int) -> int:
    return conn.execute("SELECT COALESCE(SUM(seconds),0) FROM events WHERE block_id=?", (block_id,)).fetchone()[0]


def _check_client(conn, client_id):
    if client_id is not None and not conn.execute("SELECT 1 FROM clients WHERE id=?", (client_id,)).fetchone():
        raise OpError("Cliente inexistente")


def _check_process(process):
    if process not in C.PROCESSES:
        raise OpError(f"Proceso inválido: {process}")


def _append_note(old: str, new: str | None) -> str:
    if not new:
        return old or ""
    return f"{old} | {new}" if old else new


def _merge_into(conn, target_id: int, source_ids: list[int]) -> None:
    t = conn.execute("SELECT * FROM blocks WHERE id=?", (target_id,)).fetchone()
    adj, notes, extra = t["adjustment_seconds"], t["notes"], json.loads(t["extra_tools"])
    origins = {t["origin"]}
    for sid in source_ids:
        s = conn.execute("SELECT * FROM blocks WHERE id=?", (sid,)).fetchone()
        adj += s["adjustment_seconds"]
        notes = _append_note(notes, s["notes"])
        extra += [x for x in json.loads(s["extra_tools"]) if x not in extra]
        origins.add(s["origin"])
        conn.execute("UPDATE events SET block_id=? WHERE block_id=?", (target_id, sid))
        conn.execute("UPDATE idle_periods SET block_id=? WHERE block_id=?", (target_id, sid))
        conn.execute("DELETE FROM blocks WHERE id=?", (sid,))
    has_events = _auto_seconds(conn, target_id) > 0
    origin = "manual" if not has_events else ("adjusted" if (adj or origins - {"auto"}) else "auto")
    conn.execute(
        """UPDATE blocks SET adjustment_seconds=?, notes=?, extra_tools=?, origin=?, touched=1,
           group_hint='', updated_at=datetime('now') WHERE id=?""",
        (adj, notes, json.dumps(extra), origin, target_id))


# ================================================================ acciones de la bandeja
def reassign(conn, user_id: int, block_id: int, client_id: int | None, process: str) -> int:
    b = _get_block(conn, user_id, block_id)
    _check_client(conn, client_id)
    _check_process(process)
    conn.execute(
        """UPDATE blocks SET client_id=?, process=?, group_hint='', touched=1, updated_at=datetime('now')
           WHERE id=?""", (client_id, process, block_id))
    audit(conn, user_id, "reassign", {
        "block_id": block_id, "from": [b["client_id"], b["process"]], "to": [client_id, process],
        # Etapa 2: estas muestras alimentarán el aprendizaje de reglas por historial
        "samples": [dict(file_path=e["file_path"], title=e["window_title"], url=e["url"], tool=e["tool"])
                    for e in conn.execute("SELECT * FROM events WHERE block_id=? LIMIT 20", (block_id,))],
    })
    # Mantener la llave única [Cliente]+[Proceso]: si ya hay un bloque pendiente igual, se une.
    twin = conn.execute(
        """SELECT id FROM blocks WHERE user_id=? AND day=? AND status='pending' AND id != ?
           AND client_id IS ? AND process=? AND origin != 'manual' AND group_hint = '' ORDER BY id LIMIT 1""",
        (user_id, b["day"], block_id, client_id, process)).fetchone()
    if twin and client_id is not None:
        _merge_into(conn, twin["id"], [block_id])
        return twin["id"]
    return block_id


def set_total(conn, user_id: int, block_id: int, total_seconds: int, notes: str | None,
              phone: bool = False) -> None:
    b = _get_block(conn, user_id, block_id)
    if total_seconds < 0:
        raise OpError("El tiempo no puede ser negativo")
    auto = _auto_seconds(conn, block_id)
    adj = total_seconds - auto
    origin = b["origin"] if b["origin"] == "manual" else ("adjusted" if adj else "auto")
    extra = json.loads(b["extra_tools"])
    if phone and "Teléfono" not in extra:
        extra.append("Teléfono")
    conn.execute(
        """UPDATE blocks SET adjustment_seconds=?, origin=?, notes=?, extra_tools=?, touched=1,
           updated_at=datetime('now') WHERE id=?""",
        (adj, origin, _append_note(b["notes"], notes), json.dumps(extra), block_id))
    audit(conn, user_id, "set_total", {"block_id": block_id, "total": total_seconds, "auto": auto, "notes": notes})


def merge(conn, user_id: int, block_ids: list[int]) -> int:
    ids = list(dict.fromkeys(block_ids))
    if len(ids) < 2:
        raise OpError("Selecciona al menos dos bloques para fusionar")
    blocks = [_get_block(conn, user_id, i) for i in ids]
    if len({b["day"] for b in blocks}) > 1:
        raise OpError("Sólo se pueden fusionar bloques del mismo día")
    # el destino es el primer bloque clasificado (o el primero de la selección)
    target = next((b for b in blocks if b["client_id"] is not None), blocks[0])
    _merge_into(conn, target["id"], [b["id"] for b in blocks if b["id"] != target["id"]])
    audit(conn, user_id, "merge", {"target": target["id"], "sources": ids})
    return target["id"]


def split(conn, user_id: int, block_id: int, seconds: int, client_id: int | None, process: str,
          notes: str | None) -> int:
    b = _get_block(conn, user_id, block_id)
    _check_client(conn, client_id)
    _check_process(process)
    total = _auto_seconds(conn, block_id) + b["adjustment_seconds"]
    if seconds <= 0 or seconds >= total:
        raise OpError("La fracción debe ser mayor a 0 y menor al tiempo total del bloque")
    origin = "manual" if b["origin"] == "manual" else "adjusted"
    conn.execute(
        """UPDATE blocks SET adjustment_seconds = adjustment_seconds - ?, origin=?, touched=1,
           notes=?, updated_at=datetime('now') WHERE id=?""",
        (seconds, origin, _append_note(b["notes"], f"Dividido: {seconds // 60} min a otro registro"), block_id))
    new_id = conn.execute(
        """INSERT INTO blocks(user_id, day, client_id, process, origin, touched, adjustment_seconds, notes, extra_tools)
           VALUES (?,?,?,?, 'manual', 1, ?, ?, ?)""",
        (user_id, b["day"], client_id, process, seconds,
         _append_note(f"Dividido del bloque #{block_id}", notes), b["extra_tools"])).lastrowid
    audit(conn, user_id, "split", {"block_id": block_id, "new": new_id, "seconds": seconds})
    return new_id


def discard(conn, user_id: int, block_ids: list[int]) -> None:
    for i in block_ids:
        _get_block(conn, user_id, i)
        conn.execute("UPDATE blocks SET status='discarded', touched=1, updated_at=datetime('now') WHERE id=?", (i,))
    audit(conn, user_id, "discard", {"blocks": block_ids})


def confirm(conn, user_id: int, block_ids: list[int]) -> dict:
    done, skipped = [], []
    for i in block_ids:
        b = _get_block(conn, user_id, i, editable=False)
        if b["status"] != "pending":
            continue
        if b["client_id"] is None:
            skipped.append(i)  # no se confirma tiempo "Sin clasificar": contaminaría la rentabilidad
            continue
        conn.execute("""UPDATE blocks SET status='confirmed', touched=1, confirmed_at=datetime('now'),
                        updated_at=datetime('now') WHERE id=?""", (i,))
        done.append(i)
    audit(conn, user_id, "confirm", {"blocks": done})
    return {"confirmed": done, "skipped_unclassified": skipped}


def confirm_day(conn, user_id: int, day: str) -> dict:
    ids = [r["id"] for r in conn.execute(
        "SELECT id FROM blocks WHERE user_id=? AND day=? AND status='pending'", (user_id, day))]
    return confirm(conn, user_id, ids)


def add_manual(conn, user_id: int, day: str, client_id: int | None, process: str, seconds: int,
               notes: str, tool: str = "Manual") -> int:
    _check_client(conn, client_id)
    _check_process(process)
    if seconds <= 0:
        raise OpError("La duración debe ser mayor a cero")
    bid = conn.execute(
        """INSERT INTO blocks(user_id, day, client_id, process, origin, touched, adjustment_seconds, notes, extra_tools)
           VALUES (?,?,?,?, 'manual', 1, ?, ?, ?)""",
        (user_id, day, client_id, process, seconds, notes or "", json.dumps([tool]))).lastrowid
    audit(conn, user_id, "manual", {"block_id": bid, "seconds": seconds})
    return bid


# ================================================================ inactividad (5.1)
def resolve_idle(conn, user_id: int, idle_id: int, action: str, client_id: int | None = None,
                 process: str | None = None, notes: str | None = None) -> dict:
    idle = conn.execute("SELECT * FROM idle_periods WHERE id=? AND user_id=?", (idle_id, user_id)).fetchone()
    if not idle:
        raise OpError("Periodo de inactividad no encontrado", 404)
    if idle["status"] != "pending":
        raise OpError("Este periodo ya fue resuelto")
    secs = idle["seconds"]
    if action == "discard":
        conn.execute("UPDATE idle_periods SET status='discarded' WHERE id=?", (idle_id,))
        return {"status": "discarded"}
    if action == "keep":
        # bloque de la actividad que estaba abierta justo antes de la pausa
        prev = conn.execute(
            """SELECT e.block_id FROM events e JOIN blocks b ON b.id = e.block_id
               WHERE e.user_id=? AND e.end_ts <= ? ORDER BY e.end_ts DESC LIMIT 1""",
            (user_id, idle["start_ts"])).fetchone()
        b = conn.execute("SELECT * FROM blocks WHERE id=?", (prev["block_id"],)).fetchone() if prev else None
        if b and b["status"] == "pending":
            conn.execute(
                """UPDATE blocks SET adjustment_seconds = adjustment_seconds + ?,
                   origin = CASE origin WHEN 'manual' THEN 'manual' ELSE 'adjusted' END, touched=1,
                   notes=?, updated_at=datetime('now') WHERE id=?""",
                (secs, _append_note(b["notes"], f"+{secs // 60} min de trabajo fuera de pantalla"), b["id"]))
            bid = b["id"]
        elif b:  # ya confirmado: se registra aparte con la misma llave
            bid = add_manual(conn, user_id, idle["day"], b["client_id"], b["process"], secs,
                             "Trabajo fuera de pantalla (inactividad mantenida)")
        else:
            raise OpError("No hay una actividad previa a la cual sumar este tiempo")
        conn.execute("UPDATE idle_periods SET status='kept', block_id=? WHERE id=?", (bid, idle_id))
        return {"status": "kept", "block_id": bid}
    if action == "reassign":
        bid = add_manual(conn, user_id, idle["day"], client_id, process or C.LLAMADAS, secs,
                         notes or "Llamada / reunión registrada desde inactividad", tool="Teléfono")
        conn.execute("UPDATE idle_periods SET status='reassigned', block_id=? WHERE id=?", (bid, idle_id))
        return {"status": "reassigned", "block_id": bid}
    raise OpError("Acción inválida (discard | keep | reassign)")


# ================================================================ reporte (sólo confirmado)
def report(conn, date_from: str, date_to: str) -> list[dict]:
    rows = conn.execute(
        """SELECT b.*, u.name AS user_name, u.hourly_cost, c.name AS client_name,
                  COALESCE((SELECT SUM(seconds) FROM events e WHERE e.block_id=b.id),0) AS auto
           FROM blocks b JOIN users u ON u.id=b.user_id LEFT JOIN clients c ON c.id=b.client_id
           WHERE b.status='confirmed' AND b.day BETWEEN ? AND ?""", (date_from, date_to)).fetchall()
    agg = defaultdict(lambda: {"seconds": 0, "cost": 0.0})
    for r in rows:
        secs = max(0, r["auto"] + r["adjustment_seconds"])
        k = (r["client_name"], r["process"])
        agg[k]["seconds"] += secs
        agg[k]["cost"] += secs / 3600 * r["hourly_cost"]
    return [{"client": c, "process": p, "seconds": v["seconds"], "cost": round(v["cost"], 2)}
            for (c, p), v in sorted(agg.items(), key=lambda kv: (kv[0][0] or "", kv[0][1]))]
