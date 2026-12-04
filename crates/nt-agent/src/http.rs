//! Destino por HTTP: el agente manda la cola a un servidor central de Next Time
//! (`nt-server`), así la contraseña de la base nunca vive en la computadora del contador.
use crate::agent::Sink;
use anyhow::{anyhow, Result};
use nt_core::service::AgentEvent;
use serde_json::{json, Value};
use std::time::Duration;

pub struct HttpSink {
    pub base: String,
    pub token: String,
    agent: ureq::Agent,
}

impl HttpSink {
    pub fn new(base: &str, token: &str) -> HttpSink {
        HttpSink {
            base: base.trim_end_matches('/').to_string(),
            token: token.to_string(),
            agent: ureq::AgentBuilder::new().timeout(Duration::from_secs(20)).build(),
        }
    }

    fn post(&self, path: &str, body: Value) -> Result<Value> {
        self.agent
            .post(&format!("{}{path}", self.base))
            .set("Authorization", &format!("Bearer {}", self.token))
            .send_json(body)
            .map_err(|e| anyhow!("{path}: {e}"))?
            .into_json()
            .map_err(|e| anyhow!("{path}: {e}"))
    }

    fn get(&self, path: &str) -> Result<Value> {
        self.agent
            .get(&format!("{}{path}", self.base))
            .set("Authorization", &format!("Bearer {}", self.token))
            .call()
            .map_err(|e| anyhow!("{path}: {e}"))?
            .into_json()
            .map_err(|e| anyhow!("{path}: {e}"))
    }
}

impl Sink for HttpSink {
    fn send_events(&self, events: &[AgentEvent]) -> Result<()> {
        let evs: Vec<Value> = events
            .iter()
            .map(|e| {
                json!({"id": e.id, "start": e.start, "end": e.end, "process_name": e.process_name,
                       "window_title": e.window_title, "file_path": e.file_path, "url": e.url})
            })
            .collect();
        self.post("/api/agent/events", json!({"events": evs})).map(|_| ())
    }
    fn send_idle(&self, item: &Value) -> Result<()> {
        let mut body = item.clone();
        if let Some(real) = item["agent_idle_id"].as_str() {
            body["id"] = json!(real);
        }
        self.post("/api/agent/idle", body).map(|_| ())
    }
    fn catalog(&self) -> Result<Value> {
        let clients: Vec<Value> = self
            .get("/api/clients")?
            .as_array()
            .map(|a| a.iter().filter(|c| c["active"] != 0).map(|c| json!({"id": c["id"], "name": c["name"]})).collect())
            .unwrap_or_default();
        Ok(json!({"clients": clients, "processes": self.get("/api/processes")?}))
    }
    fn pending_cut_days(&self, _today: &str) -> Result<Vec<String>> {
        let r = self.get("/api/cuts/pending")?;
        Ok(r["days"].as_array().map(|a| a.iter().filter_map(|d| d.as_str().map(String::from)).collect()).unwrap_or_default())
    }
}

/// GET con sesión (para identificar al usuario contra un servidor central).
pub fn get_json(url: &str, token: &str) -> Result<Value> {
    ureq::AgentBuilder::new()
        .timeout(Duration::from_secs(15))
        .build()
        .get(url)
        .set("Authorization", &format!("Bearer {token}"))
        .call()
        .map_err(|e| anyhow!("{url}: {e}"))?
        .into_json()
        .map_err(|e| anyhow!("{url}: {e}"))
}
