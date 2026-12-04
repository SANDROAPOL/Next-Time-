//! Servidor de Next Time: API + panel web. Útil para un servidor central del despacho
//! o para desarrollar el frontend sin la app de escritorio.
//!
//!     nt-server --db timetracker.db --addr 127.0.0.1:47611 --web frontend/dist [--demo]
//!     nt-server --db "postgresql://...supabase..." --addr 0.0.0.0:8080
use std::sync::Arc;

fn arg(args: &[String], name: &str) -> Option<String> {
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).cloned()
}

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    tracing_subscriber::fmt().with_env_filter(tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into())).init();
    let args: Vec<String> = std::env::args().collect();
    let db_url = arg(&args, "--db")
        .or_else(|| std::env::var("SUPABASE_DB_URL").ok())
        .or_else(|| std::env::var("TT_DB").ok())
        .unwrap_or_else(|| "timetracker.db".into());
    let addr = arg(&args, "--addr").unwrap_or_else(|| "127.0.0.1:47611".into());
    let web = arg(&args, "--web").map(std::path::PathBuf::from);
    // con Supabase/PostgreSQL arranca aunque la base no responda y se reconecta sola
    let state = if nt_core::db::is_postgres_url(&db_url) {
        Arc::new(nt_core::api::AppState::lazy(&db_url))
    } else {
        Arc::new(nt_core::api::AppState::new(nt_core::open_db(&db_url, true).map_err(|e| anyhow::anyhow!("{e}"))?))
    };
    if args.iter().any(|a| a == "--demo") {
        match state.with(|db| nt_core::demo::load_demo_day(db, &nt_core::time::today())) {
            Ok(()) => tracing::info!("jornada de ejemplo cargada"),
            Err(e) => tracing::warn!("no se cargó la jornada de ejemplo: {e}"),
        }
    }
    nt_core::api::serve(state, &addr, web).await
}
