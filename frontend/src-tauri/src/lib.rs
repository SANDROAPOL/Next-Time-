//! Next Time — app de escritorio (Tauri 2).
//!
//! Una sola aplicación por usuario de Windows (también en sesiones RDP):
//! * API y motor en Rust dentro de la app (SQLite local o Supabase), en un puerto
//!   local aleatorio por sesión; o, si se configura `server_url`, todo contra un servidor central.
//! * Agente en segundo plano: ventana activa, inactividad, RDP y cola cifrada.
//! * Icono junto al reloj, panel compacto, ventana completa y aviso de inactividad.
//! * El registro NO se puede detener: no hay pausa ni opción de salir, cerrar ventanas solo
//!   las esconde, cerrar sesión no apaga el agente, arranca con Windows y un proceso vigilante
//!   (más una tarea programada) lo vuelve a abrir si alguien termina el proceso.

use nt_agent::agent::IdleDecision;
use nt_agent::{Agent, AgentConfig, DirectSink, HttpSink, Queue, Signal, Sink};
use nt_core::api::AppState;
use serde::{Deserialize, Serialize};
use std::path::PathBuf;
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent};
use tauri_plugin_autostart::{MacosLauncher, ManagerExt};

const SYNC_EVERY: Duration = Duration::from_secs(10);

// ================================================================ configuración
/// `%APPDATA%\mx.nexttime.app\config.json`
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
struct Config {
    /// Base de datos: vacío = SQLite local; `postgresql://…` = Supabase.
    #[serde(default)]
    database_url: Option<String>,
    /// Servidor central (`nt-server`). Si existe, la app no abre base de datos propia.
    #[serde(default)]
    server_url: Option<String>,
    /// Sesión del agente (se renueva al iniciar sesión en la app).
    #[serde(default)]
    token: Option<String>,
    /// Usuario de esa sesión (para seguir registrando aunque al abrir no haya conexión).
    #[serde(default)]
    user_id: Option<i64>,
}

#[derive(Debug, Clone, Default, Serialize)]
struct AgentStatus {
    tracking: bool,
    idle: bool,
    /// ¿La última sincronización con la base funcionó?
    online: bool,
    queued: usize,
    app: Option<String>,
    title: Option<String>,
    last_sync_error: Option<String>,
    user_id: Option<i64>,
}

enum Cmd {
    /// Inicio de sesión en la app: el agente registra a ese usuario.
    Login(String),
    /// Respuesta del usuario al aviso de inactividad (id local de la cola).
    Decide(String, IdleDecision),
    /// Windows avisó que cambió la ventana activa o su título: muestrear ya.
    Wake,
}

struct Shared {
    cfg: Mutex<Config>,
    cfg_path: PathBuf,
    data_dir: PathBuf,
    api_base: String,
    core: Option<Arc<AppState>>,
    status: Mutex<AgentStatus>,
    tx: Sender<Cmd>,
}

impl Shared {
    fn save_cfg(&self) {
        let cfg = self.cfg.lock().unwrap().clone();
        if let Ok(s) = serde_json::to_string_pretty(&cfg) {
            let _ = std::fs::write(&self.cfg_path, s);
        }
    }
}

/// Servicio central instalado en el servidor (`nt-server install`). El archivo es público y solo
/// trae la dirección local del servicio; las credenciales de la base las guarda el servicio.
fn central_service_url() -> Option<String> {
    let dir = std::env::var_os("ProgramData")?;
    let s = std::fs::read_to_string(PathBuf::from(dir).join("NextTime").join("cliente.json")).ok()?;
    let v: serde_json::Value = serde_json::from_str(&s).ok()?;
    v["server_url"].as_str().filter(|u| !u.trim().is_empty()).map(String::from)
}

/// ¿Corre dentro de una sesión de escritorio remoto?
#[tauri::command]
fn is_remote_session() -> bool {
    #[cfg(windows)]
    {
        nt_agent::windows::is_remote_session()
    }
    #[cfg(not(windows))]
    {
        false
    }
}

fn load_cfg(path: &PathBuf) -> Config {
    let mut cfg: Config = std::fs::read_to_string(path).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default();
    if let Ok(url) = std::env::var("SUPABASE_DB_URL") {
        if !url.trim().is_empty() {
            cfg.database_url = Some(url);
        }
    }
    if let Ok(url) = std::env::var("NEXT_TIME_SERVER") {
        if !url.trim().is_empty() {
            cfg.server_url = Some(url);
        }
    }
    cfg
}

// ================================================================ ventanas
fn with_route<'a>(app: &'a AppHandle, label: &str, route: &str) -> WebviewWindowBuilder<'a, tauri::Wry, AppHandle> {
    let script = format!("if (!window.location.hash || window.location.hash === '#/') window.location.hash = '{route}';");
    WebviewWindowBuilder::new(app, label, WebviewUrl::App("index.html".into())).initialization_script(&script)
}

fn show(w: &WebviewWindow) {
    let _ = w.unminimize();
    let _ = w.show();
    let _ = w.set_focus();
}

fn open_main_window(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        show(&w);
        return;
    }
    let built = with_route(app, "main", "#/")
        .title("Next Time")
        .inner_size(1280.0, 820.0)
        .min_inner_size(960.0, 620.0)
        .center()
        .build();
    if let Ok(w) = built {
        let w2 = w.clone();
        w.on_window_event(move |e| {
            // cerrar la ventana no detiene el registro: se esconde junto al reloj
            if let WindowEvent::CloseRequested { api, .. } = e {
                api.prevent_close();
                let _ = w2.hide();
            }
        });
        show(&w);
    }
}

fn toggle_panel(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("panel") {
        if w.is_visible().unwrap_or(false) {
            let _ = w.hide();
        } else {
            let _ = w.eval("window.dispatchEvent(new Event('focus'))");
            show(&w);
        }
        return;
    }
    let (width, height) = (380.0, 560.0);
    let mut b = with_route(app, "panel", "#/panel")
        .title("Next Time")
        .inner_size(width, height)
        .resizable(false)
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true);
    if let Ok(Some(m)) = app.primary_monitor() {
        let scale = m.scale_factor();
        let size = m.size().to_logical::<f64>(scale);
        let pos = m.position().to_logical::<f64>(scale);
        b = b.position(pos.x + size.width - width - 16.0, pos.y + size.height - height - 64.0);
    }
    if let Ok(w) = b.build() {
        let w2 = w.clone();
        w.on_window_event(move |e| {
            if let WindowEvent::Focused(false) = e {
                let _ = w2.hide();
            }
        });
        show(&w);
    }
}

fn open_idle_window(app: &AppHandle, local_id: &str, minutes: i64) {
    if let Some(old) = app.get_webview_window("idle") {
        let _ = old.destroy();
    }
    let route = format!("#/idle/{local_id}?minutes={minutes}");
    if let Ok(w) = with_route(app, "idle", &route)
        .title("Next Time · Tiempo inactivo")
        .inner_size(560.0, 500.0)
        .resizable(false)
        .always_on_top(true)
        .minimizable(false)
        .center()
        .build()
    {
        // hay que elegir una de las tres acciones; la ventana se cierra sola al resolver
        w.on_window_event(|e| {
            if let WindowEvent::CloseRequested { api, .. } = e {
                api.prevent_close();
            }
        });
        show(&w);
    }
}

// ================================================================ agente en segundo plano
fn make_sink(shared: &Shared, token: &str) -> Box<dyn Sink + Send> {
    match (&shared.core, shared.cfg.lock().unwrap().server_url.clone()) {
        (Some(core), _) => Box::new(DirectSink { state: core.clone(), token: token.to_string() }),
        (None, Some(url)) => Box::new(HttpSink::new(&url, token)),
        (None, None) => Box::new(HttpSink::new(shared.api_base.trim_end_matches("/api"), token)),
    }
}

/// Identifica al usuario de la sesión y lee los ajustes del despacho.
fn resolve_user(shared: &Shared, token: &str) -> Option<(i64, AgentConfig)> {
    let online = resolve_user_online(shared, token);
    let mut cfg = shared.cfg.lock().unwrap();
    match online {
        Some((uid, ac)) => {
            cfg.user_id = Some(uid);
            drop(cfg);
            shared.save_cfg();
            Some((uid, ac))
        }
        // sin conexión: se sigue con el usuario de la última sesión (todo va a la cola cifrada)
        None if cfg.token.as_deref() == Some(token) => cfg.user_id.map(|u| (u, AgentConfig::default())),
        None => None,
    }
}

fn resolve_user_online(shared: &Shared, token: &str) -> Option<(i64, AgentConfig)> {
    if let Some(core) = &shared.core {
        return core
            .with(|db| {
                let user = nt_core::service::user_for_token(db, token)?.ok_or_else(|| nt_core::Error::op("sesión", 401))?;
                let settings = nt_core::store::get_settings(db)?;
                Ok((user.id, nt_agent::agent::config_from_settings(&settings)))
            })
            .ok();
    }
    let base = shared.api_base.trim_end_matches("/api").to_string();
    let get = |path: &str| -> Option<serde_json::Value> {
        ureq_get(&format!("{base}{path}"), token)
    };
    let me = get("/api/me")?;
    let cfg = get("/api/agent/config").unwrap_or_default();
    let mut ac = AgentConfig::default();
    if let Some(m) = cfg["idle_threshold_minutes"].as_f64() {
        ac.idle_threshold_seconds = m * 60.0;
    }
    Some((me["id"].as_i64()?, ac))
}

fn ureq_get(url: &str, token: &str) -> Option<serde_json::Value> {
    nt_agent::http::get_json(url, token).ok()
}

struct Running {
    agent: Agent,
    sink: Box<dyn Sink + Send>,
    user_id: i64,
}

fn start_agent(shared: &Shared, token: &str) -> Option<Running> {
    let (user_id, cfg) = resolve_user(shared, token)?;
    // una cola cifrada por usuario: lo pendiente de un usuario nunca se manda con la sesión de otro
    let queue = Queue::open(
        &shared.data_dir.join(format!("queue-{user_id}.db")),
        &shared.data_dir.join("agent.key"),
    )
    .map_err(|e| tracing::error!("no se pudo abrir la cola: {e}"))
    .ok()?;
    let mut agent = Agent::new(cfg, nt_agent::system_collector(), queue, Box::new(nt_core::time::now_local));
    // "último latido": si Windows cerró la sesión o se apagó el equipo, se recupera lo que
    // faltaba guardar y se pregunta por el tiempo fuera
    match agent.with_heartbeat(shared.data_dir.join(format!("heartbeat-{user_id}.json"))) {
        Ok(r) => tracing::info!("agente iniciado para el usuario {user_id} ({r:?})"),
        Err(e) => tracing::warn!("no se pudo recuperar el último latido: {e}"),
    }
    Some(Running { agent, sink: make_sink(shared, token), user_id })
}

/// Clientes y procesos para el aviso de inactividad, guardados para usarlos sin conexión.
fn catalog_path(shared: &Shared, user_id: i64) -> PathBuf {
    shared.data_dir.join(format!("catalogo-{user_id}.json"))
}

fn agent_loop(app: AppHandle, rx: Receiver<Cmd>) {
    let shared = app.state::<Arc<Shared>>().inner().clone();
    let mut running: Option<Running> = None;
    let mut last_start_try = Instant::now() - Duration::from_secs(60);
    let mut last_sync = Instant::now() - SYNC_EVERY;
    let mut last_catalog = Instant::now() - Duration::from_secs(3600);
    let mut last_emit = Instant::now() - Duration::from_secs(60);
    let mut online = false;
    loop {
        // con sesión guardada pero sin agente (p. ej. abrió sin conexión): reintentar cada 30 s
        if running.is_none() && last_start_try.elapsed() > Duration::from_secs(30) {
            last_start_try = Instant::now();
            // el candado de la configuración se suelta ANTES de arrancar: start_agent lo vuelve a
            // tomar y, dentro del `if let`, el candado seguía tomado (el agente se trababa)
            let token = shared.cfg.lock().unwrap().token.clone();
            if let Some(t) = token {
                running = start_agent(&shared, &t);
            }
        }
        let wait = running.as_ref().map(|r| r.agent.cfg.sample_seconds).unwrap_or(2.0);
        match rx.recv_timeout(Duration::from_secs_f64(wait)) {
            Ok(Cmd::Login(token)) => {
                // cambio de usuario en la app: se cierra lo del anterior y se sigue con el nuevo
                if let Some(mut r) = running.take() {
                    let _ = r.agent.flush();
                    let _ = r.agent.sync(r.sink.as_ref());
                }
                shared.cfg.lock().unwrap().token = Some(token.clone());
                shared.save_cfg();
                running = start_agent(&shared, &token);
                last_catalog = Instant::now() - Duration::from_secs(3600);
            }
            Ok(Cmd::Decide(local_id, d)) => {
                if let Some(r) = running.as_mut() {
                    if let Err(e) = r.agent.decide_idle(&local_id, &d) {
                        tracing::warn!("no se pudo guardar la respuesta del aviso: {e}");
                    }
                    last_sync = Instant::now() - SYNC_EVERY; // se intenta subir ya
                }
            }
            Ok(Cmd::Wake) | Err(mpsc::RecvTimeoutError::Timeout) => {}
            Err(mpsc::RecvTimeoutError::Disconnected) => return,
        }
        let Some(r) = running.as_mut() else { continue };
        if let Err(e) = r.agent.tick() {
            tracing::warn!("muestreo: {e}");
        }
        // el aviso de inactividad sale en cuanto el usuario regresa, con o sin conexión
        for sig in r.agent.take_signals() {
            match sig {
                Signal::IdleNeedsDecision { local_id, minutes } => {
                    let h = app.clone();
                    let _ = app.run_on_main_thread(move || open_idle_window(&h, &local_id, minutes));
                }
                Signal::DayCutPending(days) => {
                    let h = app.clone();
                    let _ = app.run_on_main_thread(move || open_main_window(&h));
                    let _ = app.emit("day-cut-pending", days);
                }
            }
        }
        let mut sync_error = None;
        if last_sync.elapsed() >= SYNC_EVERY || r.agent.wants_sync() {
            last_sync = Instant::now();
            match r.agent.sync(r.sink.as_ref()) {
                Ok(_) => online = true,
                Err(e) => {
                    online = false;
                    tracing::warn!("sin conexión, se queda en la cola cifrada: {e}");
                    sync_error = Some(e.to_string());
                }
            }
            if online && last_catalog.elapsed() > Duration::from_secs(300) {
                if let Ok(c) = r.sink.catalog() {
                    let _ = std::fs::write(catalog_path(&shared, r.user_id), c.to_string());
                    last_catalog = Instant::now();
                }
            }
        }
        let status = AgentStatus {
            tracking: r.agent.current_window().is_some() && !r.agent.is_idle(),
            idle: r.agent.is_idle(),
            online,
            queued: r.agent.queued(),
            app: r.agent.current_window().map(|w| nt_core::classifier::tool_for(&w.process_name, &w.url)),
            title: r.agent.current_window().map(|w| w.window_title.clone()),
            last_sync_error: sync_error.or_else(|| shared.status.lock().unwrap().last_sync_error.clone()).filter(|_| !online),
            user_id: Some(r.user_id),
        };
        let changed = {
            let mut cur = shared.status.lock().unwrap();
            let changed = cur.tracking != status.tracking || cur.idle != status.idle || cur.app != status.app || cur.online != status.online;
            *cur = status.clone();
            changed
        };
        if changed || last_emit.elapsed() > Duration::from_secs(5) {
            last_emit = Instant::now();
            let _ = app.emit("agent-status", status.clone());
            if let Some(tray) = app.tray_by_id("main") {
                let label = if status.idle { "Fuera de la computadora" } else { "Registrando" };
                let net = if online { "" } else { " · sin conexión (se guarda en el equipo)" };
                let _ = tray.set_tooltip(Some(format!("Next Time · {label}{net}")));
            }
        }
    }
}

// ================================================================ comandos para el frontend
#[tauri::command]
fn api_base(shared: tauri::State<Arc<Shared>>) -> String {
    shared.api_base.clone()
}

#[tauri::command]
fn agent_login(token: String, shared: tauri::State<Arc<Shared>>) {
    let _ = shared.tx.send(Cmd::Login(token));
}

#[tauri::command]
fn agent_status(shared: tauri::State<Arc<Shared>>) -> AgentStatus {
    shared.status.lock().unwrap().clone()
}

/// Respuesta del aviso de inactividad: se guarda en la cola cifrada (funciona sin conexión).
#[tauri::command]
fn idle_decision(id: String, decision: IdleDecision, shared: tauri::State<Arc<Shared>>) {
    let _ = shared.tx.send(Cmd::Decide(id, decision));
}

/// Clientes y procesos para el aviso (de la base si hay conexión; si no, los guardados).
#[tauri::command]
fn idle_options(shared: tauri::State<Arc<Shared>>) -> serde_json::Value {
    let uid = shared.status.lock().unwrap().user_id.or(shared.cfg.lock().unwrap().user_id);
    let cached = uid
        .and_then(|u| std::fs::read_to_string(catalog_path(&shared, u)).ok())
        .and_then(|s| serde_json::from_str::<serde_json::Value>(&s).ok());
    cached.unwrap_or_else(|| serde_json::json!({"clients": [], "processes": nt_core::classifier::PROCESSES}))
}

#[tauri::command]
fn open_main(app: AppHandle) {
    if let Some(p) = app.get_webview_window("panel") {
        let _ = p.hide();
    }
    open_main_window(&app);
}

#[tauri::command]
fn close_window(window: tauri::Window) {
    match window.label() {
        "main" => {
            let _ = window.hide();
        }
        _ => {
            let _ = window.destroy();
        }
    }
}

// ================================================================ arranque
fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let open_panel = MenuItem::with_id(app, "panel", "Ver mi día (panel)", true, None::<&str>)?;
    let open_full = MenuItem::with_id(app, "main", "Abrir Next Time", true, None::<&str>)?;
    let info = MenuItem::with_id(app, "info", "El registro está siempre activo", false, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open_panel, &open_full, &PredefinedMenuItem::separator(app)?, &info])?;
    TrayIconBuilder::with_id("main")
        .icon(app.default_window_icon().cloned().expect("icono"))
        .tooltip("Next Time · Registrando")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = event {
                toggle_panel(tray.app_handle());
            }
        })
        .on_menu_event(|app, event| match event.id.as_ref() {
            "panel" => toggle_panel(app),
            "main" => open_main_window(app),
            _ => {}
        })
        .build(app)?;
    Ok(())
}

/// Versiones anteriores guardaban en %APPDATA% (perfil móvil): se copian a %LOCALAPPDATA%.
fn migrate_roaming(old: &std::path::Path, new: &std::path::Path) {
    if old == new || new.join("config.json").exists() || !old.join("config.json").exists() {
        return;
    }
    if let Ok(entries) = std::fs::read_dir(old) {
        for e in entries.flatten() {
            let p = e.path();
            if p.is_file() {
                let _ = std::fs::copy(&p, new.join(e.file_name()));
            }
        }
    }
}

// ================================================================ que nadie lo pueda detener
/// Argumento con el que la app se lanza a sí misma como vigilante.
const WATCHDOG_ARG: &str = "--watchdog";

fn pid_alive(pid: u32) -> bool {
    use sysinfo::{Pid, ProcessesToUpdate, System};
    let mut sys = System::new();
    let pid = Pid::from_u32(pid);
    sys.refresh_processes(ProcessesToUpdate::Some(&[pid]), true);
    sys.process(pid).is_some()
}

fn spawn_hidden(args: &[&str]) -> Option<std::process::Child> {
    let exe = std::env::current_exe().ok()?;
    let mut cmd = std::process::Command::new(exe);
    cmd.args(args);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        const DETACHED_PROCESS: u32 = 0x0000_0008;
        cmd.creation_flags(CREATE_NO_WINDOW | DETACHED_PROCESS);
    }
    cmd.spawn().ok()
}

/// Modo vigilante: si la app principal termina (alguien la mata), la vuelve a abrir.
fn run_watchdog(main_pid: u32) {
    loop {
        std::thread::sleep(Duration::from_secs(2));
        if !pid_alive(main_pid) {
            std::thread::sleep(Duration::from_secs(1));
            let _ = spawn_hidden(&["--hidden"]);
            return; // la nueva instancia lanza su propio vigilante
        }
    }
}

/// La app mantiene vivo a su vigilante (y el vigilante a la app).
fn keep_watchdog_alive() {
    std::thread::spawn(|| {
        let me = std::process::id().to_string();
        let mut child = spawn_hidden(&[WATCHDOG_ARG, &me]);
        loop {
            std::thread::sleep(Duration::from_secs(5));
            let dead = match child.as_mut() {
                Some(c) => !matches!(c.try_wait(), Ok(None)),
                None => true,
            };
            if dead {
                child = spawn_hidden(&[WATCHDOG_ARG, &me]);
            }
        }
    });
}

/// Respaldo en Windows: tarea programada del usuario que cada minuto abre la app si no está
/// corriendo (si ya corre, la instancia única ignora el arranque).
fn ensure_scheduled_task() {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let Ok(exe) = std::env::current_exe() else { return };
        let tr = format!("\"{}\" --hidden", exe.display());
        let _ = std::process::Command::new("schtasks")
            .args(["/Create", "/F", "/SC", "MINUTE", "/MO", "1", "/TN", "Next Time - vigilante", "/TR", &tr])
            .creation_flags(0x0800_0000)
            .output();
    }
}

fn init_logging(dir: &std::path::Path) {
    let file = std::fs::OpenOptions::new().create(true).append(true).open(dir.join("next-time.log"));
    let filter = tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into());
    match file {
        Ok(f) => {
            let _ = tracing_subscriber::fmt().with_env_filter(filter).with_ansi(false).with_writer(Mutex::new(f)).try_init();
        }
        Err(_) => {
            let _ = tracing_subscriber::fmt().with_env_filter(filter).try_init();
        }
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let args: Vec<String> = std::env::args().collect();
    if let Some(i) = args.iter().position(|a| a == WATCHDOG_ARG) {
        if let Some(pid) = args.get(i + 1).and_then(|p| p.parse().ok()) {
            run_watchdog(pid);
        }
        return;
    }
    let hidden = args.iter().any(|a| a == "--hidden");
    tauri::Builder::default()
        // un segundo arranque abre la ventana, salvo los arranques automáticos (--hidden)
        .plugin(tauri_plugin_single_instance::init(|app, args, _cwd| {
            if !args.iter().any(|a| a == "--hidden") {
                open_main_window(app);
            }
        }))
        .plugin(tauri_plugin_autostart::init(MacosLauncher::LaunchAgent, Some(vec!["--hidden"])))
        .invoke_handler(tauri::generate_handler![
            api_base,
            agent_login,
            agent_status,
            idle_decision,
            idle_options,
            is_remote_session,
            open_main,
            close_window
        ])
        .setup(move |app| {
            // %LOCALAPPDATA%: disco local; con perfiles móviles en RDP no viaja por la red
            let data_dir = app.path().app_local_data_dir()?;
            std::fs::create_dir_all(&data_dir)?;
            if let Ok(old) = app.path().app_data_dir() {
                migrate_roaming(&old, &data_dir);
            }
            init_logging(&data_dir);
            #[cfg(windows)]
            nt_agent::windows::lower_priority();
            let cfg_path = data_dir.join("config.json");
            let mut cfg = load_cfg(&cfg_path);
            // servidor central: el de la configuración o el servicio instalado en este equipo
            let server = cfg.server_url.clone().or_else(central_service_url);
            if server.is_some() && cfg.database_url.take().is_some() {
                // con servicio central, la contraseña de la base ya no se guarda en el perfil
                if let Ok(s) = serde_json::to_string_pretty(&cfg) {
                    let _ = std::fs::write(&cfg_path, s);
                }
                tracing::info!("se quitó database_url del perfil: la conexión la tiene el servicio");
            }

            // motor y API dentro de la app (o servidor central)
            let (core, api_base) = match &server {
                Some(url) => (None, format!("{}/api", url.trim_end_matches('/'))),
                None => {
                    let core = match cfg.database_url.clone().filter(|u| !u.trim().is_empty()) {
                        // Supabase: se conecta cuando haga falta y se reconecta solo; nunca se
                        // cambia a otra base (el agente guarda todo en su cola mientras tanto)
                        Some(url) => Arc::new(AppState::lazy(&url)),
                        None => {
                            let path = data_dir.join("nexttime.db").to_string_lossy().to_string();
                            Arc::new(AppState::new(nt_core::open_db(&path, true).map_err(|e| anyhow::anyhow!("{e}"))?))
                        }
                    };
                    // puerto aleatorio por sesión: en un servidor RDP cada usuario tiene su propia API
                    let listener = tauri::async_runtime::block_on(tokio::net::TcpListener::bind("127.0.0.1:0"))?;
                    let port = listener.local_addr()?.port();
                    let router = nt_core::api::router(core.clone(), None);
                    tauri::async_runtime::spawn(async move {
                        if let Err(e) = axum_serve(listener, router).await {
                            tracing::error!("API local detenida: {e}");
                        }
                    });
                    (Some(core), format!("http://127.0.0.1:{port}/api"))
                }
            };
            tracing::info!("API en {api_base}");

            let (tx, rx) = mpsc::channel();
            #[cfg(windows)]
            {
                let wake = tx.clone();
                nt_agent::windows::watch_focus(move || {
                    let _ = wake.send(Cmd::Wake);
                });
            }
            let shared = Arc::new(Shared {
                cfg: Mutex::new(cfg),
                cfg_path,
                data_dir,
                api_base,
                core,
                status: Mutex::new(AgentStatus::default()),
                tx,
            });
            app.manage(shared.clone());

            // arranque con Windows siempre activo (se vuelve a registrar en cada inicio)
            let _ = app.autolaunch().enable();
            ensure_scheduled_task();
            keep_watchdog_alive();

            build_tray(app.handle())?;
            let handle = app.handle().clone();
            std::thread::Builder::new().name("agente".into()).spawn(move || agent_loop(handle, rx))?;

            let logged_in = shared.cfg.lock().unwrap().token.is_some();
            if !hidden || !logged_in {
                open_main_window(app.handle());
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("no se pudo iniciar Next Time")
        .run(|_app, event| {
            // la app no se cierra: ni al cerrar ventanas ni con Alt+F4 (sigue junto al reloj)
            if let tauri::RunEvent::ExitRequested { api, .. } = event {
                api.prevent_exit();
            }
        });
}

async fn axum_serve(listener: tokio::net::TcpListener, router: nt_core::axum::Router) -> std::io::Result<()> {
    nt_core::axum::serve(listener, router).await
}
