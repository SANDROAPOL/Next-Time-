//! Agente de escritorio de Next Time.
pub mod agent;
pub mod collector;
pub mod http;
#[cfg(any(target_os = "macos", test))]
pub mod macos;
mod protect;
pub mod queue;
#[cfg(windows)]
pub mod windows;

pub use agent::{Agent, AgentConfig, DirectSink, Signal, Sink};
pub use collector::{system_collector, Collector, WindowInfo};
pub use http::HttpSink;
pub use queue::Queue;

#[cfg(test)]
mod tests {
    //! Escenarios de tests/test_agent_rdp_offline.py con reloj y ventana simulados.
    use super::*;
    use chrono::{DateTime, Duration, FixedOffset};
    use std::sync::{Arc, Mutex};

    #[derive(Default)]
    struct FakeState {
        info: Option<WindowInfo>,
        idle: f64,
        paused: bool,
    }

    struct Fake(Arc<Mutex<FakeState>>);

    impl Collector for Fake {
        fn foreground(&mut self) -> Option<WindowInfo> {
            self.0.lock().unwrap().info.clone()
        }
        fn idle_seconds(&mut self) -> f64 {
            self.0.lock().unwrap().idle
        }
        fn session_paused(&mut self) -> bool {
            self.0.lock().unwrap().paused
        }
    }

    struct Rig {
        agent: Agent,
        fake: Arc<Mutex<FakeState>>,
        clock: Arc<Mutex<DateTime<FixedOffset>>>,
        _dir: tempfile::TempDir,
    }

    impl Rig {
        fn new(start: &str) -> Rig {
            let dir = tempfile::tempdir().unwrap();
            let q = Queue::open(&dir.path().join("q.db"), &dir.path().join("k")).unwrap();
            let fake = Arc::new(Mutex::new(FakeState::default()));
            let clock = Arc::new(Mutex::new(DateTime::parse_from_rfc3339(start).unwrap()));
            let c2 = clock.clone();
            let agent = Agent::new(AgentConfig::default(), Box::new(Fake(fake.clone())), q, Box::new(move || *c2.lock().unwrap()));
            Rig { agent, fake, clock, _dir: dir }
        }
        fn win(&self, proc_: &str, title: &str) {
            self.fake.lock().unwrap().info =
                Some(WindowInfo { process_name: proc_.into(), window_title: title.into(), ..Default::default() });
        }
        fn adv(&self, secs: i64) {
            *self.clock.lock().unwrap() += Duration::seconds(secs);
        }
        fn set(&self, ts: &str) {
            *self.clock.lock().unwrap() = DateTime::parse_from_rfc3339(ts).unwrap();
        }
        fn tick(&mut self) {
            self.agent.tick().unwrap();
        }
        /// Simula que Windows cerró la sesión (el proceso muere sin aviso) y se vuelve a abrir.
        fn kill_and_restart(&mut self) -> agent::Recovery {
            let dir = self._dir.path().to_path_buf();
            let q = Queue::open(&dir.join("q.db"), &dir.join("k")).unwrap();
            let c2 = self.clock.clone();
            let fresh = Agent::new(AgentConfig::default(), Box::new(Fake(self.fake.clone())), q, Box::new(move || *c2.lock().unwrap()));
            drop(std::mem::replace(&mut self.agent, fresh));
            self.agent.with_heartbeat(dir.join("heartbeat.json")).unwrap()
        }
        fn enable_heartbeat(&mut self) {
            let p = self._dir.path().join("heartbeat.json");
            assert_eq!(self.agent.with_heartbeat(p).unwrap(), agent::Recovery::Nothing);
        }
        fn events(&mut self) -> Vec<serde_json::Value> {
            self.agent.queue.peek("event", 1000).unwrap()
        }
        fn idles(&mut self) -> Vec<serde_json::Value> {
            self.agent.queue.peek("idle", 1000).unwrap()
        }
    }

    fn secs(v: &serde_json::Value) -> i64 {
        nt_core::time::seconds_between(v["start"].as_str().unwrap(), v["end"].as_str().unwrap())
    }

    #[test]
    fn window_changes_and_one_minute_chunks() {
        let mut r = Rig::new("2026-11-24T09:00:00-06:00");
        r.win("EXCEL.EXE", "Nómina BS.xlsx - Excel");
        r.tick();
        for _ in 0..3 {
            r.adv(40);
            r.tick();
        }
        r.win("NOI.exe", "Empresa 04 - BS");
        r.adv(30);
        r.tick();
        let ev = r.events();
        // corte al primer muestreo después de 1 min (80 s) y luego el cambio de ventana
        assert_eq!(ev.len(), 2, "{ev:?}");
        assert_eq!(secs(&ev[0]), 80);
        assert_eq!(secs(&ev[1]), 70);
        assert_eq!(ev[1]["window_title"], "Nómina BS.xlsx - Excel");
    }

    #[test]
    fn private_processes_lose_title() {
        let mut r = Rig::new("2026-11-24T09:00:00-06:00");
        r.win("KeePass.exe", "Banco personal - KeePass");
        r.tick();
        r.adv(60);
        r.win("EXCEL.EXE", "x");
        r.tick();
        let ev = r.events();
        assert_eq!(ev[0]["process_name"], "KeePass.exe");
        assert_eq!(ev[0]["window_title"], "");
    }

    #[test]
    fn idle_stops_clock_at_last_activity_and_queues_recoverable_period() {
        let mut r = Rig::new("2026-11-24T09:00:00-06:00");
        r.win("EXCEL.EXE", "a");
        r.tick();
        r.adv(600); // 10 min después; lleva 6 min sin tocar nada
        r.fake.lock().unwrap().idle = 360.0;
        r.tick();
        assert!(r.agent.is_idle());
        let ev = r.events();
        assert_eq!(secs(&ev[0]), 240); // solo 4 min reales de actividad
        r.adv(1200);
        r.fake.lock().unwrap().idle = 0.0;
        r.tick();
        let idles = r.idles();
        assert_eq!(idles.len(), 1);
        assert_eq!(secs(&idles[0]), 1560); // 26 min fuera de la pantalla
        assert!(r.agent.wants_sync());
    }

    #[test]
    fn rdp_microcut_recoverable_and_overnight_cutoff() {
        let mut r = Rig::new("2026-11-24T09:00:00-06:00");
        r.win("COI.exe", "Aspel-COI 10.0 - Empresa 04 - BS ECOLOGICO SA DE CV");
        r.tick();
        r.adv(360);
        r.fake.lock().unwrap().paused = true;
        r.tick();
        r.adv(45);
        r.fake.lock().unwrap().paused = false;
        r.tick();
        assert!(r.idles().is_empty(), "microcorte < 2 min se ignora");

        r.adv(60);
        r.fake.lock().unwrap().paused = true;
        r.tick();
        r.adv(180);
        r.fake.lock().unwrap().paused = false;
        r.tick();
        let idles = r.idles();
        assert_eq!(idles.len(), 1);
        assert_eq!(secs(&idles[0]), 180);

        r.adv(60);
        r.fake.lock().unwrap().paused = true;
        r.tick();
        r.adv(5 * 3600);
        r.fake.lock().unwrap().paused = false;
        r.tick();
        let idles = r.idles();
        assert_eq!(idles.len(), 2, "una pausa de 5 h el mismo día también es tiempo muerto");
        assert_eq!(secs(&idles[1]), 5 * 3600);

        // olvida cerrar sesión: 18:02 -> 08:30 del día siguiente
        r.set("2026-11-24T18:00:00-06:00");
        r.tick();
        r.adv(120);
        r.fake.lock().unwrap().idle = 300.0;
        r.tick();
        r.set("2026-11-25T08:30:00-06:00");
        r.fake.lock().unwrap().idle = 52_200.0;
        r.tick();
        r.fake.lock().unwrap().idle = 0.0;
        r.tick();
        assert_eq!(r.idles().len(), 2, "la noche no es tiempo muerto");
        // la noche no se registra: ningún evento termina después de las 18:02 ni cruza el día
        assert!(r.events().iter().all(|e| e["end"].as_str().unwrap() <= "2026-11-24T18:02:00-06:00"));
        assert!(r.agent.wants_sync());
    }

    #[test]
    fn events_are_split_at_midnight() {
        let mut r = Rig::new("2026-11-24T23:58:00-06:00");
        r.win("EXCEL.EXE", "a");
        r.tick();
        r.adv(240);
        r.tick();
        let ev = r.events();
        assert_eq!(ev.len(), 2);
        assert_eq!(ev[0]["end"], "2026-11-25T00:00:00-06:00");
        assert_eq!(secs(&ev[1]), 120);
    }

    #[test]
    fn logoff_mid_event_then_return_same_day_asks_what_happened() {
        let mut r = Rig::new("2026-11-24T09:00:00-06:00");
        r.enable_heartbeat();
        r.win("EXCEL.EXE", "Nómina BS.xlsx - Excel");
        r.tick();
        r.adv(50);
        r.tick(); // último latido a las 09:00:50; el evento aún no se guardaba
        assert!(r.events().is_empty());
        r.adv(40 * 60); // cerró sesión y regresó 40 min después
        let rec = r.kill_and_restart();
        assert_eq!(rec, agent::Recovery::Recovered(agent::PauseOutcome::Recoverable));
        let ev = r.events();
        assert_eq!(ev.len(), 1, "se recupera el tramo que no se había guardado");
        assert_eq!(secs(&ev[0]), 50);
        let idles = r.idles();
        assert_eq!(idles.len(), 1);
        assert_eq!(secs(&idles[0]), 40 * 60);
        assert!(r.agent.wants_sync(), "se pregunta al usuario en cuanto vuelve");
    }

    #[test]
    fn short_logoff_is_a_microcut_and_overnight_is_end_of_day() {
        let mut r = Rig::new("2026-11-24T17:58:00-06:00");
        r.enable_heartbeat();
        r.win("COI.exe", "Empresa 04");
        r.tick();
        r.adv(60);
        r.tick();
        r.adv(60);
        assert_eq!(r.kill_and_restart(), agent::Recovery::Recovered(agent::PauseOutcome::Microcut));
        assert!(r.idles().is_empty());
        r.win("COI.exe", "Empresa 04");
        r.tick();
        r.adv(30);
        r.tick();
        r.set("2026-11-25T08:30:00-06:00"); // apagó la computadora en la noche
        assert_eq!(r.kill_and_restart(), agent::Recovery::Recovered(agent::PauseOutcome::Cutoff));
        assert!(r.idles().is_empty(), "la noche no es tiempo muerto");
        assert!(r.agent.wants_sync(), "pide el Corte de Día pendiente");
        assert!(r.events().iter().all(|e| e["end"].as_str().unwrap() < "2026-11-25"));
    }

    #[test]
    fn logoff_while_idle_counts_from_last_real_activity() {
        let mut r = Rig::new("2026-11-24T09:00:00-06:00");
        r.enable_heartbeat();
        r.win("EXCEL.EXE", "a");
        r.tick();
        r.adv(600);
        r.fake.lock().unwrap().idle = 400.0; // inactivo desde 09:03:20
        r.tick();
        r.adv(600);
        r.tick();
        r.adv(1200); // se cerró la sesión estando inactivo; vuelve a las 09:40
        r.kill_and_restart();
        let idles = r.idles();
        assert_eq!(idles.len(), 1);
        assert_eq!(idles[0]["start"], "2026-11-24T09:03:20-06:00");
        assert_eq!(secs(&idles[0]), 36 * 60 + 40);
    }

    #[test]
    fn system_processes_do_not_cut_the_current_activity() {
        let mut r = Rig::new("2026-11-24T09:00:00-06:00");
        r.win("EXCEL.EXE", "Nómina BS.xlsx - Excel");
        r.tick();
        r.adv(20);
        r.win("SearchHost.exe", "Buscar");
        r.tick();
        r.adv(20);
        r.win("EXCEL.EXE", "Nómina BS.xlsx - Excel");
        r.tick();
        r.adv(10);
        r.agent.flush().unwrap();
        let ev = r.events();
        assert_eq!(ev.len(), 1, "{ev:?}");
        assert_eq!(secs(&ev[0]), 50);
        assert_eq!(ev[0]["process_name"], "EXCEL.EXE");
    }

    #[test]
    fn flush_closes_current_event() {
        let mut r = Rig::new("2026-11-24T09:00:00-06:00");
        r.win("EXCEL.EXE", "a");
        r.tick();
        r.adv(90);
        r.agent.flush().unwrap();
        assert_eq!(r.events().len(), 1);
        assert_eq!(secs(&r.events()[0]), 90);
    }

    #[test]
    fn idle_decision_taken_offline_travels_in_the_queue() {
        let state = Arc::new(nt_core::api::AppState::new(nt_core::open_db(":memory:", true).unwrap()));
        let token = state.with(|db| nt_core::service::login(db, "ana@despacho.mx", nt_core::store::DEMO_PASSWORD)).unwrap()["token"]
            .as_str()
            .unwrap()
            .to_string();
        let mut r = Rig::new("2026-11-24T09:00:00-06:00");
        r.win("NOI.exe", "Aspel-NOI 11.0 - Empresa 04 - BS ECOLOGICO SA DE CV");
        r.tick();
        r.adv(600);
        r.fake.lock().unwrap().idle = 400.0;
        r.tick();
        r.adv(1800);
        r.fake.lock().unwrap().idle = 0.0;
        r.tick();
        let Some(Signal::IdleNeedsDecision { local_id, minutes }) = r.agent.take_signals().into_iter().next() else {
            panic!("debía preguntar")
        };
        assert_eq!(minutes, 37);
        // sin conexión: el usuario responde y la respuesta se guarda en la cola cifrada
        let d = agent::IdleDecision { action: "reassign".into(), client_id: Some(2), process: Some(nt_core::classifier::LLAMADAS.into()), notes: Some("Llamada con Planeta".into()) };
        r.agent.decide_idle(&local_id, &d).unwrap();
        assert!(r.agent.sync(&DirectSink { state: state.clone(), token: "sin-red".into() }).is_err());
        // vuelve la conexión: se sube el periodo ya resuelto
        r.agent.sync(&DirectSink { state: state.clone(), token: token.clone() }).unwrap();
        let blocks = state.with(|db| nt_core::service::serialize_blocks(db, 1, "2026-11-24")).unwrap();
        let call = blocks.iter().find(|b| b["process"] == nt_core::classifier::LLAMADAS).expect("bloque de llamada");
        assert_eq!(call["client_id"], 2);
        assert_eq!(call["total_seconds"], 36 * 60 + 40);
        assert!(state.with(|db| nt_core::service::pending_idles(db, 1, None)).unwrap().is_empty());

        // y si ya se había subido, la decisión se manda después
        r.adv(60);
        r.tick();
        r.fake.lock().unwrap().idle = 400.0;
        r.adv(600);
        r.tick();
        r.fake.lock().unwrap().idle = 0.0;
        r.adv(60);
        r.tick();
        let Some(Signal::IdleNeedsDecision { local_id, .. }) = r.agent.take_signals().into_iter().next() else { panic!() };
        r.agent.sync(&DirectSink { state: state.clone(), token: token.clone() }).unwrap();
        assert_eq!(state.with(|db| nt_core::service::pending_idles(db, 1, None)).unwrap().len(), 1);
        r.agent.decide_idle(&local_id, &agent::IdleDecision { action: "discard".into(), client_id: None, process: None, notes: None }).unwrap();
        r.agent.sync(&DirectSink { state, token }).unwrap();
    }

    #[test]
    fn sync_to_core_database_and_offline_queue() {
        let state = Arc::new(nt_core::api::AppState::new(nt_core::open_db(":memory:", true).unwrap()));
        let token = state.with(|db| nt_core::service::login(db, "ana@despacho.mx", nt_core::store::DEMO_PASSWORD)).unwrap()["token"]
            .as_str()
            .unwrap()
            .to_string();
        let sink = DirectSink { state: state.clone(), token };
        let mut r = Rig::new("2026-11-24T09:00:00-06:00");
        r.win("NOI.exe", "Aspel-NOI 11.0 - Empresa 04 - BS ECOLOGICO SA DE CV");
        r.tick();
        r.adv(600);
        r.fake.lock().unwrap().idle = 400.0;
        r.tick();
        r.adv(600);
        r.fake.lock().unwrap().idle = 0.0;
        r.tick();

        // sin conexión (o sesión inválida): todo se queda en la cola cifrada
        let bad = DirectSink { state: state.clone(), token: "nadie".into() };
        assert!(r.agent.sync(&bad).is_err());
        assert_eq!(r.agent.queued(), 2);

        // el aviso sale al regresar, sin esperar a la conexión
        let sig = r.agent.take_signals();
        assert!(matches!(&sig[0], Signal::IdleNeedsDecision { minutes: 17, .. }), "{sig:?}");
        let sent = r.agent.sync(&sink).unwrap();
        assert_eq!(sent, 2);
        assert_eq!(r.agent.queued(), 0);

        let blocks = state.with(|db| nt_core::service::serialize_blocks(db, 1, "2026-11-24")).unwrap();
        assert_eq!(blocks[0]["client_id"], 1);
        assert_eq!(blocks[0]["total_seconds"], 200); // 600 s - 400 s de inactividad
    }

    #[test]
    fn tab_and_workbook_changes_split_blocks_without_ghost_events() {
        let mut r = Rig::new("2026-12-04T10:00:00-06:00");
        let tab = |r: &Rig, title: &str, url: &str| {
            r.fake.lock().unwrap().info = Some(WindowInfo {
                process_name: "chrome.exe".into(),
                window_title: title.into(),
                url: url.into(),
                ..Default::default()
            });
        };
        // pestaña del SAT: el título llega antes que la URL (primera muestra sin URL)
        tab(&r, "Portal SAT - Google Chrome", "");
        r.tick();
        r.adv(2);
        tab(&r, "Portal SAT - Google Chrome", "https://portalcfdi.facturaelectronica.sat.gob.mx/");
        r.tick();
        r.adv(718); // 10:12
        // misma ventana de Chrome, otra pestaña: Gmail
        tab(&r, "Recibidos - Gmail - Google Chrome", "");
        r.tick();
        r.adv(2);
        tab(&r, "Recibidos - Gmail - Google Chrome", "https://mail.google.com/mail/u/0/");
        r.tick();
        r.adv(478); // 10:20
        tab(&r, "Portal SAT - Google Chrome", "https://portalcfdi.facturaelectronica.sat.gob.mx/");
        r.tick();
        r.adv(600); // 10:30
        // Excel: cambio de libro sin cambiar de programa
        r.win("EXCEL.EXE", "Nómina Planeta Verde.xlsx - Excel");
        r.tick();
        r.adv(300);
        r.win("EXCEL.EXE", "IVA Ferretera.xlsx - Excel");
        r.tick();
        r.adv(120);
        r.agent.flush().unwrap();

        let ev = r.events();
        let got: Vec<(String, String, i64)> = ev
            .iter()
            .map(|e| (e["window_title"].as_str().unwrap().to_string(), e["url"].as_str().unwrap_or("").to_string(), secs(e)))
            .collect();
        assert_eq!(got.len(), 5, "{got:?}");
        assert_eq!((got[0].0.as_str(), got[0].2), ("Portal SAT - Google Chrome", 720));
        assert!(got[0].1.contains("sat.gob.mx"), "la URL completa el mismo bloque: {got:?}");
        assert_eq!((got[1].0.as_str(), got[1].2), ("Recibidos - Gmail - Google Chrome", 480));
        assert!(got[1].1.contains("mail.google.com"));
        assert_eq!(got[2].2, 600);
        assert_eq!((got[3].0.as_str(), got[3].2), ("Nómina Planeta Verde.xlsx - Excel", 300));
        assert_eq!((got[4].0.as_str(), got[4].2), ("IVA Ferretera.xlsx - Excel", 120));
    }
}
