//! Consolidación ("englobe"), contexto temporal (nivel 4) y tiempos muertos.
//!
//! * Cada evento trae su clasificación por reglas (niveles 1, 2, 5 y 3).
//! * Aquí se aplica el contexto temporal y se agrupan los eventos por la llave
//!   [Usuario]+[Fecha]+[Cliente]+[Proceso].
//! * Los bloques que el usuario ya tocó quedan congelados: la reconstrucción nunca los rompe.
//! * `detect_dead_times` registra los huecos sin actividad del día (sin importar su duración)
//!   para justificarlos en el Corte de Día.

use crate::classifier::{self as C};
use crate::db::Db;
use crate::error::R;
use crate::p;
use crate::store::{get_settings, now_iso, setting_f64};
use crate::time::parse_ts;
use chrono::{DateTime, FixedOffset};
use serde_json::Value as Json;

#[derive(Debug, Clone)]
pub struct Ev {
    pub id: i64,
    pub start_ts: String,
    pub end_ts: String,
    pub seconds: i64,
    pub tool: String,
    pub rule_client_id: Option<i64>,
    pub rule_level: Option<i64>,
    pub rule_process: Option<String>,
    pub fixed: bool,
    pub fixed_client_id: Option<i64>,
    pub fixed_process: Option<String>,
    // resultado
    pub client_id: Option<i64>,
    pub client_level: Option<i64>,
    pub process: Option<String>,
    start: DateTime<FixedOffset>,
    end: DateTime<FixedOffset>,
}

impl Ev {
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        id: i64,
        start_ts: &str,
        end_ts: &str,
        seconds: i64,
        tool: &str,
        rule_client_id: Option<i64>,
        rule_level: Option<i64>,
        rule_process: Option<String>,
    ) -> Ev {
        Ev {
            id,
            start_ts: start_ts.into(),
            end_ts: end_ts.into(),
            seconds,
            tool: tool.into(),
            rule_client_id,
            rule_level,
            rule_process,
            fixed: false,
            fixed_client_id: None,
            fixed_process: None,
            client_id: None,
            client_level: None,
            process: None,
            start: parse_ts(start_ts),
            end: parse_ts(end_ts),
        }
    }
}

fn gap(a_end: DateTime<FixedOffset>, b_start: DateTime<FixedOffset>) -> f64 {
    ((b_start - a_end).num_milliseconds() as f64 / 1000.0).abs()
}

/// Índice del evento más cercano (antes o después de `i`) que cumple `pred` dentro de la ventana.
fn nearest(events: &[Ev], i: usize, window_s: f64, pred: impl Fn(&Ev) -> bool) -> (Option<usize>, f64) {
    let me = &events[i];
    let mut best: Option<usize> = None;
    let mut best_gap = f64::INFINITY;
    let mut j = i as isize - 1;
    while j >= 0 {
        let g = gap(events[j as usize].end, me.start);
        if g > window_s {
            break;
        }
        if pred(&events[j as usize]) {
            best = Some(j as usize);
            best_gap = g;
            break;
        }
        j -= 1;
    }
    let mut j = i + 1;
    while j < events.len() {
        let g = gap(me.end, events[j].start);
        if g > window_s || g >= best_gap {
            break;
        }
        if pred(&events[j]) {
            best = Some(j);
            best_gap = g;
            break;
        }
        j += 1;
    }
    (best, best_gap)
}

/// Rellena client_id / client_level / process de cada evento (ordenados por inicio).
pub fn apply_context(events: &mut [Ev], window_minutes: f64) {
    let window_s = window_minutes * 60.0;
    for e in events.iter_mut() {
        if e.fixed {
            e.client_id = e.fixed_client_id;
            e.client_level = Some(0);
            e.process = e.fixed_process.clone();
        } else {
            e.client_id = e.rule_client_id;
            e.client_level = e.rule_level;
            e.process = e.rule_process.clone();
        }
    }

    // ---- Nivel 4: herencia temporal de cliente para rachas breves de mensajería/correo.
    let candidate = |x: &Ev| !x.fixed && x.client_id.is_none() && C::is_comm(&x.tool);
    let mut i = 0;
    while i < events.len() {
        if !candidate(&events[i]) {
            i += 1;
            continue;
        }
        let mut j = i;
        while j + 1 < events.len()
            && candidate(&events[j + 1])
            && events[j + 1].tool == events[i].tool
            && gap(events[j].end, events[j + 1].start) <= 10.0
        {
            j += 1;
        }
        let run_secs: i64 = events[i..=j].iter().map(|e| e.seconds).sum();
        if (run_secs as f64) <= window_s {
            let src = |x: &Ev| x.client_id.is_some() && !(C::is_comm(&x.tool) && x.client_level == Some(4));
            let (mut before, mut g1) = nearest(events, i, window_s, src);
            let (mut after, mut g2) = nearest(events, j, window_s, src);
            if before.is_some_and(|b| b > i) {
                before = None;
                g1 = f64::INFINITY;
            }
            if after.is_some_and(|a| a < j) {
                after = None;
                g2 = f64::INFINITY;
            }
            let nb = if g1 <= g2 { before } else { after };
            if let Some(nb) = nb {
                let cid = events[nb].client_id;
                for e in events[i..=j].iter_mut() {
                    e.client_id = cid;
                    e.client_level = Some(4);
                }
            }
        }
        i = j + 1;
    }

    // ---- Herencia de proceso dentro del flujo de trabajo.
    for i in 0..events.len() {
        let e = &events[i];
        if e.fixed || e.client_id.is_none() {
            continue;
        }
        if e.process.as_deref().is_some_and(|p| C::SUBSTANTIVE.contains(&p)) {
            continue;
        }
        let cid = e.client_id;
        let (nb, _) = nearest(events, i, window_s, |x| {
            x.client_id == cid && x.process.as_deref().is_some_and(|p| C::SUBSTANTIVE.contains(&p))
        });
        if let Some(nb) = nb {
            events[i].process = events[nb].process.clone();
        }
    }

    for e in events.iter_mut() {
        if e.process.is_none() {
            e.process = Some(C::SIN_CLASIFICAR.into());
        }
    }
}

fn block_key(e: &Ev) -> (Option<i64>, String, String) {
    let hint = if e.client_id.is_some() { String::new() } else { e.tool.clone() };
    (e.client_id, e.process.clone().unwrap_or_default(), hint)
}

/// Reconstruye los bloques automáticos no tocados de un usuario en un día.
pub fn rebuild_day(db: &mut Db, user_id: i64, day: &str) -> R<()> {
    let settings = get_settings(db)?;
    let window = setting_f64(&settings, "context_window_minutes", 5.0);
    let rows = db.query(
        "SELECT e.*, b.status AS b_status, b.touched AS b_touched, b.origin AS b_origin,
                b.client_id AS b_client_id, b.process AS b_process
         FROM events e LEFT JOIN blocks b ON b.id = e.block_id
         WHERE e.user_id = ? AND e.day = ? ORDER BY e.start_ts, e.id",
        p![user_id, day],
    )?;
    let mut events: Vec<Ev> = rows
        .iter()
        .map(|r| {
            let mut e = Ev::new(
                r.i("id"),
                &r.s("start_ts"),
                &r.s("end_ts"),
                r.i("seconds"),
                &r.s("tool"),
                r.oi("rule_client_id"),
                r.oi("rule_client_level"),
                r.os("rule_process"),
            );
            let free = r.oi("block_id").is_none()
                || (r.s("b_status") == "pending" && r.i("b_touched") == 0 && r.s("b_origin") == "auto");
            e.fixed = !free;
            if !free {
                e.fixed_client_id = r.oi("b_client_id");
                e.fixed_process = r.os("b_process");
            }
            e
        })
        .collect();

    apply_context(&mut events, window);

    for e in events.iter().filter(|e| !e.fixed) {
        db.exec("UPDATE events SET block_id = NULL WHERE id = ?", p![e.id])?;
    }

    // agrupado en orden de aparición (igual que el dict de Python)
    type Key = (Option<i64>, String, String);
    let mut groups: Vec<(Key, Vec<&Ev>)> = Vec::new();
    for e in events.iter().filter(|e| !e.fixed) {
        let k = block_key(e);
        match groups.iter_mut().find(|(gk, _)| *gk == k) {
            Some((_, v)) => v.push(e),
            None => groups.push((k, vec![e])),
        }
    }

    for ((client_id, process, hint), evs) in groups {
        let target = match client_id {
            None => db.one(
                "SELECT id FROM blocks WHERE user_id = ? AND day = ? AND status = 'pending'
                 AND origin != 'manual' AND client_id IS NULL AND process = ? AND group_hint = ?
                 ORDER BY touched DESC, id LIMIT 1",
                p![user_id, day, &process, &hint],
            )?,
            Some(cid) => db.one(
                "SELECT id FROM blocks WHERE user_id = ? AND day = ? AND status = 'pending'
                 AND origin != 'manual' AND client_id = ? AND process = ? AND group_hint = ?
                 ORDER BY touched DESC, id LIMIT 1",
                p![user_id, day, cid, &process, &hint],
            )?,
        };
        let bid = match target {
            Some(t) => t.i("id"),
            None => {
                let ts = now_iso();
                db.insert_id(
                    "INSERT INTO blocks(user_id, day, client_id, process, group_hint, created_at, updated_at)
                     VALUES (?, ?, ?, ?, ?, ?, ?)",
                    p![user_id, day, client_id, &process, &hint, &ts, &ts],
                )?
            }
        };
        for e in evs {
            db.exec(
                "UPDATE events SET client_id = ?, client_level = ?, process = ?, block_id = ? WHERE id = ?",
                p![e.client_id, e.client_level, e.process.clone(), bid, e.id],
            )?;
        }
    }

    db.exec(
        "DELETE FROM blocks WHERE user_id = ? AND day = ? AND status = 'pending'
         AND touched = 0 AND origin = 'auto'
         AND id NOT IN (SELECT block_id FROM events WHERE block_id IS NOT NULL)
         AND id NOT IN (SELECT block_id FROM idle_periods WHERE block_id IS NOT NULL)",
        p![user_id, day],
    )?;
    Ok(())
}

/// Registra (idempotente) los huecos entre eventos sin inactividad registrada y devuelve
/// los periodos pendientes del día.
pub fn detect_dead_times(db: &mut Db, user_id: i64, day: &str) -> R<Vec<Json>> {
    let settings = get_settings(db)?;
    let min_sec = setting_f64(&settings, "dead_time_min_minutes", 10.0) * 60.0;

    let ev_rows = db.query(
        "SELECT start_ts, end_ts FROM events WHERE user_id = ? AND day = ? ORDER BY start_ts, end_ts, id",
        p![user_id, day],
    )?;
    if ev_rows.len() >= 2 {
        let mut existing: Vec<(DateTime<FixedOffset>, DateTime<FixedOffset>)> = db
            .query("SELECT start_ts, end_ts FROM idle_periods WHERE user_id = ? AND day = ?", p![user_id, day])?
            .iter()
            .map(|r| (parse_ts(&r.s("start_ts")), parse_ts(&r.s("end_ts"))))
            .collect();
        let mut prev_end_str = ev_rows[0].s("end_ts");
        let mut prev_end = parse_ts(&prev_end_str);
        for r in &ev_rows[1..] {
            let next_start_str = r.s("start_ts");
            let cur_end_str = r.s("end_ts");
            let next_start = parse_ts(&next_start_str);
            let cur_end = parse_ts(&cur_end_str);
            let gap_sec = (next_start - prev_end).num_milliseconds() as f64 / 1000.0;
            // cualquier hueco dentro del día cuenta, dure lo que dure (el día termina a las 23:59)
            if min_sec <= gap_sec {
                let overlaps = existing.iter().any(|(s, e)| prev_end < *e && *s < next_start);
                if !overlaps {
                    let agent_idle_id = format!("gap-{day}-{prev_end_str}-{next_start_str}");
                    db.exec(
                        "INSERT INTO idle_periods(user_id, agent_idle_id, day, start_ts, end_ts, seconds, status, source)
                         VALUES (?, ?, ?, ?, ?, ?, 'pending', 'gap')
                         ON CONFLICT(user_id, agent_idle_id) DO NOTHING",
                        p![user_id, agent_idle_id, day, &prev_end_str, &next_start_str, gap_sec.round() as i64],
                    )?;
                    existing.push((prev_end, next_start));
                }
            }
            if cur_end > prev_end {
                prev_end = cur_end;
                prev_end_str = cur_end_str;
            }
        }
    }
    Ok(db
        .query(
            "SELECT * FROM idle_periods WHERE user_id = ? AND day = ? AND status = 'pending' ORDER BY start_ts, id",
            p![user_id, day],
        )?
        .iter()
        .map(|r| r.to_json())
        .collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ev(id: i64, start: &str, mins: i64, tool: &str, cid: Option<i64>, proc_: Option<&str>) -> Ev {
        let s = parse_ts(start);
        let e = s + chrono::Duration::minutes(mins);
        Ev::new(id, start, &e.to_rfc3339(), mins * 60, tool, cid, cid.map(|_| 3), proc_.map(String::from))
    }

    #[test]
    fn whatsapp_inherits_neighbor_client_and_process() {
        let mut evs = vec![
            ev(1, "2026-12-01T09:00:00-06:00", 20, "Excel", Some(1), Some(C::NOMINAS)),
            ev(2, "2026-12-01T09:20:00-06:00", 3, "WhatsApp", None, Some(C::ENVIO)),
            ev(3, "2026-12-01T09:23:00-06:00", 10, "Excel", Some(2), None),
        ];
        apply_context(&mut evs, 5.0);
        assert_eq!(evs[1].client_id, Some(1));
        assert_eq!(evs[1].client_level, Some(4));
        assert_eq!(evs[1].process.as_deref(), Some(C::NOMINAS));
        assert_eq!(evs[2].process.as_deref(), Some(C::SIN_CLASIFICAR));
    }

    #[test]
    fn long_whatsapp_run_does_not_inherit() {
        let mut evs = vec![
            ev(1, "2026-12-01T09:00:00-06:00", 20, "Excel", Some(1), Some(C::NOMINAS)),
            ev(2, "2026-12-01T09:20:00-06:00", 4, "WhatsApp", None, Some(C::ENVIO)),
            ev(3, "2026-12-01T09:24:00-06:00", 4, "WhatsApp", None, Some(C::ENVIO)),
        ];
        apply_context(&mut evs, 5.0);
        assert_eq!(evs[1].client_id, None);
        assert_eq!(evs[2].client_id, None);
    }
}
