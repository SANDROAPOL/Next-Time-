//! Motor de clasificación: detecta Cliente y Proceso de cada evento.
//!
//! Niveles (orden estricto de prioridad):
//!   1. Ruta de carpeta: el archivo está dentro de una carpeta raíz del cliente.
//!   2. Sistema: encabezado de Aspel (COI/NOI/SAE) o portal fiscal (empresa, número o RFC).
//!   5. Regla aprendida (Etapa 2): firma específica aprendida del historial.
//!   3. Alias / palabras clave del cliente en título, archivo o URL.
//!   4. Contexto: herencia temporal para mensajería (ver `consolidation`).
//!
//! Funciones puras; es una traducción fiel de `core/classifier.py`.

use crate::store::{Client, LearnedRule};
use regex::Regex;
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet};
use std::sync::LazyLock;
use unicode_normalization::{char::is_combining_mark, UnicodeNormalization};

// ---------------------------------------------------------------- procesos
pub const NOMINAS: &str = "Nóminas y Seguridad Social";
pub const IMPUESTOS: &str = "Contabilidad e Impuestos";
pub const FACTURACION: &str = "Facturación";
pub const ENVIO: &str = "Envío / Gestión de Información";
pub const LLAMADAS: &str = "Llamadas y Reuniones";
pub const TRAMITES: &str = "Trámites presenciales";
pub const INTERNO: &str = "Administración interna";
pub const SIN_CLASIFICAR: &str = "Sin clasificar";

pub const PROCESSES: [&str; 8] = [NOMINAS, IMPUESTOS, FACTURACION, ENVIO, LLAMADAS, TRAMITES, INTERNO, SIN_CLASIFICAR];
pub const SUBSTANTIVE: [&str; 3] = [NOMINAS, IMPUESTOS, FACTURACION];

// ---------------------------------------------------------------- herramientas
const TOOL_BY_PROCESS: &[(&str, &str)] = &[
    ("excel", "Excel"), ("winword", "Word"), ("microsoft excel", "Excel"), ("microsoft word", "Word"),
    ("contpaq", "CONTPAQi"), ("contpaqi", "CONTPAQi"), ("sua", "SUA"), ("diot", "DIOT"), ("declarasat", "DeclaraSAT"),
    ("acrobat", "PDF"), ("acrord32", "PDF"), ("foxitpdfreader", "PDF"), ("foxitreader", "PDF"),
    ("sumatrapdf", "PDF"), ("preview", "PDF"), ("vista previa", "PDF"), ("adobe acrobat reader", "PDF"),
    ("chrome", "Chrome"), ("google chrome", "Chrome"), ("msedge", "Edge"), ("microsoft edge", "Edge"),
    ("firefox", "Firefox"), ("safari", "Safari"), ("brave", "Brave"),
    ("whatsapp", "WhatsApp"), ("whatsapp.root", "WhatsApp"),
    ("outlook", "Outlook"), ("microsoft outlook", "Outlook"), ("olk", "Outlook"), ("mail", "Correo"),
    ("thunderbird", "Correo"), ("explorer", "Explorador"), ("finder", "Explorador"),
    ("teams", "Teams"), ("ms-teams", "Teams"), ("microsoft teams", "Teams"), ("zoom", "Zoom"),
    ("webex", "Webex"), ("ciscowebexstart", "Webex"),
    ("notepad", "Bloc de notas"), ("xmlviewer", "Visor XML"),
    // apps de la tienda de Windows (el agente ya entrega su proceso real)
    ("calculatorapp", "Calculadora"), ("calculator", "Calculadora"), ("calc", "Calculadora"),
    ("mspaint", "Paint"), ("paintapp", "Paint"), ("photos", "Fotos"), ("microsoft.photos", "Fotos"),
    ("snippingtool", "Recortes"), ("screenclippinghost", "Recortes"), ("windowsterminal", "Terminal"),
    ("hxoutlook", "Correo"), ("hxcalendarappimm", "Calendario"), ("wordpad", "WordPad"),
];

/// Las apps de la tienda de Windows (Calculadora, Fotos, Correo...) corren dentro de
/// `ApplicationFrameHost.exe`. Si el agente no pudo ver el proceso real (agentes anteriores o la app
/// minimizada), se usa el título de la ventana, que es el nombre de la app ("Calculadora").
pub fn normalize_process(process_name: &str, window_title: &str) -> String {
    let p = process_name.trim().to_lowercase();
    if p.strip_suffix(".exe").unwrap_or(&p) != "applicationframehost" {
        return process_name.to_string();
    }
    // "Fotos - imagen.jpg" -> "Fotos"; "Calculadora" -> "Calculadora"
    let t = window_title.trim();
    let app = t.rsplit(['-', '–', '—']).next().unwrap_or("").trim();
    let app = if app.is_empty() { t } else { app };
    if app.is_empty() { "App de Windows".into() } else { app.to_string() }
}
pub const BROWSERS: [&str; 5] = ["Chrome", "Edge", "Firefox", "Safari", "Brave"];
const ASPEL: [&str; 7] = ["COI", "NOI", "SAE", "Banco", "FACTURe", "Caja", "PROD"];
/// Mensajería y correo: "Envío / Gestión de Información" (y se pueden englobar al cliente vecino).
const COMM_TOOLS: [&str; 4] = ["WhatsApp", "Outlook", "Correo", "Gmail"];
/// Videollamadas: "Llamadas y Reuniones".
const MEETING_TOOLS: [&str; 4] = ["Teams", "Zoom", "Meet", "Webex"];
/// Claves de 3-4 letras: solo cuentan como nombre exacto del ejecutable (o con "aspel" / versión),
/// para que "Coincidir.exe" o "NoiseTool.exe" no se tomen como Aspel.
const ASPEL_EXE: &[(&str, &str)] = &[
    ("coi", "COI"), ("noi", "NOI"), ("sae", "SAE"), ("banco", "Banco"), ("fact", "FACTURe"),
    ("facture", "FACTURe"), ("caja", "Caja"), ("prod", "PROD"),
];

const WEB_TOOLS: &[(&str, &str)] = &[
    ("web.whatsapp.com", "WhatsApp"),
    ("mail.google.com", "Gmail"),
    ("outlook.office.com", "Outlook"),
    ("outlook.live.com", "Outlook"),
    ("meet.google.com", "Meet"),
    ("teams.microsoft.com", "Teams"),
    ("teams.live.com", "Teams"),
    ("zoom.us", "Zoom"),
    ("webex.com", "Webex"),
];

// ---------------------------------------------------------------- portales
const NOMINA_DOMAINS: [&str; 5] = ["idse.imss.gob.mx", "imss.gob.mx", "sua", "infonavit.org.mx", "infonavit"];
const SAT_DOMAINS: [&str; 1] = ["sat.gob.mx"];
const FACTURA_DOMAINS: [&str; 5] = ["facturacion", "facturama", "factura", "contpaqi", "timbrado"];

const PROCESS_KEYWORDS: &[(&str, &[&str])] = &[
    (
        NOMINAS,
        &["nomina", "nominas", "prenomina", "timbrado de nomina", "finiquito", "aguinaldo", "cuotas",
          "incidencias", "imss", "idse", "sua", "infonavit", "ptu", "recibos de nomina", "liquidacion",
          "vacaciones", "sbc"],
    ),
    (
        FACTURACION,
        &["factura", "facturas", "facturacion", "cfdi", "complemento de pago", "rep", "carta porte",
          "cancelacion", "nota de credito", "emision"],
    ),
    (
        IMPUESTOS,
        &["impuesto", "impuestos", "declaracion", "declaraciones", "provisional", "anual", "diot",
          "opinion de cumplimiento", "papel de trabajo", "papel trabajo", "iva", "isr", "xml", "balanza",
          "contabilidad electronica", "conciliacion bancaria", "poliza", "polizas", "estados financieros",
          "estado de cuenta", "auxiliar", "depreciacion", "declarasat", "buzon tributario", "contabilidad",
          "bancos"],
    ),
];
const PROCESS_TIEBREAK: [&str; 3] = [NOMINAS, FACTURACION, IMPUESTOS];

const GENERIC_WINDOW_TITLES: &[&str] = &[
    "", "whatsapp", "whatsapp web", "outlook", "microsoft outlook", "correo", "mail", "gmail",
    "bandeja de entrada", "inbox", "recibidos", "enviados", "borradores", "google chrome", "chrome",
    "microsoft edge", "edge", "mozilla firefox", "firefox", "safari", "brave", "opera", "sin titulo",
    "untitled", "inicio", "home", "nueva pestana", "new tab", "explorador de archivos", "explorador",
    "file explorer", "windows explorer", "este equipo", "this pc", "teams", "microsoft teams", "zoom",
    "configuracion", "settings", "excel", "microsoft excel", "libro1", "libro 1", "word", "microsoft word",
    "documento1", "documento 1", "bloc de notas", "notepad", "acrobat reader", "adobe acrobat reader",
    "foxit pdf reader", "visor xml", "youtube", "google", "diot", "declaraciones", "factura electronica",
    "idse", "buzon tributario",
];

static SEPARATORS: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"[_\-\.\\/,;:|()\[\]{}+]+").unwrap());
static SPACES: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\s+").unwrap());
static APP_SUFFIX: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(
        r"(?i)\s*[-–—]\s*(?:google chrome|chrome|microsoft edge|edge|mozilla firefox|firefox|brave|safari|microsoft excel|excel|microsoft word|word|microsoft outlook|outlook|adobe acrobat reader(?:\s*\([^)]*\))?|acrobat reader|foxit pdf reader|bloc de notas|notepad|whatsapp|microsoft teams|teams)\s*$",
    )
    .unwrap()
});
static RFC_RE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\b([A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3})\b").unwrap());
static EMPRESA_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)empresa\s*(?:no\.?|num\.?|#)?\s*0*(\d{1,3})\s*(?:[-–:]\s*(.+))?").unwrap()
});
static LEGAL_SUFFIX: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\b(s ?a|s de r ?l|de c ?v|sa de cv|s de rl de cv|sc|sapi)\b").unwrap());
static PATH_START: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^([a-zA-Z]:[\\/]|\\\\|/)").unwrap());
static NOTIF_PREFIX: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^\(\d+\)\s*").unwrap());
static NOTIF_SUFFIX: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\s*\(\d+\)$").unwrap());
static GENERIC_START: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^(bandeja de entrada|inbox|correo|recibidos|sin titulo|untitled)\b").unwrap());
static GENERIC_MAIL_PATH: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^(|mail(/u/\d+)?(/\d+)?(/(inbox|sent|drafts|archive|junkemail|deleteditems))?|owa(/.*)?)$").unwrap()
});
static DRIVE_ROOT: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^([a-z]:|/)$").unwrap());

// ================================================================ utilidades
fn strip_accents(s: &str) -> String {
    s.nfkd().filter(|c| !is_combining_mark(*c)).collect()
}

/// minúsculas, sin acentos, separadores (_ - . / \) convertidos en espacio.
pub fn norm(text: &str) -> String {
    if text.is_empty() {
        return String::new();
    }
    let t = strip_accents(text).to_lowercase();
    let t = SEPARATORS.replace_all(&t, " ");
    SPACES.replace_all(&t, " ").trim().to_string()
}

pub fn norm_path(p: &str) -> String {
    if p.is_empty() {
        return String::new();
    }
    strip_accents(p).replace('\\', "/").trim_end_matches('/').to_lowercase()
}

pub fn looks_like_path(s: &str) -> bool {
    PATH_START.is_match(s)
}

fn is_word_char(c: char) -> bool {
    c.is_ascii_lowercase() || c.is_ascii_digit()
}

/// ¿Aparece `term` en `text` como palabra completa (sin letras/dígitos pegados)?
pub fn word_in(text: &str, term: &str) -> bool {
    if term.is_empty() {
        return false;
    }
    let mut start = 0;
    while let Some(pos) = text[start..].find(term) {
        let a = start + pos;
        let b = a + term.len();
        let before_ok = text[..a].chars().next_back().map_or(true, |c| !is_word_char(c));
        let after_ok = text[b..].chars().next().map_or(true, |c| !is_word_char(c));
        if before_ok && after_ok {
            return true;
        }
        start = a + text[a..].chars().next().map_or(1, |c| c.len_utf8());
    }
    false
}

fn parse_url(url: &str) -> Option<url::Url> {
    if url.trim().is_empty() {
        return None;
    }
    let full = if url.contains("://") { url.to_string() } else { format!("https://{url}") };
    url::Url::parse(&full).ok()
}

/// (host en minúsculas, path + "?query")
pub fn url_host_path(url: &str) -> (String, String) {
    match parse_url(url) {
        Some(u) => {
            let host = u.host_str().unwrap_or("").to_lowercase();
            let mut path = u.path().to_string();
            if let Some(q) = u.query() {
                if !q.is_empty() {
                    path.push('?');
                    path.push_str(q);
                }
            }
            (host, path)
        }
        None => (String::new(), String::new()),
    }
}

/// Etiqueta de herramienta mostrada en Trazabilidad.
pub fn tool_for(process_name: &str, url: &str) -> String {
    if !url.is_empty() {
        let (host, _) = url_host_path(url);
        for (dom, tool) in WEB_TOOLS {
            if host.ends_with(dom) {
                return tool.to_string();
            }
        }
    }
    let p = process_name.trim().to_lowercase();
    let p = p.strip_suffix(".exe").or_else(|| p.strip_suffix(".app")).unwrap_or(&p).to_string();
    if let Some((_, t)) = TOOL_BY_PROCESS.iter().find(|(k, _)| *k == p) {
        return t.to_string();
    }
    if let Some(t) = aspel_tool(&p) {
        return t.to_string();
    }
    // coincidencia parcial solo con nombres largos ("excel" en "excel_x64"), nunca con siglas
    if let Some((_, t)) = TOOL_BY_PROCESS.iter().find(|(k, _)| k.len() >= 5 && p.contains(k)) {
        return t.to_string();
    }
    if process_name.is_empty() {
        "Otro".into()
    } else {
        process_name.rsplit_once('.').map(|(a, _)| a).unwrap_or(process_name).to_string()
    }
}

/// Ejecutables de Aspel: "noi", "NOI10", "aspelnoi", "Aspel-NOI 11", "coiwin"...
fn aspel_tool(stem: &str) -> Option<&'static str> {
    let s: String = stem.chars().filter(|c| c.is_ascii_alphanumeric()).collect();
    let s = s.strip_prefix("aspel").unwrap_or(&s);
    let s = s.trim_end_matches(|c: char| c.is_ascii_digit());
    let s = s.strip_suffix("win").unwrap_or(s);
    let s = s.trim_end_matches(|c: char| c.is_ascii_digit());
    ASPEL_EXE.iter().find(|(k, _)| *k == s).map(|(_, t)| *t)
}

pub fn is_meeting(tool: &str) -> bool {
    MEETING_TOOLS.contains(&tool)
}

/// Procesos de Windows que no son trabajo: buscador, menú Inicio, pantalla de bloqueo,
/// instaladores, avisos de permisos y el propio Next Time. No cuentan como actividad.
const SYSTEM_PROCESSES: &[&str] = &[
    "searchhost", "searchapp", "searchui", "shellhost", "shellexperiencehost", "startmenuexperiencehost",
    "lockapp", "logonui", "textinputhost", "msiexec", "consent", "openwith", "rundll32", "dllhost", "sihost",
    "ctfmon", "smartscreen", "securityhealthsystray", "next-time", "next time", "nt-server",
    // procesos de fondo de Windows que a veces quedan como "ventana activa" sin ser trabajo
    "svchost", "runtimebroker", "backgroundtaskhost", "dwm", "csrss", "winlogon", "fontdrvhost",
    "taskhostw", "audiodg", "wudfhost", "systemsettingsbroker", "lsass", "services",
];

pub fn is_system_process(process_name: &str) -> bool {
    let p = process_name.trim().to_lowercase();
    let p = p.strip_suffix(".exe").unwrap_or(&p);
    SYSTEM_PROCESSES.contains(&p)
}

pub fn is_portal(url: &str) -> bool {
    let (host, _) = url_host_path(url);
    NOMINA_DOMAINS.iter().chain(SAT_DOMAINS.iter()).any(|d| host.contains(d))
}

pub fn is_comm(tool: &str) -> bool {
    COMM_TOOLS.contains(&tool)
}

// ================================================================ Etapa 2: firmas aprendidas
fn is_generic_url(url: &str) -> bool {
    let Some(u) = parse_url(url) else { return true };
    let host = u.host_str().unwrap_or("").to_lowercase();
    if host.is_empty() || ["about", "newtab", "extensions", "localhost", "127.0.0.1"].contains(&host.as_str()) {
        return true;
    }
    let clean_path = u.path().trim_matches('/').to_lowercase();
    let query = u.query().unwrap_or("").trim().to_lowercase();
    let frag = u.fragment().unwrap_or("").trim_matches('/').to_lowercase();

    if host.ends_with("web.whatsapp.com") && clean_path.is_empty() && query.is_empty() {
        return true;
    }
    let mail_hosts = ["mail.google.com", "outlook.office.com", "outlook.live.com", "outlook.office365.com", "teams.microsoft.com"];
    if mail_hosts.iter().any(|h| host.ends_with(h)) {
        let generic_frag = ["", "inbox", "sent", "drafts", "spam", "trash", "starred", "all"].contains(&frag.as_str());
        if GENERIC_MAIL_PATH.is_match(&clean_path) && query.is_empty() && generic_frag {
            return true;
        }
    }
    let searchers = ["google.com", "google.com.mx", "bing.com", "duckduckgo.com", "youtube.com", "youtu.be"];
    if searchers.iter().any(|d| host == *d || host.ends_with(&format!(".{d}")))
        && ["", "search", "webhp"].contains(&clean_path.as_str())
        && query.is_empty()
    {
        return true;
    }
    if is_portal(url) && query.is_empty() {
        return true;
    }
    false
}

fn sha_hex(s: &str) -> String {
    hex::encode(Sha256::digest(s.as_bytes()))
}

fn truncate(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// Firma estable (hash, tipo, vista previa) para reglas aprendidas, o None si es genérico.
pub fn signature_for_event(_process: &str, title: &str, file_path: &str, url: &str) -> Option<(String, String, String)> {
    let fp = norm_path(file_path);
    if !fp.is_empty() && !DRIVE_ROOT.is_match(&fp) {
        return Some((sha_hex(&format!("file_path:{fp}")), "file_path".into(), truncate(file_path.trim(), 180)));
    }

    if !url.is_empty() && !is_generic_url(url) {
        if let Some(u) = parse_url(url) {
            let host = u.host_str().unwrap_or("").to_lowercase();
            let clean_path = u.path().trim_end_matches('/').to_lowercase();
            let query = u.query().unwrap_or("").trim().to_lowercase();
            let frag = u.fragment().unwrap_or("").trim_matches('/').to_lowercase();
            let mut norm_u = format!("{host}{clean_path}");
            if !query.is_empty() {
                norm_u.push_str(&format!("?{query}"));
            }
            if !frag.is_empty() && frag != "inbox" {
                norm_u.push_str(&format!("#{frag}"));
            }
            if !norm_u.is_empty() {
                let mut preview = format!("{host}{}", u.path());
                if let Some(q) = u.query().filter(|q| !q.is_empty()) {
                    preview.push_str(&format!("?{q}"));
                }
                return Some((sha_hex(&format!("url:{norm_u}")), "url".into(), truncate(&preview, 180)));
            }
        }
    }

    let raw = title.trim();
    if !raw.is_empty() {
        let cleaned = NOTIF_PREFIX.replace(raw, "").to_string();
        let cleaned = NOTIF_SUFFIX.replace(&cleaned, "").trim().to_string();
        let core1 = APP_SUFFIX.replace(&cleaned, "").trim().to_string();
        let core2 = APP_SUFFIX.replace(&core1, "").trim().to_string();
        let full_norm = norm(&cleaned);
        let core_norm = norm(&core2);
        if core_norm.chars().count() < 4 {
            return None;
        }
        if GENERIC_WINDOW_TITLES.contains(&core_norm.as_str()) || GENERIC_WINDOW_TITLES.contains(&full_norm.as_str()) {
            return None;
        }
        if GENERIC_START.is_match(&core_norm) {
            return None;
        }
        return Some((sha_hex(&format!("window_title:{full_norm}")), "window_title".into(), truncate(&cleaned, 180)));
    }
    None
}

// ================================================================ catálogo compilado
#[derive(Debug, Clone)]
pub struct CompiledClient {
    pub id: i64,
    pub name: String,
    pub paths: Vec<String>,
    pub rfc: String,
    pub razon_norm: String,
    pub name_norm: String,
    pub empresas: HashSet<String>,
    /// términos normalizados, de mayor a menor longitud
    pub keywords: Vec<String>,
}

fn empresa_key(e: &str) -> String {
    let t = e.trim_start_matches('0');
    if t.is_empty() { "0".into() } else { t.to_string() }
}

pub fn compile_catalog(clients: &[Client]) -> Vec<CompiledClient> {
    clients
        .iter()
        .map(|c| {
            let mut kws: HashSet<String> = HashSet::new();
            for k in c.keywords.iter().chain([&c.name, &c.razon_social, &c.rfc]) {
                let nk = norm(k);
                if !nk.is_empty() {
                    kws.insert(nk);
                }
            }
            let rs = LEGAL_SUFFIX.replace_all(&norm(&c.razon_social), " ").to_string();
            let rs = SPACES.replace_all(&rs, " ").trim().to_string();
            if rs.chars().count() >= 4 {
                kws.insert(rs);
            }
            let mut keywords: Vec<String> = kws.into_iter().collect();
            keywords.sort_by(|a, b| b.len().cmp(&a.len()).then_with(|| a.cmp(b)));
            CompiledClient {
                id: c.id,
                name: c.name.clone(),
                paths: c.paths.iter().filter(|p| !p.is_empty()).map(|p| norm_path(p)).collect(),
                rfc: c.rfc.trim().to_uppercase(),
                razon_norm: norm(&c.razon_social),
                name_norm: norm(&c.name),
                empresas: c.aspel_empresas.iter().map(|e| empresa_key(e)).collect(),
                keywords,
            }
        })
        .collect()
}

// ================================================================ niveles 1-3
pub fn level1_path(file_path: &str, title: &str, catalog: &[CompiledClient]) -> Option<i64> {
    let mut candidates = vec![norm_path(file_path)];
    if looks_like_path(title) {
        candidates.push(norm_path(title.split(" - ").next().unwrap_or("")));
    }
    let mut best: Option<i64> = None;
    let mut best_len: i64 = -1;
    for cand in candidates.iter().filter(|c| !c.is_empty()) {
        for c in catalog {
            for root in &c.paths {
                if (cand == root || cand.starts_with(&format!("{root}/"))) && (root.len() as i64) > best_len {
                    best = Some(c.id);
                    best_len = root.len() as i64;
                }
            }
        }
    }
    best
}

pub fn level2_system(tool: &str, title: &str, url: &str, catalog: &[CompiledClient]) -> Option<i64> {
    if !ASPEL.contains(&tool) && !is_portal(url) {
        return None;
    }
    let upper = title.to_uppercase();
    for m in RFC_RE.captures_iter(&upper) {
        let rfc = &m[1];
        if let Some(c) = catalog.iter().find(|c| !c.rfc.is_empty() && c.rfc == rfc) {
            return Some(c.id);
        }
    }
    if let Some(m) = EMPRESA_RE.captures(title) {
        let num = empresa_key(&m[1]);
        let name_part = norm(m.get(2).map(|x| x.as_str()).unwrap_or(""));
        if !name_part.is_empty() {
            for c in catalog {
                if !c.razon_norm.is_empty() && (name_part.contains(&c.razon_norm) || c.razon_norm.contains(&name_part)) {
                    return Some(c.id);
                }
                if !c.name_norm.is_empty() && name_part.contains(&c.name_norm) {
                    return Some(c.id);
                }
            }
        }
        let hits: Vec<i64> = catalog.iter().filter(|c| c.empresas.contains(&num)).map(|c| c.id).collect();
        if hits.len() == 1 {
            return Some(hits[0]);
        }
    }
    None
}

fn file_name(file_path: &str) -> String {
    file_path.replace('\\', "/").rsplit('/').next().unwrap_or("").to_string()
}

pub fn level3_keywords(title: &str, file_path: &str, url: &str, catalog: &[CompiledClient]) -> Option<i64> {
    let (_, path) = url_host_path(url);
    let text = [norm(title), norm(&file_name(file_path)), norm(&path)]
        .into_iter()
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join(" ");
    if text.is_empty() {
        return None;
    }
    let mut best_len = 0usize;
    let mut winners: HashSet<i64> = HashSet::new();
    for c in catalog {
        for term in &c.keywords {
            if term.len() < best_len {
                break;
            }
            if word_in(&text, term) {
                if term.len() > best_len {
                    best_len = term.len();
                    winners = HashSet::from([c.id]);
                } else {
                    winners.insert(c.id);
                }
                break;
            }
        }
    }
    if winners.len() == 1 { winners.into_iter().next() } else { None } // empate = ambiguo
}

// ================================================================ proceso
pub fn detect_process(tool: &str, title: &str, file_path: &str, url: &str) -> Option<&'static str> {
    match tool {
        // el programa decide cuando por sí mismo es de un solo proceso
        "NOI" | "SUA" => return Some(NOMINAS),
        "COI" | "Banco" | "DIOT" | "DeclaraSAT" => return Some(IMPUESTOS),
        "SAE" | "FACTURe" | "Caja" => return Some(FACTURACION),
        _ => {}
    }
    let (host, path) = url_host_path(url);
    let fname = file_name(file_path);
    let text = [norm(title), norm(file_path), norm(&path), norm(&host)]
        .into_iter()
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join(" ");
    if fname.to_lowercase().ends_with(".xml") {
        return Some(IMPUESTOS);
    }
    let mut scores: HashMap<&str, usize> = HashMap::new();
    for (proc_, kws) in PROCESS_KEYWORDS {
        let n = kws.iter().filter(|k| word_in(&text, k)).count();
        if n > 0 {
            scores.insert(proc_, n);
        }
    }
    if let Some(top) = scores.values().max().copied() {
        for p in PROCESS_TIEBREAK {
            if scores.get(p) == Some(&top) {
                return Some(p);
            }
        }
    }
    if !host.is_empty() {
        if NOMINA_DOMAINS.iter().any(|d| host.contains(d)) {
            return Some(NOMINAS);
        }
        if FACTURA_DOMAINS.iter().any(|d| host.contains(d)) {
            return Some(FACTURACION);
        }
        if SAT_DOMAINS.iter().any(|d| host.contains(d)) {
            return Some(IMPUESTOS);
        }
    }
    // reunión o llamada por el título (p. ej. "Llamada con Planeta Verde")
    if ["reunion", "llamada", "videollamada", "junta", "meeting"].iter().any(|k| word_in(&text, k)) || is_meeting(tool) {
        return Some(LLAMADAS);
    }
    if is_comm(tool) {
        return Some(ENVIO);
    }
    None
}

#[derive(Debug, Clone, PartialEq)]
pub struct RuleResult {
    pub client_id: Option<i64>,
    pub level: Option<i64>,
    pub process: Option<String>,
    pub tool: String,
}

/// Cascada de clasificación (niveles 1, 2, 5 y 3). El nivel 4 vive en `consolidation`.
pub fn classify(
    process_name: &str,
    title: &str,
    file_path: &str,
    url: &str,
    catalog: &[CompiledClient],
    learned: &HashMap<String, LearnedRule>,
) -> RuleResult {
    let tool = tool_for(process_name, url);
    let detected = detect_process(&tool, title, file_path, url).map(str::to_string);
    let res = |cid: Option<i64>, level: Option<i64>, process: Option<String>| RuleResult {
        client_id: cid,
        level,
        process,
        tool: tool.clone(),
    };

    if let Some(cid) = level1_path(file_path, title, catalog) {
        return res(Some(cid), Some(1), detected);
    }
    if let Some(cid) = level2_system(&tool, title, url, catalog) {
        return res(Some(cid), Some(2), detected);
    }
    if !learned.is_empty() {
        if let Some((hash, _, _)) = signature_for_event(process_name, title, file_path, url) {
            if let Some(rule) = learned.get(&hash) {
                if rule.confidence_hits >= 1 {
                    let lp = if rule.process == SIN_CLASIFICAR || rule.process.is_empty() {
                        None
                    } else {
                        Some(rule.process.clone())
                    };
                    return res(Some(rule.client_id), Some(5), lp.or(detected));
                }
            }
        }
    }
    if let Some(cid) = level3_keywords(title, file_path, url, catalog) {
        return res(Some(cid), Some(3), detected);
    }
    res(None, None, detected)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn demo_catalog() -> Vec<CompiledClient> {
        let mk = |id, name: &str, rs: &str, rfc: &str, emp: &[&str], paths: &[&str], kws: &[&str]| Client {
            id,
            name: name.into(),
            razon_social: rs.into(),
            rfc: rfc.into(),
            aspel_empresas: emp.iter().map(|s| s.to_string()).collect(),
            paths: paths.iter().map(|s| s.to_string()).collect(),
            keywords: kws.iter().map(|s| s.to_string()).collect(),
            active: true,
            hourly_rate: 0.0,
        };
        compile_catalog(&[
            mk(1, "BS Ecológico", "BS ECOLOGICO SA DE CV", "BEC150312AB1", &["04"], &[r"Z:\Despacho\Clientes\BS_ECOLOGICO"], &["BS", "BS Ecologico", "Ecologico"]),
            mk(2, "Planeta Verde", "PLANETA VERDE DISTRIBUCIONES SA DE CV", "PVD180901QW3", &["07"], &[r"Z:\Despacho\Clientes\PLANETA_VERDE"], &["Planeta", "PVD"]),
            mk(3, "Renacido Construcciones", "RENACIDO CONSTRUCCIONES S DE RL DE CV", "RCO200115TT8", &["11"], &[r"Z:\Despacho\Clientes\RENACIDO"], &["Renacido", "RCO"]),
        ])
    }

    #[test]
    fn norm_and_words() {
        assert_eq!(norm("Prenómina_BS-Sem47.xlsx"), "prenomina bs sem47 xlsx");
        assert!(word_in("papel de trabajo iva", "iva"));
        assert!(!word_in("archivo", "iva"));
        assert!(word_in("bs", "bs"));
        assert!(!word_in("bsx", "bs"));
        assert_eq!(norm_path(r"Z:\Despacho\Clientes\ÁRBOL\"), "z:/despacho/clientes/arbol");
    }

    #[test]
    fn tools() {
        assert_eq!(tool_for("EXCEL.EXE", ""), "Excel");
        assert_eq!(tool_for("CalculatorApp.exe", ""), "Calculadora");
        assert_eq!(tool_for("mspaint.exe", ""), "Paint");
        assert_eq!(normalize_process("ApplicationFrameHost.exe", "Calculadora"), "Calculadora");
        assert_eq!(normalize_process("ApplicationFrameHost.exe", "imagen.jpg – Fotos"), "Fotos");
        assert_eq!(normalize_process("ApplicationFrameHost.exe", ""), "App de Windows");
        assert_eq!(tool_for(&normalize_process("ApplicationFrameHost.exe", "Calculadora"), ""), "Calculadora");
        assert_eq!(normalize_process("EXCEL.EXE", "Libro1"), "EXCEL.EXE");
        assert_eq!(tool_for("chrome.exe", "https://web.whatsapp.com/"), "WhatsApp");
        assert_eq!(tool_for("NOI.exe", ""), "NOI");
        assert_eq!(tool_for("NOI10.exe", ""), "NOI");
        assert_eq!(tool_for("AspelSAE.exe", ""), "SAE");
        assert_eq!(tool_for("COIWIN.EXE", ""), "COI");
        assert_eq!(tool_for("BANCO.exe", ""), "Banco");
        // siglas dentro de otro nombre ya no se confunden con Aspel
        assert_eq!(tool_for("Coincidir.exe", ""), "Coincidir");
        assert!(is_system_process("SearchHost.exe") && is_system_process("next-time.exe") && is_system_process("msiexec"));
        assert!(is_system_process("svchost.exe") && is_system_process("RuntimeBroker.exe") && !is_system_process("cmd.exe"));
        assert!(!is_system_process("EXCEL.EXE") && !is_system_process("explorer.exe"));
        assert_eq!(tool_for("NoiseTool.exe", ""), "NoiseTool");
        assert_eq!(tool_for("chrome.exe", "https://meet.google.com/abc-defg-hij"), "Meet");
        assert_eq!(tool_for("Raro.exe", ""), "Raro");
        assert_eq!(tool_for("", ""), "Otro");
    }

    #[test]
    fn levels() {
        let cat = demo_catalog();
        let none = HashMap::new();
        let r = classify("EXCEL.EXE", "x", r"Z:\Despacho\Clientes\BS_ECOLOGICO\2026\nomina.xlsx", "", &cat, &none);
        assert_eq!((r.client_id, r.level, r.process.as_deref()), (Some(1), Some(1), Some(NOMINAS)));

        let r = classify("NOI.exe", "Aspel-NOI 11.0 - Empresa 07 - PLANETA VERDE DISTRIBUCIONES SA DE CV", "", "", &cat, &none);
        assert_eq!((r.client_id, r.level, r.process.as_deref()), (Some(2), Some(2), Some(NOMINAS)));

        let r = classify("COI.exe", "Aspel-COI 10.0 - Empresa 11", "", "", &cat, &none);
        assert_eq!((r.client_id, r.level), (Some(3), Some(2)));

        let r = classify("chrome.exe", "SAT - RCO200115TT8", "", "https://www.sat.gob.mx/x", &cat, &none);
        assert_eq!((r.client_id, r.level, r.process.as_deref()), (Some(3), Some(2), Some(IMPUESTOS)));

        let r = classify("EXCEL.EXE", "Papel de trabajo IVA Planeta.xlsx - Excel", "", "", &cat, &none);
        assert_eq!((r.client_id, r.level, r.process.as_deref()), (Some(2), Some(3), Some(IMPUESTOS)));

        // dos clientes con la misma longitud de término = ambiguo
        let r = classify("EXCEL.EXE", "PVD y RCO", "", "", &cat, &none);
        assert_eq!(r.client_id, None);

        let r = classify("WhatsApp.exe", "WhatsApp", "", "", &cat, &none);
        assert_eq!((r.client_id, r.process.as_deref()), (None, Some(ENVIO)));

        // proceso por tipo de programa
        let p = |exe: &str, title: &str, url: &str| classify(exe, title, "", url, &cat, &none).process;
        assert_eq!(p("Zoom.exe", "Zoom", "").as_deref(), Some(LLAMADAS));
        assert_eq!(p("ms-teams.exe", "Chat | Microsoft Teams", "").as_deref(), Some(LLAMADAS));
        assert_eq!(p("chrome.exe", "Meet", "https://meet.google.com/abc").as_deref(), Some(LLAMADAS));
        assert_eq!(p("BANCO.exe", "Aspel-BANCO 6.0", "").as_deref(), Some(IMPUESTOS));
        assert_eq!(p("SUA.exe", "SUA", "").as_deref(), Some(NOMINAS));
        assert_eq!(p("EXCEL.EXE", "Llamada con cliente.xlsx - Excel", "").as_deref(), Some(LLAMADAS));
        // las palabras de un proceso sustantivo pesan más que "reunión"
        assert_eq!(p("WINWORD.EXE", "Minuta reunión nómina.docx - Word", "").as_deref(), Some(NOMINAS));
        assert_eq!(p("Coincidir.exe", "Coincidir", "").as_deref(), None);
    }

    #[test]
    fn learned_rules_and_signatures() {
        let cat = demo_catalog();
        assert!(signature_for_event("WhatsApp.exe", "(3) WhatsApp", "", "").is_none());
        assert!(signature_for_event("chrome.exe", "Gmail", "", "https://mail.google.com/mail/u/0/#inbox").is_none());
        let (h, t, _) = signature_for_event("EXCEL.EXE", "Libro raro.xlsx - Excel", r"C:\x\Libro raro.xlsx", "").unwrap();
        assert_eq!(t, "file_path");
        let mut learned = HashMap::new();
        learned.insert(h, LearnedRule { client_id: 2, process: SIN_CLASIFICAR.into(), confidence_hits: 1 });
        let r = classify("EXCEL.EXE", "Libro raro.xlsx - Excel", r"C:\x\Libro raro.xlsx", "", &cat, &learned);
        assert_eq!((r.client_id, r.level), (Some(2), Some(5)));
    }

    /// Paridad con la versión en Python: mismos clientes, niveles, procesos, herramientas y firmas.
    #[test]
    fn same_results_as_python() {
        let cases: Vec<serde_json::Value> =
            serde_json::from_str(include_str!("../tests/fixtures/classify_cases.json")).unwrap();
        let cat = demo_catalog_full();
        let none = HashMap::new();
        for c in &cases {
            let g = |k: &str| c[k].as_str().unwrap_or("").to_string();
            let r = classify(&g("process_name"), &g("title"), &g("file_path"), &g("url"), &cat, &none);
            let ctx = format!("{c}");
            assert_eq!(r.client_id, c["client_id"].as_i64(), "cliente: {ctx}");
            assert_eq!(r.level, c["level"].as_i64(), "nivel: {ctx}");
            assert_eq!(r.process.as_deref(), c["process"].as_str(), "proceso: {ctx}");
            assert_eq!(r.tool, g("tool"), "herramienta: {ctx}");
            assert_eq!(norm(&g("title")), g("norm_title"), "norm: {ctx}");
            let sig = signature_for_event(&g("process_name"), &g("title"), &g("file_path"), &g("url"));
            let expected = c["signature"].as_array().map(|a| {
                (a[0].as_str().unwrap().to_string(), a[1].as_str().unwrap().to_string(), a[2].as_str().unwrap().to_string())
            });
            assert_eq!(sig, expected, "firma: {ctx}");
        }
        assert!(cases.len() > 40);
    }

    fn demo_catalog_full() -> Vec<CompiledClient> {
        let mut db = crate::db::Db::open(":memory:").unwrap();
        crate::store::init_db(&mut db, true).unwrap();
        compile_catalog(&crate::store::load_clients(&mut db, true).unwrap())
    }
}
