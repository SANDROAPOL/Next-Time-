//! Capa de datos única para SQLite (local / pruebas) y PostgreSQL (Supabase).
//!
//! Todo el SQL del motor se escribe una sola vez con marcadores `?`.
//! En PostgreSQL cada `?` se traduce a `$n` con conversión explícita según el tipo del
//! valor (`$1::BIGINT`, `$2::TEXT`…), y los `NULL` se insertan como literal. Así el mismo
//! SQL funciona con columnas INTEGER/SERIAL del esquema de Supabase sin errores de tipos.

use crate::error::{Error, R};
use serde_json::{Map, Value as Json};
use std::sync::Arc;

/// Valor de una celda o parámetro.
#[derive(Debug, Clone, PartialEq)]
pub enum Val {
    Null,
    Int(i64),
    Real(f64),
    Text(String),
}

impl Val {
    pub fn as_i64(&self) -> Option<i64> {
        match self {
            Val::Int(i) => Some(*i),
            Val::Real(f) => Some(*f as i64),
            Val::Text(s) => s.trim().parse().ok(),
            Val::Null => None,
        }
    }
    pub fn as_f64(&self) -> Option<f64> {
        match self {
            Val::Int(i) => Some(*i as f64),
            Val::Real(f) => Some(*f),
            Val::Text(s) => s.trim().parse().ok(),
            Val::Null => None,
        }
    }
    pub fn as_str(&self) -> Option<String> {
        match self {
            Val::Text(s) => Some(s.clone()),
            Val::Int(i) => Some(i.to_string()),
            Val::Real(f) => Some(f.to_string()),
            Val::Null => None,
        }
    }
    pub fn to_json(&self) -> Json {
        match self {
            Val::Null => Json::Null,
            Val::Int(i) => Json::from(*i),
            Val::Real(f) => serde_json::Number::from_f64(*f).map(Json::Number).unwrap_or(Json::Null),
            Val::Text(s) => Json::String(s.clone()),
        }
    }
}

impl From<i64> for Val {
    fn from(v: i64) -> Self {
        Val::Int(v)
    }
}
impl From<i32> for Val {
    fn from(v: i32) -> Self {
        Val::Int(v as i64)
    }
}
impl From<usize> for Val {
    fn from(v: usize) -> Self {
        Val::Int(v as i64)
    }
}
impl From<bool> for Val {
    fn from(v: bool) -> Self {
        Val::Int(v as i64)
    }
}
impl From<f64> for Val {
    fn from(v: f64) -> Self {
        Val::Real(v)
    }
}
impl From<&str> for Val {
    fn from(v: &str) -> Self {
        Val::Text(v.to_string())
    }
}
impl From<String> for Val {
    fn from(v: String) -> Self {
        Val::Text(v)
    }
}
impl From<&String> for Val {
    fn from(v: &String) -> Self {
        Val::Text(v.clone())
    }
}
impl<T: Into<Val>> From<Option<T>> for Val {
    fn from(v: Option<T>) -> Self {
        v.map(Into::into).unwrap_or(Val::Null)
    }
}

/// Construye un `Vec<Val>` de parámetros: `p![a, b, c]`.
#[macro_export]
macro_rules! p {
    () => { Vec::<$crate::db::Val>::new() };
    ($($x:expr),+ $(,)?) => { vec![$($crate::db::Val::from($x)),+] };
}

/// Fila de resultado con acceso por nombre de columna.
#[derive(Debug, Clone)]
pub struct Row {
    cols: Arc<Vec<String>>,
    vals: Vec<Val>,
}

impl Row {
    fn idx(&self, name: &str) -> Option<usize> {
        self.cols.iter().position(|c| c == name)
    }
    pub fn val(&self, name: &str) -> &Val {
        static NULL: Val = Val::Null;
        self.idx(name).map(|i| &self.vals[i]).unwrap_or(&NULL)
    }
    pub fn at(&self, i: usize) -> &Val {
        &self.vals[i]
    }
    /// Entero opcional.
    pub fn oi(&self, name: &str) -> Option<i64> {
        self.val(name).as_i64()
    }
    /// Entero (0 si es NULL).
    pub fn i(&self, name: &str) -> i64 {
        self.oi(name).unwrap_or(0)
    }
    pub fn f(&self, name: &str) -> f64 {
        self.val(name).as_f64().unwrap_or(0.0)
    }
    /// Texto opcional.
    pub fn os(&self, name: &str) -> Option<String> {
        self.val(name).as_str()
    }
    /// Texto ("" si es NULL).
    pub fn s(&self, name: &str) -> String {
        self.os(name).unwrap_or_default()
    }
    pub fn has(&self, name: &str) -> bool {
        self.idx(name).is_some()
    }
    pub fn to_json(&self) -> Json {
        let mut m = Map::new();
        for (c, v) in self.cols.iter().zip(&self.vals) {
            m.insert(c.clone(), v.to_json());
        }
        Json::Object(m)
    }
}

enum Backend {
    Sqlite(rusqlite::Connection),
    Pg(postgres::Client),
}

pub struct Db {
    backend: Backend,
    tx_depth: u32,
    pub url: String,
}

pub fn is_postgres_url(url: &str) -> bool {
    let u = url.trim().to_ascii_lowercase();
    u.starts_with("postgres://") || u.starts_with("postgresql://") || (u.contains("host=") && u.contains("dbname="))
}

/// Traduce `?` a `$n` (respetando comillas) y prepara los parámetros con conversión explícita.
fn pg_translate(sql: &str, params: &[Val]) -> R<(String, Vec<Box<dyn postgres::types::ToSql + Sync>>)> {
    let mut out = String::with_capacity(sql.len() + params.len() * 10);
    let mut boxed: Vec<Box<dyn postgres::types::ToSql + Sync>> = Vec::new();
    let mut in_quote = false;
    let mut k = 0usize;
    for ch in sql.chars() {
        if ch == '\'' {
            in_quote = !in_quote;
            out.push(ch);
            continue;
        }
        if ch == '?' && !in_quote {
            let v = params
                .get(k)
                .ok_or_else(|| Error::Db(format!("faltan parámetros para la consulta: {sql}")))?;
            k += 1;
            match v {
                Val::Null => out.push_str("NULL"),
                Val::Int(i) => {
                    boxed.push(Box::new(*i));
                    out.push_str(&format!("${}::BIGINT", boxed.len()));
                }
                Val::Real(f) => {
                    boxed.push(Box::new(*f));
                    out.push_str(&format!("${}::FLOAT8", boxed.len()));
                }
                Val::Text(s) => {
                    boxed.push(Box::new(s.clone()));
                    out.push_str(&format!("${}::TEXT", boxed.len()));
                }
            }
            continue;
        }
        out.push(ch);
    }
    if k != params.len() {
        return Err(Error::Db(format!("sobran parámetros ({} de {}) en: {sql}", k, params.len())));
    }
    Ok((out, boxed))
}

fn pg_val(row: &postgres::Row, i: usize) -> Val {
    use postgres::types::Type;
    let ty = row.columns()[i].type_().clone();
    macro_rules! get {
        ($t:ty, $f:expr) => {
            match row.try_get::<_, Option<$t>>(i) {
                Ok(Some(v)) => $f(v),
                _ => Val::Null,
            }
        };
    }
    match ty {
        Type::INT2 => get!(i16, |v: i16| Val::Int(v as i64)),
        Type::INT4 => get!(i32, |v: i32| Val::Int(v as i64)),
        Type::INT8 => get!(i64, Val::Int),
        Type::FLOAT4 => get!(f32, |v: f32| Val::Real(v as f64)),
        Type::FLOAT8 => get!(f64, Val::Real),
        Type::BOOL => get!(bool, |v: bool| Val::Int(v as i64)),
        _ => get!(String, Val::Text),
    }
}

fn sq_val(v: rusqlite::types::ValueRef<'_>) -> Val {
    use rusqlite::types::ValueRef as V;
    match v {
        V::Null => Val::Null,
        V::Integer(i) => Val::Int(i),
        V::Real(f) => Val::Real(f),
        V::Text(t) => Val::Text(String::from_utf8_lossy(t).into_owned()),
        V::Blob(b) => Val::Text(String::from_utf8_lossy(b).into_owned()),
    }
}

fn sq_params(params: &[Val]) -> Vec<rusqlite::types::Value> {
    params
        .iter()
        .map(|v| match v {
            Val::Null => rusqlite::types::Value::Null,
            Val::Int(i) => rusqlite::types::Value::Integer(*i),
            Val::Real(f) => rusqlite::types::Value::Real(*f),
            Val::Text(s) => rusqlite::types::Value::Text(s.clone()),
        })
        .collect()
}

fn pg_connect(url: &str) -> R<postgres::Client> {
    let lower = url.to_ascii_lowercase();
    let local = lower.contains("@localhost") || lower.contains("@127.0.0.1") || lower.contains("host=/");
    if lower.contains("sslmode=disable") || (local && !lower.contains("sslmode=require")) {
        return Ok(postgres::Client::connect(url, postgres::NoTls)?);
    }
    let tls = native_tls::TlsConnector::builder()
        .build()
        .map_err(|e| Error::Db(format!("TLS: {e}")))?;
    let tls = postgres_native_tls::MakeTlsConnector::new(tls);
    Ok(postgres::Client::connect(url, tls)?)
}

impl Db {
    /// Abre `postgres://…` (Supabase) o un archivo SQLite (`:memory:` para pruebas).
    pub fn open(url: &str) -> R<Db> {
        let url = url.trim();
        let backend = if is_postgres_url(url) {
            Backend::Pg(pg_connect(url)?)
        } else {
            let c = if url.is_empty() || url == ":memory:" {
                rusqlite::Connection::open_in_memory()?
            } else {
                if let Some(parent) = std::path::Path::new(url).parent() {
                    if !parent.as_os_str().is_empty() {
                        let _ = std::fs::create_dir_all(parent);
                    }
                }
                rusqlite::Connection::open(url)?
            };
            c.busy_timeout(std::time::Duration::from_secs(10))?;
            c.execute_batch("PRAGMA foreign_keys = ON; PRAGMA journal_mode = WAL;")?;
            Backend::Sqlite(c)
        };
        Ok(Db { backend, tx_depth: 0, url: url.to_string() })
    }

    pub fn is_pg(&self) -> bool {
        matches!(self.backend, Backend::Pg(_))
    }

    /// ¿Se perdió la conexión con el servidor (solo PostgreSQL)?
    pub fn is_closed(&self) -> bool {
        match &self.backend {
            Backend::Pg(c) => c.is_closed(),
            Backend::Sqlite(_) => false,
        }
    }

    /// Ejecuta un script con varias sentencias (sin parámetros).
    pub fn batch(&mut self, sql: &str) -> R<()> {
        match &mut self.backend {
            Backend::Sqlite(c) => Ok(c.execute_batch(sql)?),
            Backend::Pg(c) => Ok(c.batch_execute(sql)?),
        }
    }

    /// Ejecuta y devuelve el número de filas afectadas.
    pub fn exec(&mut self, sql: &str, params: Vec<Val>) -> R<u64> {
        match &mut self.backend {
            Backend::Sqlite(c) => {
                let mut st = c.prepare_cached(sql)?;
                let n = st.execute(rusqlite::params_from_iter(sq_params(&params)))?;
                Ok(n as u64)
            }
            Backend::Pg(c) => {
                let (q, b) = pg_translate(sql, &params)?;
                let refs: Vec<&(dyn postgres::types::ToSql + Sync)> = b.iter().map(|x| x.as_ref()).collect();
                Ok(c.execute(q.as_str(), &refs)?)
            }
        }
    }

    pub fn query(&mut self, sql: &str, params: Vec<Val>) -> R<Vec<Row>> {
        match &mut self.backend {
            Backend::Sqlite(c) => {
                let mut st = c.prepare_cached(sql)?;
                let cols: Arc<Vec<String>> = Arc::new(st.column_names().iter().map(|s| s.to_string()).collect());
                let n = cols.len();
                let mut rows = st.query(rusqlite::params_from_iter(sq_params(&params)))?;
                let mut out = Vec::new();
                while let Some(r) = rows.next()? {
                    let mut vals = Vec::with_capacity(n);
                    for i in 0..n {
                        vals.push(sq_val(r.get_ref(i)?));
                    }
                    out.push(Row { cols: cols.clone(), vals });
                }
                Ok(out)
            }
            Backend::Pg(c) => {
                let (q, b) = pg_translate(sql, &params)?;
                let refs: Vec<&(dyn postgres::types::ToSql + Sync)> = b.iter().map(|x| x.as_ref()).collect();
                let rows = c.query(q.as_str(), &refs)?;
                let cols: Arc<Vec<String>> = Arc::new(
                    rows.first()
                        .map(|r| r.columns().iter().map(|c| c.name().to_string()).collect())
                        .unwrap_or_default(),
                );
                Ok(rows
                    .iter()
                    .map(|r| Row { cols: cols.clone(), vals: (0..r.len()).map(|i| pg_val(r, i)).collect() })
                    .collect())
            }
        }
    }

    pub fn one(&mut self, sql: &str, params: Vec<Val>) -> R<Option<Row>> {
        Ok(self.query(sql, params)?.into_iter().next())
    }

    /// Primer valor entero de la primera fila (0 si no hay).
    pub fn scalar_i64(&mut self, sql: &str, params: Vec<Val>) -> R<i64> {
        Ok(self.one(sql, params)?.and_then(|r| r.at(0).as_i64()).unwrap_or(0))
    }

    /// `INSERT … RETURNING id` en ambos motores.
    pub fn insert_id(&mut self, sql: &str, params: Vec<Val>) -> R<i64> {
        let q = format!("{} RETURNING id", sql.trim().trim_end_matches(';'));
        self.one(&q, params)?
            .and_then(|r| r.at(0).as_i64())
            .ok_or_else(|| Error::Db("INSERT … RETURNING id no devolvió fila".into()))
    }

    /// Ejecuta `f` dentro de una transacción (anidable: solo la exterior confirma).
    pub fn tx<T>(&mut self, f: impl FnOnce(&mut Db) -> R<T>) -> R<T> {
        if self.tx_depth > 0 {
            self.tx_depth += 1;
            let r = f(self);
            self.tx_depth -= 1;
            return r;
        }
        self.batch("BEGIN")?;
        self.tx_depth = 1;
        let r = f(self);
        self.tx_depth = 0;
        match r {
            Ok(v) => {
                self.batch("COMMIT")?;
                Ok(v)
            }
            Err(e) => {
                let _ = self.batch("ROLLBACK");
                Err(e)
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn translate_respects_quotes_and_nulls() {
        let (q, b) = pg_translate(
            "SELECT * FROM t WHERE a = ? AND b = '?' AND c = ? AND d = ?",
            &[Val::Int(1), Val::Null, Val::Text("x".into())],
        )
        .unwrap();
        assert_eq!(q, "SELECT * FROM t WHERE a = $1::BIGINT AND b = '?' AND c = NULL AND d = $2::TEXT");
        assert_eq!(b.len(), 2);
        assert!(pg_translate("SELECT ?", &[]).is_err());
    }

    #[test]
    fn sqlite_roundtrip() {
        let mut db = Db::open(":memory:").unwrap();
        db.batch("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT, n REAL)").unwrap();
        let id = db.insert_id("INSERT INTO t(name, n) VALUES (?, ?)", p!["á", 1.5]).unwrap();
        let r = db.one("SELECT * FROM t WHERE id = ?", p![id]).unwrap().unwrap();
        assert_eq!(r.s("name"), "á");
        assert_eq!(r.f("n"), 1.5);
        assert_eq!(r.oi("missing"), None);
        let err: R<()> = db.tx(|db| {
            db.exec("INSERT INTO t(name) VALUES (?)", p!["b"])?;
            Err(Error::op("falla", 400))
        });
        assert!(err.is_err());
        assert_eq!(db.scalar_i64("SELECT COUNT(*) FROM t", p![]).unwrap(), 1);
    }
}
