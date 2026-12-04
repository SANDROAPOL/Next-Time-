//! Pruebas de la API HTTP (mismo contrato que el FastAPI original).
use axum::body::Body;
use axum::http::{Request, StatusCode};
use http_body_util::BodyExt;
use nt_core::api::{router, AppState};
use serde_json::{json, Value};
use std::sync::Arc;
use tower::ServiceExt;

fn app() -> axum::Router {
    let db = nt_core::open_db(":memory:", true).unwrap();
    router(Arc::new(AppState::new(db)), None)
}

async fn call(app: &axum::Router, method: &str, path: &str, token: Option<&str>, body: Option<Value>) -> (StatusCode, Value) {
    let mut req = Request::builder().method(method).uri(path).header("content-type", "application/json");
    if let Some(t) = token {
        req = req.header("authorization", format!("Bearer {t}"));
    }
    let body = body.map(|b| Body::from(b.to_string())).unwrap_or_else(Body::empty);
    let res = app.clone().oneshot(req.body(body).unwrap()).await.unwrap();
    let status = res.status();
    let bytes = res.into_body().collect().await.unwrap().to_bytes();
    (status, serde_json::from_slice(&bytes).unwrap_or(Value::Null))
}

async fn login(app: &axum::Router, email: &str) -> String {
    let (s, v) = call(app, "POST", "/api/login", None, Some(json!({"email": email, "password": "NextTime123!"}))).await;
    assert_eq!(s, StatusCode::OK, "{v}");
    v["token"].as_str().unwrap().to_string()
}

#[tokio::test]
async fn login_me_logout() {
    let app = app();
    let (s, _) = call(&app, "POST", "/api/login", None, Some(json!({"email": "ana@despacho.mx", "password": "x"}))).await;
    assert_eq!(s, StatusCode::UNAUTHORIZED);
    let t = login(&app, "ana@despacho.mx").await;
    let (s, me) = call(&app, "GET", "/api/me", Some(&t), None).await;
    assert_eq!(s, StatusCode::OK);
    assert_eq!(me["email"], "ana@despacho.mx");
    let (s, _) = call(&app, "GET", "/api/me", None, None).await;
    assert_eq!(s, StatusCode::UNAUTHORIZED);
    call(&app, "POST", "/api/logout", Some(&t), None).await;
    let (s, _) = call(&app, "GET", "/api/me", Some(&t), None).await;
    assert_eq!(s, StatusCode::UNAUTHORIZED);
    // ya no existe la lista pública de usuarios ni los tokens fijos
    let (s, _) = call(&app, "GET", "/api/demo/users", None, None).await;
    assert_ne!(s, StatusCode::OK);
    let (s, _) = call(&app, "GET", "/api/me", Some("demo-ana"), None).await;
    assert_eq!(s, StatusCode::UNAUTHORIZED);
}

#[tokio::test]
async fn agent_events_day_and_roles() {
    let app = app();
    let ana = login(&app, "ana@despacho.mx").await;
    let carlos = login(&app, "carlos@despacho.mx").await;
    let admin = login(&app, "admin@despacho.mx").await;
    let today = nt_core::time::today();
    let ev = json!({"events": [{
        "id": "x1", "start": format!("{today}T09:00:00-06:00"), "end": format!("{today}T09:30:00-06:00"),
        "process_name": "NOI.exe", "window_title": "Empresa 04 - BS ECOLOGICO SA DE CV"
    }]});
    let (s, r) = call(&app, "POST", "/api/agent/events", Some(&ana), Some(ev)).await;
    assert_eq!(s, StatusCode::OK, "{r}");
    assert_eq!(r["inserted"], 1);

    let (s, day) = call(&app, "GET", &format!("/api/day?day={today}"), Some(&ana), None).await;
    assert_eq!(s, StatusCode::OK);
    assert_eq!(day["totals"]["tracked"], 1800);
    assert_eq!(day["blocks"][0]["client_name"], "BS Ecológico");
    assert_eq!(day["can_edit"], true);

    // nadie ve el día en curso de otro
    for t in [&carlos, &admin] {
        let (s, _) = call(&app, "GET", &format!("/api/team/users/1/day?day={today}"), Some(t.as_str()), None).await;
        assert_eq!(s, StatusCode::FORBIDDEN);
    }
    let (s, _) = call(&app, "GET", "/api/team/day", Some(&ana), None).await;
    assert_eq!(s, StatusCode::FORBIDDEN);

    let (s, c) = call(&app, "POST", &format!("/api/day/{today}/close"), Some(&ana), Some(json!({"notes": "ok"}))).await;
    assert_eq!(s, StatusCode::OK, "{c}");
    assert_eq!(c["closed"], true);
    let (s, v) = call(&app, "GET", &format!("/api/team/users/1/day?day={today}"), Some(&carlos), None).await;
    assert_eq!(s, StatusCode::OK);
    assert_eq!(v["can_edit"], false);
    let bid = v["blocks"][0]["id"].as_i64().unwrap();
    let (s, _) = call(&app, "PATCH", &format!("/api/blocks/{bid}"), Some(&carlos), Some(json!({"total_seconds": 2400}))).await;
    assert_eq!(s, StatusCode::FORBIDDEN);
    let (s, _) = call(&app, "PATCH", &format!("/api/blocks/{bid}"), Some(&admin), Some(json!({"total_seconds": 2400}))).await;
    assert_eq!(s, StatusCode::OK);
}

#[tokio::test]
async fn meetings_sites_reports_and_catalog() {
    let app = app();
    let t = login(&app, "ana@despacho.mx").await;
    let (_, cur) = call(&app, "GET", "/api/meetings/current", Some(&t), None).await;
    assert!(cur["meeting"].is_null());
    let (s, m) = call(&app, "POST", "/api/meetings/start", Some(&t), Some(json!({"client_id": 1, "notes": "Junta"}))).await;
    assert_eq!(s, StatusCode::OK, "{m}");
    let (s, _) = call(&app, "POST", "/api/meetings/start", Some(&t), Some(json!({}))).await;
    assert_eq!(s, StatusCode::CONFLICT);
    let (s, r) = call(&app, "POST", "/api/meetings/stop", Some(&t), Some(json!({}))).await;
    assert_eq!(s, StatusCode::OK);
    assert!(r["seconds"].as_i64().unwrap() >= 60);

    let today = nt_core::time::today();
    let (s, _) = call(&app, "GET", &format!("/api/sites?date_from={today}&date_to={today}&everyone=true"), Some(&t), None).await;
    assert_eq!(s, StatusCode::FORBIDDEN);
    let (s, _) = call(&app, "GET", "/api/reports/profitability?date_from=2026-01-01&date_to=2026-12-31", Some(&t), None).await;
    assert_eq!(s, StatusCode::FORBIDDEN);

    let admin = login(&app, "admin@despacho.mx").await;
    let (s, _) = call(&app, "GET", "/api/reports/profitability?date_from=2026-01-01&date_to=2026-12-31", Some(&admin), None).await;
    assert_eq!(s, StatusCode::OK);
    let (s, c) = call(&app, "PUT", "/api/clients/2", Some(&admin), Some(json!({"name": "Planeta Verde", "hourly_rate": 800}))).await;
    assert_eq!(s, StatusCode::OK, "{c}");
    let (_, clients) = call(&app, "GET", "/api/clients", Some(&admin), None).await;
    let pv = clients.as_array().unwrap().iter().find(|c| c["id"] == 2).unwrap();
    assert_eq!(pv["hourly_rate"], 800.0);
    let (s, _) = call(&app, "PUT", "/api/settings", Some(&admin), Some(json!({"idle_threshold_minutes": 50}))).await;
    assert_eq!(s, StatusCode::UNPROCESSABLE_ENTITY);
    let (s, st) = call(&app, "PUT", "/api/settings", Some(&admin), Some(json!({"idle_threshold_minutes": 7}))).await;
    assert_eq!(s, StatusCode::OK);
    assert_eq!(st["idle_threshold_minutes"], "7");
    let (s, users) = call(&app, "GET", "/api/users", Some(&admin), None).await;
    assert_eq!(s, StatusCode::OK);
    assert!(users[0].get("password_hash").is_none() && users[0].get("token").is_none());
}

// ---------------------------------------------------------------- seguridad (OWASP)
async fn raw(app: &axum::Router, req: Request<Body>) -> axum::response::Response {
    app.clone().oneshot(req).await.unwrap()
}

#[tokio::test]
async fn owasp_cors_exact_and_security_headers() {
    let app = app();
    let t = login(&app, "ana@despacho.mx").await;
    for (origin, allowed) in [
        ("http://localhost:5173", true),
        ("http://127.0.0.1:47600", true),
        ("tauri://localhost", true),
        ("http://localhost.evil.com", false),
        ("http://127.0.0.1.evil.com", false),
        ("http://evil.com", false),
        ("https://localhost", false),
    ] {
        let req = Request::get("/api/me").header("authorization", format!("Bearer {t}")).header("origin", origin).body(Body::empty()).unwrap();
        let res = raw(&app, req).await;
        let acao = res.headers().get("access-control-allow-origin").map(|v| v.to_str().unwrap().to_string());
        assert_eq!(acao.as_deref() == Some(origin), allowed, "{origin}");
        assert_eq!(res.headers()["x-content-type-options"], "nosniff");
        assert_eq!(res.headers()["x-frame-options"], "DENY");
        assert_eq!(res.headers()["cache-control"], "no-store");
    }
}

#[tokio::test]
async fn owasp_password_change_needs_current_and_dates_are_validated() {
    let app = app();
    let t = login(&app, "carlos@despacho.mx").await;
    let (s, _) = call(&app, "PUT", "/api/me/password", Some(&t), Some(json!({"new_password": "Secuestro99"}))).await;
    assert_eq!(s, StatusCode::FORBIDDEN, "sin la contraseña actual no se cambia");
    let (s, _) = call(&app, "PUT", "/api/me/password", Some(&t), Some(json!({"current_password": "mala", "new_password": "Secuestro99"}))).await;
    assert_eq!(s, StatusCode::FORBIDDEN);
    for bad in ["2026-12-01'%20OR%20'1'='1", "..%2F..%2Fetc%2Fpasswd", "2026-13-45", "ayer"] {
        let t = login(&app, "ana@despacho.mx").await;
        let (s, _) = call(&app, "GET", &format!("/api/day?day={bad}"), Some(&t), None).await;
        assert_eq!(s, StatusCode::UNPROCESSABLE_ENTITY, "{bad}");
    }
}

#[tokio::test]
async fn owasp_login_lockout_after_five_failures() {
    let app = app();
    let mut codes = vec![];
    for i in 0..6 {
        let (s, _) = call(&app, "POST", "/api/login", None, Some(json!({"email": "nadie.bloqueo@despacho.mx", "password": format!("x{i}")}))).await;
        codes.push(s.as_u16());
    }
    assert_eq!(&codes[..4], &[401, 401, 401, 401]);
    assert_eq!(codes[4], 429, "{codes:?}");
    assert_eq!(codes[5], 429);
}

#[test]
fn owasp_sessions_expire() {
    let mut db = nt_core::open_db(":memory:", true).unwrap();
    let r = nt_core::service::login(&mut db, "admin@despacho.mx", "NextTime123!").unwrap();
    let token = r["token"].as_str().unwrap().to_string();
    assert!(nt_core::service::user_for_token(&mut db, &token).unwrap().is_some());
    db.exec("UPDATE sessions SET created_at = ? WHERE token = ?", nt_core::p!["2020-01-01T09:00:00-06:00", &token]).unwrap();
    assert!(nt_core::service::user_for_token(&mut db, &token).unwrap().is_none(), "sesión de hace años ya no sirve");
}

#[tokio::test]
async fn tutorial_is_shown_once_per_role() {
    let app = app();
    let t = login(&app, "carlos@despacho.mx").await;
    let (_, me) = call(&app, "GET", "/api/me", Some(&t), None).await;
    assert_eq!(me["tour_done"], "", "usuario nuevo: todavía no ve el tutorial");
    let (s, _) = call(&app, "PUT", "/api/me/tour", Some(&t), Some(json!({"done": "contador:1"}))).await;
    assert_eq!(s, StatusCode::OK);
    let (_, me) = call(&app, "GET", "/api/me", Some(&t), None).await;
    assert_eq!(me["tour_done"], "contador:1");
    for bad in ["jefe:1", "contador:", "contador:1; DROP TABLE users", "x"] {
        let (s, _) = call(&app, "PUT", "/api/me/tour", Some(&t), Some(json!({ "done": bad }))).await;
        assert_eq!(s, StatusCode::UNPROCESSABLE_ENTITY, "{bad}");
    }
    let (s, _) = call(&app, "PUT", "/api/me/tour", None, Some(json!({"done": "admin:1"}))).await;
    assert_eq!(s, StatusCode::UNAUTHORIZED);
}
