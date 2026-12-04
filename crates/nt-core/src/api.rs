//! API HTTP (axum) con el mismo contrato que la versión FastAPI, más login, reuniones,
//! páginas/apps y rentabilidad. La usa el frontend React (dentro de Tauri o en el navegador).

use crate::classifier as C;
use crate::db::Db;
use crate::error::{Error, R};
use crate::service::{self as S, AgentEvent, BlockPatch, ClientIn, IdleIn};
use crate::store::{self, User};
use crate::{p, time};
use axum::extract::{Path, Query, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, patch, post, put};
use axum::{Json, Router};
use serde::Deserialize;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

/// Estado compartido: la base de datos (SQLite o Supabase) con reconexión automática.
///
/// Nunca se cambia a otra base: si Supabase no responde, las llamadas devuelven 503
/// ("Sin conexión") y se vuelve a intentar en la siguiente; el agente guarda todo en su
/// cola SQLite cifrada mientras tanto.
pub struct AppState {
    url: String,
    db: Mutex<Option<Db>>,
    last_try: Mutex<Option<std::time::Instant>>,
}

impl AppState {
    /// Con una base ya abierta.
    pub fn new(db: Db) -> AppState {
        AppState { url: db.url.clone(), db: Mutex::new(Some(db)), last_try: Mutex::new(None) }
    }

    /// Conecta cuando se necesite (y reintenta si no hay conexión).
    pub fn lazy(url: &str) -> AppState {
        AppState { url: url.to_string(), db: Mutex::new(None), last_try: Mutex::new(None) }
    }

    pub fn is_connected(&self) -> bool {
        self.db.lock().unwrap_or_else(|e| e.into_inner()).as_ref().is_some_and(|d| !d.is_closed())
    }

    /// Ejecuta `f` con la base; si la conexión se perdió, se reconecta.
    pub fn with<T>(&self, f: impl FnOnce(&mut Db) -> R<T>) -> R<T> {
        let mut guard = self.db.lock().unwrap_or_else(|e| e.into_inner());
        if guard.as_ref().is_some_and(|d| d.is_closed()) {
            tracing::warn!("se perdió la conexión con la base; se reconectará");
            *guard = None;
        }
        if guard.is_none() {
            // no martillar al servidor: como máximo un intento cada 3 s
            let mut last = self.last_try.lock().unwrap_or_else(|e| e.into_inner());
            if last.is_some_and(|t| t.elapsed() < std::time::Duration::from_secs(3)) {
                return Err(Error::op("Sin conexión con la base de datos; se reintentará en unos segundos", 503));
            }
            *last = Some(std::time::Instant::now());
            match crate::open_db(&self.url, true) {
                Ok(db) => {
                    tracing::info!("conectado a la base de datos");
                    *guard = Some(db);
                }
                Err(e) => {
                    tracing::warn!("sin conexión con la base: {e}");
                    return Err(Error::op("Sin conexión con la base de datos; se reintentará en unos segundos", 503));
                }
            }
        }
        let db = guard.as_mut().expect("conectada");
        let r = f(db);
        if let Err(Error::Db(m)) = &r {
            if db.is_closed() {
                *guard = None;
                return Err(Error::op(format!("Se perdió la conexión con la base de datos: {m}"), 503));
            }
        }
        r
    }
}

pub type St = Arc<AppState>;

pub struct ApiErr(u16, String);

impl From<Error> for ApiErr {
    fn from(e: Error) -> Self {
        if let Error::Db(m) = &e {
            // el detalle solo va a la bitácora del servidor (A05: sin filtrar SQL ni rutas)
            tracing::error!("error de base de datos: {m}");
            return ApiErr(500, "Ocurrió un error interno; intenta de nuevo en un momento".into());
        }
        ApiErr(e.status(), e.message())
    }
}

impl IntoResponse for ApiErr {
    fn into_response(self) -> Response {
        let code = StatusCode::from_u16(self.0).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
        (code, Json(json!({"detail": self.1}))).into_response()
    }
}

type Res = Result<Json<Value>, ApiErr>;

fn token_of(h: &HeaderMap) -> String {
    let auth = h.get("authorization").and_then(|v| v.to_str().ok()).unwrap_or("");
    let t = auth.strip_prefix("Bearer ").unwrap_or(auth).trim();
    if !t.is_empty() {
        return t.to_string();
    }
    h.get("x-user-token").and_then(|v| v.to_str().ok()).unwrap_or("").trim().to_string()
}

fn auth(db: &mut Db, token: &str) -> R<User> {
    S::user_for_token(db, token)?.ok_or_else(|| Error::op("Sesión inválida o vencida", 401))
}

fn require(u: &User, admin_only: bool) -> R<()> {
    if admin_only && !u.is_admin() {
        return Err(Error::op("Sólo administradores", 403));
    }
    if !admin_only && !u.is_manager() {
        return Err(Error::op("Sólo coordinadores o administradores", 403));
    }
    Ok(())
}

/// Ejecuta `f` con la base de datos en un hilo de bloqueo, dentro de una transacción.
async fn run<F>(st: &St, h: &HeaderMap, f: F) -> Res
where
    F: FnOnce(&mut Db, &User) -> R<Value> + Send + 'static,
{
    let st = st.clone();
    let token = token_of(h);
    tokio::task::spawn_blocking(move || {
        st.with(|db| {
            db.tx(|db| {
                let u = auth(db, &token)?;
                f(db, &u)
            })
        })
    })
    .await
    .map_err(|e| ApiErr(500, e.to_string()))?
    .map(Json)
    .map_err(ApiErr::from)
}

/// Igual que `run` pero sin sesión (login, catálogos públicos).
async fn run_public<F>(st: &St, f: F) -> Res
where
    F: FnOnce(&mut Db) -> R<Value> + Send + 'static,
{
    let st = st.clone();
    tokio::task::spawn_blocking(move || st.with(|db| db.tx(f)))
    .await
    .map_err(|e| ApiErr(500, e.to_string()))?
    .map(Json)
    .map_err(ApiErr::from)
}

fn to_json<T: serde::Serialize>(v: T) -> R<Value> {
    Ok(serde_json::to_value(v)?)
}

// ---------------------------------------------------------------- cuerpos y consultas
#[derive(Deserialize)]
struct LoginIn {
    email: String,
    password: String,
}
#[derive(Deserialize)]
struct PasswordIn {
    #[serde(default)]
    current_password: String,
    new_password: String,
}
#[derive(Deserialize)]
struct EventBatch {
    events: Vec<AgentEvent>,
}
#[derive(Deserialize, Default)]
struct DayQ {
    day: Option<String>,
    user_id: Option<i64>,
}
#[derive(Deserialize)]
struct RangeQ {
    date_from: String,
    date_to: String,
    user_id: Option<i64>,
    #[serde(default)]
    everyone: bool,
}
#[derive(Deserialize)]
struct IdsIn {
    ids: Vec<i64>,
    user_id: Option<i64>,
}
#[derive(Deserialize)]
struct SplitIn {
    seconds: i64,
    client_id: Option<i64>,
    process: String,
    notes: Option<String>,
}
#[derive(Deserialize)]
struct ManualIn {
    day: String,
    client_id: Option<i64>,
    process: String,
    seconds: i64,
    #[serde(default)]
    notes: String,
    #[serde(default)]
    phone: bool,
    user_id: Option<i64>,
}
#[derive(Deserialize)]
struct IdleResolve {
    action: String,
    client_id: Option<i64>,
    process: Option<String>,
    notes: Option<String>,
}
#[derive(Deserialize, Default)]
struct CloseIn {
    #[serde(default)]
    notes: String,
    user_id: Option<i64>,
}
#[derive(Deserialize)]
struct MeetingStart {
    client_id: Option<i64>,
    process: Option<String>,
    #[serde(default)]
    notes: String,
}
#[derive(Deserialize, Default)]
struct MeetingStop {
    #[serde(default, deserialize_with = "some_value")]
    client_id: Option<Option<i64>>,
    notes: Option<String>,
}
fn some_value<'de, D: serde::Deserializer<'de>>(d: D) -> Result<Option<Option<i64>>, D::Error> {
    Ok(Some(Option::<i64>::deserialize(d)?))
}
#[derive(Deserialize)]
struct CostIn {
    hourly_cost: f64,
}

/// Fecha AAAA-MM-DD válida (A03: nada de texto libre en parámetros de fecha).
fn valid_day(d: &str) -> R<String> {
    let d = d.trim();
    if d.len() == 10 && chrono::NaiveDate::parse_from_str(d, "%Y-%m-%d").is_ok() {
        Ok(d.to_string())
    } else {
        Err(Error::op("Fecha no válida: usa el formato AAAA-MM-DD", 422))
    }
}

fn day_or_today(d: Option<String>) -> R<String> {
    match d {
        Some(d) => valid_day(&d),
        None => Ok(time::today()),
    }
}

/// Dueño de los bloques de una acción en lote (o el usuario indicado / el actual).
fn ids_owner(db: &mut Db, u: &User, ids: &[i64], user_id: Option<i64>) -> R<i64> {
    if let Some(uid) = user_id {
        return Ok(uid);
    }
    match ids.first() {
        Some(first) => S::block_owner(db, *first).or(Ok(u.id)),
        None => Ok(u.id),
    }
}

// ---------------------------------------------------------------- router
pub fn router(state: St, static_dir: Option<PathBuf>) -> Router {
    let api = Router::new()
        .route("/api/health", get(health))
        // login
        .route("/api/login", post(login))
        .route("/api/logout", post(logout))
        .route("/api/me", get(me))
        .route("/api/me/password", put(change_password))
        .route("/api/me/tour", put(tour_done))
        // agente
        .route("/api/agent/config", get(agent_config))
        .route("/api/agent/events", post(agent_events))
        .route("/api/agent/idle", post(agent_idle))
        // catálogos
        .route("/api/processes", get(|| async { Json(json!(C::PROCESSES)) }))
        .route("/api/clients", get(clients).post(create_client))
        .route("/api/clients/{id}", put(update_client))
        .route("/api/settings", get(settings).put(put_settings))
        .route("/api/learned-rules", get(learned_rules))
        .route("/api/users", get(users).post(create_user))
        .route("/api/users/{id}/cost", put(set_cost))
        .route("/api/users/{id}", patch(update_user).delete(deactivate_user))
        // bandeja, Corte de Día y roles
        .route("/api/day", get(day_summary))
        .route("/api/cuts/pending", get(pending_cuts))
        .route("/api/day/{day}/cut", get(day_cut))
        .route("/api/day/{day}/close", post(close_day))
        .route("/api/day/{day}/confirm", post(confirm_day))
        .route("/api/team/day", get(team_day))
        .route("/api/team/users/{uid}/day", get(team_user_day))
        .route("/api/blocks/{id}", patch(patch_block))
        .route("/api/blocks/confirm", post(confirm_blocks))
        .route("/api/blocks/merge", post(merge_blocks))
        .route("/api/blocks/{id}/split", post(split_block))
        .route("/api/blocks/discard", post(discard_blocks))
        .route("/api/blocks/manual", post(manual_block))
        .route("/api/idle/{id}/resolve", post(resolve_idle))
        // reuniones, páginas y reportes
        .route("/api/meetings/current", get(meeting_current))
        .route("/api/meetings/start", post(meeting_start))
        .route("/api/meetings/stop", post(meeting_stop))
        .route("/api/sites", get(sites))
        .route("/api/reports/summary", get(report_summary))
        .route("/api/reports/profitability", get(report_profitability))
        .with_state(state);

    let api = api.layer(
        tower_http::cors::CorsLayer::new()
            .allow_origin(tower_http::cors::AllowOrigin::predicate(|origin, _| {
                origin.to_str().is_ok_and(allowed_origin)
            }))
            .allow_methods(tower_http::cors::Any)
            .allow_headers(tower_http::cors::Any),
    );

    let app = match static_dir {
        Some(dir) if dir.join("index.html").exists() => {
            let index = dir.join("index.html");
            api.fallback_service(tower_http::services::ServeDir::new(dir).fallback(tower_http::services::ServeFile::new(index)))
        }
        _ => api,
    };
    app.layer(axum::middleware::map_response(security_headers))
}

/// Orígenes del navegador permitidos: la app de escritorio y localhost/127.0.0.1 con puerto.
/// Comparación exacta del host (antes "http://localhost.evil.com" pasaba por prefijo).
pub fn allowed_origin(o: &str) -> bool {
    if matches!(o, "tauri://localhost" | "http://tauri.localhost" | "https://tauri.localhost") {
        return true;
    }
    let Some(rest) = o.strip_prefix("http://") else { return false };
    let (host, port) = match rest.split_once(':') {
        Some((h, p)) => (h, Some(p)),
        None => (rest, None),
    };
    let port_ok = port.is_none_or(|p| !p.is_empty() && p.len() <= 5 && p.bytes().all(|b| b.is_ascii_digit()));
    matches!(host, "localhost" | "127.0.0.1") && port_ok
}

/// Cabeceras de seguridad (A05) en todas las respuestas.
async fn security_headers(mut res: Response) -> Response {
    use axum::http::header::{self, HeaderValue};
    let h = res.headers_mut();
    let is_html = h
        .get(header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| v.starts_with("text/html"));
    h.insert(header::X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff"));
    h.insert(header::X_FRAME_OPTIONS, HeaderValue::from_static("DENY"));
    h.insert(header::REFERRER_POLICY, HeaderValue::from_static("no-referrer"));
    h.insert(
        "permissions-policy",
        HeaderValue::from_static("camera=(), microphone=(), geolocation=(), payment=()"),
    );
    if is_html {
        h.insert(
            header::CONTENT_SECURITY_POLICY,
            HeaderValue::from_static(
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; \
                 font-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; \
                 object-src 'none'",
            ),
        );
    } else {
        // respuestas del API: que nadie las guarde en caché (datos personales y de clientes)
        h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    }
    res
}

/// Arranca el servidor en `addr` (p. ej. "127.0.0.1:47611").
pub async fn serve(state: St, addr: &str, static_dir: Option<PathBuf>) -> anyhow::Result<()> {
    let listener = tokio::net::TcpListener::bind(addr).await?;
    tracing::info!("API de Next Time en http://{addr}");
    axum::serve(listener, router(state, static_dir)).await?;
    Ok(())
}

// ---------------------------------------------------------------- handlers
async fn health(State(st): State<St>) -> Json<Value> {
    let connected = tokio::task::spawn_blocking(move || st.with(|_| Ok(())).is_ok()).await.unwrap_or(false);
    Json(json!({"ok": true, "app": "Next Time", "version": env!("CARGO_PKG_VERSION"), "database": connected}))
}

async fn login(State(st): State<St>, Json(b): Json<LoginIn>) -> Res {
    run_public(&st, move |db| S::login(db, &b.email, &b.password)).await
}

async fn logout(State(st): State<St>, h: HeaderMap) -> Res {
    let token = token_of(&h);
    run_public(&st, move |db| {
        S::logout(db, &token)?;
        Ok(json!({"ok": true}))
    })
    .await
}

async fn me(State(st): State<St>, h: HeaderMap) -> Res {
    run(&st, &h, |_, u| {
        // A07: la contraseña de prueba es pública (README); la pantalla avisa hasta que se cambie
        let default_password = store::check_password(store::DEMO_PASSWORD, u.password_hash.as_deref());
        Ok(json!({"id": u.id, "name": u.name, "role": u.role, "username": u.username, "email": u.email,
                  "default_password": default_password, "tour_done": u.tour_done}))
    })
    .await
}

#[derive(Deserialize)]
struct TourIn {
    done: String,
}

/// Marca el tutorial de bienvenida como visto ("contador:1"); vacío lo vuelve a mostrar.
async fn tour_done(State(st): State<St>, h: HeaderMap, Json(b): Json<TourIn>) -> Res {
    run(&st, &h, move |db, u| {
        let done = b.done.trim();
        let valid = done.is_empty()
            || done.split_once(':').is_some_and(|(role, v)| {
                S::ROLES.contains(&role) && !v.is_empty() && v.len() <= 8 && v.chars().all(|c| c.is_ascii_digit())
            });
        if !valid {
            return Err(Error::op("Valor de tutorial no válido", 422));
        }
        db.exec("UPDATE users SET tour_done = ? WHERE id = ?", p![done.to_string(), u.id])?;
        Ok(json!({"tour_done": done}))
    })
    .await
}

async fn change_password(State(st): State<St>, h: HeaderMap, Json(b): Json<PasswordIn>) -> Res {
    run(&st, &h, move |db, u| {
        // A07: con una sesión robada no se puede secuestrar la cuenta
        if !store::check_password(&b.current_password, u.password_hash.as_deref()) {
            return Err(Error::op("La contraseña actual no coincide", 403));
        }
        S::set_password(db, u.id, &b.new_password)?;
        Ok(json!({"ok": true}))
    })
    .await
}

async fn agent_config(State(st): State<St>, h: HeaderMap) -> Res {
    run(&st, &h, |db, u| {
        let s = store::get_settings(db)?;
        let n = |k: &str, d: f64| store::setting_f64(&s, k, d) as i64;
        Ok(json!({
            "user": {"id": u.id, "name": u.name, "role": u.role},
            "idle_threshold_minutes": n("idle_threshold_minutes", 5.0),
            "sample_seconds": n("sample_seconds", 2.0),
            "dead_time_min_minutes": n("dead_time_min_minutes", 10.0),
        }))
    })
    .await
}

async fn agent_events(State(st): State<St>, h: HeaderMap, Json(b): Json<EventBatch>) -> Res {
    run(&st, &h, move |db, u| S::ingest_events(db, u.id, &b.events)).await
}

async fn agent_idle(State(st): State<St>, h: HeaderMap, Json(b): Json<IdleIn>) -> Res {
    run(&st, &h, move |db, u| S::agent_idle(db, u, &b)).await
}

async fn clients(State(st): State<St>, h: HeaderMap) -> Res {
    run(&st, &h, |db, _| Ok(json!(store::load_clients(db, false)?.iter().map(|c| c.to_json()).collect::<Vec<_>>()))).await
}

async fn create_client(State(st): State<St>, h: HeaderMap, Json(c): Json<ClientIn>) -> Res {
    run(&st, &h, move |db, u| {
        require(u, true)?;
        S::save_client(db, &c, None)
    })
    .await
}

async fn update_client(State(st): State<St>, h: HeaderMap, Path(id): Path<i64>, Json(c): Json<ClientIn>) -> Res {
    run(&st, &h, move |db, u| {
        require(u, true)?;
        S::save_client(db, &c, Some(id))
    })
    .await
}

async fn settings(State(st): State<St>, h: HeaderMap) -> Res {
    run(&st, &h, |db, _| to_json(store::get_settings(db)?)).await
}

async fn put_settings(State(st): State<St>, h: HeaderMap, Json(b): Json<serde_json::Map<String, Value>>) -> Res {
    run(&st, &h, move |db, u| {
        require(u, true)?;
        to_json(S::save_settings(db, &b)?)
    })
    .await
}

async fn learned_rules(State(st): State<St>, h: HeaderMap) -> Res {
    run(&st, &h, |db, _| to_json(store::learned_rules_json(db)?)).await
}

#[derive(Deserialize)]
struct UsersQ {
    all: Option<u8>,
}

async fn users(State(st): State<St>, h: HeaderMap, Query(q): Query<UsersQ>) -> Res {
    run(&st, &h, move |db, u| {
        require(u, false)?;
        // el admin puede ver también a quienes dio de baja
        let only_active = !(q.all == Some(1) && u.is_admin());
        Ok(json!(store::load_users(db, only_active)?.iter().map(User::public_json).collect::<Vec<_>>()))
    })
    .await
}

async fn create_user(State(st): State<St>, h: HeaderMap, Json(b): Json<S::UserIn>) -> Res {
    run(&st, &h, move |db, u| S::create_user(db, u, &b)).await
}

async fn update_user(State(st): State<St>, h: HeaderMap, Path(id): Path<i64>, Json(b): Json<S::UserPatch>) -> Res {
    run(&st, &h, move |db, u| S::update_user(db, u, id, &b)).await
}

/// "Borrar" a alguien es darlo de baja: su historial de horas se conserva.
async fn deactivate_user(State(st): State<St>, h: HeaderMap, Path(id): Path<i64>) -> Res {
    run(&st, &h, move |db, u| S::update_user(db, u, id, &S::UserPatch { active: Some(false), ..Default::default() })).await
}

async fn set_cost(State(st): State<St>, h: HeaderMap, Path(id): Path<i64>, Json(b): Json<CostIn>) -> Res {
    run(&st, &h, move |db, u| {
        require(u, true)?;
        if b.hourly_cost < 0.0 {
            return Err(Error::op("El costo no puede ser negativo", 422));
        }
        db.exec("UPDATE users SET hourly_cost = ? WHERE id = ?", p![b.hourly_cost, id])?;
        Ok(json!({"ok": true}))
    })
    .await
}

async fn day_summary(State(st): State<St>, h: HeaderMap, Query(q): Query<DayQ>) -> Res {
    run(&st, &h, move |db, u| {
        let target = q.user_id.unwrap_or(u.id);
        S::get_day_for_viewer(db, u, target, &day_or_today(q.day)?, None)
    })
    .await
}

async fn pending_cuts(State(st): State<St>, h: HeaderMap) -> Res {
    run(&st, &h, |db, u| Ok(json!({"days": S::pending_cut_days(db, u.id, None)?}))).await
}

async fn day_cut(State(st): State<St>, h: HeaderMap, Path(day): Path<String>, Query(q): Query<DayQ>) -> Res {
    run(&st, &h, move |db, u| S::get_day_for_viewer(db, u, q.user_id.unwrap_or(u.id), &valid_day(&day)?, None)).await
}

async fn close_day(State(st): State<St>, h: HeaderMap, Path(day): Path<String>, body: Option<Json<CloseIn>>) -> Res {
    let b = body.map(|Json(b)| b).unwrap_or_default();
    run(&st, &h, move |db, u| S::close_day_cut(db, u, b.user_id.unwrap_or(u.id), &valid_day(&day)?, &b.notes, None)).await
}

async fn confirm_day(State(st): State<St>, h: HeaderMap, Path(day): Path<String>, Query(q): Query<DayQ>) -> Res {
    run(&st, &h, move |db, u| S::confirm_day(db, q.user_id.unwrap_or(u.id), &valid_day(&day)?, u, None)).await
}

async fn team_day(State(st): State<St>, h: HeaderMap, Query(q): Query<DayQ>) -> Res {
    run(&st, &h, move |db, u| to_json(S::list_team_day_status(db, u, &day_or_today(q.day)?, None)?)).await
}

async fn team_user_day(State(st): State<St>, h: HeaderMap, Path(uid): Path<i64>, Query(q): Query<DayQ>) -> Res {
    run(&st, &h, move |db, u| S::get_day_for_viewer(db, u, uid, &day_or_today(q.day)?, None)).await
}

async fn patch_block(State(st): State<St>, h: HeaderMap, Path(id): Path<i64>, Json(b): Json<BlockPatch>) -> Res {
    run(&st, &h, move |db, u| Ok(json!({"id": S::patch_block(db, id, &b, u)?}))).await
}

async fn confirm_blocks(State(st): State<St>, h: HeaderMap, Json(b): Json<IdsIn>) -> Res {
    run(&st, &h, move |db, u| {
        let target = ids_owner(db, u, &b.ids, b.user_id)?;
        S::confirm(db, target, &b.ids, u, None)
    })
    .await
}

async fn merge_blocks(State(st): State<St>, h: HeaderMap, Json(b): Json<IdsIn>) -> Res {
    run(&st, &h, move |db, u| {
        let target = ids_owner(db, u, &b.ids, b.user_id)?;
        Ok(json!({"id": S::merge(db, target, &b.ids, u, None)?}))
    })
    .await
}

async fn split_block(State(st): State<St>, h: HeaderMap, Path(id): Path<i64>, Json(b): Json<SplitIn>) -> Res {
    run(&st, &h, move |db, u| {
        let owner = S::block_owner(db, id)?;
        Ok(json!({"id": S::split(db, owner, id, b.seconds, b.client_id, &b.process, b.notes.as_deref(), u, None)?}))
    })
    .await
}

async fn discard_blocks(State(st): State<St>, h: HeaderMap, Json(b): Json<IdsIn>) -> Res {
    run(&st, &h, move |db, u| {
        let target = ids_owner(db, u, &b.ids, b.user_id)?;
        S::discard(db, target, &b.ids, u, None)?;
        Ok(json!({"ok": true}))
    })
    .await
}

async fn manual_block(State(st): State<St>, h: HeaderMap, Json(b): Json<ManualIn>) -> Res {
    run(&st, &h, move |db, u| {
        let tool = if b.phone { "Teléfono" } else { "Manual" };
        let id = S::add_manual(db, b.user_id.unwrap_or(u.id), &valid_day(&b.day)?, b.client_id, &b.process, b.seconds, &b.notes, tool, u, None)?;
        Ok(json!({"id": id}))
    })
    .await
}

async fn resolve_idle(State(st): State<St>, h: HeaderMap, Path(id): Path<i64>, Json(b): Json<IdleResolve>) -> Res {
    run(&st, &h, move |db, u| {
        let owner = db
            .one("SELECT user_id FROM idle_periods WHERE id = ?", p![id])?
            .map(|r| r.i("user_id"))
            .ok_or_else(|| Error::op("Periodo de inactividad no encontrado", 404))?;
        S::resolve_idle(db, owner, id, &b.action, b.client_id, b.process.as_deref(), b.notes.as_deref(), u, None)
    })
    .await
}

async fn meeting_current(State(st): State<St>, h: HeaderMap) -> Res {
    run(&st, &h, |db, u| Ok(json!({"meeting": S::running_meeting(db, u.id)?}))).await
}

async fn meeting_start(State(st): State<St>, h: HeaderMap, Json(b): Json<MeetingStart>) -> Res {
    run(&st, &h, move |db, u| {
        let process = b.process.clone().unwrap_or_else(|| C::LLAMADAS.to_string());
        Ok(json!({"meeting": S::start_meeting(db, u.id, b.client_id, &process, &b.notes, None)?}))
    })
    .await
}

async fn meeting_stop(State(st): State<St>, h: HeaderMap, body: Option<Json<MeetingStop>>) -> Res {
    let b = body.map(|Json(b)| b).unwrap_or_default();
    run(&st, &h, move |db, u| S::stop_meeting(db, u, b.client_id, b.notes.as_deref(), None)).await
}

async fn sites(State(st): State<St>, h: HeaderMap, Query(q): Query<RangeQ>) -> Res {
    run(&st, &h, move |db, u| to_json(S::sites(db, u, &valid_day(&q.date_from)?, &valid_day(&q.date_to)?, q.user_id, q.everyone, None)?)).await
}

async fn report_summary(State(st): State<St>, h: HeaderMap, Query(q): Query<RangeQ>) -> Res {
    run(&st, &h, move |db, u| {
        require(u, true)?;
        to_json(S::report(db, &valid_day(&q.date_from)?, &valid_day(&q.date_to)?, q.user_id)?)
    })
    .await
}

async fn report_profitability(State(st): State<St>, h: HeaderMap, Query(q): Query<RangeQ>) -> Res {
    run(&st, &h, move |db, u| {
        require(u, true)?;
        to_json(S::profitability(db, &valid_day(&q.date_from)?, &valid_day(&q.date_to)?, q.user_id)?)
    })
    .await
}
