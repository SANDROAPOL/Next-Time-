"""Consolidación ("englobe"), cambio de contexto (nivel 4) y detección de tiempos muertos.

Idea central:
  * Cada evento crudo trae su clasificación por reglas (niveles 1, 2, 2.5 Etapa 2 y 3).
  * Aquí se aplica el contexto temporal (nivel 4 y herencia de proceso) y se
    agrupan los eventos por la llave [Usuario]+[Fecha]+[Cliente]+[Proceso].
  * Los bloques que el usuario ya tocó en la bandeja (reasignó, ajustó, fusionó,
    confirmó, descartó) quedan "congelados": la reconstrucción nunca los rompe,
    pero los bloques pendientes ajustados sí siguen recibiendo eventos nuevos
    de la misma llave.
  * detect_dead_times identifica huecos sin actividad registrada durante la jornada
    para que el usuario los justifique o descarte antes del Corte de Día.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from . import classifier as C
from .db import get_settings, insert_id, now_iso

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
    # Se evalúa la RACHA continua de la misma app de mensajería sin cliente: sólo hereda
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
            if before is not None and events.index(before) > i:
                before, g1 = None, float("inf")
            if after is not None and events.index(after) < j:
                after, g2 = None, float("inf")
            nb = before if g1 <= g2 else after
            if nb:
                for e in events[i:j + 1]:
                    e["client_id"], e["client_level"] = nb["client_id"], 4
        i = j + 1

    # ---- Herencia de proceso dentro del flujo de trabajo:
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
    hint = "" if e["client_id"] is not None else (e["tool"] or "")
    return (e["client_id"], e["process"], hint)


def rebuild_day(conn: Any, user_id: int, day: str) -> None:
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

    # Libera los eventos automáticos intactos y reutiliza IDs de bloques existentes con la misma llave
    free_ids = [(e["id"],) for e in events if not e["fixed"]]
    if free_ids:
        conn.executemany("UPDATE events SET block_id = NULL WHERE id = ?", free_ids)

    groups: dict[tuple, list[dict]] = {}
    for e in events:
        if not e["fixed"]:
            groups.setdefault(block_key(e), []).append(e)

    for (client_id, process, hint), evs in groups.items():
        if client_id is None:
            target = conn.execute(
                """SELECT id FROM blocks WHERE user_id = ? AND day = ? AND status = 'pending'
                   AND origin != 'manual' AND client_id IS NULL AND process = ? AND group_hint = ?
                   ORDER BY touched DESC, id LIMIT 1""",
                (user_id, day, process, hint),
            ).fetchone()
        else:
            target = conn.execute(
                """SELECT id FROM blocks WHERE user_id = ? AND day = ? AND status = 'pending'
                   AND origin != 'manual' AND client_id = ? AND process = ? AND group_hint = ?
                   ORDER BY touched DESC, id LIMIT 1""",
                (user_id, day, client_id, process, hint),
            ).fetchone()

        if target:
            bid = target["id"]
        else:
            ts = now_iso()
            bid = insert_id(
                conn,
                """INSERT INTO blocks(user_id, day, client_id, process, group_hint, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (user_id, day, client_id, process, hint, ts, ts),
            )
        conn.executemany(
            "UPDATE events SET client_id = ?, client_level = ?, process = ?, block_id = ? WHERE id = ?",
            [(e["client_id"], e["client_level"], e["process"], bid, e["id"]) for e in evs],
        )

    # Elimina únicamente los bloques automáticos intactos que quedaron huérfanos tras reagrupar
    conn.execute(
        """DELETE FROM blocks WHERE user_id = ? AND day = ? AND status = 'pending'
           AND touched = 0 AND origin = 'auto'
           AND id NOT IN (SELECT block_id FROM events WHERE block_id IS NOT NULL)
           AND id NOT IN (SELECT block_id FROM idle_periods WHERE block_id IS NOT NULL)""",
        (user_id, day),
    )


def detect_dead_times(conn: Any, user_id: int, day: str) -> list[dict]:
    """Detecta huecos cronológicos entre eventos consecutivos de un día que no tengan
    un periodo de inactividad registrado y los inserta de forma idempotente en idle_periods.
    Retorna todos los idle_periods con status='pending' de (user_id, day).
    """
    settings = get_settings(conn)
    min_sec = float(settings.get("dead_time_min_minutes", 10)) * 60.0
    max_sec = float(settings.get("max_recoverable_idle_minutes", 240)) * 60.0

    ev_rows = conn.execute(
        "SELECT start_ts, end_ts FROM events WHERE user_id = ? AND day = ? ORDER BY start_ts, end_ts, id",
        (user_id, day),
    ).fetchall()

    if len(ev_rows) >= 2:
        existing_rows = conn.execute(
            "SELECT start_ts, end_ts FROM idle_periods WHERE user_id = ? AND day = ?",
            (user_id, day),
        ).fetchall()
        existing_intervals: list[tuple[datetime, datetime]] = [
            (_dt(r["start_ts"]), _dt(r["end_ts"])) for r in existing_rows
        ]

        prev_end_str = ev_rows[0]["end_ts"]
        prev_end_dt = _dt(prev_end_str)

        for r in ev_rows[1:]:
            next_start_str = r["start_ts"]
            cur_end_str = r["end_ts"]
            next_start_dt = _dt(next_start_str)
            cur_end_dt = _dt(cur_end_str)

            gap_sec = (next_start_dt - prev_end_dt).total_seconds()
            if min_sec <= gap_sec <= max_sec:
                overlaps = any(
                    prev_end_dt < ex_end and ex_start < next_start_dt
                    for ex_start, ex_end in existing_intervals
                )
                if not overlaps:
                    agent_idle_id = f"gap-{day}-{prev_end_str}-{next_start_str}"
                    conn.execute(
                        """INSERT INTO idle_periods(
                               user_id, agent_idle_id, day, start_ts, end_ts, seconds, status, source
                           )
                           VALUES (?, ?, ?, ?, ?, ?, 'pending', 'gap')
                           ON CONFLICT(user_id, agent_idle_id) DO NOTHING""",
                        (user_id, agent_idle_id, day, prev_end_str, next_start_str, int(round(gap_sec))),
                    )
                    existing_intervals.append((prev_end_dt, next_start_dt))

            if cur_end_dt > prev_end_dt:
                prev_end_dt = cur_end_dt
                prev_end_str = cur_end_str

    pending_rows = conn.execute(
        "SELECT * FROM idle_periods WHERE user_id = ? AND day = ? AND status = 'pending' ORDER BY start_ts, id",
        (user_id, day),
    ).fetchall()
    return [dict(r) for r in pending_rows]
