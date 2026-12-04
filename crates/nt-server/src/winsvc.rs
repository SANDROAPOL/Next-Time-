//! Servicio de Windows para el servidor de escritorio remoto.
//!
//! * Una sola conexión a Supabase para todas las sesiones RDP; las credenciales viven en
//!   `%ProgramData%\NextTime\servicio.json`, legible solo por SYSTEM y Administradores.
//! * `%ProgramData%\NextTime\cliente.json` (público) solo dice dónde está el servicio; la app de
//!   cada sesión lo lee y deja de guardar la contraseña de la base en el perfil del usuario.
//! * Vigila las sesiones: si en una sesión activa no corre Next Time, lo vuelve a abrir en ella.
//! * Lo administra Windows (arranque automático, reinicio si falla); un usuario sin permisos de
//!   administrador no lo puede detener.
use std::collections::{HashMap, HashSet};
use std::ffi::{OsStr, OsString};
use std::os::windows::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use windows::core::{PCWSTR, PWSTR};
use windows::Win32::Foundation::{CloseHandle, HANDLE};
use windows::Win32::System::Environment::{CreateEnvironmentBlock, DestroyEnvironmentBlock};
use windows::Win32::System::RemoteDesktop::{
    ProcessIdToSessionId, WTSActive, WTSEnumerateSessionsW, WTSFreeMemory, WTSQueryUserToken, WTS_CURRENT_SERVER_HANDLE,
    WTS_SESSION_INFOW,
};
use windows::Win32::System::Threading::{CreateProcessAsUserW, CREATE_UNICODE_ENVIRONMENT, PROCESS_INFORMATION, STARTUPINFOW};
use windows_service::service::{
    ServiceAccess, ServiceAction, ServiceActionType, ServiceControl, ServiceControlAccept, ServiceErrorControl, ServiceExitCode,
    ServiceFailureActions, ServiceFailureResetPeriod, ServiceInfo, ServiceStartType, ServiceState, ServiceStatus, ServiceType,
};
use windows_service::service_control_handler::{self, ServiceControlHandlerResult};
use windows_service::service_manager::{ServiceManager, ServiceManagerAccess};
use windows_service::{define_windows_service, service_dispatcher};

pub const SERVICE_NAME: &str = "NextTime";
pub const DEFAULT_ADDR: &str = "127.0.0.1:47600";

#[derive(Debug, Default, Serialize, Deserialize)]
struct ServiceConfig {
    database_url: String,
    #[serde(default)]
    addr: String,
    /// Ejecutable de la app que se mantiene abierto en cada sesión.
    #[serde(default)]
    app_path: Option<String>,
}

fn data_dir() -> PathBuf {
    PathBuf::from(std::env::var("ProgramData").unwrap_or_else(|_| r"C:\ProgramData".into())).join("NextTime")
}

fn wide(s: &OsStr) -> Vec<u16> {
    s.encode_wide().chain(std::iter::once(0)).collect()
}

// ================================================================ instalar / desinstalar
pub fn install(args: &[String]) -> anyhow::Result<()> {
    let db = crate::arg(args, "--db")
        .or_else(|| std::env::var("SUPABASE_DB_URL").ok())
        .ok_or_else(|| anyhow::anyhow!("falta --db \"postgresql://...\" (cadena de Supabase)"))?;
    let addr = crate::arg(args, "--addr").unwrap_or_else(|| DEFAULT_ADDR.into());
    let app = crate::arg(args, "--app").or_else(find_app);
    let dir = data_dir();
    std::fs::create_dir_all(&dir)?;

    // privado: credenciales de la base
    let private = dir.join("servicio.json");
    let cfg = ServiceConfig { database_url: db, addr: addr.clone(), app_path: app.clone() };
    std::fs::write(&private, serde_json::to_string_pretty(&cfg)?)?;
    lock_down(&private)?;

    // público: solo la dirección local del servicio
    let port = addr.rsplit(':').next().unwrap_or("47600");
    let public = serde_json::json!({ "server_url": format!("http://127.0.0.1:{port}") });
    std::fs::write(dir.join("cliente.json"), serde_json::to_string_pretty(&public)?)?;

    let mgr = ServiceManager::local_computer(None::<&str>, ServiceManagerAccess::CONNECT | ServiceManagerAccess::CREATE_SERVICE)?;
    let info = ServiceInfo {
        name: OsString::from(SERVICE_NAME),
        display_name: OsString::from("Next Time (servicio del despacho)"),
        service_type: ServiceType::OWN_PROCESS,
        start_type: ServiceStartType::AutoStart,
        error_control: ServiceErrorControl::Normal,
        executable_path: std::env::current_exe()?,
        launch_arguments: vec![OsString::from("service")],
        dependencies: vec![],
        account_name: None, // LocalSystem
        account_password: None,
    };
    let access = ServiceAccess::QUERY_STATUS | ServiceAccess::START | ServiceAccess::STOP | ServiceAccess::CHANGE_CONFIG;
    let svc = match mgr.create_service(&info, access) {
        Ok(s) => s,
        Err(_) => {
            let s = mgr.open_service(SERVICE_NAME, access)?;
            s.change_config(&info)?;
            s
        }
    };
    svc.set_description("Registro de tiempo de Next Time: conexión central a la base y vigilancia de las sesiones RDP.")?;
    let restart = |secs| ServiceAction { action_type: ServiceActionType::Restart, delay: Duration::from_secs(secs) };
    svc.update_failure_actions(ServiceFailureActions {
        reset_period: ServiceFailureResetPeriod::After(Duration::from_secs(86_400)),
        reboot_msg: None,
        command: None,
        actions: Some(vec![restart(5), restart(10), restart(30)]),
    })?;
    svc.set_failure_actions_on_non_crash_failures(true)?;

    // reinicia para tomar la configuración nueva
    if svc.query_status()?.current_state != ServiceState::Stopped {
        let _ = svc.stop();
        let t = Instant::now();
        while svc.query_status()?.current_state != ServiceState::Stopped && t.elapsed() < Duration::from_secs(20) {
            std::thread::sleep(Duration::from_millis(300));
        }
    }
    svc.start::<&str>(&[])?;
    println!("Servicio \"{SERVICE_NAME}\" instalado y en marcha en http://{addr}");
    match app {
        Some(a) => println!("Mantendrá abierta la app en cada sesión: {a}"),
        None => println!("AVISO: no se encontró la app instalada; vuelve a correr con --app \"ruta\\Next Time.exe\" para vigilar las sesiones."),
    }
    Ok(())
}

pub fn uninstall() -> anyhow::Result<()> {
    let mgr = ServiceManager::local_computer(None::<&str>, ServiceManagerAccess::CONNECT)?;
    let svc = mgr.open_service(SERVICE_NAME, ServiceAccess::QUERY_STATUS | ServiceAccess::STOP | ServiceAccess::DELETE)?;
    if svc.query_status()?.current_state != ServiceState::Stopped {
        let _ = svc.stop();
    }
    svc.delete()?;
    let dir = data_dir();
    let _ = std::fs::remove_file(dir.join("cliente.json"));
    let _ = std::fs::remove_file(dir.join("servicio.json"));
    println!("Servicio \"{SERVICE_NAME}\" eliminado. Las apps vuelven a su configuración propia.");
    Ok(())
}

/// Quita la herencia de permisos: solo SYSTEM (S-1-5-18) y Administradores (S-1-5-32-544).
/// Se usan los SID para que funcione en Windows en español ("Administradores").
fn lock_down(path: &Path) -> anyhow::Result<()> {
    let out = std::process::Command::new("icacls")
        .arg(path)
        .args(["/inheritance:r", "/grant:r", "*S-1-5-18:F", "*S-1-5-32-544:F"])
        .output()?;
    anyhow::ensure!(out.status.success(), "icacls falló: {}", String::from_utf8_lossy(&out.stdout));
    Ok(())
}

/// Ubicaciones normales de la app instalada para todo el equipo (MSI).
fn find_app() -> Option<String> {
    let mut dirs = vec![];
    for var in ["ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"] {
        if let Ok(p) = std::env::var(var) {
            dirs.push(PathBuf::from(p).join("Next Time"));
        }
    }
    if let Some(here) = std::env::current_exe().ok().and_then(|p| p.parent().map(Path::to_path_buf)) {
        dirs.push(here);
    }
    dirs.iter()
        .flat_map(|d| [d.join("Next Time.exe"), d.join("next-time.exe")])
        .find(|p| p.is_file())
        .map(|p| p.to_string_lossy().to_string())
}

// ================================================================ servicio
pub fn run() -> anyhow::Result<()> {
    init_logging();
    service_dispatcher::start(SERVICE_NAME, ffi_service_main)?;
    Ok(())
}

fn init_logging() {
    let dir = data_dir();
    let _ = std::fs::create_dir_all(&dir);
    let filter = tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into());
    if let Ok(f) = std::fs::OpenOptions::new().create(true).append(true).open(dir.join("servicio.log")) {
        let _ = tracing_subscriber::fmt().with_env_filter(filter).with_ansi(false).with_writer(Mutex::new(f)).try_init();
    }
}

define_windows_service!(ffi_service_main, service_main);

fn service_main(_args: Vec<OsString>) {
    if let Err(e) = run_service() {
        tracing::error!("el servicio terminó con error: {e:#}");
    }
}

fn run_service() -> anyhow::Result<()> {
    let stop = Arc::new(tokio::sync::Notify::new());
    let stop_ctl = stop.clone();
    let handle = service_control_handler::register(SERVICE_NAME, move |c| match c {
        ServiceControl::Stop | ServiceControl::Shutdown => {
            stop_ctl.notify_one();
            ServiceControlHandlerResult::NoError
        }
        ServiceControl::Interrogate => ServiceControlHandlerResult::NoError,
        _ => ServiceControlHandlerResult::NotImplemented,
    })?;
    let status = |state: ServiceState, accept: ServiceControlAccept| ServiceStatus {
        service_type: ServiceType::OWN_PROCESS,
        current_state: state,
        controls_accepted: accept,
        exit_code: ServiceExitCode::Win32(0),
        checkpoint: 0,
        wait_hint: Duration::default(),
        process_id: None,
    };
    handle.set_service_status(status(ServiceState::Running, ServiceControlAccept::STOP | ServiceControlAccept::SHUTDOWN))?;

    let cfg: ServiceConfig = serde_json::from_str(&std::fs::read_to_string(data_dir().join("servicio.json"))?)?;
    let addr = if cfg.addr.is_empty() { DEFAULT_ADDR.to_string() } else { cfg.addr.clone() };
    let done = Arc::new(AtomicBool::new(false));
    if let Some(app) = cfg.app_path.clone() {
        let done = done.clone();
        std::thread::Builder::new().name("sesiones".into()).spawn(move || keep_sessions(PathBuf::from(app), done))?;
    } else {
        tracing::warn!("sin app_path: no se vigilan las sesiones");
    }

    let state = crate::build_state(&cfg.database_url)?;
    tracing::info!("servicio en http://{addr}");
    let rt = tokio::runtime::Runtime::new()?;
    rt.block_on(async {
        tokio::select! {
            r = nt_core::api::serve(state, &addr, None) => {
                if let Err(e) = r {
                    tracing::error!("la API se detuvo: {e:#}");
                }
            }
            _ = stop.notified() => tracing::info!("deteniendo el servicio"),
        }
    });
    done.store(true, Ordering::Relaxed);
    handle.set_service_status(status(ServiceState::Stopped, ServiceControlAccept::empty()))?;
    Ok(())
}

// ================================================================ vigilancia de sesiones
/// Cada 10 s: en cada sesión activa con usuario, si no corre la app, se abre ahí.
/// Se dejan 60 s al iniciar sesión para que la abra Windows y 30 s entre reintentos.
fn keep_sessions(app: PathBuf, done: Arc<AtomicBool>) {
    let exe = app.file_name().map(|n| n.to_string_lossy().to_lowercase()).unwrap_or_default();
    let mut first_seen: HashMap<u32, Instant> = HashMap::new();
    let mut last_launch: HashMap<u32, Instant> = HashMap::new();
    let mut sys = sysinfo::System::new();
    while !done.load(Ordering::Relaxed) {
        std::thread::sleep(Duration::from_secs(10));
        let sessions = active_sessions();
        first_seen.retain(|s, _| sessions.contains(s));
        last_launch.retain(|s, _| sessions.contains(s));
        sys.refresh_processes(sysinfo::ProcessesToUpdate::All, true);
        let running: HashSet<u32> = sys
            .processes()
            .values()
            .filter(|p| p.name().to_string_lossy().to_lowercase() == exe)
            .filter_map(|p| session_of(p.pid().as_u32()))
            .collect();
        for s in sessions {
            let seen = *first_seen.entry(s).or_insert_with(Instant::now);
            if running.contains(&s)
                || seen.elapsed() < Duration::from_secs(60)
                || last_launch.get(&s).is_some_and(|t| t.elapsed() < Duration::from_secs(30))
            {
                continue;
            }
            last_launch.insert(s, Instant::now());
            match launch_in_session(s, &app) {
                Ok(()) => tracing::info!("Next Time no corría en la sesión {s}: se volvió a abrir"),
                Err(e) => tracing::warn!("no se pudo abrir Next Time en la sesión {s}: {e}"),
            }
        }
    }
}

fn active_sessions() -> Vec<u32> {
    let mut out = vec![];
    unsafe {
        let mut ptr: *mut WTS_SESSION_INFOW = std::ptr::null_mut();
        let mut n = 0u32;
        if WTSEnumerateSessionsW(Some(WTS_CURRENT_SERVER_HANDLE), 0, 1, &mut ptr, &mut n).is_err() || ptr.is_null() {
            return out;
        }
        for s in std::slice::from_raw_parts(ptr, n as usize) {
            // la sesión 0 es la de los servicios; solo sesiones con alguien conectado
            if s.SessionId != 0 && s.State == WTSActive {
                out.push(s.SessionId);
            }
        }
        WTSFreeMemory(ptr as *mut _);
    }
    out
}

fn session_of(pid: u32) -> Option<u32> {
    let mut s = 0u32;
    unsafe { ProcessIdToSessionId(pid, &mut s).ok().map(|_| s) }
}

/// Abre la app en el escritorio de la sesión, con el usuario y el entorno de esa sesión.
fn launch_in_session(session: u32, app: &Path) -> anyhow::Result<()> {
    unsafe {
        let mut token = HANDLE::default();
        WTSQueryUserToken(session, &mut token)?;
        let mut env: *mut core::ffi::c_void = std::ptr::null_mut();
        let has_env = CreateEnvironmentBlock(&mut env, Some(token), false).is_ok();

        let app_w = wide(app.as_os_str());
        let mut cmd = wide(OsStr::new(&format!("\"{}\" --hidden", app.display())));
        let mut desktop = wide(OsStr::new("winsta0\\default"));
        let dir_w = app.parent().map(|d| wide(d.as_os_str()));
        let si = STARTUPINFOW {
            cb: std::mem::size_of::<STARTUPINFOW>() as u32,
            lpDesktop: PWSTR(desktop.as_mut_ptr()),
            ..Default::default()
        };
        let mut pi = PROCESS_INFORMATION::default();
        let r = CreateProcessAsUserW(
            Some(token),
            PCWSTR(app_w.as_ptr()),
            Some(PWSTR(cmd.as_mut_ptr())),
            None,
            None,
            false,
            CREATE_UNICODE_ENVIRONMENT,
            if has_env { Some(env as *const _) } else { None },
            dir_w.as_ref().map_or(PCWSTR::null(), |d| PCWSTR(d.as_ptr())),
            &si,
            &mut pi,
        );
        if has_env {
            let _ = DestroyEnvironmentBlock(env);
        }
        let _ = CloseHandle(token);
        r?;
        let _ = CloseHandle(pi.hProcess);
        let _ = CloseHandle(pi.hThread);
    }
    Ok(())
}
