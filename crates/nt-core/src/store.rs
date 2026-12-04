//! Esquema, migraciones, datos demo y consultas básicas (usuarios, clientes, ajustes,
//! reglas aprendidas, cierres de día y bitácora).

use crate::db::{Db, Row, Val};
use crate::error::R;
use crate::p;
use chrono::Utc;
use hmac::Hmac;
use serde_json::{json, Value as Json};
use sha2::Sha256;
use std::collections::BTreeMap;

const SQLITE_SCHEMA: &str = include_str!("../sql/sqlite.sql");
const POSTGRES_SCHEMA: &str = include_str!("../sql/postgres.sql");

pub const DEFAULT_SETTINGS: &[(&str, &str)] = &[
    ("idle_threshold_minutes", "5"),
    ("context_window_minutes", "5"),
    ("sample_seconds", "2"),
    ("dead_time_min_minutes", "10"),
    ("max_recoverable_idle_minutes", "240"),
];

/// Contraseña de los usuarios demo (se guarda con hash PBKDF2).
pub const DEMO_PASSWORD: &str = "NextTime123!";

// (id, username, nombre, rol, token, costo/hora, correo)
const DEMO_USERS: &[(i64, &str, &str, &str, &str, f64, &str)] = &[
    (1, "contador", "Ana López", "contador", "demo-ana", 180.0, "ana@despacho.mx"),
    (2, "coordinador", "Carlos Ruiz", "coordinador", "demo-carlos", 220.0, "carlos@despacho.mx"),
    (3, "admin", "Administrador", "admin", "demo-admin", 0.0, "admin@despacho.mx"),
];

struct DemoClient {
    id: i64,
    name: &'static str,
    razon: &'static str,
    rfc: &'static str,
    empresas: &'static [&'static str],
    paths: &'static [&'static str],
    keywords: &'static [&'static str],
    rate: f64,
}

const DEMO_CLIENTS: &[DemoClient] = &[
    DemoClient {
        id: 1,
        name: "BS Ecológico",
        razon: "BS ECOLOGICO SA DE CV",
        rfc: "BEC150312AB1",
        empresas: &["04"],
        paths: &[r"Z:\Despacho\Clientes\BS_ECOLOGICO"],
        keywords: &["BS", "BS Ecologico", "Ecologico"],
        rate: 650.0,
    },
    DemoClient {
        id: 2,
        name: "Planeta Verde",
        razon: "PLANETA VERDE DISTRIBUCIONES SA DE CV",
        rfc: "PVD180901QW3",
        empresas: &["07"],
        paths: &[r"Z:\Despacho\Clientes\PLANETA_VERDE"],
        keywords: &["Planeta", "PVD"],
        rate: 550.0,
    },
    DemoClient {
        id: 3,
        name: "Renacido Construcciones",
        razon: "RENACIDO CONSTRUCCIONES S DE RL DE CV",
        rfc: "RCO200115TT8",
        empresas: &["11"],
        paths: &[r"Z:\Despacho\Clientes\RENACIDO"],
        keywords: &["Renacido", "RCO"],
        rate: 600.0,
    },
    DemoClient {
        id: 4,
        name: "Ferretera del Norte",
        razon: "FERRETERA DEL NORTE SA DE CV",
        rfc: "FNO990707KL2",
        empresas: &["02"],
        paths: &[r"Z:\Despacho\Clientes\FERRETERA_NORTE", "/Volumes/Despacho/Clientes/FERRETERA_NORTE"],
        keywords: &["Ferretera", "FerreNorte"],
        rate: 500.0,
    },
];

/// Marca de tiempo UTC ISO-8601 (mismo formato que la versión en Python).
pub fn now_iso() -> String {
    Utc::now().format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
}

// ---------------------------------------------------------------- contraseñas
/// PBKDF2-SHA256, 200 000 iteraciones: `pbkdf2$<iter>$<salt hex>$<hash hex>` (compatible con Python).
pub fn hash_password(password: &str) -> String {
    let salt: [u8; 16] = rand::random();
    hash_with_salt(password, &salt, 200_000)
}

fn hash_with_salt(password: &str, salt: &[u8], iters: u32) -> String {
    let mut out = [0u8; 32];
    pbkdf2::pbkdf2::<Hmac<Sha256>>(password.as_bytes(), salt, iters, &mut out).expect("pbkdf2");
    format!("pbkdf2${}${}${}", iters, hex::encode(salt), hex::encode(out))
}

pub fn check_password(password: &str, stored: Option<&str>) -> bool {
    let (Some(stored), false) = (stored, password.is_empty()) else { return false };
    let parts: Vec<&str> = stored.split('$').collect();
    if parts.len() != 4 || parts[0] != "pbkdf2" {
        return false;
    }
    let (Ok(iters), Ok(salt)) = (parts[1].parse::<u32>(), hex::decode(parts[2])) else { return false };
    let candidate = hash_with_salt(password, &salt, iters);
    // comparación en tiempo constante
    let a = candidate.as_bytes();
    let b = stored.as_bytes();
    a.len() == b.len() && a.iter().zip(b).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

// ---------------------------------------------------------------- esquema
fn sqlite_cols(db: &mut Db, table: &str) -> R<Vec<String>> {
    Ok(db
        .query(&format!("PRAGMA table_info({table})"), p![])?
        .iter()
        .map(|r| r.s("name"))
        .collect())
}

fn migrate(db: &mut Db) -> R<()> {
    if db.is_pg() {
        db.batch(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS username TEXT;
             ALTER TABLE users ADD COLUMN IF NOT EXISTS active INTEGER NOT NULL DEFAULT 1;
             ALTER TABLE users ADD COLUMN IF NOT EXISTS email TEXT;
             ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash TEXT;
             ALTER TABLE users ADD COLUMN IF NOT EXISTS tour_done TEXT;
             ALTER TABLE clients ADD COLUMN IF NOT EXISTS hourly_rate DOUBLE PRECISION NOT NULL DEFAULT 0;
             ALTER TABLE idle_periods ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'agent';
             ALTER TABLE day_closures ADD COLUMN IF NOT EXISTS auto INTEGER NOT NULL DEFAULT 0;",
        )?;
    } else {
        let users = sqlite_cols(db, "users")?;
        for (col, ddl) in [
            ("username", "TEXT"),
            ("active", "INTEGER NOT NULL DEFAULT 1"),
            ("email", "TEXT"),
            ("password_hash", "TEXT"),
            ("tour_done", "TEXT"),
        ] {
            if !users.iter().any(|c| c == col) {
                db.batch(&format!("ALTER TABLE users ADD COLUMN {col} {ddl}"))?;
            }
        }
        if !sqlite_cols(db, "clients")?.iter().any(|c| c == "hourly_rate") {
            db.batch("ALTER TABLE clients ADD COLUMN hourly_rate REAL NOT NULL DEFAULT 0")?;
        }
        if !sqlite_cols(db, "day_closures")?.iter().any(|c| c == "auto") {
            db.batch("ALTER TABLE day_closures ADD COLUMN auto INTEGER NOT NULL DEFAULT 0")?;
        }
        if !sqlite_cols(db, "idle_periods")?.iter().any(|c| c == "source") {
            db.batch("ALTER TABLE idle_periods ADD COLUMN source TEXT NOT NULL DEFAULT 'agent'")?;
        }
    }
    db.batch("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email ON users(email)")?;
    Ok(())
}

fn reset_pg_sequences(db: &mut Db) -> R<()> {
    if !db.is_pg() {
        return Ok(());
    }
    for t in ["users", "clients"] {
        db.batch(&format!(
            "SELECT setval(pg_get_serial_sequence('{t}', 'id'), COALESCE((SELECT MAX(id) FROM {t}), 1), (SELECT COUNT(*) > 0 FROM {t}))"
        ))?;
    }
    Ok(())
}

fn seed_demo_login_and_rates(db: &mut Db) -> R<()> {
    for (id, _, _, _, token, _, email) in DEMO_USERS {
        // Solo el usuario demo original (mismo id y token demo), nunca usuarios reales.
        db.exec(
            "UPDATE users SET email = ? WHERE id = ? AND token = ? AND (email IS NULL OR email = '')",
            p![*email, *id, *token],
        )?;
        db.exec(
            "UPDATE users SET password_hash = ? WHERE id = ? AND token = ? AND (password_hash IS NULL OR password_hash = '')",
            p![hash_password(DEMO_PASSWORD), *id, *token],
        )?;
    }
    for c in DEMO_CLIENTS {
        db.exec(
            "UPDATE clients SET hourly_rate = ? WHERE id = ? AND rfc = ? AND hourly_rate = 0",
            p![c.rate, c.id, c.rfc],
        )?;
    }
    Ok(())
}

pub fn seed_demo(db: &mut Db) -> R<()> {
    for (id, username, name, role, token, cost, _) in DEMO_USERS {
        db.exec(
            "INSERT INTO users(id, username, name, role, token, hourly_cost, active) VALUES (?, ?, ?, ?, ?, ?, 1)
             ON CONFLICT DO NOTHING",
            p![*id, *username, *name, *role, *token, *cost],
        )?;
    }
    for c in DEMO_CLIENTS {
        db.exec(
            "INSERT INTO clients(id, name, razon_social, rfc, aspel_empresas, paths, keywords, active)
             VALUES (?, ?, ?, ?, ?, ?, ?, 1) ON CONFLICT DO NOTHING",
            p![
                c.id,
                c.name,
                c.razon,
                c.rfc,
                serde_json::to_string(c.empresas)?,
                serde_json::to_string(c.paths)?,
                serde_json::to_string(c.keywords)?
            ],
        )?;
    }
    seed_demo_login_and_rates(db)?;
    reset_pg_sequences(db)
}

/// Crea el esquema, aplica migraciones seguras y siembra ajustes y datos demo.
pub fn init_db(db: &mut Db, seed: bool) -> R<()> {
    let schema = if db.is_pg() { POSTGRES_SCHEMA } else { SQLITE_SCHEMA };
    db.batch(schema)?;
    migrate(db)?;
    for (k, v) in DEFAULT_SETTINGS {
        db.exec(
            "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
            p![*k, *v],
        )?;
    }
    if seed {
        if db.scalar_i64("SELECT COUNT(*) FROM users", p![])? == 0 {
            seed_demo(db)?;
        } else {
            seed_demo_login_and_rates(db)?;
        }
    }
    // los tokens fijos de la versión Python (demo-ana, demo-admin…) dejaban entrar sin
    // contraseña: se reemplazan por valores aleatorios; solo vale el login
    for r in db.query("SELECT id FROM users WHERE token LIKE 'demo-%'", p![])? {
        let random = hex::encode(rand::random::<[u8; 24]>());
        db.exec("UPDATE users SET token = ? WHERE id = ?", p![random, r.i("id")])?;
    }
    Ok(())
}

// ---------------------------------------------------------------- consultas
pub fn get_settings(db: &mut Db) -> R<BTreeMap<String, String>> {
    let mut out: BTreeMap<String, String> =
        DEFAULT_SETTINGS.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect();
    for r in db.query("SELECT key, value FROM settings", p![])? {
        out.insert(r.s("key"), r.s("value"));
    }
    Ok(out)
}

pub fn setting_f64(s: &BTreeMap<String, String>, key: &str, default: f64) -> f64 {
    s.get(key).and_then(|v| v.parse().ok()).unwrap_or(default)
}

#[derive(Debug, Clone)]
pub struct Client {
    pub id: i64,
    pub name: String,
    pub razon_social: String,
    pub rfc: String,
    pub aspel_empresas: Vec<String>,
    pub paths: Vec<String>,
    pub keywords: Vec<String>,
    pub active: bool,
    pub hourly_rate: f64,
}

fn json_list(v: &Val) -> Vec<String> {
    match v {
        Val::Text(s) => serde_json::from_str::<Vec<Json>>(s)
            .unwrap_or_default()
            .into_iter()
            .map(|x| match x {
                Json::String(s) => s,
                other => other.to_string(),
            })
            .collect(),
        _ => Vec::new(),
    }
}

impl Client {
    fn from_row(r: &Row) -> Client {
        Client {
            id: r.i("id"),
            name: r.s("name"),
            razon_social: r.s("razon_social"),
            rfc: r.s("rfc"),
            aspel_empresas: json_list(r.val("aspel_empresas")),
            paths: json_list(r.val("paths")),
            keywords: json_list(r.val("keywords")),
            active: r.i("active") != 0,
            hourly_rate: r.f("hourly_rate"),
        }
    }
    pub fn to_json(&self) -> Json {
        json!({
            "id": self.id, "name": self.name, "razon_social": self.razon_social, "rfc": self.rfc,
            "aspel_empresas": self.aspel_empresas, "paths": self.paths, "keywords": self.keywords,
            "active": if self.active { 1 } else { 0 }, "hourly_rate": self.hourly_rate,
        })
    }
}

pub fn load_clients(db: &mut Db, only_active: bool) -> R<Vec<Client>> {
    let q = format!(
        "SELECT * FROM clients{} ORDER BY name",
        if only_active { " WHERE active = 1" } else { "" }
    );
    Ok(db.query(&q, p![])?.iter().map(Client::from_row).collect())
}

#[derive(Debug, Clone)]
pub struct User {
    pub id: i64,
    pub username: String,
    pub name: String,
    pub role: String,
    pub token: String,
    pub hourly_cost: f64,
    pub active: bool,
    pub email: Option<String>,
    pub password_hash: Option<String>,
    /// Tutorial de bienvenida ya visto: "<rol>:<versión>" (vacío si nunca lo vio).
    pub tour_done: String,
}

impl User {
    pub fn from_row(r: &Row) -> User {
        User {
            id: r.i("id"),
            username: r.s("username"),
            name: r.s("name"),
            role: r.s("role"),
            token: r.s("token"),
            hourly_cost: r.f("hourly_cost"),
            active: r.oi("active").unwrap_or(1) != 0,
            email: r.os("email").filter(|e| !e.is_empty()),
            password_hash: r.os("password_hash"),
            tour_done: r.os("tour_done").unwrap_or_default(),
        }
    }
    pub fn is_manager(&self) -> bool {
        self.role == "coordinador" || self.role == "admin"
    }
    pub fn is_admin(&self) -> bool {
        self.role == "admin"
    }
    /// Datos públicos (sin token ni contraseña).
    pub fn public_json(&self) -> Json {
        json!({"id": self.id, "username": self.username, "name": self.name, "role": self.role,
               "email": self.email, "hourly_cost": self.hourly_cost, "active": self.active})
    }
}

pub fn load_users(db: &mut Db, only_active: bool) -> R<Vec<User>> {
    let q = format!(
        "SELECT * FROM users{} ORDER BY id",
        if only_active { " WHERE active = 1" } else { "" }
    );
    Ok(db.query(&q, p![])?.iter().map(User::from_row).collect())
}

pub fn get_user_by_token(db: &mut Db, token: &str) -> R<Option<User>> {
    if token.is_empty() {
        return Ok(None);
    }
    Ok(db
        .one("SELECT * FROM users WHERE token = ? AND active = 1", p![token])?
        .map(|r| User::from_row(&r)))
}

pub fn get_user_by_id(db: &mut Db, id: i64) -> R<Option<User>> {
    Ok(db.one("SELECT * FROM users WHERE id = ?", p![id])?.map(|r| User::from_row(&r)))
}

#[derive(Debug, Clone)]
pub struct LearnedRule {
    pub client_id: i64,
    pub process: String,
    pub confidence_hits: i64,
}

pub fn load_learned_rules(db: &mut Db) -> R<std::collections::HashMap<String, LearnedRule>> {
    Ok(db
        .query("SELECT * FROM learned_rules ORDER BY id", p![])?
        .iter()
        .map(|r| {
            (
                r.s("signature_hash"),
                LearnedRule { client_id: r.i("client_id"), process: r.s("process"), confidence_hits: r.i("confidence_hits") },
            )
        })
        .collect())
}

pub fn learned_rules_json(db: &mut Db) -> R<Vec<Json>> {
    Ok(db
        .query("SELECT * FROM learned_rules ORDER BY confidence_hits DESC, id", p![])?
        .iter()
        .map(Row::to_json)
        .collect())
}

pub fn upsert_learned_rule(
    db: &mut Db,
    hash: &str,
    sig_type: &str,
    preview: &str,
    client_id: i64,
    process: &str,
    created_by: Option<i64>,
) -> R<()> {
    db.exec(
        "INSERT INTO learned_rules(signature_hash, signature_type, pattern_preview, client_id, process,
                                   confidence_hits, created_by, updated_at)
         VALUES (?, ?, ?, ?, ?, 1, ?, ?)
         ON CONFLICT(signature_hash) DO UPDATE SET
             signature_type = EXCLUDED.signature_type,
             pattern_preview = EXCLUDED.pattern_preview,
             confidence_hits = CASE WHEN learned_rules.client_id = EXCLUDED.client_id
                                    THEN learned_rules.confidence_hits + 1 ELSE 1 END,
             client_id = EXCLUDED.client_id,
             process = EXCLUDED.process,
             created_by = COALESCE(EXCLUDED.created_by, learned_rules.created_by),
             updated_at = EXCLUDED.updated_at",
        p![hash, sig_type, preview, client_id, process, created_by, now_iso()],
    )?;
    Ok(())
}

pub fn is_day_closed(db: &mut Db, user_id: i64, day: &str) -> R<bool> {
    Ok(db.one("SELECT 1 FROM day_closures WHERE user_id = ? AND day = ?", p![user_id, day])?.is_some())
}

pub fn get_day_closure(db: &mut Db, user_id: i64, day: &str) -> R<Option<Json>> {
    Ok(db
        .one("SELECT * FROM day_closures WHERE user_id = ? AND day = ?", p![user_id, day])?
        .map(|r| r.to_json()))
}

/// ¿El día se cerró solo a las 23:59 y aún le falta al usuario completarlo?
pub fn is_auto_closed(db: &mut Db, user_id: i64, day: &str) -> R<bool> {
    Ok(db
        .one("SELECT auto FROM day_closures WHERE user_id = ? AND day = ?", p![user_id, day])?
        .is_some_and(|r| r.i("auto") != 0))
}

/// Registra (o actualiza) el cierre del día. `auto`: cierre automático de las 23:59.
#[allow(clippy::too_many_arguments)]
pub fn record_day_closure_at(db: &mut Db, user_id: i64, day: &str, by: i64, total: i64, notes: &str, closed_at: &str, auto: bool) -> R<Json> {
    db.exec(
        "INSERT INTO day_closures(user_id, day, closed_at, closed_by, total_seconds, notes, auto)
         VALUES (?, ?, ?, ?, ?, ?, ?)
         ON CONFLICT(user_id, day) DO UPDATE SET closed_at = EXCLUDED.closed_at,
             closed_by = EXCLUDED.closed_by, total_seconds = EXCLUDED.total_seconds, notes = EXCLUDED.notes,
             auto = EXCLUDED.auto",
        p![user_id, day, closed_at, by, total, notes, auto],
    )?;
    Ok(get_day_closure(db, user_id, day)?.unwrap_or(Json::Null))
}

/// Cierre hecho por una persona (corte manual o actualización de totales).
pub fn record_day_closure(db: &mut Db, user_id: i64, day: &str, by: i64, total: i64, notes: &str) -> R<Json> {
    db.exec(
        "INSERT INTO day_closures(user_id, day, closed_at, closed_by, total_seconds, notes)
         VALUES (?, ?, ?, ?, ?, ?)
         ON CONFLICT(user_id, day) DO UPDATE SET closed_at = EXCLUDED.closed_at,
             closed_by = EXCLUDED.closed_by, total_seconds = EXCLUDED.total_seconds, notes = EXCLUDED.notes",
        p![user_id, day, now_iso(), by, total, notes],
    )?;
    Ok(get_day_closure(db, user_id, day)?.unwrap_or(Json::Null))
}

pub fn audit(db: &mut Db, user_id: i64, action: &str, payload: Json) -> R<()> {
    db.exec(
        "INSERT INTO audit_log(user_id, action, payload, ts) VALUES (?, ?, ?, ?)",
        p![user_id, action, payload.to_string(), now_iso()],
    )?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn password_compatible_with_python_format() {
        let h = hash_password("secreta123");
        assert!(h.starts_with("pbkdf2$200000$"));
        assert!(check_password("secreta123", Some(&h)));
        assert!(!check_password("otra", Some(&h)));
        assert!(!check_password("x", None));
        // hash generado por core.db.hash_password (Python) con salt fijo 00..0f
        let py = "pbkdf2$200000$000102030405060708090a0b0c0d0e0f$3c134e4d5d161321e1989181a041b56ab5f6c3eede607e85791106365e2f07bf";
        assert!(check_password("NextTime123!", Some(py)));
        assert_eq!(hash_with_salt("NextTime123!", &(0u8..16).collect::<Vec<_>>(), 200_000), py);
    }

    #[test]
    fn init_seeds_demo() {
        let mut db = Db::open(":memory:").unwrap();
        init_db(&mut db, true).unwrap();
        init_db(&mut db, true).unwrap(); // idempotente
        let users = load_users(&mut db, true).unwrap();
        assert_eq!(users.len(), 3);
        assert_eq!(users[0].email.as_deref(), Some("ana@despacho.mx"));
        assert!(check_password(DEMO_PASSWORD, users[2].password_hash.as_deref()));
        let clients = load_clients(&mut db, true).unwrap();
        assert_eq!(clients.len(), 4);
        let pv = clients.iter().find(|c| c.id == 2).unwrap();
        assert_eq!(pv.aspel_empresas, vec!["07"]);
        assert_eq!(pv.hourly_rate, 550.0);
    }
}
