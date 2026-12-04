//! Lógica del agente: muestreo de la ventana activa, cortes de evento, inactividad,
//! desconexiones RDP, fin de jornada y sincronización con la base central.
//!
//! Reglas (iguales a la versión Python):
//! * Mismo proceso/título/archivo/URL = mismo evento; se corta cada minuto (para verlo casi en
//!   tiempo real en Mi Track) y a medianoche. La consolidación los vuelve a juntar en bloques.
//! * Inactividad ≥ umbral: el reloj se detiene en el último momento con actividad real.
//! * Microcorte RDP (< 2 min): se reanuda en silencio.
//! * Pausa (desde 2 min en RDP o desde el umbral de inactividad) dentro del mismo día, dure lo
//!   que dure: tiempo muerto y aviso (popup) al regresar.
//! * Cambio de día: el día anterior terminó (se cierra solo a las 23:59 si nadie hizo el corte)
//!   y al día siguiente se pide llenar sus tiempos muertos.

use crate::collector::{Collector, WindowInfo};
use crate::queue::Queue;
use anyhow::Result;
use chrono::{DateTime, Duration, FixedOffset, NaiveDate, TimeZone};
use nt_core::service::AgentEvent;
use nt_core::time::iso;
use serde_json::{json, Value};
use std::collections::HashSet;

pub const MAX_EVENT_SECONDS: i64 = 60;

#[derive(Debug, Clone)]
pub struct AgentConfig {
    pub sample_seconds: f64,
    pub idle_threshold_seconds: f64,
    pub rdp_microcut_seconds: f64,
    /// Procesos privados (gestores de contraseñas, banca): se registran sin título ni ruta.
    pub private_processes: HashSet<String>,
}

impl Default for AgentConfig {
    fn default() -> Self {
        AgentConfig {
            sample_seconds: 2.0,
            idle_threshold_seconds: 5.0 * 60.0,
            rdp_microcut_seconds: 120.0,
            private_processes: ["1password.exe", "keepass.exe", "bitwarden.exe"].iter().map(|s| s.to_string()).collect(),
        }
    }
}

/// Avisos del agente para la interfaz.
#[derive(Debug, Clone, PartialEq)]
pub enum Signal {
    /// El usuario regresó tras un tiempo inactivo: hay que preguntarle qué hizo, en ese
    /// momento y aunque no haya conexión (la respuesta viaja en la cola cifrada).
    IdleNeedsDecision { local_id: String, minutes: i64 },
    /// Hay días anteriores sin Corte de Día.
    DayCutPending(Vec<String>),
}

#[derive(Debug, Clone, Copy, PartialEq)]
enum PauseReason {
    Idle,
    SessionPaused,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum PauseOutcome {
    Microcut,
    Cutoff,
    Recoverable,
}

/// Destino de la sincronización (la base central, directa o por HTTP).
pub trait Sink {
    fn send_events(&self, events: &[AgentEvent]) -> Result<()>;
    /// Registra un periodo de inactividad y devuelve su id en la base central.
    /// Registra un periodo de inactividad de la cola (con la decisión del usuario si ya la tomó:
    /// `action`, `client_id`, `process`, `notes`; o solo la decisión si `resolve_only`).
    fn send_idle(&self, item: &Value) -> Result<()>;
    fn pending_cut_days(&self, today: &str) -> Result<Vec<String>>;
    /// Clientes y procesos para el aviso de inactividad (se guardan para usarlos sin conexión).
    fn catalog(&self) -> Result<Value>;
}

/// Lo que el usuario eligió en el aviso de inactividad (Especificación 5.1).
#[derive(Debug, Clone, serde::Deserialize, serde::Serialize, PartialEq)]
pub struct IdleDecision {
    /// `discard` | `keep` | `reassign`
    pub action: String,
    pub client_id: Option<i64>,
    pub process: Option<String>,
    pub notes: Option<String>,
}

pub type Clock = Box<dyn Fn() -> DateTime<FixedOffset> + Send>;

pub struct Agent {
    pub cfg: AgentConfig,
    collector: Box<dyn Collector>,
    pub queue: Queue,
    clock: Clock,
    current: Option<(WindowInfo, DateTime<FixedOffset>)>,
    idle_since: Option<DateTime<FixedOffset>>,
    idle_reason: Option<PauseReason>,
    last_active_date: NaiveDate,
    signals: Vec<Signal>,
    check_cut_after_sync: bool,
    /// Archivo del "último latido": se reescribe en cada muestreo.
    heartbeat: Option<std::path::PathBuf>,
}

/// Estado mínimo que se guarda en cada muestreo para recuperarse si Windows cierra la
/// sesión o se apaga el equipo sin avisar.
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize, PartialEq)]
pub struct Heartbeat {
    /// Última vez que el agente estuvo vivo.
    pub ts: String,
    /// Ventana que se estaba registrando y desde cuándo (evento aún no guardado).
    pub current: Option<(String, String, String, String, String)>,
    /// Si ya estaba inactivo, desde cuándo.
    pub idle_since: Option<String>,
}

/// Qué pasó al recuperar el último latido.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Recovery {
    /// No había latido (primera vez).
    Nothing,
    /// Se recuperó lo pendiente; el tiempo fuera se resolvió con esta regla.
    Recovered(PauseOutcome),
}

/// `new` es la misma ventana que `cur` con un dato que faltaba: el título y el programa no cambian
/// y solo se completó la URL o la ruta (en una pestaña nueva el título llega antes que la URL).
fn fills_in(cur: &WindowInfo, new: &WindowInfo) -> bool {
    let completes = |a: &str, b: &str| a == b || (a.is_empty() && !b.is_empty());
    cur.process_name == new.process_name
        && cur.window_title == new.window_title
        && completes(&cur.url, &new.url)
        && completes(&cur.file_path, &new.file_path)
}

fn new_id() -> String {
    hex::encode(rand::random::<[u8; 16]>())
}

fn local_midnight_after(d: DateTime<FixedOffset>) -> DateTime<FixedOffset> {
    let next = d.date_naive().succ_opt().unwrap_or(d.date_naive());
    d.offset().from_local_datetime(&next.and_hms_opt(0, 0, 0).unwrap()).single().unwrap_or(d)
}

impl Agent {
    pub fn new(cfg: AgentConfig, collector: Box<dyn Collector>, queue: Queue, clock: Clock) -> Agent {
        let today = clock().date_naive();
        Agent {
            cfg,
            collector,
            queue,
            clock,
            current: None,
            idle_since: None,
            idle_reason: None,
            last_active_date: today,
            signals: Vec::new(),
            check_cut_after_sync: true,
            heartbeat: None,
        }
    }

    /// Activa el "último latido" en `path` y recupera lo que quedó del arranque anterior.
    pub fn with_heartbeat(&mut self, path: std::path::PathBuf) -> Result<Recovery> {
        let previous = std::fs::read_to_string(&path).ok().and_then(|s| serde_json::from_str::<Heartbeat>(&s).ok());
        self.heartbeat = Some(path);
        let Some(hb) = previous else { return Ok(Recovery::Nothing) };
        let last = nt_core::time::parse_ts(&hb.ts);
        // 1. el evento que se estaba registrando cuando se cerró la sesión no se pierde
        if let Some((process_name, window_title, file_path, url, start)) = hb.current {
            let info = WindowInfo { process_name, window_title, file_path, url };
            let start = nt_core::time::parse_ts(&start);
            self.current = Some((info, start));
            self.close(last)?;
        }
        // 2. el tiempo que estuvo apagado se trata como una pausa de sesión
        let away_from = hb.idle_since.as_deref().map(nt_core::time::parse_ts).unwrap_or(last);
        let now = self.now();
        let outcome = if now <= away_from {
            PauseOutcome::Microcut
        } else {
            self.handle_pause_return(away_from, now, PauseReason::SessionPaused)?
        };
        tracing::info!("recuperado tras cierre de sesión/apagado ({away_from} -> {now}): {outcome:?}");
        self.write_heartbeat();
        Ok(Recovery::Recovered(outcome))
    }

    fn write_heartbeat(&self) {
        let Some(path) = &self.heartbeat else { return };
        let hb = Heartbeat {
            ts: iso(&self.now()),
            current: self.current.as_ref().map(|(w, s)| {
                (w.process_name.clone(), w.window_title.clone(), w.file_path.clone(), w.url.clone(), iso(s))
            }),
            idle_since: self.idle_since.map(|d| iso(&d)),
        };
        if let Ok(text) = serde_json::to_string(&hb) {
            // escritura atómica: primero a un temporal y luego se renombra
            let tmp = path.with_extension("tmp");
            if std::fs::write(&tmp, text).is_ok() {
                let _ = std::fs::rename(&tmp, path);
            }
        }
    }

    pub fn now(&self) -> DateTime<FixedOffset> {
        (self.clock)()
    }

    pub fn is_idle(&self) -> bool {
        self.idle_since.is_some()
    }

    /// Ventana que se está registrando ahora (para el panel).
    pub fn current_window(&self) -> Option<&WindowInfo> {
        self.current.as_ref().map(|(w, _)| w)
    }

    pub fn take_signals(&mut self) -> Vec<Signal> {
        std::mem::take(&mut self.signals)
    }

    // ------------------------------------------------------------ eventos
    fn emit(&mut self, info: &WindowInfo, start: DateTime<FixedOffset>, end: DateTime<FixedOffset>) -> Result<()> {
        if (end - start).num_milliseconds() < 1000 {
            return Ok(());
        }
        let private = self.cfg.private_processes.contains(&info.process_name.to_lowercase());
        let blank = |s: &str| if private { String::new() } else { s.to_string() };
        self.queue.put(
            "event",
            &json!({
                "id": new_id(),
                "start": iso(&start),
                "end": iso(&end),
                "process_name": info.process_name,
                "window_title": blank(&info.window_title),
                "file_path": blank(&info.file_path),
                "url": blank(&info.url),
            }),
        )
    }

    /// Cierra el evento en curso en `end`, partiéndolo a medianoche si hace falta.
    fn close(&mut self, end: DateTime<FixedOffset>) -> Result<()> {
        let Some((info, mut start)) = self.current.take() else { return Ok(()) };
        while start.date_naive() < end.date_naive() {
            let midnight = local_midnight_after(start);
            self.emit(&info, start, midnight)?;
            start = midnight;
        }
        self.emit(&info, start, end)
    }

    /// Cierra el evento en curso (al apagar el equipo o cambiar de usuario en la app).
    /// No existe una pausa: el registro no se puede detener desde la app.
    pub fn flush(&mut self) -> Result<()> {
        let t = self.now();
        if let Some(since) = self.idle_since.take() {
            self.on_idle_return(since, t)?;
        }
        self.close(t)?;
        self.write_heartbeat();
        Ok(())
    }

    pub fn tick(&mut self) -> Result<()> {
        let r = self.tick_inner();
        self.write_heartbeat();
        r
    }

    fn tick_inner(&mut self) -> Result<()> {
        let t = self.now();
        let paused = self.collector.session_paused();
        let idle = self.collector.idle_seconds();
        let idle_d = Duration::milliseconds((idle * 1000.0) as i64);

        match self.idle_since {
            None => {
                if paused {
                    let since = if idle >= self.cfg.idle_threshold_seconds { t - idle_d } else { t };
                    self.idle_since = Some(since);
                    self.idle_reason = Some(PauseReason::SessionPaused);
                    let cut = self.current.as_ref().map_or(since, |(_, s)| since.max(*s));
                    self.close(cut)?;
                    tracing::info!("sesión pausada/bloqueada desde {since}");
                    return Ok(());
                }
                if idle >= self.cfg.idle_threshold_seconds {
                    // el reloj se detiene en el último momento con actividad real
                    let since = t - idle_d;
                    self.idle_since = Some(since);
                    self.idle_reason = Some(PauseReason::Idle);
                    let cut = self.current.as_ref().map_or(since, |(_, s)| since.max(*s));
                    self.close(cut)?;
                    tracing::info!("inactividad detectada desde {since}");
                    return Ok(());
                }
            }
            Some(start) => {
                if paused || idle >= self.cfg.idle_threshold_seconds {
                    return Ok(());
                }
                let reason = self.idle_reason.take().unwrap_or(PauseReason::Idle);
                let end = if reason == PauseReason::SessionPaused { t } else { start.max(t - idle_d) };
                self.idle_since = None;
                self.handle_pause_return(start, end, reason)?;
            }
        }

        if t.date_naive() != self.last_active_date {
            if self.current.as_ref().is_some_and(|(_, s)| s.date_naive() != t.date_naive()) {
                self.close(t)?;
            }
            self.last_active_date = t.date_naive();
            self.check_cut_after_sync = true;
        }

        let Some(info) = self.collector.foreground() else {
            return self.close(t);
        };
        // buscador, menú Inicio, el propio Next Time…: el rato se suma a lo que se estaba haciendo
        if nt_core::classifier::is_system_process(&info.process_name) {
            if self.current.is_some() {
                return Ok(());
            }
            return self.close(t);
        }
        match &self.current {
            None => self.current = Some((info, t)),
            Some((cur, start)) => {
                if cur.key() != info.key() && fills_in(cur, &info) {
                    // misma pestaña o libro: solo llegó la URL o la ruta que aún se estaba leyendo
                    let start = *start;
                    self.current = Some((info, start));
                } else if cur.key() != info.key() {
                    // otra ventana, otra pestaña (cambia el título) u otro libro: bloque nuevo
                    self.close(t)?;
                    self.current = Some((info, t));
                } else if (t - *start).num_seconds() >= MAX_EVENT_SECONDS || t.date_naive() != start.date_naive() {
                    self.close(t)?;
                    self.current = Some((info, t));
                }
            }
        }
        Ok(())
    }

    fn handle_pause_return(&mut self, start: DateTime<FixedOffset>, end: DateTime<FixedOffset>, reason: PauseReason) -> Result<PauseOutcome> {
        let delta = ((end - start).num_milliseconds() as f64 / 1000.0).max(0.0);
        if reason == PauseReason::SessionPaused && delta < self.cfg.rdp_microcut_seconds {
            tracing::info!("microcorte RDP de {delta:.0}s ignorado");
            return Ok(PauseOutcome::Microcut);
        }
        if start.date_naive() != end.date_naive() {
            tracing::info!("cambio de día ({start} -> {end}): fin de jornada");
            self.last_active_date = end.date_naive();
            self.check_cut_after_sync = true;
            return Ok(PauseOutcome::Cutoff);
        }
        self.on_idle_return(start, end)?;
        Ok(PauseOutcome::Recoverable)
    }

    fn on_idle_return(&mut self, start: DateTime<FixedOffset>, end: DateTime<FixedOffset>) -> Result<()> {
        let id = new_id();
        self.queue.put("idle", &json!({"id": id, "start": iso(&start), "end": iso(&end)}))?;
        let minutes = (((end - start).num_seconds() as f64) / 60.0).round().max(1.0) as i64;
        // se pregunta de inmediato, con o sin conexión
        self.signals.push(Signal::IdleNeedsDecision { local_id: id, minutes });
        Ok(())
    }

    /// Guarda la respuesta del usuario al aviso. Si el periodo aún no se sube, viaja junto con él;
    /// si ya se subió, se manda después como "solo resolver" (idempotente).
    pub fn decide_idle(&mut self, local_id: &str, d: &IdleDecision) -> Result<()> {
        let decision = serde_json::to_value(d)?;
        match self.queue.get(local_id)? {
            Some(mut item) => {
                if let (Value::Object(m), Value::Object(dm)) = (&mut item, decision) {
                    m.extend(dm);
                }
                self.queue.put("idle", &item)
            }
            None => {
                let mut item = json!({"id": local_id, "resolve_only": true});
                if let (Value::Object(m), Value::Object(dm)) = (&mut item, decision) {
                    m.extend(dm);
                }
                // otro id en la cola para no pisar nada; la llave real va en agent_idle_id
                let qid = format!("{local_id}-r");
                item["id"] = json!(qid);
                item["agent_idle_id"] = json!(local_id);
                self.queue.put("idle", &item)
            }
        }
    }

    /// ¿Conviene sincronizar ya (por ejemplo, revisar cortes pendientes)?
    pub fn wants_sync(&self) -> bool {
        self.check_cut_after_sync
    }

    /// Envía la cola a la base central. Si no hay conexión, todo se queda en la cola cifrada.
    pub fn sync(&mut self, sink: &dyn Sink) -> Result<usize> {
        let mut sent = 0;
        loop {
            let batch = self.queue.peek("event", 500)?;
            if batch.is_empty() {
                break;
            }
            let evs: Vec<AgentEvent> = batch.iter().filter_map(|v| serde_json::from_value(v.clone()).ok()).collect();
            sink.send_events(&evs)?;
            let ids: Vec<String> = batch.iter().filter_map(|v| v["id"].as_str().map(String::from)).collect();
            self.queue.remove(&ids)?;
            sent += ids.len();
        }
        for item in self.queue.peek("idle", 1000)? {
            let id = item["id"].as_str().unwrap_or_default().to_string();
            sink.send_idle(&item)?;
            self.queue.remove(std::slice::from_ref(&id))?;
            sent += 1;
        }
        if self.check_cut_after_sync {
            let today = self.now().date_naive().to_string();
            let days = sink.pending_cut_days(&today)?;
            self.check_cut_after_sync = false;
            if !days.is_empty() {
                self.signals.push(Signal::DayCutPending(days));
            }
        }
        Ok(sent)
    }

    /// Elementos en cola (sin sincronizar).
    pub fn queued(&mut self) -> usize {
        self.queue.count()
    }
}

/// Destino directo: la misma base del motor (SQLite local o Supabase) con el usuario del token.
pub struct DirectSink {
    pub state: std::sync::Arc<nt_core::api::AppState>,
    pub token: String,
}

impl DirectSink {
    fn with_user<T>(&self, f: impl FnOnce(&mut nt_core::db::Db, &nt_core::store::User) -> nt_core::R<T>) -> Result<T> {
        self.state
            .with(|db| {
                db.tx(|db| {
                    let u = nt_core::service::user_for_token(db, &self.token)?
                        .ok_or_else(|| nt_core::Error::op("Sesión del agente inválida", 401))?;
                    f(db, &u)
                })
            })
            .map_err(|e| anyhow::anyhow!("{e}"))
    }
}

impl Sink for DirectSink {
    fn send_events(&self, events: &[AgentEvent]) -> Result<()> {
        self.with_user(|db, u| nt_core::service::ingest_events(db, u.id, events).map(|_| ()))
    }
    fn send_idle(&self, item: &Value) -> Result<()> {
        let mut idle: nt_core::service::IdleIn = serde_json::from_value(item.clone())?;
        if let Some(real) = item["agent_idle_id"].as_str() {
            idle.id = real.to_string();
        }
        self.with_user(|db, u| {
            let r = nt_core::service::agent_idle(db, u, &idle)?;
            if let Some(err) = r["resolution"]["error"].as_str() {
                // p. ej. "mantener" sin actividad previa: queda pendiente para el Corte de Día
                tracing::warn!("no se pudo aplicar la decisión del aviso: {err}");
            }
            Ok(())
        })
    }
    fn pending_cut_days(&self, today: &str) -> Result<Vec<String>> {
        self.with_user(|db, u| nt_core::service::pending_cut_days(db, u.id, Some(today)))
    }
    fn catalog(&self) -> Result<Value> {
        self.with_user(|db, _| {
            let clients: Vec<Value> = nt_core::store::load_clients(db, true)?
                .iter()
                .map(|c| json!({"id": c.id, "name": c.name}))
                .collect();
            Ok(json!({"clients": clients, "processes": nt_core::classifier::PROCESSES}))
        })
    }
}

/// Lee ajustes del agente desde la tabla `settings` (umbral de inactividad, etc.).
pub fn config_from_settings(settings: &std::collections::BTreeMap<String, String>) -> AgentConfig {
    let f = |k: &str, d: f64| nt_core::store::setting_f64(settings, k, d);
    AgentConfig {
        sample_seconds: f("sample_seconds", 2.0).clamp(1.0, 30.0),
        idle_threshold_seconds: f("idle_threshold_minutes", 5.0) * 60.0,
        ..AgentConfig::default()
    }
}

pub fn value_of(v: &Value, k: &str) -> String {
    v[k].as_str().unwrap_or("").to_string()
}
