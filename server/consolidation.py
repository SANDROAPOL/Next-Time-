"""Consolidación ("englobe") y cambio de contexto (secciones 3 nivel 4 y 4).

Idea central:
  * Cada evento crudo ya trae su clasificación por reglas (niveles 1-3).
  * Aquí se aplica el contexto temporal (nivel 4 y herencia de proceso) y se
    agrupan los eventos por la llave [Usuario]+[Fecha]+[Cliente]+[Proceso].
  * Los bloques que el usuario ya tocó en la bandeja (reasignó, ajustó, fusionó,
    confirmó, descartó) quedan "congelados": la reconstrucción nunca los rompe,
    pero los bloques pendientes ajustados sí siguen recibiendo eventos nuevos
    de la misma llave.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from . import classifier as C
from .db import get_settings

SUBSTANTIVE = {C.NOMINAS, C.IMPUESTOS, C.FACTURACION}


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _gap(a_end: datetime, b_start: datetime) -> float:
    return abs((b_start - a_end).total_seconds())


def _nearest(events: list[dict], i: int, window_s: float, pred) -> tuple[dict | None, float]:
    """Evento más cercano (antes o después de events[i]) que cumpla pred y esté dentro de la ventana."""
    me = events[i]
    best, best_gap = None, float("inf")
    j = i - 1
    while j >= 0:
        g = _gap(events[j]["_end"], me["_start"])
        if g > window_s:
            break
        if pred(events[j]):
            best, best_gap = events[j], g
            break
        j -= 1
    j = i + 1
    while j < len(events):
        g = _gap(me["_end"], events[j]["_start"])
        if g > window_s or g >= best_gap:
            break
        if pred(events[j]):
            best, best_gap = events[j], g
            break
        j += 1
    return best, best_gap


def apply_context(events: list[dict], window_minutes: float = 5) -> None:
    """Rellena client_id / client_level / process de cada evento (in place).

    events: ordenados por inicio; cada uno con rule_client_id, rule_client_level,
    rule_process, tool, start_ts, end_ts, seconds y opcionalmente fixed_client_id /
    fixed_process (cuando pertenece a un bloque que el usuario ya editó).
    """
    window_s = window_minutes * 60
    for e in events:
        e["_start"], e["_end"] = _dt(e["start_ts"]), _dt(e["end_ts"])
        if e.get("fixed"):
            e["client_id"], e["client_level"], e["process"] = e["fixed_client_id"], 0, e["fixed_process"]
        else:
            e["client_id"], e["client_level"], e["process"] = (
                e["rule_client_id"], e["rule_client_level"], e["rule_process"])

    # ---- Nivel 4: herencia temporal de cliente para mensajería / correo.
    # Se evalúa la RACHA continua de la misma app de mensajería sin cliente (el agente corta los eventos
    # largos en tramos de 5 min, así que 12 min de WhatsApp son 3 eventos): sólo hereda
    # si la racha completa es breve (<= ventana).
    def candidate(x):
        return not x.get("fixed") and x["client_id"] is None and C.is_comm(x["tool"])

    i = 0
    while i < len(events):
        if not candidate(events[i]):
            i += 1
            continue
        j = i
        while (j + 1 < len(events) and candidate(events[j + 1])
               and events[j + 1]["tool"] == events[i]["tool"]
               and _gap(events[j]["_end"], events[j + 1]["_start"]) <= 10):
            j += 1
        run_secs = sum(e["seconds"] for e in events[i:j + 1])
        if run_secs <= window_s:
            def src(x):
                return x["client_id"] is not None and not (C.is_comm(x["tool"]) and x["client_level"] == 4)
            before, g1 = _nearest(events, i, window_s, src)
            after, g2 = _nearest(events, j, window_s, src)
            # el más cercano; para no tomar vecinos internos de la racha se acotan los lados
            if before is not None and events.index(before) > i:
                before, g1 = None, float("inf")
            if after is not None and events.index(after) < j:
                after, g2 = None, float("inf")
            nb = before if g1 <= g2 else after
            if nb:
                for e in events[i:j + 1]:
                    e["client_id"], e["client_level"] = nb["client_id"], 4
        i = j + 1

    # ---- Herencia de proceso dentro del flujo de trabajo (sección 4.1):
    # un Excel sin palabras clave en la carpeta del cliente, o el WhatsApp con el que
    # se envían los recibos, pertenecen al proceso que se estaba trabajando.
    for i, e in enumerate(events):
        if e.get("fixed") or e["client_id"] is None:
            continue
        if e["process"] in SUBSTANTIVE:
            continue
        cid = e["client_id"]
        nb, _ = _nearest(events, i, window_s,
                         lambda x: x["client_id"] == cid and x["process"] in SUBSTANTIVE)
        if nb:
            e["process"] = nb["process"]

    for e in events:
        if e["process"] is None:
            e["process"] = C.SIN_CLASIFICAR


def block_key(e: dict) -> tuple:
    # Lo no clasificado se sub-agrupa por herramienta para que sea fácil reasignar o
    # descartar (p. ej. "YouTube en Chrome" no se mezcla con un PDF suelto).
    hint = "" if e["client_id"] is not None else (e["tool"] or "")
    return (e["client_id"], e["process"], hint)


def rebuild_day(conn: sqlite3.Connection, user_id: int, day: str) -> None:
    """Reconstruye los bloques automáticos no tocados de un usuario en un día."""
    settings = get_settings(conn)
    window = float(settings.get("context_window_minutes", 5))
    rows = conn.execute(
        """SELECT e.*, b.status AS b_status, b.touched AS b_touched, b.origin AS b_origin,
                  b.client_id AS b_client_id, b.process AS b_process
           FROM events e LEFT JOIN blocks b ON b.id = e.block_id
           WHERE e.user_id = ? AND e.day = ? ORDER BY e.start_ts, e.id""",
        (user_id, day),
    ).fetchall()
    events = []
    for r in rows:
        e = dict(r)
        free = e["block_id"] is None or (
            e["b_status"] == "pending" and not e["b_touched"] and e["b_origin"] == "auto")
        e["fixed"] = not free
        if not free:
            e["fixed_client_id"], e["fixed_process"] = e["b_client_id"], e["b_process"]
        events.append(e)

    apply_context(events, window)

    # libera los bloques automáticos intactos: se regeneran desde cero
    conn.executemany("UPDATE events SET block_id = NULL WHERE id = ?",
                     [(e["id"],) for e in events if not e["fixed"]])
    conn.execute(
        """DELETE FROM blocks WHERE user_id = ? AND day = ? AND status = 'pending'
           AND touched = 0 AND origin = 'auto'
           AND id NOT IN (SELECT block_id FROM idle_periods WHERE block_id IS NOT NULL)""",
        (user_id, day),
    )

    groups: dict[tuple, list[dict]] = {}
    for e in events:
        if not e["fixed"]:
            groups.setdefault(block_key(e), []).append(e)

    for (client_id, process, hint), evs in groups.items():
        target = conn.execute(
            """SELECT id FROM blocks WHERE user_id = ? AND day = ? AND status = 'pending'
               AND origin != 'manual' AND client_id IS ? AND process = ? AND group_hint = ?
               ORDER BY touched DESC, id LIMIT 1""",
            (user_id, day, client_id, process, hint),
        ).fetchone()
        if target:
            bid = target["id"]
        else:
            bid = conn.execute(
                "INSERT INTO blocks(user_id, day, client_id, process, group_hint) VALUES (?,?,?,?,?)",
                (user_id, day, client_id, process, hint),
            ).lastrowid
        conn.executemany(
            "UPDATE events SET client_id = ?, client_level = ?, process = ?, block_id = ? WHERE id = ?",
            [(e["client_id"], e["client_level"], e["process"], bid, e["id"]) for e in evs],
        )
