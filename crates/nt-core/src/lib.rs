//! Next Time: motor del Time Tracker para despachos contables.
//!
//! * `db`: SQLite local o PostgreSQL (Supabase) con el mismo SQL.
//! * `classifier` y `consolidation`: detección de cliente/proceso y englobe.
//! * `service`: reglas de negocio (roles, bandeja, Corte de Día, login, reuniones…).
//! * `api`: API HTTP que consume el frontend.
pub mod api;
pub mod classifier;
pub mod consolidation;
pub mod db;
pub mod demo;
pub mod error;
pub mod service;
pub mod store;
pub mod time;

pub use axum;
pub use error::{Error, R};

/// Abre la base de datos y la deja lista (esquema, migraciones y datos demo).
pub fn open_db(url: &str, seed: bool) -> R<db::Db> {
    let mut db = db::Db::open(url)?;
    store::init_db(&mut db, seed)?;
    Ok(db)
}
