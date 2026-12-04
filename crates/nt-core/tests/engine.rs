//! Escenarios del motor portados de tests/test_core.py, tests/test_engine_roles_cut.py y
//! tests/test_login_reuniones_sitios.py. Corren en SQLite y, si existe `NT_TEST_PG`
//! (p. ej. `postgresql://postgres@localhost:5433/nt_test`), también en PostgreSQL:
//!     NT_TEST_PG=... cargo test -p nt-core --test engine -- --test-threads=1
use chrono::{Duration, FixedOffset, TimeZone};
use nt_core::classifier as C;
use nt_core::db::Db;
use nt_core::service::{self as S, AgentEvent};
use nt_core::store::{self, User};
use nt_core::{consolidation as K, p};
use serde_json::Value;
use std::collections::HashMap;

const BS: i64 = 1;
const PLANETA: i64 = 2;
const RENACIDO: i64 = 3;
const ANA: i64 = 1;
const CARLOS: i64 = 2;
const ADMIN: i64 = 3;
const DAY: &str = "2026-11-24";
const YESTERDAY: &str = "2026-11-23";
const TODAY: &str = "2026-11-24";

fn fresh_db() -> Db {
    let mut db = match std::env::var("NT_TEST_PG") {
        Ok(url) if !url.is_empty() => {
            let mut db = Db::open(&url).unwrap();
            db.batch("DROP SCHEMA public CASCADE; CREATE SCHEMA public;").unwrap();
            db
        }
        _ => Db::open(":memory:").unwrap(),
    };
    store::init_db(&mut db, true).unwrap();
    db
}

fn u(db: &mut Db, id: i64) -> User {
    store::get_user_by_id(db, id).unwrap().unwrap()
}

/// Genera eventos consecutivos como los mandaría el agente.
struct Tl {
    t: chrono::DateTime<FixedOffset>,
    tag: String,
    events: Vec<AgentEvent>,
}

impl Tl {
    fn new(day: &str, start: &str, tag: &str) -> Tl {
        let t = chrono::DateTime::parse_from_rfc3339(&format!("{day}T{start}:00-06:00")).unwrap();
        Tl { t, tag: tag.into(), events: vec![] }
    }
    fn add(mut self, minutes: i64, process: &str, title: &str, file: &str, url: &str) -> Tl {
        let end = self.t + Duration::minutes(minutes);
        self.events.push(AgentEvent {
            id: format!("{}-{}", self.tag, self.events.len() + 1),
            start: self.t.to_rfc3339(),
            end: end.to_rfc3339(),
            process_name: process.into(),
            window_title: title.into(),
            file_path: file.into(),
            url: url.into(),
        });
        self.t = end;
        self
    }
    fn gap(mut self, minutes: i64) -> Tl {
        self.t += Duration::minutes(minutes);
        self
    }
}

fn blocks(db: &mut Db, user: i64, day: &str) -> HashMap<(Option<i64>, String), Value> {
    S::serialize_blocks(db, user, day)
        .unwrap()
        .into_iter()
        .filter(|b| b["status"] != "discarded")
        .map(|b| ((b["client_id"].as_i64(), b["process"].as_str().unwrap().to_string()), b))
        .collect()
}

fn k(c: Option<i64>, p_: &str) -> (Option<i64>, String) {
    (c, p_.to_string())
}

fn secs(b: &Value) -> i64 {
    b["total_seconds"].as_i64().unwrap()
}

fn status_of(r: nt_core::R<impl Sized>) -> u16 {
    match r {
        Ok(_) => 200,
        Err(e) => e.status(),
    }
}

const NOI_BS: &str = "Empresa 04 - BS ECOLOGICO SA DE CV";

// ------------------------------------------------------------------ englobe
#[test]
fn caso_a_interrupcion_otro_cliente() {
    let mut db = fresh_db();
    let tl = Tl::new(DAY, "09:00", "a")
        .add(4, "WhatsApp.exe", "WhatsApp", "", "")
        .add(26, "EXCEL.EXE", "Prenomina_BS.xlsx - Excel", r"Z:\Despacho\Clientes\BS_ECOLOGICO\Prenomina_BS.xlsx", "")
        .add(20, "chrome.exe", "Emitir CFDI - Planeta", "", "https://facturacion.midespacho.mx/emitir?cliente=planeta")
        .add(25, "NOI.exe", "Aspel-NOI 11.0 - Empresa 04 - BS ECOLOGICO SA DE CV", "", "")
        .add(10, "EXCEL.EXE", "Incidencias.xlsx - Excel", r"Z:\Despacho\Clientes\BS_ECOLOGICO\Incidencias.xlsx", "");
    S::ingest_events(&mut db, ANA, &tl.events).unwrap();
    let b = blocks(&mut db, ANA, DAY);
    assert_eq!(b.len(), 2);
    assert_eq!(secs(&b[&k(Some(BS), C::NOMINAS)]), 65 * 60);
    assert_eq!(secs(&b[&k(Some(PLANETA), C::FACTURACION)]), 20 * 60);
    let mut tools: Vec<&str> = b[&k(Some(BS), C::NOMINAS)]["tools"].as_array().unwrap().iter().map(|t| t.as_str().unwrap()).collect();
    tools.sort();
    assert_eq!(tools, vec!["Excel", "NOI", "WhatsApp"]);
}

#[test]
fn caso_b_mismo_cliente_otro_proceso() {
    let mut db = fresh_db();
    let tl = Tl::new(DAY, "09:00", "b")
        .add(45, "NOI.exe", "Aspel-NOI 11.0 - Empresa 04 - BS ECOLOGICO SA DE CV", "", "")
        .add(30, "chrome.exe", "Declaración provisional - BEC150312AB1", "", "https://ptscdecprov.clouda.sat.gob.mx/")
        .add(20, "EXCEL.EXE", "Papel_Trabajo_Impuestos_BS_Ecologico_Nov2026.xlsx - Excel",
             r"Z:\Despacho\Clientes\BS_ECOLOGICO\2026\11_Noviembre\Papel_Trabajo_Impuestos_BS_Ecologico_Nov2026.xlsx", "");
    S::ingest_events(&mut db, ANA, &tl.events).unwrap();
    let b = blocks(&mut db, ANA, DAY);
    assert_eq!(secs(&b[&k(Some(BS), C::NOMINAS)]), 45 * 60);
    assert_eq!(secs(&b[&k(Some(BS), C::IMPUESTOS)]), 50 * 60);
}

#[test]
fn level4_needs_neighbor_and_short_duration() {
    let mut db = fresh_db();
    let tl = Tl::new(DAY, "09:00", "c")
        .add(30, "COI.exe", "Aspel-COI - Empresa 11 - RENACIDO CONSTRUCCIONES", "", "")
        .add(3, "OUTLOOK.EXE", "Bandeja de entrada - Outlook", "", "")
        .gap(60)
        .add(15, "WhatsApp.exe", "WhatsApp", "", "");
    S::ingest_events(&mut db, ANA, &tl.events).unwrap();
    let b = blocks(&mut db, ANA, DAY);
    assert_eq!(secs(&b[&k(Some(RENACIDO), C::IMPUESTOS)]), 33 * 60);
    assert_eq!(secs(&b[&k(None, C::ENVIO)]), 15 * 60);
}

#[test]
fn late_events_reclassify_previous_comm_and_idempotent_sync() {
    let mut db = fresh_db();
    let tl = Tl::new(DAY, "09:00", "d").add(4, "WhatsApp.exe", "WhatsApp", "", "").add(20, "NOI.exe", NOI_BS, "", "");
    S::ingest_events(&mut db, ANA, &tl.events[..1]).unwrap();
    assert!(blocks(&mut db, ANA, DAY).contains_key(&k(None, C::ENVIO)));
    S::ingest_events(&mut db, ANA, &tl.events[1..]).unwrap();
    assert_eq!(secs(&blocks(&mut db, ANA, DAY)[&k(Some(BS), C::NOMINAS)]), 24 * 60);
    let r = S::ingest_events(&mut db, ANA, &tl.events).unwrap();
    assert_eq!(r["inserted"], 0);
}

#[test]
fn long_comm_split_in_chunks_is_not_inherited() {
    let mut db = fresh_db();
    let mut tl = Tl::new(DAY, "09:00", "e").add(20, "NOI.exe", NOI_BS, "", "");
    for _ in 0..3 {
        tl = tl.add(4, "WhatsApp.exe", "WhatsApp", "", "");
    }
    S::ingest_events(&mut db, ANA, &tl.events).unwrap();
    let b = blocks(&mut db, ANA, DAY);
    assert_eq!(secs(&b[&k(Some(BS), C::NOMINAS)]), 20 * 60);
    assert_eq!(secs(&b[&k(None, C::ENVIO)]), 12 * 60);
}

// ------------------------------------------------------------------ bandeja
#[test]
fn edit_time_marks_adjusted_and_survives_new_events() {
    let mut db = fresh_db();
    let ana = u(&mut db, ANA);
    let tl = Tl::new(DAY, "09:00", "f").add(40, "NOI.exe", NOI_BS, "", "");
    S::ingest_events(&mut db, ANA, &tl.events).unwrap();
    let bid = blocks(&mut db, ANA, DAY)[&k(Some(BS), C::NOMINAS)]["id"].as_i64().unwrap();
    S::set_total(&mut db, ANA, bid, 3600, Some("Llamada para validar incidencias"), true, &ana, Some(TODAY)).unwrap();
    let tl = tl.add(10, "NOI.exe", NOI_BS, "", "");
    S::ingest_events(&mut db, ANA, &tl.events[1..]).unwrap();
    let b = &blocks(&mut db, ANA, DAY)[&k(Some(BS), C::NOMINAS)];
    assert_eq!(b["origin"], "adjusted");
    assert!(b["tools"].as_array().unwrap().iter().any(|t| t == "Teléfono"));
    assert_eq!(secs(b), 70 * 60);
}

#[test]
fn reassign_merges_split_discard_merge_confirm() {
    let mut db = fresh_db();
    let ana = u(&mut db, ANA);
    let tl = Tl::new(DAY, "09:00", "g")
        .add(30, "NOI.exe", NOI_BS, "", "")
        .add(10, "AcroRd32.exe", "recibos.pdf - Adobe Acrobat Reader", r"C:\Users\ana\Downloads\recibos.pdf", "")
        .add(20, "COI.exe", "Empresa 07 - PLANETA VERDE", "", "")
        .add(5, "chrome.exe", "YouTube", "", "https://www.youtube.com/watch?v=x");
    S::ingest_events(&mut db, ANA, &tl.events).unwrap();
    let all = S::serialize_blocks(&mut db, ANA, DAY).unwrap();
    let pdf = all.iter().find(|x| x["client_id"].is_null() && x["tools"][0] == "PDF").unwrap()["id"].as_i64().unwrap();
    S::reassign(&mut db, ANA, pdf, Some(BS), C::NOMINAS, &ana, Some(TODAY)).unwrap();
    let b = blocks(&mut db, ANA, DAY);
    assert_eq!(secs(&b[&k(Some(BS), C::NOMINAS)]), 40 * 60);

    let new = S::split(&mut db, ANA, b[&k(Some(BS), C::NOMINAS)]["id"].as_i64().unwrap(), 600, Some(RENACIDO), C::NOMINAS, Some("llamada"), &ana, Some(TODAY)).unwrap();
    let b = blocks(&mut db, ANA, DAY);
    assert_eq!(secs(&b[&k(Some(BS), C::NOMINAS)]), 30 * 60);
    assert_eq!(b[&k(Some(RENACIDO), C::NOMINAS)]["origin"], "manual");
    let yt = b.values().find(|x| x["client_id"].is_null()).unwrap()["id"].as_i64().unwrap();
    S::discard(&mut db, ANA, &[yt], &ana, Some(TODAY)).unwrap();
    let tid = S::merge(&mut db, ANA, &[b[&k(Some(PLANETA), C::IMPUESTOS)]["id"].as_i64().unwrap(), new], &ana, Some(TODAY)).unwrap();
    let res = S::confirm_day(&mut db, ANA, DAY, &ana, Some(TODAY)).unwrap();
    assert!(res["confirmed"].as_array().unwrap().iter().any(|x| x.as_i64() == Some(tid)));
    assert_eq!(res["skipped_unclassified"].as_array().unwrap().len(), 0);
    assert!(S::set_total(&mut db, ANA, tid, 100, None, false, &ana, Some(TODAY)).is_err());
}

#[test]
fn idle_actions() {
    let mut db = fresh_db();
    let ana = u(&mut db, ANA);
    let tl = Tl::new(DAY, "09:00", "h").add(30, "NOI.exe", NOI_BS, "", "");
    S::ingest_events(&mut db, ANA, &tl.events).unwrap();
    let end = tl.t;
    let mut mk = |i: &str, a: i64, m: i64| {
        let s = (end + Duration::minutes(a)).to_rfc3339();
        let e = (end + Duration::minutes(a + m)).to_rfc3339();
        S::ingest_idle(&mut db, ANA, &s, &e, i, "agent").unwrap()["id"].as_i64().unwrap()
    };
    let (keep, drop, call) = (mk("i1", 0, 12), mk("i2", 20, 45), mk("i3", 70, 15));
    S::resolve_idle(&mut db, ANA, keep, "keep", None, None, None, &ana, Some(TODAY)).unwrap();
    S::resolve_idle(&mut db, ANA, drop, "discard", None, None, None, &ana, Some(TODAY)).unwrap();
    S::resolve_idle(&mut db, ANA, call, "reassign", Some(PLANETA), Some(C::LLAMADAS), None, &ana, Some(TODAY)).unwrap();
    let b = blocks(&mut db, ANA, DAY);
    assert_eq!(secs(&b[&k(Some(BS), C::NOMINAS)]), 42 * 60);
    assert_eq!(b[&k(Some(BS), C::NOMINAS)]["origin"], "adjusted");
    assert_eq!(secs(&b[&k(Some(PLANETA), C::LLAMADAS)]), 15 * 60);
    assert!(S::pending_idles(&mut db, ANA, None).unwrap().is_empty());
}

// ------------------------------------------------------------------ Etapa 2
#[test]
fn stage2_learns_specific_file_but_not_generic_whatsapp() {
    let mut db = fresh_db();
    let ana = u(&mut db, ANA);
    let f = r"C:\Users\ana\Downloads\Cedula_Especial_Arrendamiento_2026.xlsx";
    let t = "Cedula_Especial_Arrendamiento_2026.xlsx - Excel";
    let d1 = Tl::new("2026-11-20", "09:00", "d1").add(25, "EXCEL.EXE", t, f, "").gap(30).add(15, "WhatsApp.exe", "WhatsApp", "", "");
    S::ingest_events(&mut db, ANA, &d1.events).unwrap();
    S::ingest_events(&mut db, ANA, &Tl::new("2026-11-21", "09:00", "d2").add(20, "EXCEL.EXE", t, f, "").events).unwrap();
    let b1 = S::serialize_blocks(&mut db, ANA, "2026-11-20").unwrap();
    let excel = b1.iter().find(|b| b["tools"].as_array().unwrap().iter().any(|x| x == "Excel")).unwrap()["id"].as_i64().unwrap();
    let wa = b1.iter().find(|b| b["tools"].as_array().unwrap().iter().any(|x| x == "WhatsApp")).unwrap()["id"].as_i64().unwrap();

    S::reassign(&mut db, ANA, excel, Some(RENACIDO), C::IMPUESTOS, &ana, Some("2026-11-22")).unwrap();
    assert_eq!(store::load_learned_rules(&mut db).unwrap().len(), 1);
    let b2 = S::serialize_blocks(&mut db, ANA, "2026-11-21").unwrap();
    assert_eq!(b2.len(), 1);
    assert_eq!(b2[0]["client_id"], RENACIDO);
    assert_eq!(b2[0]["detection"], "Regla aprendida (historial)");

    S::reassign(&mut db, ANA, wa, Some(PLANETA), C::ENVIO, &ana, Some("2026-11-22")).unwrap();
    assert_eq!(store::load_learned_rules(&mut db).unwrap().len(), 1);
}

// ------------------------------------------------------------------ Corte de Día
#[test]
fn dead_times_and_day_cut_workflow() {
    let mut db = fresh_db();
    let ana = u(&mut db, ANA);
    let tl = Tl::new(YESTERDAY, "09:00", "cut")
        .add(30, "NOI.exe", NOI_BS, "", "")
        .gap(4)
        .add(20, "COI.exe", "Empresa 07 - PLANETA VERDE", "", "")
        .gap(25)
        .add(15, "chrome.exe", "Portal Noticias", "", "https://noticias.ejemplo.mx/nota1")
        .gap(20)
        .add(15, "NOI.exe", NOI_BS, "", "");
    S::ingest_events(&mut db, ANA, &tl.events).unwrap();
    S::ingest_idle(&mut db, ANA, &format!("{YESTERDAY}T10:34:00-06:00"), &format!("{YESTERDAY}T10:54:00-06:00"), "agent-idle-1", "agent").unwrap();

    assert_eq!(K::detect_dead_times(&mut db, ANA, YESTERDAY).unwrap().len(), 2);
    let d = K::detect_dead_times(&mut db, ANA, YESTERDAY).unwrap();
    assert_eq!(d.len(), 2);
    assert_eq!(S::pending_cut_days(&mut db, ANA, Some(TODAY)).unwrap(), vec![YESTERDAY]);

    let st = S::day_cut_status(&mut db, ANA, YESTERDAY).unwrap();
    assert_eq!(st["can_close"], false);
    assert_eq!(st["blocking_reasons"].as_array().unwrap().len(), 2);
    assert_eq!(status_of(S::close_day_cut(&mut db, &ana, ANA, YESTERDAY, "", Some(TODAY))), 400);

    let dead = st["dead_times"].as_array().unwrap();
    let gap_id = dead.iter().find(|i| i["source"] == "gap").unwrap()["id"].as_i64().unwrap();
    let ag_id = dead.iter().find(|i| i["source"] == "agent").unwrap()["id"].as_i64().unwrap();
    S::resolve_idle(&mut db, ANA, gap_id, "keep", None, None, None, &ana, Some(TODAY)).unwrap();
    S::resolve_idle(&mut db, ANA, ag_id, "reassign", Some(RENACIDO), Some(C::LLAMADAS), None, &ana, Some(TODAY)).unwrap();
    assert!(S::close_day_cut(&mut db, &ana, ANA, YESTERDAY, "", Some(TODAY)).is_err());
    let unc = st["unclassified"][0]["id"].as_i64().unwrap();
    S::discard(&mut db, ANA, &[unc], &ana, Some(TODAY)).unwrap();
    assert_eq!(S::day_cut_status(&mut db, ANA, YESTERDAY).unwrap()["can_close"], true);

    let res = S::close_day_cut(&mut db, &ana, ANA, YESTERDAY, "Jornada conciliada", Some(TODAY)).unwrap();
    assert_eq!(res["closed"], true);
    assert_eq!(res["total_seconds"], 110 * 60);
    assert!(S::pending_cut_days(&mut db, ANA, Some(TODAY)).unwrap().is_empty());
    let any = S::serialize_blocks(&mut db, ANA, YESTERDAY).unwrap()[0]["id"].as_i64().unwrap();
    assert_eq!(status_of(S::set_total(&mut db, ANA, any, 1200, None, false, &ana, Some(TODAY))), 403);
}

// ------------------------------------------------------------------ roles y privacidad
#[test]
fn three_roles_and_non_realtime_privacy() {
    let mut db = fresh_db();
    let (ana, carlos, admin) = (u(&mut db, ANA), u(&mut db, CARLOS), u(&mut db, ADMIN));
    S::ingest_events(&mut db, ANA, &Tl::new(YESTERDAY, "09:00", "y").add(30, "NOI.exe", NOI_BS, "", "").events).unwrap();
    S::ingest_events(&mut db, ANA, &Tl::new(TODAY, "09:00", "t").add(40, "COI.exe", "Empresa 07 - PLANETA VERDE", "", "").events).unwrap();
    S::ingest_events(&mut db, CARLOS, &Tl::new(TODAY, "09:00", "c").add(25, "NOI.exe", "Empresa 02 - FERRETERA DEL NORTE SA DE CV", "", "").events).unwrap();

    let own = S::get_day_for_viewer(&mut db, &ana, ANA, TODAY, Some(TODAY)).unwrap();
    assert_eq!((own["can_view"].clone(), own["can_edit"].clone()), (true.into(), true.into()));
    for d in [YESTERDAY, TODAY] {
        assert_eq!(status_of(S::get_day_for_viewer(&mut db, &ana, CARLOS, d, Some(TODAY))), 403);
    }
    assert_eq!(status_of(S::list_team_day_status(&mut db, &ana, TODAY, Some(TODAY))), 403);

    for sup in [&carlos, &admin] {
        assert_eq!(status_of(S::get_day_for_viewer(&mut db, sup, ANA, TODAY, Some(TODAY))), 403);
        let team = S::list_team_day_status(&mut db, sup, TODAY, Some(TODAY)).unwrap();
        let a = team.iter().find(|x| x["user_id"] == ANA).unwrap();
        assert_eq!(a["can_inspect"], false);
        assert!(a["total_seconds"].is_null());
    }
    let ana_today = S::serialize_blocks(&mut db, ANA, TODAY).unwrap()[0]["id"].as_i64().unwrap();
    assert_eq!(status_of(S::set_total(&mut db, ANA, ana_today, 3000, None, false, &admin, Some(TODAY))), 403);

    let cy = S::get_day_for_viewer(&mut db, &carlos, ANA, YESTERDAY, Some(TODAY)).unwrap();
    assert_eq!(cy["can_edit"], false);
    let yb = cy["blocks"][0]["id"].as_i64().unwrap();
    assert_eq!(status_of(S::set_total(&mut db, ANA, yb, 2400, None, false, &carlos, Some(TODAY))), 403);
    assert_eq!(S::get_day_for_viewer(&mut db, &admin, ANA, YESTERDAY, Some(TODAY)).unwrap()["can_edit"], true);

    S::close_day_cut(&mut db, &ana, ANA, TODAY, "Fin de turno", Some(TODAY)).unwrap();
    let after = S::get_day_for_viewer(&mut db, &carlos, ANA, TODAY, Some(TODAY)).unwrap();
    assert_eq!(after["can_edit"], false);
    assert_eq!(after["totals"]["confirmed"], 40 * 60);
    assert_eq!(status_of(S::set_total(&mut db, ANA, ana_today, 3000, None, false, &carlos, Some(TODAY))), 403);

    let nb = S::reassign(&mut db, ANA, ana_today, Some(BS), C::IMPUESTOS, &admin, Some(TODAY)).unwrap();
    S::set_total(&mut db, ANA, nb, 50 * 60, Some("Ajuste de auditoría"), false, &admin, Some(TODAY)).unwrap();
    let closure = store::get_day_closure(&mut db, ANA, TODAY).unwrap().unwrap();
    assert_eq!(closure["total_seconds"], 50 * 60);
}

// ------------------------------------------------------------------ login, reuniones, sitios, rentabilidad
#[test]
fn login_logout_and_password() {
    let mut db = fresh_db();
    assert_eq!(status_of(S::login(&mut db, "ana@despacho.mx", "mal")), 401);
    assert_eq!(status_of(S::login(&mut db, "nadie@x.mx", "x")), 401);
    let r = S::login(&mut db, "ANA@despacho.mx", store::DEMO_PASSWORD).unwrap();
    let token = r["token"].as_str().unwrap().to_string();
    assert_eq!(r["user"]["role"], "contador");
    assert_eq!(S::user_for_token(&mut db, &token).unwrap().unwrap().id, ANA);
    assert!(S::user_for_token(&mut db, "demo-ana").unwrap().is_none(), "sin tokens fijos");
    S::logout(&mut db, &token).unwrap();
    assert!(S::user_for_token(&mut db, &token).unwrap().is_none());
    assert_eq!(status_of(S::set_password(&mut db, CARLOS, "corta")), 422);
    S::set_password(&mut db, CARLOS, "NuevaClave2026").unwrap();
    assert!(S::login(&mut db, "carlos@despacho.mx", "NuevaClave2026").is_ok());
}

#[test]
fn meeting_timer_creates_manual_block() {
    let mut db = fresh_db();
    let ana = u(&mut db, ANA);
    let m = S::start_meeting(&mut db, ANA, Some(PLANETA), C::LLAMADAS, "Revisión anual", Some("2026-12-03T10:00:00-06:00")).unwrap();
    assert!(m["end_ts"].is_null());
    assert_eq!(status_of(S::start_meeting(&mut db, ANA, None, C::LLAMADAS, "", None)), 409);
    let out = S::stop_meeting(&mut db, &ana, None, None, Some("2026-12-03T10:47:00-06:00")).unwrap();
    assert_eq!(out["seconds"], 47 * 60);
    let b = S::serialize_blocks(&mut db, ANA, "2026-12-03").unwrap();
    let blk = b.iter().find(|x| x["id"] == out["block_id"]).unwrap();
    assert_eq!(blk["client_id"], PLANETA);
    assert_eq!(blk["total_seconds"], 47 * 60);
    assert!(blk["notes"].as_str().unwrap().contains("Reunión 10:00–10:47"));
    assert_eq!(status_of(S::stop_meeting(&mut db, &ana, None, None, None)), 404);

    // cliente elegido al detener, mínimo 1 minuto
    S::start_meeting(&mut db, ANA, None, C::LLAMADAS, "", Some("2026-12-03T16:00:00-06:00")).unwrap();
    let out = S::stop_meeting(&mut db, &ana, Some(Some(RENACIDO)), Some("Llamada"), Some("2026-12-03T16:00:20-06:00")).unwrap();
    assert_eq!(out["seconds"], 60);
}

#[test]
fn sites_grouped_by_client_with_privacy() {
    let mut db = fresh_db();
    let (ana, carlos) = (u(&mut db, ANA), u(&mut db, CARLOS));
    let past = "2026-12-01";
    let tl = Tl::new(past, "09:00", "s")
        .add(20, "chrome.exe", "Declaraciones - BS ECOLOGICO", "", "https://www.sat.gob.mx/declaracion")
        .add(15, "EXCEL.EXE", "Papel de trabajo IVA BS Ecologico.xlsx", "", "")
        .add(10, "chrome.exe", "IDSE Planeta Verde", "", "https://idse.imss.gob.mx/");
    S::ingest_events(&mut db, ANA, &tl.events).unwrap();
    let rows = S::sites(&mut db, &ana, past, past, None, false, Some("2026-12-03")).unwrap();
    let find = |c: &str, l: &str| rows.iter().find(|r| r["client"] == c && r["label"] == l).unwrap().clone();
    assert_eq!(find("BS Ecológico", "Portal SAT")["seconds"], 20 * 60);
    assert_eq!(find("BS Ecológico", "Excel")["kind"], "app");
    assert_eq!(find("Planeta Verde", "IMSS IDSE")["seconds"], 10 * 60);

    let mut ana_as_counter = carlos.clone();
    ana_as_counter.role = "contador".into();
    assert_eq!(status_of(S::sites(&mut db, &ana_as_counter, past, past, Some(ANA), false, Some("2026-12-03"))), 403);
    assert_eq!(S::sites(&mut db, &carlos, past, past, Some(ANA), false, Some("2026-12-03")).unwrap().len(), rows.len());

    let today = "2026-12-03";
    S::ingest_events(&mut db, ANA, &Tl::new(today, "09:00", "s2").add(5, "EXCEL.EXE", "Nómina Renacido.xlsx", "", "").events).unwrap();
    assert!(S::sites(&mut db, &carlos, today, today, Some(ANA), false, Some(today)).unwrap().is_empty());
    assert_eq!(S::sites(&mut db, &ana, today, today, None, false, Some(today)).unwrap().len(), 1);
}

#[test]
fn profitability_revenue_cost_margin() {
    let mut db = fresh_db();
    let ana = u(&mut db, ANA);
    S::add_manual(&mut db, ANA, "2026-12-02", Some(BS), C::IMPUESTOS, 7200, "Declaración", "Manual", &ana, Some("2026-12-03")).unwrap();
    S::confirm_day(&mut db, ANA, "2026-12-02", &ana, Some("2026-12-03")).unwrap();
    let rows = S::profitability(&mut db, "2026-12-02", "2026-12-02", None).unwrap();
    assert_eq!(rows.len(), 1);
    assert_eq!(rows[0]["revenue"], 1300.0);
    assert_eq!(rows[0]["cost"], 360.0);
    assert_eq!(rows[0]["margin"], 940.0);
    assert_eq!(rows[0]["margin_pct"], 72.3);
    let rep = S::report(&mut db, "2026-12-02", "2026-12-02", None).unwrap();
    assert_eq!(rep[0]["cost"], 360.0);
}

#[test]
fn time_parsing_with_offsets_matches_utc() {
    // eventos con zona distinta se ordenan por instante real al calcular segundos
    let a = FixedOffset::west_opt(6 * 3600).unwrap().with_ymd_and_hms(2026, 12, 3, 9, 0, 0).unwrap();
    assert_eq!(nt_core::time::seconds_between(&a.to_rfc3339(), "2026-12-03T15:10:00+00:00"), 600);
    let mut db = fresh_db();
    assert_eq!(db.scalar_i64("SELECT COUNT(*) FROM clients", p![]).unwrap(), 4);
}

// ------------------------------------------------------------------ cierre automático a las 23:59
#[test]
fn forgotten_day_closes_at_2359_and_next_day_asks_for_dead_times() {
    let mut db = fresh_db();
    let (ana, carlos) = (u(&mut db, ANA), u(&mut db, CARLOS));
    // Ana trabajó ayer, tuvo una pausa de 5 h y dejó un bloque sin cliente; nunca hizo el corte
    let tl = Tl::new(YESTERDAY, "09:00", "olvido")
        .add(30, "NOI.exe", NOI_BS, "", "")
        .gap(5 * 60)
        .add(20, "COI.exe", "Empresa 07 - PLANETA VERDE", "", "")
        .add(10, "chrome.exe", "Portal Noticias", "", "https://noticias.ejemplo.mx/n");
    S::ingest_events(&mut db, ANA, &tl.events).unwrap();
    assert!(!store::is_day_closed(&mut db, ANA, YESTERDAY).unwrap());

    // hoy: el día de ayer ya está cerrado a las 23:59 y le pide llenar lo pendiente
    assert_eq!(S::pending_cut_days(&mut db, ANA, Some(TODAY)).unwrap(), vec![YESTERDAY]);
    let closure = store::get_day_closure(&mut db, ANA, YESTERDAY).unwrap().unwrap();
    assert!(closure["closed_at"].as_str().unwrap().starts_with(&format!("{YESTERDAY}T23:59:00")));
    assert_eq!(closure["auto"], 1);
    assert_eq!(closure["total_seconds"], 0, "el cierre automático no confirma nada sin el usuario");
    assert!(S::profitability(&mut db, YESTERDAY, YESTERDAY, None).unwrap().is_empty(), "nada llega a reportes");

    let st = S::get_day_for_viewer(&mut db, &ana, ANA, YESTERDAY, Some(TODAY)).unwrap();
    assert_eq!(st["closed"], true);
    assert_eq!(st["auto_closed"], true);
    assert_eq!(st["can_edit"], true, "todavía puede completar su día");
    let dead = st["dead_times"].as_array().unwrap();
    assert_eq!(dead.len(), 1);
    assert_eq!(dead[0]["seconds"], 5 * 3600, "una pausa de 5 h también es tiempo muerto");

    // el coordinador ya lo ve (está cerrado), pero no lo edita
    let cv = S::get_day_for_viewer(&mut db, &carlos, ANA, YESTERDAY, Some(TODAY)).unwrap();
    assert_eq!(cv["can_edit"], false);

    // Ana llena su tiempo muerto y descarta lo personal; completa el corte
    let dead_id = dead[0]["id"].as_i64().unwrap();
    S::resolve_idle(&mut db, ANA, dead_id, "reassign", Some(RENACIDO), Some(C::LLAMADAS), Some("Visita al SAT"), &ana, Some(TODAY)).unwrap();
    let unc = st["unclassified"][0]["id"].as_i64().unwrap();
    S::discard(&mut db, ANA, &[unc], &ana, Some(TODAY)).unwrap();
    let res = S::close_day_cut(&mut db, &ana, ANA, YESTERDAY, "Completado al día siguiente", Some(TODAY)).unwrap();
    assert_eq!(res["total_seconds"], 50 * 60 + 5 * 3600);
    assert_eq!(store::get_day_closure(&mut db, ANA, YESTERDAY).unwrap().unwrap()["auto"], 0);
    assert!(S::pending_cut_days(&mut db, ANA, Some(TODAY)).unwrap().is_empty());

    // ya completado, queda bloqueado como cualquier corte
    let any = S::serialize_blocks(&mut db, ANA, YESTERDAY).unwrap()[0]["id"].as_i64().unwrap();
    assert_eq!(status_of(S::set_total(&mut db, ANA, any, 60, None, false, &ana, Some(TODAY))), 403);
}

#[test]
fn today_is_never_auto_closed() {
    let mut db = fresh_db();
    S::ingest_events(&mut db, ANA, &Tl::new(TODAY, "09:00", "hoy").add(30, "NOI.exe", NOI_BS, "", "").events).unwrap();
    assert!(S::auto_close_overdue(&mut db, None, Some(TODAY)).unwrap().is_empty());
    assert!(!store::is_day_closed(&mut db, ANA, TODAY).unwrap());
}

#[test]
fn day_timeline_joins_consecutive_events_of_the_same_block() {
    let mut db = fresh_db();
    let tl = Tl::new(DAY, "09:00", "tl")
        .add(30, "COI.exe", "Aspel-COI - Empresa 11 - RENACIDO CONSTRUCCIONES", "", "")
        .add(3, "OUTLOOK.EXE", "Bandeja de entrada - Outlook", "", "")
        .gap(60)
        .add(15, "WhatsApp.exe", "WhatsApp", "", "");
    S::ingest_events(&mut db, ANA, &tl.events).unwrap();
    let st = S::day_cut_status(&mut db, ANA, DAY).unwrap();
    let t = st["timeline"].as_array().unwrap();
    // el correo de 3 min se englobó al bloque de Renacido: un solo tramo 09:00–09:33
    assert_eq!(t.len(), 2, "{t:?}");
    assert!(t[0]["start"].as_str().unwrap().contains("T09:00"));
    assert!(t[0]["end"].as_str().unwrap().contains("T09:33"));
    assert_ne!(t[0]["block_id"], t[1]["block_id"]);
}

#[test]
fn team_crud_rules() {
    let mut db = fresh_db();
    let admin = u(&mut db, ADMIN);
    let ana = u(&mut db, ANA);
    let nuevo = S::UserIn {
        name: "Lucía Pérez".into(),
        email: "  Lucia@Despacho.MX ".into(),
        role: "contador".into(),
        password: "Segura2026!".into(),
        hourly_cost: 190.0,
    };
    // solo el admin da de alta
    assert_eq!(S::create_user(&mut db, &ana, &nuevo).unwrap_err().status(), 403);
    let lucia = S::create_user(&mut db, &admin, &nuevo).unwrap();
    let lid = lucia["id"].as_i64().unwrap();
    assert_eq!(lucia["email"], "lucia@despacho.mx");
    assert_eq!(lucia["username"], "lucia");
    // entra con su contraseña
    assert!(S::login(&mut db, "lucia@despacho.mx", "Segura2026!").is_ok());
    // correo repetido, rol inválido y contraseña corta
    assert_eq!(S::create_user(&mut db, &admin, &nuevo).unwrap_err().status(), 409);
    let bad = S::UserIn { email: "otra@despacho.mx".into(), role: "jefe".into(), ..S::UserIn { password: "12345678".into(), name: "X Y".into(), ..Default::default() } };
    assert_eq!(S::create_user(&mut db, &admin, &bad).unwrap_err().status(), 422);

    // edición: rol y costo
    let p = S::UserPatch { role: Some("coordinador".into()), hourly_cost: Some(250.0), ..Default::default() };
    let r = S::update_user(&mut db, &admin, lid, &p).unwrap();
    assert_eq!((r["role"].as_str(), r["hourly_cost"].as_f64()), (Some("coordinador"), Some(250.0)));

    // siempre queda un admin activo y nadie se da de baja a sí mismo
    let demote = S::UserPatch { role: Some("contador".into()), ..Default::default() };
    assert_eq!(S::update_user(&mut db, &admin, ADMIN, &demote).unwrap_err().status(), 409);
    let me_out = S::UserPatch { active: Some(false), ..Default::default() };
    assert_eq!(S::update_user(&mut db, &admin, ADMIN, &me_out).unwrap_err().status(), 409);

    // baja: ya no entra y no aparece en el equipo, pero su historial se queda
    S::update_user(&mut db, &admin, lid, &me_out).unwrap();
    assert!(S::login(&mut db, "lucia@despacho.mx", "Segura2026!").is_err());
    assert!(store::load_users(&mut db, true).unwrap().iter().all(|x| x.id != lid));
    assert!(store::load_users(&mut db, false).unwrap().iter().any(|x| x.id == lid));
    // y se puede reactivar con contraseña nueva
    let back = S::UserPatch { active: Some(true), password: Some("OtraClave99".into()), ..Default::default() };
    S::update_user(&mut db, &admin, lid, &back).unwrap();
    assert!(S::login(&mut db, "lucia@despacho.mx", "OtraClave99").is_ok());
}
