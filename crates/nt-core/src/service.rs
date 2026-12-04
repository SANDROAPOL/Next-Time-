//! Casos de uso: ingesta, bandeja de conciliación, tiempos muertos, Corte de Día,
//! roles (contador / coordinador / admin), login, reuniones, páginas y apps y rentabilidad.
//! Traducción de `core/service.py`.

use crate::classifier::{self as C};
use crate::consolidation::{detect_dead_times, rebuild_day};
use crate::db::{Db, Row};
use crate::error::{Error, R};
use crate::p;
use crate::store::{
    self, audit, get_day_closure, get_user_by_id, is_auto_closed, is_day_closed, load_clients, load_learned_rules,
    load_users, now_iso, record_day_closure_at, upsert_learned_rule, User,
};
use crate::time::{iso, now_local, parse_ts, seconds_between, today};
use serde::Deserialize;
use serde_json::{json, Value as Json};
use std::collections::{BTreeMap, HashMap, HashSet};

pub fn origin_label(o: &str) -> &'static str {
    match o {
        "adjusted" => "Ajustado",
        "manual" => "Manual",
        _ => "Automático",
    }
}

pub fn level_label(l: i64) -> Option<&'static str> {
    Some(match l {
        0 => "Asignado por usuario",
        1 => "Ruta de carpeta",
        2 => "Encabezado de sistema/portal",
        3 => "Alias / palabra clave",
        4 => "Herencia temporal",
        5 => "Regla aprendida (historial)",
        _ => return None,
    })
}

fn today_or(t: Option<&str>) -> String {
    t.map(str::to_string).unwrap_or_else(today)
}

fn user(db: &mut Db, id: i64) -> R<User> {
    get_user_by_id(db, id)?.ok_or_else(|| Error::op("Usuario no encontrado", 404))
}

// ================================================================ permisos (3 roles)
#[derive(Debug, Clone, Copy)]
pub struct Perm {
    pub can_view: bool,
    pub can_edit: bool,
    pub closed: bool,
}

/// Lectura/escritura bajo los 3 roles y la privacidad NO en tiempo real sobre otros usuarios.
pub fn authorize_access(db: &mut Db, viewer: &User, target: i64, day: &str, write: bool, today: Option<&str>) -> R<Perm> {
    let today = today_or(today);
    let closed = is_day_closed(db, target, day)?;
    if viewer.id == target {
        // un día cerrado solo a las 23:59 todavía se puede completar (tiempos muertos y pendientes)
        let can_edit = !closed || viewer.role == "admin" || is_auto_closed(db, target, day)?;
        if write && !can_edit {
            return Err(Error::op("El corte de este día ya fue cerrado", 403));
        }
        return Ok(Perm { can_view: true, can_edit, closed });
    }
    if !viewer.is_manager() {
        return Err(Error::op("El contador solo puede consultar su propio rastreo", 403));
    }
    if !closed && day >= today.as_str() {
        return Err(Error::op(
            "El rastreo de otros usuarios solo está disponible al final/cierre del día, no en tiempo real",
            403,
        ));
    }
    if viewer.role == "coordinador" {
        if write {
            return Err(Error::op("El coordinador solo tiene permiso de lectura sobre otros usuarios", 403));
        }
        return Ok(Perm { can_view: true, can_edit: false, closed });
    }
    Ok(Perm { can_view: true, can_edit: true, closed })
}

fn authorize_write(db: &mut Db, target: i64, day: &str, actor: &User, today: Option<&str>) -> R<()> {
    authorize_access(db, actor, target, day, true, today).map(|_| ())
}

fn refresh_closure_if_closed(db: &mut Db, user_id: i64, day: &str, actor_id: i64) -> R<()> {
    let Some(closure) = get_day_closure(db, user_id, day)? else { return Ok(()) };
    let total: i64 = serialize_blocks(db, user_id, day)?
        .iter()
        .filter(|b| b["status"] == "confirmed")
        .map(|b| b["total_seconds"].as_i64().unwrap_or(0))
        .sum();
    record_day_closure_at(
        db,
        user_id,
        day,
        closure["closed_by"].as_i64().unwrap_or(actor_id),
        total,
        closure["notes"].as_str().unwrap_or(""),
        closure["closed_at"].as_str().unwrap_or(&now_iso()),
        closure["auto"].as_i64().unwrap_or(0) != 0,
    )?;
    Ok(())
}

// ================================================================ ingesta
#[derive(Debug, Clone, Deserialize)]
pub struct AgentEvent {
    pub id: String,
    pub start: String,
    pub end: String,
    #[serde(default)]
    pub process_name: String,
    #[serde(default)]
    pub window_title: String,
    #[serde(default)]
    pub file_path: String,
    #[serde(default)]
    pub url: String,
}

pub fn ingest_events(db: &mut Db, user_id: i64, events: &[AgentEvent]) -> R<Json> {
    let catalog = C::compile_catalog(&load_clients(db, true)?);
    let learned = load_learned_rules(db)?;
    let mut days: Vec<String> = Vec::new();
    let mut inserted = 0;
    for ev in events {
        let secs = seconds_between(&ev.start, &ev.end);
        // procesos del sistema (agentes anteriores los mandaban): no son actividad
        if secs < 1 || C::is_system_process(&ev.process_name) {
            continue;
        }
        let process_name = C::normalize_process(&ev.process_name, &ev.window_title);
        let r = C::classify(&process_name, &ev.window_title, &ev.file_path, &ev.url, &catalog, &learned);
        let day: String = ev.start.chars().take(10).collect();
        let n = db.exec(
            "INSERT INTO events(user_id, agent_event_id, day, start_ts, end_ts, seconds, process_name, window_title,
                                file_path, url, rule_client_id, rule_client_level, rule_process, tool)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
             ON CONFLICT(user_id, agent_event_id) DO NOTHING",
            p![
                user_id, &ev.id, &day, &ev.start, &ev.end, secs, &process_name, &ev.window_title, &ev.file_path,
                &ev.url, r.client_id, r.level, r.process, &r.tool
            ],
        )?;
        if n > 0 {
            inserted += 1;
            if !days.contains(&day) {
                days.push(day);
            }
        }
    }
    days.sort();
    for d in &days {
        rebuild_day(db, user_id, d)?;
    }
    Ok(json!({"received": events.len(), "inserted": inserted, "days": days}))
}

/// Tras cambiar el catálogo o aprender una regla, reclasifica lo pendiente intacto.
pub fn reclassify_pending(db: &mut Db) -> R<usize> {
    let catalog = C::compile_catalog(&load_clients(db, true)?);
    let learned = load_learned_rules(db)?;
    let rows = db.query(
        "SELECT e.* FROM events e LEFT JOIN blocks b ON b.id = e.block_id
         WHERE e.block_id IS NULL OR (b.status = 'pending' AND b.touched = 0 AND b.origin = 'auto')",
        p![],
    )?;
    let mut todo: Vec<(i64, String)> = Vec::new();
    for e in &rows {
        let r = C::classify(&e.s("process_name"), &e.s("window_title"), &e.s("file_path"), &e.s("url"), &catalog, &learned);
        db.exec(
            "UPDATE events SET rule_client_id = ?, rule_client_level = ?, rule_process = ?, tool = ? WHERE id = ?",
            p![r.client_id, r.level, r.process, &r.tool, e.i("id")],
        )?;
        let k = (e.i("user_id"), e.s("day"));
        if !todo.contains(&k) {
            todo.push(k);
        }
    }
    todo.sort();
    for (uid, d) in todo {
        rebuild_day(db, uid, &d)?;
    }
    Ok(rows.len())
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct IdleIn {
    pub id: String,
    pub start: Option<String>,
    pub end: Option<String>,
    pub action: Option<String>,
    pub client_id: Option<i64>,
    pub process: Option<String>,
    pub notes: Option<String>,
    #[serde(default)]
    pub resolve_only: bool,
    pub source: Option<String>,
}

pub fn ingest_idle(db: &mut Db, user_id: i64, start: &str, end: &str, agent_idle_id: &str, source: &str) -> R<Json> {
    let secs = seconds_between(start, end);
    let day: String = start.chars().take(10).collect();
    let n = db.exec(
        "INSERT INTO idle_periods(user_id, agent_idle_id, day, start_ts, end_ts, seconds, source)
         VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(user_id, agent_idle_id) DO NOTHING",
        p![user_id, agent_idle_id, day, start, end, secs, source],
    )?;
    let id = db.scalar_i64(
        "SELECT id FROM idle_periods WHERE user_id = ? AND agent_idle_id = ?",
        p![user_id, agent_idle_id],
    )?;
    Ok(json!({"id": id, "inserted": n > 0, "seconds": secs}))
}

/// Periodo de inactividad del agente (con resolución opcional ya elegida en el popup).
pub fn agent_idle(db: &mut Db, user: &User, idle: &IdleIn) -> R<Json> {
    let mut res = if idle.resolve_only {
        let id = db
            .one("SELECT id FROM idle_periods WHERE user_id = ? AND agent_idle_id = ?", p![user.id, &idle.id])?
            .ok_or_else(|| Error::op("Periodo no encontrado", 404))?
            .i("id");
        json!({"id": id})
    } else {
        let (Some(s), Some(e)) = (&idle.start, &idle.end) else {
            return Err(Error::op("start y end son obligatorios", 422));
        };
        ingest_idle(db, user.id, s, e, &idle.id, idle.source.as_deref().unwrap_or("agent"))?
    };
    if let Some(action) = &idle.action {
        let id = res["id"].as_i64().unwrap_or(0);
        let r = resolve_idle(db, user.id, id, action, idle.client_id, idle.process.as_deref(), idle.notes.as_deref(), user, None);
        res["resolution"] = match r {
            Ok(v) => v,
            Err(e) => json!({"error": e.message()}),
        };
    }
    Ok(res)
}

// ================================================================ lectura
fn client_names(db: &mut Db) -> R<HashMap<i64, String>> {
    Ok(db.query("SELECT id, name FROM clients", p![])?.iter().map(|r| (r.i("id"), r.s("name"))).collect())
}

fn json_list(s: &str) -> Vec<String> {
    serde_json::from_str::<Vec<String>>(if s.is_empty() { "[]" } else { s }).unwrap_or_default()
}

pub fn serialize_blocks(db: &mut Db, user_id: i64, day: &str) -> R<Vec<Json>> {
    let names = client_names(db)?;
    let blocks = db.query(
        "SELECT * FROM blocks WHERE user_id = ? AND day = ? AND status != 'merged' ORDER BY id",
        p![user_id, day],
    )?;
    let mut evs: HashMap<i64, Vec<Row>> = HashMap::new();
    for e in db.query("SELECT * FROM events WHERE user_id = ? AND day = ? ORDER BY start_ts", p![user_id, day])? {
        if let Some(b) = e.oi("block_id").filter(|b| *b != 0) {
            evs.entry(b).or_default().push(e);
        }
    }
    let mut out = Vec::new();
    for b in &blocks {
        let empty = Vec::new();
        let items = evs.get(&b.i("id")).unwrap_or(&empty);
        let auto: i64 = items.iter().map(|e| e.i("seconds")).sum();
        let mut tool_secs: Vec<(String, i64)> = Vec::new();
        let mut levels: Vec<(i64, i64)> = Vec::new(); // orden de aparición, como el dict de Python
        let mut files: Vec<(String, String, Json)> = Vec::new();
        for e in items {
            let secs = e.i("seconds");
            let tool = e.s("tool");
            match tool_secs.iter_mut().find(|(t, _)| *t == tool) {
                Some((_, s)) => *s += secs,
                None => tool_secs.push((tool.clone(), secs)),
            }
            if let Some(l) = e.oi("client_level") {
                match levels.iter_mut().find(|(k, _)| *k == l) {
                    Some((_, s)) => *s += secs,
                    None => levels.push((l, secs)),
                }
            }
            let fp = e.s("file_path");
            let label = if !fp.is_empty() {
                fp.replace('\\', "/").rsplit('/').next().unwrap_or("").to_string()
            } else {
                [e.s("window_title"), e.s("url"), e.s("process_name")].into_iter().find(|x| !x.is_empty()).unwrap_or_default()
            };
            match files.iter_mut().find(|(t, l, _)| *t == tool && *l == label) {
                Some((_, _, f)) => f["seconds"] = json!(f["seconds"].as_i64().unwrap_or(0) + secs),
                None => files.push((
                    tool.clone(),
                    label.clone(),
                    json!({"tool": tool, "label": label, "path": fp, "url": e.s("url"), "seconds": secs}),
                )),
            }
        }
        // orden estable por segundos descendentes (como sorted() de Python)
        tool_secs.sort_by(|a, b| b.1.cmp(&a.1));
        let mut tools: Vec<String> = tool_secs.into_iter().map(|(t, _)| t).collect();
        for t in json_list(&b.s("extra_tools")) {
            if !tools.contains(&t) {
                tools.push(t);
            }
        }
        let mut files: Vec<Json> = files.into_iter().map(|(_, _, f)| f).collect();
        files.sort_by(|a, b| b["seconds"].as_i64().cmp(&a["seconds"].as_i64()));
        let main_level = levels
            .iter()
            .fold(None::<(i64, i64)>, |acc, (l, s)| match acc {
                Some((_, bs)) if bs >= *s => acc,
                _ => Some((*l, *s)),
            })
            .map(|(l, _)| l);
        let cid = b.oi("client_id");
        let adj = b.i("adjustment_seconds");
        out.push(json!({
            "id": b.i("id"),
            "user_id": b.i("user_id"),
            "day": b.s("day"),
            "client_id": cid,
            "client_name": cid.and_then(|c| names.get(&c).cloned()),
            "process": b.s("process"),
            "status": b.s("status"),
            "origin": b.s("origin"),
            "origin_label": origin_label(&b.s("origin")),
            "auto_seconds": auto,
            "adjustment_seconds": adj,
            "total_seconds": (auto + adj).max(0),
            "tools": tools,
            "files": files,
            "detection": if cid.is_some() { main_level.and_then(level_label) } else { None },
            "first_start": items.first().map(|e| e.s("start_ts")),
            "last_end": items.last().map(|e| e.s("end_ts")),
            "event_count": items.len(),
            "notes": b.s("notes"),
        }));
    }
    out.sort_by(|a, b| {
        let ka = (a["first_start"].is_null(), a["first_start"].as_str().unwrap_or("").to_string(), a["id"].as_i64());
        let kb = (b["first_start"].is_null(), b["first_start"].as_str().unwrap_or("").to_string(), b["id"].as_i64());
        ka.cmp(&kb)
    });
    Ok(out)
}

pub fn pending_idles(db: &mut Db, user_id: i64, day: Option<&str>) -> R<Vec<Json>> {
    let rows = match day {
        Some(d) => db.query(
            "SELECT * FROM idle_periods WHERE user_id = ? AND status = 'pending' AND day = ? ORDER BY start_ts, id",
            p![user_id, d],
        )?,
        None => db.query(
            "SELECT * FROM idle_periods WHERE user_id = ? AND status = 'pending' ORDER BY start_ts, id",
            p![user_id],
        )?,
    };
    Ok(rows.iter().map(Row::to_json).collect())
}

// ================================================================ Corte de Día y vistas por rol
/// Hora de cierre automático de un día: `AAAA-MM-DDT23:59:00` en la zona local.
fn end_of_day(day: &str) -> String {
    use chrono::{Local, NaiveDate, TimeZone};
    NaiveDate::parse_from_str(day, "%Y-%m-%d")
        .ok()
        .and_then(|d| Local.from_local_datetime(&d.and_hms_opt(23, 59, 0)?).earliest())
        .map(|d| iso(&d.fixed_offset()))
        .unwrap_or_else(|| format!("{day}T23:59:00"))
}

/// Cierra a las 23:59 los días anteriores a `today` que nadie cerró (todos los usuarios si
/// `user_id` es None). No confirma nada (Especificación 6: nada llega a los reportes sin que el
/// usuario lo valide): bloques y tiempos muertos quedan pendientes para completarlos al día siguiente.
/// Se aplica en cuanto alguien consulta (aunque la computadora haya estado apagada a las 23:59).
pub fn auto_close_overdue(db: &mut Db, user_id: Option<i64>, today: Option<&str>) -> R<Vec<(i64, String)>> {
    let t = today_or(today);
    let sql = "SELECT DISTINCT user_id, day FROM (
                   SELECT user_id, day FROM events WHERE day < ?
                   UNION SELECT user_id, day FROM blocks WHERE day < ? AND status = 'pending'
                   UNION SELECT user_id, day FROM idle_periods WHERE day < ? AND status = 'pending'
               ) d";
    let rows = match user_id {
        Some(u) => db.query(&format!("{sql} WHERE user_id = ? ORDER BY day"), p![&t, &t, &t, u])?,
        None => db.query(&format!("{sql} ORDER BY user_id, day"), p![&t, &t, &t])?,
    };
    let mut closed = Vec::new();
    for r in rows {
        let (uid, day) = (r.i("user_id"), r.s("day"));
        if is_day_closed(db, uid, &day)? {
            continue;
        }
        detect_dead_times(db, uid, &day)?;
        let total = sum_secs(serialize_blocks(db, uid, &day)?.iter().filter(|b| b["status"] == "confirmed"));
        record_day_closure_at(db, uid, &day, uid, total, "Cierre automático a las 23:59", &end_of_day(&day), true)?;
        audit(db, uid, "auto_close_day", json!({"day": day, "total_seconds": total}))?;
        tracing::info!("día {day} del usuario {uid} cerrado automáticamente a las 23:59");
        closed.push((uid, day));
    }
    Ok(closed)
}

fn has_pending(db: &mut Db, user_id: i64, day: &str) -> R<bool> {
    Ok(db.scalar_i64(
        "SELECT (SELECT COUNT(*) FROM idle_periods WHERE user_id = ? AND day = ? AND status = 'pending')
              + (SELECT COUNT(*) FROM blocks WHERE user_id = ? AND day = ? AND status = 'pending')",
        p![user_id, day, user_id, day],
    )? > 0)
}

/// Días anteriores que el usuario debe completar: se cerraron solos a las 23:59 y todavía
/// tienen tiempos muertos o bloques sin cliente por llenar.
pub fn pending_cut_days(db: &mut Db, user_id: i64, today: Option<&str>) -> R<Vec<String>> {
    auto_close_overdue(db, Some(user_id), today)?;
    let t = today_or(today);
    let days: Vec<String> = db
        .query("SELECT day FROM day_closures WHERE user_id = ? AND auto = 1 AND day < ? ORDER BY day", p![user_id, &t])?
        .iter()
        .map(|r| r.s("day"))
        .collect();
    let mut out = Vec::new();
    for d in days {
        if has_pending(db, user_id, &d)? {
            out.push(d);
        }
    }
    Ok(out)
}

fn sum_secs<'a>(it: impl Iterator<Item = &'a Json>) -> i64 {
    it.map(|b| b["total_seconds"].as_i64().unwrap_or(0)).sum()
}

pub fn day_cut_status(db: &mut Db, user_id: i64, day: &str) -> R<Json> {
    let closed = is_day_closed(db, user_id, day)?;
    let auto = closed && is_auto_closed(db, user_id, day)?;
    if !closed || auto {
        detect_dead_times(db, user_id, day)?;
    }
    let blocks = serialize_blocks(db, user_id, day)?;
    let dead = pending_idles(db, user_id, Some(day))?;
    let unclassified: Vec<Json> = blocks
        .iter()
        .filter(|b| b["status"] == "pending" && b["client_id"].is_null())
        .cloned()
        .collect();
    let closure = get_day_closure(db, user_id, day)?;
    let mut reasons: Vec<String> = Vec::new();
    if !dead.is_empty() {
        reasons.push(format!("Existen {} tiempo(s) muerto(s) pendiente(s) por justificar o descartar", dead.len()));
    }
    if !unclassified.is_empty() {
        reasons.push(format!("Existen {} bloque(s) sin clasificar pendiente(s)", unclassified.len()));
    }
    let live: Vec<&Json> = blocks.iter().filter(|b| b["status"] != "discarded").collect();
    let totals = json!({
        "tracked": sum_secs(live.iter().copied()),
        "confirmed": sum_secs(live.iter().copied().filter(|b| b["status"] == "confirmed")),
        "pending": sum_secs(live.iter().copied().filter(|b| b["status"] == "pending")),
        "unclassified": sum_secs(live.iter().copied().filter(|b| b["client_id"].is_null())),
    });
    // cinta del día: tramos reales de actividad en orden, unidos cuando son seguidos y del mismo bloque
    let mut timeline: Vec<Json> = Vec::new();
    for e in db.query("SELECT block_id, start_ts, end_ts FROM events WHERE user_id = ? AND day = ? ORDER BY start_ts", p![user_id, day])? {
        let bid = e.oi("block_id").filter(|b| *b != 0);
        let (start, end) = (e.s("start_ts"), e.s("end_ts"));
        if let Some(last) = timeline.last_mut() {
            let gap = crate::time::seconds_between(last["end"].as_str().unwrap_or_default(), &start);
            if last["block_id"] == json!(bid) && gap.abs() <= 5 {
                last["end"] = json!(end);
                continue;
            }
        }
        timeline.push(json!({ "block_id": bid, "start": start, "end": end }));
    }
    Ok(json!({
        "user_id": user_id, "day": day, "blocks": blocks, "dead_times": dead, "idle": dead, "timeline": timeline,
        "unclassified": unclassified, "closed": closed, "auto_closed": auto, "closure": closure,
        "can_close": (!closed || auto) && reasons.is_empty(), "blocking_reasons": reasons, "totals": totals,
    }))
}

pub fn close_day_cut(db: &mut Db, actor: &User, target: i64, day: &str, notes: &str, today: Option<&str>) -> R<Json> {
    if actor.id != target && actor.role != "admin" {
        return Err(Error::op("Solo el propio usuario o un administrador puede cerrar el corte del día", 403));
    }
    if actor.id != target {
        authorize_access(db, actor, target, day, true, today)?;
    }
    let status = day_cut_status(db, target, day)?;
    let reasons: Vec<String> = status["blocking_reasons"]
        .as_array()
        .map(|a| a.iter().filter_map(|x| x.as_str().map(String::from)).collect())
        .unwrap_or_default();
    if !reasons.is_empty() {
        return Err(Error::bad(reasons.join("; ")));
    }
    confirm_day(db, target, day, actor, today)?;
    let total: i64 = sum_secs(serialize_blocks(db, target, day)?.iter().filter(|b| b["status"] == "confirmed"));
    // completar un día cerrado a las 23:59 lo convierte en un corte normal (ya bloqueado)
    let closure = record_day_closure_at(db, target, day, actor.id, total, notes, &now_iso(), false)?;
    audit(db, actor.id, "close_day_cut", json!({"target_user_id": target, "day": day, "total_seconds": total, "notes": notes}))?;
    let mut out = closure.clone();
    if let Json::Object(m) = &mut out {
        m.insert("user_id".into(), json!(target));
        m.insert("day".into(), json!(day));
        m.insert("closed".into(), json!(true));
        m.insert("total_seconds".into(), json!(total));
        m.insert("notes".into(), json!(notes));
        m.insert("closure".into(), closure);
    }
    Ok(out)
}

pub fn get_day_for_viewer(db: &mut Db, viewer: &User, target: i64, day: &str, today: Option<&str>) -> R<Json> {
    let perm = authorize_access(db, viewer, target, day, false, today)?;
    let tu = user(db, target)?;
    let mut status = day_cut_status(db, target, day)?;
    status["user"] = json!({"id": tu.id, "username": tu.username, "name": tu.name, "role": tu.role});
    status["can_view"] = json!(perm.can_view);
    status["can_edit"] = json!(perm.can_edit);
    status["permissions"] = json!({"can_view": perm.can_view, "can_edit": perm.can_edit, "closed": perm.closed});
    Ok(status)
}

pub fn list_team_day_status(db: &mut Db, viewer: &User, day: &str, today: Option<&str>) -> R<Vec<Json>> {
    if !viewer.is_manager() {
        return Err(Error::op("Solo coordinadores y administradores pueden consultar el estado del equipo", 403));
    }
    let t = today_or(today);
    auto_close_overdue(db, None, Some(&t))?;
    let mut out = Vec::new();
    for u in load_users(db, true)? {
        let closed = is_day_closed(db, u.id, day)?;
        let closure = if closed { get_day_closure(db, u.id, day)? } else { None };
        let can_inspect = closed || day < t.as_str() || u.id == viewer.id;
        let can_edit = can_inspect
            && if u.id == viewer.id { !closed || viewer.role == "admin" } else { viewer.role == "admin" };
        let (mut total, mut confirmed) = (Json::Null, Json::Null);
        if can_inspect {
            let blocks = serialize_blocks(db, u.id, day)?;
            let live: Vec<&Json> = blocks.iter().filter(|b| b["status"] != "discarded").collect();
            total = json!(sum_secs(live.iter().copied()));
            confirmed = json!(sum_secs(live.iter().copied().filter(|b| b["status"] == "confirmed")));
        }
        out.push(json!({
            "user_id": u.id, "username": u.username, "name": u.name, "role": u.role, "day": day,
            "closed": closed, "closed_at": closure.as_ref().map(|c| c["closed_at"].clone()),
            "auto_closed": closure.as_ref().is_some_and(|c| c["auto"].as_i64() == Some(1)),
            "can_inspect": can_inspect, "can_edit": can_edit,
            "total_seconds": total, "confirmed_seconds": confirmed,
        }));
    }
    Ok(out)
}

// ================================================================ helpers de bloques
fn get_block(db: &mut Db, user_id: i64, block_id: i64, editable: bool, allow_confirmed: bool) -> R<Row> {
    let b = db.one("SELECT * FROM blocks WHERE id = ?", p![block_id])?;
    let b = match b {
        Some(b) if b.i("user_id") == user_id => b,
        _ => return Err(Error::op("Bloque no encontrado", 404)),
    };
    if editable {
        let st = b.s("status");
        let ok = st == "pending" || (allow_confirmed && st == "confirmed");
        if !ok {
            return Err(Error::bad("El bloque ya fue confirmado o descartado"));
        }
    }
    Ok(b)
}

/// Dueño de un bloque (para rutas que reciben solo el id).
pub fn block_owner(db: &mut Db, block_id: i64) -> R<i64> {
    db.one("SELECT user_id FROM blocks WHERE id = ?", p![block_id])?
        .map(|r| r.i("user_id"))
        .ok_or_else(|| Error::op("Bloque no encontrado", 404))
}

fn auto_seconds(db: &mut Db, block_id: i64) -> R<i64> {
    db.scalar_i64("SELECT CAST(COALESCE(SUM(seconds), 0) AS BIGINT) FROM events WHERE block_id = ?", p![block_id])
}

fn check_client(db: &mut Db, client_id: Option<i64>) -> R<()> {
    if let Some(c) = client_id {
        if db.one("SELECT 1 FROM clients WHERE id = ?", p![c])?.is_none() {
            return Err(Error::bad("Cliente inexistente"));
        }
    }
    Ok(())
}

fn check_process(process: &str) -> R<()> {
    if !C::PROCESSES.contains(&process) {
        return Err(Error::bad(format!("Proceso inválido: {process}")));
    }
    Ok(())
}

fn append_note(old: &str, new: Option<&str>) -> String {
    match new {
        Some(n) if !n.is_empty() => {
            if old.is_empty() {
                n.to_string()
            } else {
                format!("{old} | {n}")
            }
        }
        _ => old.to_string(),
    }
}

fn merge_into(db: &mut Db, target_id: i64, sources: &[i64]) -> R<()> {
    let t = db.one("SELECT * FROM blocks WHERE id = ?", p![target_id])?.ok_or_else(|| Error::op("Bloque no encontrado", 404))?;
    let mut adj = t.i("adjustment_seconds");
    let mut notes = t.s("notes");
    let mut extra = json_list(&t.s("extra_tools"));
    let mut origins: HashSet<String> = HashSet::from([t.s("origin")]);
    for sid in sources {
        let Some(s) = db.one("SELECT * FROM blocks WHERE id = ?", p![*sid])? else { continue };
        adj += s.i("adjustment_seconds");
        notes = append_note(&notes, Some(&s.s("notes")));
        for x in json_list(&s.s("extra_tools")) {
            if !extra.contains(&x) {
                extra.push(x);
            }
        }
        origins.insert(s.s("origin"));
        db.exec("UPDATE events SET block_id = ? WHERE block_id = ?", p![target_id, *sid])?;
        db.exec("UPDATE idle_periods SET block_id = ? WHERE block_id = ?", p![target_id, *sid])?;
        db.exec("UPDATE meetings SET block_id = ? WHERE block_id = ?", p![target_id, *sid])?;
        db.exec("DELETE FROM blocks WHERE id = ?", p![*sid])?;
    }
    let has_events = auto_seconds(db, target_id)? > 0;
    let non_auto = origins.iter().any(|o| o != "auto");
    let origin = if !has_events { "manual" } else if adj != 0 || non_auto { "adjusted" } else { "auto" };
    db.exec(
        "UPDATE blocks SET adjustment_seconds = ?, notes = ?, extra_tools = ?, origin = ?, touched = 1,
         group_hint = '', updated_at = ? WHERE id = ?",
        p![adj, notes, serde_json::to_string(&extra)?, origin, now_iso(), target_id],
    )?;
    Ok(())
}

// ================================================================ acciones de la bandeja
pub fn reassign(db: &mut Db, user_id: i64, block_id: i64, client_id: Option<i64>, process: &str, actor: &User, today: Option<&str>) -> R<i64> {
    let b0 = get_block(db, user_id, block_id, false, false)?;
    authorize_write(db, user_id, &b0.s("day"), actor, today)?;
    let b = get_block(db, user_id, block_id, true, actor.is_admin())?;
    check_client(db, client_id)?;
    check_process(process)?;
    let block_events = db.query("SELECT * FROM events WHERE block_id = ?", p![block_id])?;
    db.exec(
        "UPDATE blocks SET client_id = ?, process = ?, group_hint = '', touched = 1, updated_at = ? WHERE id = ?",
        p![client_id, process, now_iso(), block_id],
    )?;
    db.exec("UPDATE events SET client_id = ?, process = ? WHERE block_id = ?", p![client_id, process, block_id])?;
    let samples: Vec<Json> = block_events
        .iter()
        .take(20)
        .map(|e| json!({"file_path": e.s("file_path"), "title": e.s("window_title"), "url": e.s("url"), "tool": e.s("tool")}))
        .collect();
    audit(
        db,
        actor.id,
        "reassign",
        json!({"target_user_id": user_id, "block_id": block_id, "from": [b.oi("client_id"), b.s("process")],
               "to": [client_id, process], "samples": samples}),
    )?;
    let mut result = block_id;
    if let Some(cid) = client_id {
        let twin = db.one(
            "SELECT id FROM blocks WHERE user_id = ? AND day = ? AND status = ? AND id != ?
             AND client_id = ? AND process = ? AND origin != 'manual' AND group_hint = '' ORDER BY id LIMIT 1",
            p![user_id, b.s("day"), b.s("status"), block_id, cid, process],
        )?;
        if let Some(t) = twin {
            merge_into(db, t.i("id"), &[block_id])?;
            result = t.i("id");
        }
        // Etapa 2: aprende firmas específicas (nunca ventanas genéricas)
        let mut seen = HashSet::new();
        let mut learned_any = false;
        for e in &block_events {
            if let Some((h, t, prev)) =
                C::signature_for_event(&e.s("process_name"), &e.s("window_title"), &e.s("file_path"), &e.s("url"))
            {
                if seen.insert(h.clone()) {
                    upsert_learned_rule(db, &h, &t, &prev, cid, process, Some(actor.id))?;
                    learned_any = true;
                }
            }
        }
        if learned_any {
            reclassify_pending(db)?;
        }
    }
    refresh_closure_if_closed(db, user_id, &b.s("day"), actor.id)?;
    Ok(result)
}

#[allow(clippy::too_many_arguments)]
pub fn set_total(db: &mut Db, user_id: i64, block_id: i64, total: i64, notes: Option<&str>, phone: bool, actor: &User, today: Option<&str>) -> R<()> {
    let b0 = get_block(db, user_id, block_id, false, false)?;
    authorize_write(db, user_id, &b0.s("day"), actor, today)?;
    let b = get_block(db, user_id, block_id, true, actor.is_admin())?;
    if total < 0 {
        return Err(Error::bad("El tiempo no puede ser negativo"));
    }
    let auto = auto_seconds(db, block_id)?;
    let adj = total - auto;
    let origin = if b.s("origin") == "manual" { "manual" } else if adj != 0 { "adjusted" } else { "auto" };
    let mut extra = json_list(&b.s("extra_tools"));
    if phone && !extra.iter().any(|x| x == "Teléfono") {
        extra.push("Teléfono".into());
    }
    db.exec(
        "UPDATE blocks SET adjustment_seconds = ?, origin = ?, notes = ?, extra_tools = ?, touched = 1, updated_at = ? WHERE id = ?",
        p![adj, origin, append_note(&b.s("notes"), notes), serde_json::to_string(&extra)?, now_iso(), block_id],
    )?;
    audit(db, actor.id, "set_total", json!({"target_user_id": user_id, "block_id": block_id, "total": total, "auto": auto, "notes": notes}))?;
    refresh_closure_if_closed(db, user_id, &b.s("day"), actor.id)
}

pub fn merge(db: &mut Db, user_id: i64, block_ids: &[i64], actor: &User, today: Option<&str>) -> R<i64> {
    let mut ids: Vec<i64> = Vec::new();
    for i in block_ids {
        if !ids.contains(i) {
            ids.push(*i);
        }
    }
    if ids.len() < 2 {
        return Err(Error::bad("Selecciona al menos dos bloques para fusionar"));
    }
    let mut days = HashSet::new();
    for i in &ids {
        days.insert(get_block(db, user_id, *i, false, false)?.s("day"));
    }
    if days.len() > 1 {
        return Err(Error::bad("Sólo se pueden fusionar bloques del mismo día"));
    }
    let day = days.into_iter().next().unwrap_or_default();
    authorize_write(db, user_id, &day, actor, today)?;
    let mut blocks = Vec::new();
    for i in &ids {
        blocks.push(get_block(db, user_id, *i, true, actor.is_admin())?);
    }
    let target = blocks.iter().find(|b| b.oi("client_id").is_some()).unwrap_or(&blocks[0]).i("id");
    let sources: Vec<i64> = blocks.iter().map(|b| b.i("id")).filter(|i| *i != target).collect();
    merge_into(db, target, &sources)?;
    audit(db, actor.id, "merge", json!({"target_user_id": user_id, "target": target, "sources": ids}))?;
    refresh_closure_if_closed(db, user_id, &day, actor.id)?;
    Ok(target)
}

#[allow(clippy::too_many_arguments)]
pub fn split(db: &mut Db, user_id: i64, block_id: i64, seconds: i64, client_id: Option<i64>, process: &str, notes: Option<&str>, actor: &User, today: Option<&str>) -> R<i64> {
    let b0 = get_block(db, user_id, block_id, false, false)?;
    authorize_write(db, user_id, &b0.s("day"), actor, today)?;
    let b = get_block(db, user_id, block_id, true, actor.is_admin())?;
    check_client(db, client_id)?;
    check_process(process)?;
    let total = auto_seconds(db, block_id)? + b.i("adjustment_seconds");
    if seconds <= 0 || seconds >= total {
        return Err(Error::bad("La fracción debe ser mayor a 0 y menor al tiempo total del bloque"));
    }
    let origin = if b.s("origin") == "manual" { "manual" } else { "adjusted" };
    let ts = now_iso();
    db.exec(
        "UPDATE blocks SET adjustment_seconds = adjustment_seconds - ?, origin = ?, touched = 1, notes = ?, updated_at = ? WHERE id = ?",
        p![seconds, origin, append_note(&b.s("notes"), Some(&format!("Dividido: {} min a otro registro", seconds / 60))), &ts, block_id],
    )?;
    let new_status = if b.s("status") == "confirmed" && client_id.is_some() { "confirmed" } else { "pending" };
    let confirmed_at = (new_status == "confirmed").then(|| ts.clone());
    let new_id = db.insert_id(
        "INSERT INTO blocks(user_id, day, client_id, process, status, origin, touched, adjustment_seconds, notes,
                            extra_tools, created_at, updated_at, confirmed_at)
         VALUES (?, ?, ?, ?, ?, 'manual', 1, ?, ?, ?, ?, ?, ?)",
        p![
            user_id, b.s("day"), client_id, process, new_status, seconds,
            append_note(&format!("Dividido del bloque #{block_id}"), notes), b.s("extra_tools"), &ts, &ts, confirmed_at
        ],
    )?;
    audit(db, actor.id, "split", json!({"target_user_id": user_id, "block_id": block_id, "new": new_id, "seconds": seconds}))?;
    refresh_closure_if_closed(db, user_id, &b.s("day"), actor.id)?;
    Ok(new_id)
}

pub fn discard(db: &mut Db, user_id: i64, block_ids: &[i64], actor: &User, today: Option<&str>) -> R<()> {
    if block_ids.is_empty() {
        return Ok(());
    }
    let mut days = Vec::new();
    for i in block_ids {
        let b0 = get_block(db, user_id, *i, false, false)?;
        authorize_write(db, user_id, &b0.s("day"), actor, today)?;
        get_block(db, user_id, *i, true, actor.is_admin())?;
        db.exec("UPDATE blocks SET status = 'discarded', touched = 1, updated_at = ? WHERE id = ?", p![now_iso(), *i])?;
        if !days.contains(&b0.s("day")) {
            days.push(b0.s("day"));
        }
    }
    audit(db, actor.id, "discard", json!({"target_user_id": user_id, "blocks": block_ids}))?;
    for d in days {
        refresh_closure_if_closed(db, user_id, &d, actor.id)?;
    }
    Ok(())
}

pub fn confirm(db: &mut Db, user_id: i64, block_ids: &[i64], actor: &User, today: Option<&str>) -> R<Json> {
    let (mut done, mut skipped) = (Vec::new(), Vec::new());
    let mut days = Vec::new();
    let ts = now_iso();
    for i in block_ids {
        let b = get_block(db, user_id, *i, false, false)?;
        authorize_access(db, actor, user_id, &b.s("day"), true, today)?;
        if b.s("status") != "pending" {
            continue;
        }
        if b.oi("client_id").is_none() {
            skipped.push(*i);
            continue;
        }
        db.exec(
            "UPDATE blocks SET status = 'confirmed', touched = 1, confirmed_at = ?, updated_at = ? WHERE id = ?",
            p![&ts, &ts, *i],
        )?;
        done.push(*i);
        if !days.contains(&b.s("day")) {
            days.push(b.s("day"));
        }
    }
    audit(db, actor.id, "confirm", json!({"target_user_id": user_id, "blocks": done}))?;
    for d in days {
        refresh_closure_if_closed(db, user_id, &d, actor.id)?;
    }
    Ok(json!({"confirmed": done, "skipped_unclassified": skipped}))
}

pub fn confirm_day(db: &mut Db, user_id: i64, day: &str, actor: &User, today: Option<&str>) -> R<Json> {
    authorize_write(db, user_id, day, actor, today)?;
    let ids: Vec<i64> = db
        .query("SELECT id FROM blocks WHERE user_id = ? AND day = ? AND status = 'pending'", p![user_id, day])?
        .iter()
        .map(|r| r.i("id"))
        .collect();
    confirm(db, user_id, &ids, actor, today)
}

#[allow(clippy::too_many_arguments)]
pub fn add_manual(db: &mut Db, user_id: i64, day: &str, client_id: Option<i64>, process: &str, seconds: i64, notes: &str, tool: &str, actor: &User, today: Option<&str>) -> R<i64> {
    authorize_write(db, user_id, day, actor, today)?;
    check_client(db, client_id)?;
    check_process(process)?;
    if seconds <= 0 {
        return Err(Error::bad("La duración debe ser mayor a cero"));
    }
    let ts = now_iso();
    let closed = is_day_closed(db, user_id, day)?;
    let status = if closed && client_id.is_some() { "confirmed" } else { "pending" };
    let confirmed_at = (status == "confirmed").then(|| ts.clone());
    let bid = db.insert_id(
        "INSERT INTO blocks(user_id, day, client_id, process, status, origin, touched, adjustment_seconds, notes,
                            extra_tools, created_at, updated_at, confirmed_at)
         VALUES (?, ?, ?, ?, ?, 'manual', 1, ?, ?, ?, ?, ?, ?)",
        p![user_id, day, client_id, process, status, seconds, notes, serde_json::to_string(&[tool])?, &ts, &ts, confirmed_at],
    )?;
    audit(db, actor.id, "manual", json!({"target_user_id": user_id, "block_id": bid, "seconds": seconds}))?;
    refresh_closure_if_closed(db, user_id, day, actor.id)?;
    Ok(bid)
}

/// PATCH de un bloque desde la bandeja (reasignar y/o ajustar tiempo).
#[derive(Debug, Default, Deserialize)]
pub struct BlockPatch {
    #[serde(default, deserialize_with = "double_option")]
    pub client_id: Option<Option<i64>>,
    pub process: Option<String>,
    pub total_seconds: Option<i64>,
    pub notes: Option<String>,
    #[serde(default)]
    pub phone: bool,
    #[serde(default)]
    pub reassign: bool,
}

fn double_option<'de, D: serde::Deserializer<'de>>(d: D) -> Result<Option<Option<i64>>, D::Error> {
    Ok(Some(Option::<i64>::deserialize(d)?))
}

pub fn patch_block(db: &mut Db, block_id: i64, p_: &BlockPatch, actor: &User) -> R<i64> {
    let b = db.one("SELECT * FROM blocks WHERE id = ?", p![block_id])?.ok_or_else(|| Error::op("Bloque no encontrado", 404))?;
    let target = b.i("user_id");
    let mut bid = block_id;
    let explicit_client = p_.client_id.is_some_and(|c| c.is_some());
    if p_.reassign || explicit_client || p_.process.is_some() {
        let cid = if p_.reassign || explicit_client { p_.client_id.flatten() } else { b.oi("client_id") };
        let process = p_.process.clone().unwrap_or_else(|| b.s("process"));
        bid = reassign(db, target, block_id, cid, &process, actor, None)?;
    }
    if let Some(t) = p_.total_seconds {
        if t < 0 {
            return Err(Error::op("El tiempo no puede ser negativo", 422));
        }
        set_total(db, target, bid, t, p_.notes.as_deref(), p_.phone, actor, None)?;
    }
    Ok(bid)
}

// ================================================================ inactividad y tiempos muertos
#[allow(clippy::too_many_arguments)]
pub fn resolve_idle(db: &mut Db, user_id: i64, idle_id: i64, action: &str, client_id: Option<i64>, process: Option<&str>, notes: Option<&str>, actor: &User, today: Option<&str>) -> R<Json> {
    let idle = db
        .one("SELECT * FROM idle_periods WHERE id = ? AND user_id = ?", p![idle_id, user_id])?
        .ok_or_else(|| Error::op("Periodo de inactividad no encontrado", 404))?;
    authorize_write(db, user_id, &idle.s("day"), actor, today)?;
    if idle.s("status") != "pending" {
        return Err(Error::bad("Este periodo ya fue resuelto"));
    }
    let secs = idle.i("seconds");
    match action {
        "discard" => {
            db.exec("UPDATE idle_periods SET status = 'discarded' WHERE id = ?", p![idle_id])?;
            audit(db, actor.id, "resolve_idle", json!({"idle_id": idle_id, "action": "discard"}))?;
            Ok(json!({"status": "discarded"}))
        }
        "keep" => {
            let prev = db.one(
                "SELECT e.block_id FROM events e JOIN blocks b ON b.id = e.block_id
                 WHERE e.user_id = ? AND e.end_ts <= ? ORDER BY e.end_ts DESC LIMIT 1",
                p![user_id, idle.s("start_ts")],
            )?;
            let b = match prev {
                Some(p_) => db.one("SELECT * FROM blocks WHERE id = ?", p![p_.i("block_id")])?,
                None => None,
            };
            let bid = match b {
                Some(b) if b.s("status") == "pending" => {
                    db.exec(
                        "UPDATE blocks SET adjustment_seconds = adjustment_seconds + ?,
                         origin = CASE origin WHEN 'manual' THEN 'manual' ELSE 'adjusted' END,
                         touched = 1, notes = ?, updated_at = ? WHERE id = ?",
                        p![secs, append_note(&b.s("notes"), Some(&format!("+{} min de trabajo fuera de pantalla", secs / 60))), now_iso(), b.i("id")],
                    )?;
                    b.i("id")
                }
                Some(b) => add_manual(
                    db,
                    user_id,
                    &idle.s("day"),
                    b.oi("client_id"),
                    &b.s("process"),
                    secs,
                    "Trabajo fuera de pantalla (inactividad mantenida)",
                    "Manual",
                    actor,
                    today,
                )?,
                None => return Err(Error::bad("No hay una actividad previa a la cual sumar este tiempo")),
            };
            db.exec("UPDATE idle_periods SET status = 'kept', block_id = ? WHERE id = ?", p![bid, idle_id])?;
            audit(db, actor.id, "resolve_idle", json!({"idle_id": idle_id, "action": "keep", "block_id": bid}))?;
            refresh_closure_if_closed(db, user_id, &idle.s("day"), actor.id)?;
            Ok(json!({"status": "kept", "block_id": bid}))
        }
        "reassign" => {
            let bid = add_manual(
                db,
                user_id,
                &idle.s("day"),
                client_id,
                process.unwrap_or(C::LLAMADAS),
                secs,
                notes.filter(|n| !n.is_empty()).unwrap_or("Llamada / reunión registrada desde inactividad"),
                "Teléfono",
                actor,
                today,
            )?;
            db.exec("UPDATE idle_periods SET status = 'reassigned', block_id = ? WHERE id = ?", p![bid, idle_id])?;
            audit(db, actor.id, "resolve_idle", json!({"idle_id": idle_id, "action": "reassign", "block_id": bid, "client_id": client_id}))?;
            Ok(json!({"status": "reassigned", "block_id": bid}))
        }
        _ => Err(Error::bad("Acción inválida (discard | keep | reassign)")),
    }
}

// ================================================================ reportes
const CONFIRMED_BLOCKS: &str = "SELECT b.*, u.name AS user_name, u.hourly_cost, c.name AS client_name, c.hourly_rate,
        CAST(COALESCE((SELECT SUM(seconds) FROM events e WHERE e.block_id = b.id), 0) AS BIGINT) AS auto
     FROM blocks b JOIN users u ON u.id = b.user_id LEFT JOIN clients c ON c.id = b.client_id
     WHERE b.status = 'confirmed' AND b.day BETWEEN ? AND ?";

fn confirmed_rows(db: &mut Db, from: &str, to: &str, user_id: Option<i64>) -> R<Vec<Row>> {
    match user_id {
        Some(u) => db.query(&format!("{CONFIRMED_BLOCKS} AND b.user_id = ?"), p![from, to, u]),
        None => db.query(CONFIRMED_BLOCKS, p![from, to]),
    }
}

/// Horas y costo confirmados por cliente y proceso.
pub fn report(db: &mut Db, from: &str, to: &str, user_id: Option<i64>) -> R<Vec<Json>> {
    auto_close_overdue(db, None, None)?;
    let mut agg: BTreeMap<(String, String), (i64, f64, bool)> = BTreeMap::new();
    for r in confirmed_rows(db, from, to, user_id)? {
        let secs = (r.i("auto") + r.i("adjustment_seconds")).max(0);
        let name = r.os("client_name");
        let e = agg.entry((name.clone().unwrap_or_default(), r.s("process"))).or_insert((0, 0.0, name.is_none()));
        e.0 += secs;
        e.1 += secs as f64 / 3600.0 * r.f("hourly_cost");
    }
    Ok(agg
        .into_iter()
        .map(|((c, p_), (s, cost, none))| {
            json!({"client": if none { Json::Null } else { json!(c) }, "process": p_, "seconds": s, "cost": (cost * 100.0).round() / 100.0})
        })
        .collect())
}

/// Ingreso (horas × tarifa del cliente), costo (horas × costo del contador) y margen por cliente.
pub fn profitability(db: &mut Db, from: &str, to: &str, user_id: Option<i64>) -> R<Vec<Json>> {
    auto_close_overdue(db, None, None)?;
    let mut agg: Vec<(String, i64, f64, f64)> = Vec::new();
    for r in confirmed_rows(db, from, to, user_id)? {
        let secs = (r.i("auto") + r.i("adjustment_seconds")).max(0);
        let name = r.os("client_name").unwrap_or_else(|| "Sin cliente".into());
        let h = secs as f64 / 3600.0;
        match agg.iter_mut().find(|a| a.0 == name) {
            Some(a) => {
                a.1 += secs;
                a.2 += h * r.f("hourly_rate");
                a.3 += h * r.f("hourly_cost");
            }
            None => agg.push((name, secs, h * r.f("hourly_rate"), h * r.f("hourly_cost"))),
        }
    }
    agg.sort_by(|a, b| b.2.partial_cmp(&a.2).unwrap_or(std::cmp::Ordering::Equal));
    let r2 = |x: f64| (x * 100.0).round() / 100.0;
    Ok(agg
        .into_iter()
        .map(|(client, secs, rev, cost)| {
            let margin = rev - cost;
            json!({
                "client": client, "seconds": secs, "hours": r2(secs as f64 / 3600.0),
                "revenue": r2(rev), "cost": r2(cost), "margin": r2(margin),
                "margin_pct": if rev > 0.0 { json!((margin / rev * 1000.0).round() / 10.0) } else { Json::Null },
            })
        })
        .collect())
}

// ================================================================ login
// ---------------------------------------------------------------- protección del login (A07)
/// Intentos fallidos por correo: 5 en 15 minutos bloquean ese correo 15 minutos.
const MAX_FAILS: u32 = 5;
const FAIL_WINDOW: std::time::Duration = std::time::Duration::from_secs(15 * 60);
const LOCK_FOR: std::time::Duration = std::time::Duration::from_secs(15 * 60);
/// Una sesión dura 30 días; después hay que volver a entrar.
pub const SESSION_DAYS: i64 = 30;

struct Attempts {
    fails: u32,
    first: std::time::Instant,
    locked_until: Option<std::time::Instant>,
}

static LOGIN_ATTEMPTS: std::sync::LazyLock<std::sync::Mutex<HashMap<String, Attempts>>> =
    std::sync::LazyLock::new(|| std::sync::Mutex::new(HashMap::new()));

/// Hash de relleno: si el correo no existe se calcula igual, para que el tiempo de respuesta
/// no delate qué correos están registrados.
static DUMMY_HASH: std::sync::LazyLock<String> = std::sync::LazyLock::new(|| store::hash_password("relleno-para-tiempo-constante"));

fn login_locked(key: &str) -> bool {
    let mut map = LOGIN_ATTEMPTS.lock().unwrap();
    match map.get(key).and_then(|a| a.locked_until) {
        Some(t) if t > std::time::Instant::now() => true,
        Some(_) => {
            map.remove(key);
            false
        }
        None => false,
    }
}

fn login_failed(key: &str) -> bool {
    let now = std::time::Instant::now();
    let mut map = LOGIN_ATTEMPTS.lock().unwrap();
    let a = map.entry(key.to_string()).or_insert(Attempts { fails: 0, first: now, locked_until: None });
    if now.duration_since(a.first) > FAIL_WINDOW {
        *a = Attempts { fails: 0, first: now, locked_until: None };
    }
    a.fails += 1;
    if a.fails >= MAX_FAILS {
        a.locked_until = Some(now + LOCK_FOR);
        return true;
    }
    false
}

pub fn login(db: &mut Db, email: &str, password: &str) -> R<Json> {
    let key = email.trim().to_lowercase();
    let locked = || {
        Error::op(
            "Demasiados intentos fallidos. Espera 15 minutos o pide a un administrador que restablezca tu contraseña",
            429,
        )
    };
    if login_locked(&key) {
        return Err(locked());
    }
    let row = db.one("SELECT * FROM users WHERE lower(email) = lower(?) AND active = 1", p![email.trim()])?;
    let user = row.map(|r| User::from_row(&r));
    // siempre se verifica una contraseña (la real o la de relleno): mismo tiempo exista o no
    let ok = match &user {
        Some(u) => store::check_password(password, u.password_hash.as_deref()),
        None => {
            let _ = store::check_password(password, Some(DUMMY_HASH.as_str()));
            false
        }
    };
    let Some(u) = user.filter(|_| ok) else {
        if login_failed(&key) {
            return Err(locked());
        }
        return Err(Error::op("Correo o contraseña incorrectos", 401));
    };
    LOGIN_ATTEMPTS.lock().unwrap().remove(&key);
    let token = new_token();
    db.exec("INSERT INTO sessions(token, user_id, created_at) VALUES (?, ?, ?)", p![&token, u.id, now_iso()])?;
    audit(db, u.id, "login", json!({}))?;
    Ok(json!({"token": token, "user": {"id": u.id, "name": u.name, "role": u.role, "email": u.email}}))
}

pub fn new_token() -> String {
    use base64::Engine;
    let bytes: [u8; 32] = rand::random();
    base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(bytes)
}

pub fn logout(db: &mut Db, token: &str) -> R<()> {
    db.exec("DELETE FROM sessions WHERE token = ?", p![token])?;
    Ok(())
}

/// Usuario de una sesión de login (correo + contraseña). No existen tokens fijos.
pub fn user_for_token(db: &mut Db, token: &str) -> R<Option<User>> {
    if token.is_empty() {
        return Ok(None);
    }
    let Some(r) = db.one(
        "SELECT u.*, s.created_at AS session_created FROM sessions s JOIN users u ON u.id = s.user_id
         WHERE s.token = ? AND u.active = 1",
        p![token],
    )?
    else {
        return Ok(None);
    };
    // sesiones con caducidad (A07)
    let created = parse_ts(&r.s("session_created"));
    if now_local().signed_duration_since(created).num_days() >= SESSION_DAYS {
        db.exec("DELETE FROM sessions WHERE token = ?", p![token])?;
        return Ok(None);
    }
    Ok(Some(User::from_row(&r)))
}

pub fn set_password(db: &mut Db, user_id: i64, new_password: &str) -> R<()> {
    if new_password.chars().count() < 8 {
        return Err(Error::op("La contraseña debe tener al menos 8 caracteres", 422));
    }
    db.exec("UPDATE users SET password_hash = ? WHERE id = ?", p![store::hash_password(new_password), user_id])?;
    db.exec("DELETE FROM sessions WHERE user_id = ?", p![user_id])?;
    Ok(())
}

// ================================================================ equipo: alta, edición y baja
pub const ROLES: [&str; 3] = ["contador", "coordinador", "admin"];

#[derive(Debug, Deserialize, Default)]
pub struct UserIn {
    pub name: String,
    pub email: String,
    pub role: String,
    pub password: String,
    #[serde(default)]
    pub hourly_cost: f64,
}

#[derive(Debug, Deserialize, Default)]
pub struct UserPatch {
    pub name: Option<String>,
    pub email: Option<String>,
    pub role: Option<String>,
    pub hourly_cost: Option<f64>,
    pub active: Option<bool>,
    pub password: Option<String>,
}

fn check_role(role: &str) -> R<()> {
    if ROLES.contains(&role) {
        Ok(())
    } else {
        Err(Error::op("Rol no válido: contador, coordinador o admin", 422))
    }
}

fn check_email(db: &mut Db, email: &str, except: Option<i64>) -> R<String> {
    let e = email.trim().to_lowercase();
    let valid = e.len() >= 5 && !e.contains(' ') && e.split('@').count() == 2 && e.split('@').all(|x| !x.is_empty());
    if !valid {
        return Err(Error::op("Escribe un correo válido, por ejemplo nombre@despacho.mx", 422));
    }
    if let Some(r) = db.one("SELECT id FROM users WHERE lower(email) = ?", p![&e])? {
        if Some(r.i("id")) != except {
            return Err(Error::op("Ese correo ya pertenece a otra persona del equipo", 409));
        }
    }
    Ok(e)
}

fn active_admins(db: &mut Db) -> R<i64> {
    Ok(db
        .one("SELECT COUNT(*) AS n FROM users WHERE role = 'admin' AND active = 1", p![])?
        .map(|r| r.i("n"))
        .unwrap_or(0))
}

fn only_admin(actor: &User) -> R<()> {
    if actor.role != "admin" {
        return Err(Error::op("Solo un administrador puede gestionar al equipo", 403));
    }
    Ok(())
}

/// Da de alta a una persona del equipo (solo admin).
pub fn create_user(db: &mut Db, actor: &User, b: &UserIn) -> R<Json> {
    only_admin(actor)?;
    let name = b.name.trim();
    if name.chars().count() < 2 {
        return Err(Error::op("Escribe el nombre de la persona", 422));
    }
    check_role(&b.role)?;
    let email = check_email(db, &b.email, None)?;
    if b.password.chars().count() < 8 {
        return Err(Error::op("La contraseña debe tener al menos 8 caracteres", 422));
    }
    if b.hourly_cost < 0.0 {
        return Err(Error::op("El costo por hora no puede ser negativo", 422));
    }
    // usuario único a partir del correo
    let base: String = email
        .split('@')
        .next()
        .unwrap_or_default()
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '.' || *c == '_')
        .collect();
    let base = if base.is_empty() { "usuario".to_string() } else { base };
    let mut username = base.clone();
    let mut n = 2;
    while db.one("SELECT id FROM users WHERE username = ?", p![&username])?.is_some() {
        username = format!("{base}{n}");
        n += 1;
    }
    db.exec(
        "INSERT INTO users(username, name, role, token, hourly_cost, active, email, password_hash)
         VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
        p![&username, name, &b.role, new_token(), b.hourly_cost, &email, store::hash_password(&b.password)],
    )?;
    let id = db.one("SELECT id FROM users WHERE username = ?", p![&username])?.map(|r| r.i("id")).unwrap_or(0);
    store::audit(db, actor.id, "create_user", json!({"user_id": id, "role": b.role, "email": email}))?;
    Ok(store::get_user_by_id(db, id)?.map(|u| u.public_json()).unwrap_or_else(|| json!({"id": id})))
}

/// Cambia datos, rol, costo, contraseña o activa/da de baja (solo admin). Siempre queda al
/// menos un administrador activo y nadie se da de baja a sí mismo.
pub fn update_user(db: &mut Db, actor: &User, id: i64, b: &UserPatch) -> R<Json> {
    only_admin(actor)?;
    let target = store::get_user_by_id(db, id)?.ok_or_else(|| Error::op("No existe esa persona", 404))?;
    if let Some(name) = &b.name {
        if name.trim().chars().count() < 2 {
            return Err(Error::op("Escribe el nombre de la persona", 422));
        }
        db.exec("UPDATE users SET name = ? WHERE id = ?", p![name.trim(), id])?;
    }
    if let Some(email) = &b.email {
        let e = check_email(db, email, Some(id))?;
        db.exec("UPDATE users SET email = ? WHERE id = ?", p![&e, id])?;
    }
    if let Some(cost) = b.hourly_cost {
        if cost < 0.0 {
            return Err(Error::op("El costo por hora no puede ser negativo", 422));
        }
        db.exec("UPDATE users SET hourly_cost = ? WHERE id = ?", p![cost, id])?;
    }
    let was_admin = target.role == "admin" && target.active;
    if let Some(role) = &b.role {
        check_role(role)?;
        if was_admin && role != "admin" && active_admins(db)? <= 1 {
            return Err(Error::op("Debe quedar al menos un administrador activo", 409));
        }
        db.exec("UPDATE users SET role = ? WHERE id = ?", p![role, id])?;
    }
    if let Some(active) = b.active {
        if !active {
            if id == actor.id {
                return Err(Error::op("No puedes darte de baja a ti mismo", 409));
            }
            let still_admin = db.one("SELECT role FROM users WHERE id = ?", p![id])?.map(|r| r.s("role")) == Some("admin".into());
            if still_admin && was_admin && active_admins(db)? <= 1 {
                return Err(Error::op("Debe quedar al menos un administrador activo", 409));
            }
            db.exec("DELETE FROM sessions WHERE user_id = ?", p![id])?;
        }
        db.exec("UPDATE users SET active = ? WHERE id = ?", p![if active { 1i64 } else { 0i64 }, id])?;
    }
    if let Some(pw) = &b.password {
        set_password(db, id, pw)?;
    }
    store::audit(
        db,
        actor.id,
        "update_user",
        json!({"user_id": id, "role": b.role, "active": b.active, "password": b.password.is_some()}),
    )?;
    Ok(store::get_user_by_id(db, id)?.map(|u| u.public_json()).unwrap_or_else(|| json!({"id": id})))
}

// ================================================================ reuniones (temporizador)
pub fn running_meeting(db: &mut Db, user_id: i64) -> R<Option<Json>> {
    Ok(db
        .one("SELECT * FROM meetings WHERE user_id = ? AND end_ts IS NULL ORDER BY id DESC LIMIT 1", p![user_id])?
        .map(|r| r.to_json()))
}

pub fn start_meeting(db: &mut Db, user_id: i64, client_id: Option<i64>, process: &str, notes: &str, now: Option<&str>) -> R<Json> {
    if running_meeting(db, user_id)?.is_some() {
        return Err(Error::op("Ya tienes una reunión en curso; detenla antes de iniciar otra", 409));
    }
    check_client(db, client_id)?;
    check_process(process)?;
    let start = now.map(str::to_string).unwrap_or_else(|| iso(&now_local()));
    let mid = db.insert_id(
        "INSERT INTO meetings(user_id, client_id, process, notes, start_ts) VALUES (?, ?, ?, ?, ?)",
        p![user_id, client_id, process, notes, start],
    )?;
    audit(db, user_id, "meeting_start", json!({"meeting_id": mid}))?;
    Ok(running_meeting(db, user_id)?.unwrap_or(Json::Null))
}

/// Detiene la reunión en curso y la registra como bloque manual del día en que empezó.
/// `client_id`: `None` conserva el cliente elegido al iniciar; `Some(x)` lo reemplaza.
pub fn stop_meeting(db: &mut Db, user: &User, client_id: Option<Option<i64>>, notes: Option<&str>, now: Option<&str>) -> R<Json> {
    let m = running_meeting(db, user.id)?.ok_or_else(|| Error::op("No hay ninguna reunión en curso", 404))?;
    let start = parse_ts(m["start_ts"].as_str().unwrap_or(""));
    let end = now.map(parse_ts).unwrap_or_else(now_local);
    let seconds = ((end - start).num_seconds()).max(60);
    let cid = client_id.unwrap_or_else(|| m["client_id"].as_i64());
    check_client(db, cid)?;
    let note_txt = notes.map(str::to_string).unwrap_or_else(|| m["notes"].as_str().unwrap_or("").to_string());
    let end_local = end.with_timezone(start.offset());
    let label = format!("Reunión {}–{}", start.format("%H:%M"), end_local.format("%H:%M"));
    let full = format!("{label}. {note_txt}").trim().trim_end_matches('.').to_string();
    let bid = add_manual(
        db,
        user.id,
        &start.format("%Y-%m-%d").to_string(),
        cid,
        m["process"].as_str().unwrap_or(C::LLAMADAS),
        seconds,
        &full,
        "Reunión",
        user,
        None,
    )?;
    db.exec(
        "UPDATE meetings SET end_ts = ?, client_id = ?, notes = ?, block_id = ? WHERE id = ?",
        p![iso(&end), cid, note_txt, bid, m["id"].as_i64()],
    )?;
    Ok(json!({"meeting_id": m["id"], "block_id": bid, "seconds": seconds}))
}

// ================================================================ páginas y apps por cliente
const SITE_LABELS: &[(&str, &str)] = &[
    ("sat.gob.mx", "Portal SAT"),
    ("idse.imss.gob.mx", "IMSS IDSE"),
    ("imss.gob.mx", "IMSS"),
    ("infonavit.org.mx", "INFONAVIT"),
    ("web.whatsapp.com", "WhatsApp Web"),
    ("mail.google.com", "Gmail"),
    ("outlook.office.com", "Outlook Web"),
    ("outlook.live.com", "Outlook Web"),
    ("teams.microsoft.com", "Teams Web"),
];

/// (etiqueta, tipo): tipo "web" si hay URL, si no "app".
pub fn site_label(tool: &str, process_name: &str, url: &str) -> (String, &'static str) {
    let (host, _) = C::url_host_path(url);
    if !host.is_empty() {
        for (dom, label) in SITE_LABELS {
            if host == *dom || host.ends_with(&format!(".{dom}")) {
                return (label.to_string(), "web");
            }
        }
        return (host.trim_start_matches("www.").to_string(), "web");
    }
    let t = if tool.is_empty() { C::tool_for(process_name, "") } else { tool.to_string() };
    (if t.is_empty() { "Otro".into() } else { t }, "app")
}

/// Minutos por página web o aplicación, agrupados por cliente. Los demás usuarios solo
/// se ven en días pasados o cerrados (nunca en tiempo real).
pub fn sites(db: &mut Db, viewer: &User, from: &str, to: &str, user_id: Option<i64>, everyone: bool, today: Option<&str>) -> R<Vec<Json>> {
    let t = today_or(today);
    if (everyone || user_id.is_some_and(|u| u != viewer.id)) && !viewer.is_manager() {
        return Err(Error::op("El contador solo puede consultar su propio rastreo", 403));
    }
    let base = "SELECT e.user_id, e.day, e.seconds, e.tool, e.process_name, e.url, e.window_title,
                       COALESCE(b.client_id, e.client_id) AS cid
                FROM events e LEFT JOIN blocks b ON b.id = e.block_id
                WHERE e.day BETWEEN ? AND ? AND (b.id IS NULL OR b.status != 'discarded')";
    let rows = if everyone {
        db.query(base, p![from, to])?
    } else {
        db.query(&format!("{base} AND e.user_id = ?"), p![from, to, user_id.unwrap_or(viewer.id)])?
    };
    let names = client_names(db)?;
    let mut closed_cache: HashMap<(i64, String), bool> = HashMap::new();
    struct Agg {
        client: String,
        label: String,
        kind: &'static str,
        seconds: i64,
        titles: Vec<(String, i64)>,
    }
    let mut agg: Vec<Agg> = Vec::new();
    for r in rows {
        let (uid, day) = (r.i("user_id"), r.s("day"));
        let closed = match closed_cache.get(&(uid, day.clone())) {
            Some(c) => *c,
            None => {
                let c = is_day_closed(db, uid, &day)?;
                closed_cache.insert((uid, day.clone()), c);
                c
            }
        };
        let visible = uid == viewer.id || (viewer.is_manager() && (closed || day < t));
        if !visible {
            continue;
        }
        let (label, kind) = site_label(&r.s("tool"), &r.s("process_name"), &r.s("url"));
        let client = r.oi("cid").and_then(|c| names.get(&c).cloned()).unwrap_or_else(|| "Sin cliente".into());
        let secs = r.i("seconds");
        let a = match agg.iter_mut().position(|a| a.client == client && a.label == label && a.kind == kind) {
            Some(i) => &mut agg[i],
            None => {
                agg.push(Agg { client: client.clone(), label: label.clone(), kind, seconds: 0, titles: Vec::new() });
                agg.last_mut().unwrap()
            }
        };
        a.seconds += secs;
        let title: String = r.s("window_title").trim().chars().take(120).collect();
        if !title.is_empty() {
            match a.titles.iter_mut().find(|(t, _)| *t == title) {
                Some((_, s)) => *s += secs,
                None => a.titles.push((title, secs)),
            }
        }
    }
    let mut out: Vec<Json> = agg
        .into_iter()
        .map(|mut a| {
            a.titles.sort_by(|x, y| y.1.cmp(&x.1));
            let top: Vec<Json> = a.titles.iter().take(3).map(|(t, s)| json!({"title": t, "seconds": s})).collect();
            json!({"client": a.client, "label": a.label, "kind": a.kind, "seconds": a.seconds, "top": top})
        })
        .collect();
    out.sort_by(|a, b| {
        let ka = (a["client"] == "Sin cliente", a["client"].as_str().unwrap_or("").to_string(), -a["seconds"].as_i64().unwrap_or(0));
        let kb = (b["client"] == "Sin cliente", b["client"].as_str().unwrap_or("").to_string(), -b["seconds"].as_i64().unwrap_or(0));
        ka.cmp(&kb)
    });
    Ok(out)
}

// ================================================================ catálogo y ajustes
#[derive(Debug, Clone, Deserialize)]
pub struct ClientIn {
    pub name: String,
    #[serde(default)]
    pub razon_social: String,
    #[serde(default)]
    pub rfc: String,
    #[serde(default)]
    pub aspel_empresas: Vec<String>,
    #[serde(default)]
    pub paths: Vec<String>,
    #[serde(default)]
    pub keywords: Vec<String>,
    #[serde(default = "yes")]
    pub active: bool,
    pub hourly_rate: Option<f64>,
}

fn yes() -> bool {
    true
}

fn clean(v: &[String]) -> Vec<String> {
    v.iter().map(|x| x.trim().to_string()).filter(|x| !x.is_empty()).collect()
}

pub fn save_client(db: &mut Db, c: &ClientIn, client_id: Option<i64>) -> R<Json> {
    let name = c.name.trim();
    if name.is_empty() {
        return Err(Error::op("El nombre del cliente es obligatorio", 422));
    }
    if c.hourly_rate.is_some_and(|r| r < 0.0) {
        return Err(Error::op("La tarifa no puede ser negativa", 422));
    }
    let vals = p![
        name,
        c.razon_social.trim(),
        c.rfc.trim().to_uppercase(),
        serde_json::to_string(&clean(&c.aspel_empresas))?,
        serde_json::to_string(&clean(&c.paths))?,
        serde_json::to_string(&clean(&c.keywords))?,
        c.active
    ];
    let id = match client_id {
        None => {
            let mut v = vals;
            v.push(c.hourly_rate.unwrap_or(0.0).into());
            db.insert_id(
                "INSERT INTO clients(name, razon_social, rfc, aspel_empresas, paths, keywords, active, hourly_rate)
                 VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                v,
            )?
        }
        Some(id) => {
            if db.one("SELECT 1 FROM clients WHERE id = ?", p![id])?.is_none() {
                return Err(Error::op("Cliente no encontrado", 404));
            }
            let mut v = vals;
            v.push(id.into());
            db.exec(
                "UPDATE clients SET name = ?, razon_social = ?, rfc = ?, aspel_empresas = ?, paths = ?, keywords = ?,
                 active = ? WHERE id = ?",
                v,
            )?;
            if let Some(rate) = c.hourly_rate {
                db.exec("UPDATE clients SET hourly_rate = ? WHERE id = ?", p![rate, id])?;
            }
            id
        }
    };
    let n = reclassify_pending(db)?;
    Ok(json!({"id": id, "reclassified_events": n}))
}

/// Guarda ajustes globales validando rangos.
pub fn save_settings(db: &mut Db, s: &serde_json::Map<String, Json>) -> R<BTreeMap<String, String>> {
    let ranges = [
        ("idle_threshold_minutes", 3, 10),
        ("context_window_minutes", 1, 5),
        ("dead_time_min_minutes", 3, 60),
        ("max_recoverable_idle_minutes", 30, 720),
    ];
    for (k, lo, hi) in ranges {
        let Some(v) = s.get(k) else { continue };
        if v.is_null() {
            continue;
        }
        let n = v
            .as_i64()
            .or_else(|| v.as_str().and_then(|x| x.parse().ok()))
            .ok_or_else(|| Error::op(format!("{k} debe ser un número"), 422))?;
        if n < lo || n > hi {
            return Err(Error::op(format!("{k} debe estar entre {lo} y {hi}"), 422));
        }
        db.exec(
            "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = EXCLUDED.value",
            p![k, n.to_string()],
        )?;
    }
    store::get_settings(db)
}
