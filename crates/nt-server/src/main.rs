//! Servidor de Next Time: API + panel web. Útil para un servidor central del despacho
//! o para desarrollar el frontend sin la app de escritorio.
//!
//!     nt-server --db timetracker.db --addr 127.0.0.1:47611 --web frontend/dist [--demo]
//!     nt-server --db "postgresql://...supabase..." --addr 0.0.0.0:8080
use std::sync::{Arc, Mutex};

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
    let mut db = nt_core::open_db(&db_url, true).map_err(|e| anyhow::anyhow!("{e}"))?;
    if args.iter().any(|a| a == "--demo") {
        nt_core::demo::load_demo_day(&mut db, &nt_core::time::today()).map_err(|e| anyhow::anyhow!("{e}"))?;
        tracing::info!("jornada de ejemplo cargada");
    }
    let state = Arc::new(nt_core::api::AppState { db: Mutex::new(db) });
    nt_core::api::serve(state, &addr, web).await
}
