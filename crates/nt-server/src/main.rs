//! Servidor de Next Time: API + panel web.
//!
//!     nt-server --db timetracker.db --addr 127.0.0.1:47611 --web frontend/dist [--demo]
//!     nt-server --db "postgresql://...supabase..." --addr 0.0.0.0:8080
//!
//! En el servidor de escritorio remoto (Windows), como servicio del sistema:
//!
//!     nt-server install --db "postgresql://...supabase..." [--app "C:\Program Files\Next Time\Next Time.exe"]
//!     nt-server uninstall
//!
//! El servicio tiene la única conexión a Supabase (las credenciales quedan en un archivo que solo
//! leen SYSTEM y Administradores), atiende a todas las sesiones RDP en 127.0.0.1:47600 y vuelve a
//! abrir la app en cualquier sesión donde la hayan cerrado. Un usuario normal no lo puede detener.
use std::sync::Arc;

#[cfg(windows)]
mod winsvc;

pub(crate) fn arg(args: &[String], name: &str) -> Option<String> {
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).cloned()
}

/// Con Supabase/PostgreSQL arranca aunque la base no responda y se reconecta sola.
pub(crate) fn build_state(db_url: &str) -> anyhow::Result<Arc<nt_core::api::AppState>> {
    Ok(if nt_core::db::is_postgres_url(db_url) {
        Arc::new(nt_core::api::AppState::lazy(db_url))
    } else {
        Arc::new(nt_core::api::AppState::new(nt_core::open_db(db_url, true).map_err(|e| anyhow::anyhow!("{e}"))?))
    })
}

fn main() -> anyhow::Result<()> {
    let args: Vec<String> = std::env::args().collect();
    match args.get(1).map(String::as_str) {
        #[cfg(windows)]
        Some("install") => return winsvc::install(&args),
        #[cfg(windows)]
        Some("uninstall") => return winsvc::uninstall(),
        #[cfg(windows)]
        Some("service") => return winsvc::run(),
        #[cfg(not(windows))]
        Some("install" | "uninstall" | "service") => anyhow::bail!("el servicio solo existe en Windows"),
        _ => {}
    }
    tracing_subscriber::fmt().with_env_filter(tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into())).init();
    let db_url = arg(&args, "--db")
        .or_else(|| std::env::var("SUPABASE_DB_URL").ok())
        .or_else(|| std::env::var("TT_DB").ok())
        .unwrap_or_else(|| "timetracker.db".into());
    let addr = arg(&args, "--addr").unwrap_or_else(|| "127.0.0.1:47611".into());
    let web = arg(&args, "--web").map(std::path::PathBuf::from);
    let state = build_state(&db_url)?;
    if args.iter().any(|a| a == "--demo") {
        match state.with(|db| nt_core::demo::load_demo_day(db, &nt_core::time::today())) {
            Ok(()) => tracing::info!("jornada de ejemplo cargada"),
            Err(e) => tracing::warn!("no se cargó la jornada de ejemplo: {e}"),
        }
    }
    tokio::runtime::Runtime::new()?.block_on(nt_core::api::serve(state, &addr, web))
}
