use std::fmt;

/// Error del motor: de negocio (con código HTTP) o de base de datos.
#[derive(Debug)]
pub enum Error {
    /// Regla de negocio o permiso: mensaje para el usuario y código HTTP.
    Op(String, u16),
    /// Error de base de datos o de E/S.
    Db(String),
}

pub type R<T> = Result<T, Error>;

impl Error {
    pub fn op(msg: impl Into<String>, status: u16) -> Error {
        Error::Op(msg.into(), status)
    }
    pub fn bad(msg: impl Into<String>) -> Error {
        Error::Op(msg.into(), 400)
    }
    pub fn status(&self) -> u16 {
        match self {
            Error::Op(_, s) => *s,
            Error::Db(_) => 500,
        }
    }
    pub fn message(&self) -> String {
        match self {
            Error::Op(m, _) => m.clone(),
            Error::Db(m) => m.clone(),
        }
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.message())
    }
}

impl std::error::Error for Error {}

impl From<rusqlite::Error> for Error {
    fn from(e: rusqlite::Error) -> Self {
        Error::Db(e.to_string())
    }
}

impl From<postgres::Error> for Error {
    fn from(e: postgres::Error) -> Self {
        Error::Db(e.to_string())
    }
}

impl From<serde_json::Error> for Error {
    fn from(e: serde_json::Error) -> Self {
        Error::Db(e.to_string())
    }
}

impl From<std::io::Error> for Error {
    fn from(e: std::io::Error) -> Self {
        Error::Db(e.to_string())
    }
}
