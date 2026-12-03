//! Cola local cifrada (AES-256-GCM) por usuario: guarda eventos e inactividad mientras
//! no hay conexión con la base central y se vacía al sincronizar.
//! En Windows la llave se protege además con DPAPI (solo la descifra ese usuario de Windows).

use aes_gcm::aead::{Aead, KeyInit};
use aes_gcm::{Aes256Gcm, Nonce};
use anyhow::{anyhow, Context, Result};
use base64::Engine;
use nt_core::db::Db;
use nt_core::p;
use serde_json::Value;
use std::path::Path;

pub struct Queue {
    db: Db,
    cipher: Aes256Gcm,
}

const B64: base64::engine::GeneralPurpose = base64::engine::general_purpose::STANDARD;

fn load_or_create_key(path: &Path) -> Result<[u8; 32]> {
    if let Ok(raw) = std::fs::read(path) {
        let plain = crate::protect::unprotect(&raw).context("no se pudo abrir la llave de la cola")?;
        return plain.try_into().map_err(|_| anyhow!("llave de cola inválida"));
    }
    let key: [u8; 32] = rand::random();
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir)?;
    }
    std::fs::write(path, crate::protect::protect(&key)?)?;
    Ok(key)
}

impl Queue {
    pub fn open(db_path: &Path, key_path: &Path) -> Result<Queue> {
        let key = load_or_create_key(key_path)?;
        let mut db = Db::open(&db_path.to_string_lossy()).map_err(|e| anyhow!("{e}"))?;
        db.batch(
            "CREATE TABLE IF NOT EXISTS queue (
                 id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL,
                 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)",
        )
        .map_err(|e| anyhow!("{e}"))?;
        Ok(Queue { db, cipher: Aes256Gcm::new_from_slice(&key).expect("llave de 32 bytes") })
    }

    fn seal(&self, v: &Value) -> Result<String> {
        let nonce: [u8; 12] = rand::random();
        let ct = self
            .cipher
            .encrypt(Nonce::from_slice(&nonce), v.to_string().as_bytes())
            .map_err(|_| anyhow!("no se pudo cifrar"))?;
        let mut buf = nonce.to_vec();
        buf.extend(ct);
        Ok(B64.encode(buf))
    }

    fn open_payload(&self, s: &str) -> Result<Value> {
        let raw = B64.decode(s)?;
        if raw.len() < 13 {
            return Err(anyhow!("registro de cola corrupto"));
        }
        let (nonce, ct) = raw.split_at(12);
        let pt = self.cipher.decrypt(Nonce::from_slice(nonce), ct).map_err(|_| anyhow!("no se pudo descifrar"))?;
        Ok(serde_json::from_slice(&pt)?)
    }

    /// Guarda (o reemplaza) un elemento; `item["id"]` es la llave.
    pub fn put(&mut self, kind: &str, item: &Value) -> Result<()> {
        let id = item["id"].as_str().ok_or_else(|| anyhow!("el elemento no tiene id"))?.to_string();
        let payload = self.seal(item)?;
        self.db
            .exec(
                "INSERT INTO queue(id, kind, payload) VALUES (?, ?, ?)
                 ON CONFLICT(id) DO UPDATE SET payload = EXCLUDED.payload",
                p![id, kind, payload],
            )
            .map_err(|e| anyhow!("{e}"))?;
        Ok(())
    }

    pub fn get(&mut self, id: &str) -> Result<Option<Value>> {
        let row = self.db.one("SELECT payload FROM queue WHERE id = ?", p![id]).map_err(|e| anyhow!("{e}"))?;
        row.map(|r| self.open_payload(&r.s("payload"))).transpose()
    }

    /// Elementos de un tipo en orden de llegada (máximo `limit`).
    pub fn peek(&mut self, kind: &str, limit: usize) -> Result<Vec<Value>> {
        let rows = self
            .db
            .query("SELECT payload FROM queue WHERE kind = ? ORDER BY rowid LIMIT ?", p![kind, limit as i64])
            .map_err(|e| anyhow!("{e}"))?;
        rows.iter().map(|r| self.open_payload(&r.s("payload"))).collect()
    }

    pub fn remove(&mut self, ids: &[String]) -> Result<()> {
        for id in ids {
            self.db.exec("DELETE FROM queue WHERE id = ?", p![id]).map_err(|e| anyhow!("{e}"))?;
        }
        Ok(())
    }

    pub fn count(&mut self) -> usize {
        self.db.scalar_i64("SELECT COUNT(*) FROM queue", p![]).unwrap_or(0) as usize
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn encrypted_roundtrip_and_persistence() {
        let dir = tempfile::tempdir().unwrap();
        let (qp, kp) = (dir.path().join("queue.db"), dir.path().join("agent.key"));
        {
            let mut q = Queue::open(&qp, &kp).unwrap();
            q.put("event", &json!({"id": "a", "window_title": "Nómina SECRETA BS"})).unwrap();
            q.put("idle", &json!({"id": "b", "start": "x"})).unwrap();
            assert_eq!(q.count(), 2);
        }
        // el título no queda en texto plano en el archivo
        let raw = std::fs::read(&qp).unwrap();
        assert!(!String::from_utf8_lossy(&raw).contains("SECRETA"));
        let mut q = Queue::open(&qp, &kp).unwrap();
        assert_eq!(q.peek("event", 10).unwrap()[0]["window_title"], "Nómina SECRETA BS");
        q.remove(&["a".into()]).unwrap();
        assert_eq!(q.count(), 1);
        assert!(q.get("b").unwrap().is_some());
    }
}
