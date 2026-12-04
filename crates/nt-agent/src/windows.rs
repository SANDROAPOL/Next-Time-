//! Colector para Windows / Windows Server con Escritorio Remoto (RDP).
//!
//! Principio: **observación pasiva y no intrusiva** (Aspel COI/NOI/SAE son aplicaciones de
//! 32 bits muy sensibles a bloqueos). El agente:
//! * NO inyecta DLLs ni usa hooks (`SetWindowsHookEx`), NO abre archivos de datos de Aspel
//!   (.fdb/.mdf/.noi/.coi) ni consulta sus bases.
//! * Lee la ventana activa solo con APIs de lectura: `GetForegroundWindow`, `GetWindowTextW`
//!   (no envía mensajes a otra aplicación), `GetWindowThreadProcessId`, `QueryFullProcessImageNameW`.
//! * Si la ventana está colgada ("No responde", p. ej. COI timbrando) no la toca: sigue contando
//!   con lo último que leyó (`IsHungAppWindow`).
//! * Con Aspel solo usa el nombre del ejecutable y el título (Nivel 2): nada de rutas, argumentos ni COM.
//! * Lo costoso (URL del navegador por UI Automation, ruta de Excel/Word por COM, carpeta del
//!   Explorador, argumentos de visores PDF) va en un hilo aparte con límite de 300 ms: si algo no
//!   contesta, se descarta y el muestreo cada 2 s sigue igual.
//! * Bloqueo / RDP desconectado: estado de la sesión vía WTS (lectura), sin tocar escritorios.
//! * La app corre con prioridad baja y en modo eficiencia (EcoQoS): nunca compite con Aspel.

use crate::collector::{Collector, WindowInfo};
use std::collections::{HashMap, HashSet};
use std::sync::mpsc::{self, Receiver, SyncSender};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use windows::core::{BSTR, GUID, PCWSTR, PWSTR};
use windows::core::BOOL;
use windows::Win32::Foundation::{CloseHandle, HWND, LPARAM};
use windows::Win32::System::Com::{
    CLSIDFromProgID, CoCreateInstance, CoInitializeEx, IDispatch, CLSCTX_INPROC_SERVER, CLSCTX_LOCAL_SERVER,
    COINIT_APARTMENTTHREADED, DISPATCH_METHOD, DISPATCH_PROPERTYGET, DISPPARAMS,
};
use windows::Win32::System::Ole::GetActiveObject;
use windows::Win32::System::RemoteDesktop::{
    WTSActive, WTSConnectState, WTSFreeMemory, WTSQuerySessionInformationW, WTSSessionInfoEx, WTSINFOEXW,
    WTS_CONNECTSTATE_CLASS, WTS_CURRENT_SERVER_HANDLE, WTS_CURRENT_SESSION,
};
use windows::Win32::System::SystemInformation::GetTickCount64;
use windows::Win32::System::Threading::{
    GetCurrentProcess, OpenProcess, ProcessPowerThrottling, QueryFullProcessImageNameW, SetPriorityClass,
    SetProcessInformation, BELOW_NORMAL_PRIORITY_CLASS, PROCESS_NAME_WIN32, PROCESS_POWER_THROTTLING_CURRENT_VERSION,
    PROCESS_POWER_THROTTLING_EXECUTION_SPEED, PROCESS_POWER_THROTTLING_STATE, PROCESS_QUERY_LIMITED_INFORMATION,
};
use windows::Win32::System::Variant::{VARIANT, VT_BSTR, VT_DISPATCH, VT_I4, VT_I8};
use windows::Win32::UI::Accessibility::{
    SetWinEventHook, HWINEVENTHOOK,
    CUIAutomation, IUIAutomation, TreeScope_Descendants, UIA_ControlTypePropertyId, UIA_EditControlTypeId,
    UIA_ValueValuePropertyId,
};
use windows::Win32::UI::Input::KeyboardAndMouse::{GetLastInputInfo, LASTINPUTINFO};
use windows::Win32::UI::WindowsAndMessaging::{
    DispatchMessageW, EnumChildWindows, GetForegroundWindow, GetMessageW, GetWindowTextW, GetWindowThreadProcessId,
    IsHungAppWindow, TranslateMessage, CHILDID_SELF, EVENT_OBJECT_NAMECHANGE, EVENT_SYSTEM_FOREGROUND, MSG, OBJID_WINDOW,
    WINEVENT_OUTOFCONTEXT, WINEVENT_SKIPOWNPROCESS,
};

const BROWSERS: [&str; 5] = ["chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe"];
const LOCK_PROCESSES: [&str; 2] = ["lockapp.exe", "logonui.exe"];
const OFFICE: [&str; 2] = ["excel.exe", "winword.exe"];
/// Visores cuya línea de comandos trae el archivo abierto (única lectura de argumentos permitida).
const ARG_VIEWERS: [&str; 8] = [
    "acrord32.exe", "acrobat.exe", "foxitpdfreader.exe", "foxitreader.exe", "sumatrapdf.exe", "notepad.exe",
    "notepad++.exe", "xmlviewer.exe",
];
const BROWSER_URL_REFRESH: Duration = Duration::from_secs(10);
/// Tiempo máximo que el muestreo espera una lectura costosa.
const LOOKUP_BUDGET: Duration = Duration::from_millis(300);
/// Si una lectura costosa lleva más que esto colgada, se abandona ese hilo y se crea otro.
const WORKER_STUCK: Duration = Duration::from_secs(30);

pub use crate::collector::is_aspel;

/// Milisegundos transcurridos en aritmética modular de 32 bits (como la versión Python).
pub fn elapsed_tick_ms(now_tick: u64, event_tick: u32) -> u32 {
    (now_tick as u32).wrapping_sub(event_tick)
}

/// Baja la prioridad del proceso y activa el modo eficiencia (EcoQoS) de Windows 11/Server 2022.
pub fn lower_priority() {
    unsafe {
        let me = GetCurrentProcess();
        let _ = SetPriorityClass(me, BELOW_NORMAL_PRIORITY_CLASS);
        let state = PROCESS_POWER_THROTTLING_STATE {
            Version: PROCESS_POWER_THROTTLING_CURRENT_VERSION,
            ControlMask: PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
            StateMask: PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
        };
        let _ = SetProcessInformation(
            me,
            ProcessPowerThrottling,
            &state as *const _ as *const std::ffi::c_void,
            std::mem::size_of::<PROCESS_POWER_THROTTLING_STATE>() as u32,
        );
    }
}

// ================================================================ hilo de lecturas costosas
type Key = (isize, String);

struct Lookup {
    key: Key,
    pid: u32,
    process: String,
    want_url: bool,
    want_path: bool,
}

struct Found {
    url: String,
    path: String,
    at: Instant,
}

struct Worker {
    tx: SyncSender<Lookup>,
    busy_since: Arc<Mutex<Option<Instant>>>,
}

fn spawn_worker(cache: Arc<Mutex<HashMap<Key, Found>>>, done: Arc<Mutex<HashSet<Key>>>) -> Worker {
    let (tx, rx): (SyncSender<Lookup>, Receiver<Lookup>) = mpsc::sync_channel(4);
    let busy_since = Arc::new(Mutex::new(None));
    let busy = busy_since.clone();
    std::thread::Builder::new()
        .name("lecturas-com".into())
        .spawn(move || {
            unsafe {
                let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
            }
            let uia: Option<IUIAutomation> = unsafe { CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER).ok() };
            for job in rx {
                *busy.lock().unwrap() = Some(Instant::now());
                let hwnd = HWND(job.key.0 as *mut std::ffi::c_void);
                let url = if job.want_url { browser_url(uia.as_ref(), hwnd) } else { String::new() };
                let path = if job.want_path { resolve_path(hwnd, job.pid, &job.process, &job.key.1) } else { String::new() };
                let mut c = cache.lock().unwrap();
                let keep_path = !job.want_path;
                let entry = c.entry(job.key.clone()).or_insert(Found { url: String::new(), path: String::new(), at: Instant::now() });
                entry.url = url;
                if !keep_path {
                    entry.path = path;
                }
                entry.at = Instant::now();
                drop(c);
                done.lock().unwrap().insert(job.key);
                *busy.lock().unwrap() = None;
            }
        })
        .expect("hilo de lecturas");
    Worker { tx, busy_since }
}

fn browser_url(uia: Option<&IUIAutomation>, hwnd: HWND) -> String {
    let Some(uia) = uia else { return String::new() };
    unsafe {
        let Ok(el) = uia.ElementFromHandle(hwnd) else { return String::new() };
        let Ok(cond) = uia.CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(UIA_EditControlTypeId.0)) else {
            return String::new();
        };
        let Ok(edit) = el.FindFirst(TreeScope_Descendants, &cond) else { return String::new() };
        match edit.GetCurrentPropertyValue(UIA_ValueValuePropertyId) {
            Ok(v) => variant_string(&v).trim().to_string(),
            Err(_) => String::new(),
        }
    }
}

fn resolve_path(hwnd: HWND, pid: u32, process: &str, title: &str) -> String {
    let lower = process.to_lowercase();
    if is_aspel(&lower) || BROWSERS.contains(&lower.as_str()) {
        return String::new();
    }
    if OFFICE.contains(&lower.as_str()) {
        return office_path(&lower);
    }
    if lower == "explorer.exe" {
        return explorer_path(hwnd);
    }
    if ARG_VIEWERS.contains(&lower.as_str()) {
        let args = crate::collector::process_args(pid);
        return crate::collector::path_from_args(&args, title, |p| std::path::Path::new(p).is_file());
    }
    String::new()
}

/// Ruta completa del libro/documento activo de Excel o Word vía COM.
fn office_path(process: &str) -> String {
    let (prog, prop) = match process {
        "excel.exe" => ("Excel.Application", "ActiveWorkbook"),
        "winword.exe" => ("Word.Application", "ActiveDocument"),
        _ => return String::new(),
    };
    unsafe {
        let prog_w: Vec<u16> = prog.encode_utf16().chain(Some(0)).collect();
        let Ok(clsid) = CLSIDFromProgID(PCWSTR(prog_w.as_ptr())) else { return String::new() };
        let mut unk = None;
        if GetActiveObject(&clsid, None, &mut unk).is_err() {
            return String::new();
        }
        let Some(app) = unk.and_then(|u| windows::core::Interface::cast::<IDispatch>(&u).ok()) else { return String::new() };
        let Some(doc) = get_prop(&app, prop).and_then(|v| variant_dispatch(&v)) else { return String::new() };
        get_prop(&doc, "FullName").map(|v| variant_string(&v)).unwrap_or_default()
    }
}

/// Carpeta abierta en la ventana del Explorador con ese HWND.
fn explorer_path(hwnd: HWND) -> String {
    unsafe {
        let prog: Vec<u16> = "Shell.Application".encode_utf16().chain(Some(0)).collect();
        let Ok(clsid) = CLSIDFromProgID(PCWSTR(prog.as_ptr())) else { return String::new() };
        let Ok(shell) = CoCreateInstance::<_, IDispatch>(&clsid, None, CLSCTX_INPROC_SERVER | CLSCTX_LOCAL_SERVER) else {
            return String::new();
        };
        let Some(windows) = call(&shell, "Windows", &[]).and_then(|v| variant_dispatch(&v)) else { return String::new() };
        let count = get_prop(&windows, "Count").and_then(|v| variant_i64(&v)).unwrap_or(0);
        for i in 0..count.min(64) {
            let Some(item) = call(&windows, "Item", &[VARIANT::from(i as i32)]).and_then(|v| variant_dispatch(&v)) else { continue };
            let h = get_prop(&item, "HWND").and_then(|v| variant_i64(&v)).unwrap_or(0);
            if h != hwnd.0 as i64 {
                continue;
            }
            let path = get_prop(&item, "Document")
                .and_then(|v| variant_dispatch(&v))
                .and_then(|doc| get_prop(&doc, "Folder"))
                .and_then(|v| variant_dispatch(&v))
                .and_then(|f| get_prop(&f, "Self"))
                .and_then(|v| variant_dispatch(&v))
                .and_then(|s| get_prop(&s, "Path"))
                .map(|v| variant_string(&v));
            return path.unwrap_or_default();
        }
        String::new()
    }
}

unsafe fn get_prop(obj: &IDispatch, name: &str) -> Option<VARIANT> {
    call_with(obj, name, &[], DISPATCH_PROPERTYGET)
}

/// Llama un método COM con argumentos (en orden normal; COM los recibe al revés).
unsafe fn call(obj: &IDispatch, name: &str, args: &[VARIANT]) -> Option<VARIANT> {
    call_with(obj, name, args, DISPATCH_METHOD | DISPATCH_PROPERTYGET)
}

unsafe fn call_with(obj: &IDispatch, name: &str, args: &[VARIANT], flags: windows::Win32::System::Com::DISPATCH_FLAGS) -> Option<VARIANT> {
    let wide: Vec<u16> = name.encode_utf16().chain(Some(0)).collect();
    let names = [PCWSTR(wide.as_ptr())];
    let mut dispid = 0i32;
    obj.GetIDsOfNames(&GUID::zeroed(), names.as_ptr(), 1, 0x0800, &mut dispid).ok()?;
    let mut rev: Vec<VARIANT> = args.iter().rev().cloned().collect();
    let params = DISPPARAMS {
        rgvarg: if rev.is_empty() { std::ptr::null_mut() } else { rev.as_mut_ptr() },
        rgdispidNamedArgs: std::ptr::null_mut(),
        cArgs: rev.len() as u32,
        cNamedArgs: 0,
    };
    let mut result = VARIANT::default();
    obj.Invoke(dispid, &GUID::zeroed(), 0, flags, &params, Some(&mut result), None, None).ok()?;
    Some(result)
}

unsafe fn variant_i64(v: &VARIANT) -> Option<i64> {
    let raw = &v.Anonymous.Anonymous;
    if raw.vt == VT_I4 {
        return Some(raw.Anonymous.lVal as i64);
    }
    if raw.vt == VT_I8 {
        return Some(raw.Anonymous.llVal);
    }
    None
}

unsafe fn variant_string(v: &VARIANT) -> String {
    let raw = &v.Anonymous.Anonymous;
    if raw.vt == VT_BSTR {
        let b: &BSTR = &raw.Anonymous.bstrVal;
        return b.to_string();
    }
    String::new()
}

unsafe fn variant_dispatch(v: &VARIANT) -> Option<IDispatch> {
    let raw = &v.Anonymous.Anonymous;
    if raw.vt == VT_DISPATCH {
        return (*raw.Anonymous.pdispVal).clone();
    }
    None
}

// ================================================================ colector
pub struct WindowsCollector {
    cache: Arc<Mutex<HashMap<Key, Found>>>,
    done: Arc<Mutex<HashSet<Key>>>,
    in_flight: HashSet<Key>,
    worker: Worker,
    /// Última ventana leída por HWND (para ventanas colgadas).
    last: Option<(isize, WindowInfo)>,
}

impl WindowsCollector {
    pub fn new() -> Self {
        let cache = Arc::new(Mutex::new(HashMap::new()));
        let done = Arc::new(Mutex::new(HashSet::new()));
        let worker = spawn_worker(cache.clone(), done.clone());
        WindowsCollector { cache, done, in_flight: HashSet::new(), worker, last: None }
    }

    fn process_name(pid: u32) -> String {
        unsafe {
            let Ok(h) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) else { return String::new() };
            let mut buf = [0u16; 1024];
            let mut len = buf.len() as u32;
            let ok = QueryFullProcessImageNameW(h, PROCESS_NAME_WIN32, PWSTR(buf.as_mut_ptr()), &mut len).is_ok();
            let _ = CloseHandle(h);
            if !ok {
                return String::new();
            }
            let full = String::from_utf16_lossy(&buf[..len as usize]);
            full.rsplit(['\\', '/']).next().unwrap_or("").to_string()
        }
    }

    /// URL y ruta en caché; si faltan, se piden al hilo de lecturas y se espera máximo 300 ms.
    fn details(&mut self, key: Key, pid: u32, process: &str) -> (String, String) {
        let lower = process.to_lowercase();
        if is_aspel(&lower) {
            return (String::new(), String::new()); // Aspel: solo nombre y título
        }
        let is_browser = BROWSERS.contains(&lower.as_str());
        let wants_path = OFFICE.contains(&lower.as_str()) || lower == "explorer.exe" || ARG_VIEWERS.contains(&lower.as_str());
        if !is_browser && !wants_path {
            return (String::new(), String::new());
        }
        self.done.lock().unwrap().retain(|k| {
            self.in_flight.remove(k);
            false
        });
        let (have, fresh) = match self.cache.lock().unwrap().get(&key) {
            Some(f) => (Some((f.url.clone(), f.path.clone())), !is_browser || f.at.elapsed() < BROWSER_URL_REFRESH),
            None => (None, false),
        };
        if fresh {
            return have.unwrap_or_default();
        }
        // ¿el hilo lleva demasiado tiempo atorado (p. ej. Excel con un cuadro de diálogo)? se reemplaza
        let stuck = self.worker.busy_since.lock().unwrap().is_some_and(|t| t.elapsed() > WORKER_STUCK);
        if stuck {
            tracing::warn!("lectura COM atorada; se reemplaza el hilo de lecturas");
            self.worker = spawn_worker(self.cache.clone(), self.done.clone());
            self.in_flight.clear();
        }
        if !self.in_flight.contains(&key) {
            let job = Lookup { key: key.clone(), pid, process: lower.clone(), want_url: is_browser, want_path: have.is_none() && wants_path };
            if self.worker.tx.try_send(job).is_ok() {
                self.in_flight.insert(key.clone());
            }
        }
        // esperar un poco a que llegue el resultado, sin bloquear el muestreo
        let deadline = Instant::now() + LOOKUP_BUDGET;
        while Instant::now() < deadline {
            if self.done.lock().unwrap().remove(&key) {
                self.in_flight.remove(&key);
                break;
            }
            std::thread::sleep(Duration::from_millis(15));
        }
        let mut cache = self.cache.lock().unwrap();
        if cache.len() > 500 {
            cache.clear();
        }
        cache.get(&key).map(|f| (f.url.clone(), f.path.clone())).or(have).unwrap_or_default()
    }
}

// ---------------------------------------------------------------- aviso de cambio de ventana
/// Función que despierta al agente; se fija una sola vez.
static WAKE: std::sync::OnceLock<Box<dyn Fn() + Send + Sync>> = std::sync::OnceLock::new();
/// Último aviso (ms desde el arranque): no más de uno cada 250 ms.
static LAST_WAKE: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

unsafe extern "system" fn on_win_event(
    _hook: HWINEVENTHOOK,
    event: u32,
    hwnd: HWND,
    id_object: i32,
    id_child: i32,
    _thread: u32,
    _time: u32,
) {
    // cambio de título: solo cuenta el de la ventana activa (pestaña o libro nuevo), no sus controles
    if event == EVENT_OBJECT_NAMECHANGE
        && (id_object != OBJID_WINDOW.0 || id_child != CHILDID_SELF as i32 || unsafe { GetForegroundWindow() } != hwnd)
    {
        return;
    }
    let now = unsafe { GetTickCount64() };
    let last = LAST_WAKE.load(std::sync::atomic::Ordering::Relaxed);
    if now.saturating_sub(last) < 250 {
        return; // el muestreo de cada 2 s alcanza lo que se salte aquí
    }
    LAST_WAKE.store(now, std::sync::atomic::Ordering::Relaxed);
    if let Some(wake) = WAKE.get() {
        wake();
    }
}

/// Windows avisa en cuanto cambia la ventana activa o su título (otra pestaña, otro libro de Excel)
/// y se llama a `wake` para muestrear en ese momento. Los avisos llegan fuera del proceso de la otra
/// aplicación (`WINEVENT_OUTOFCONTEXT`): no se inyecta nada ni se le envían mensajes.
pub fn watch_focus(wake: impl Fn() + Send + Sync + 'static) {
    if WAKE.set(Box::new(wake)).is_err() {
        return;
    }
    let spawned = std::thread::Builder::new().name("nt-foco".into()).spawn(|| unsafe {
        let flags = WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS;
        let fg = SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, None, Some(on_win_event), 0, 0, flags);
        let name = SetWinEventHook(EVENT_OBJECT_NAMECHANGE, EVENT_OBJECT_NAMECHANGE, None, Some(on_win_event), 0, 0, flags);
        if fg.is_invalid() && name.is_invalid() {
            tracing::warn!("sin avisos de cambio de ventana; se sigue con el muestreo");
            return;
        }
        // los avisos llegan por la cola de mensajes de este hilo
        let mut msg = MSG::default();
        while GetMessageW(&mut msg, None, 0, 0).0 > 0 {
            let _ = TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
    });
    if let Err(e) = spawned {
        tracing::warn!("no se pudo iniciar el aviso de cambio de ventana: {e}");
    }
}

/// Proceso real de una app de la tienda: la primera ventana hija que no es de ApplicationFrameHost.
/// `EnumChildWindows` solo recorre ventanas; no envía mensajes a la otra aplicación.
fn store_app_pid(frame: HWND, frame_pid: u32) -> Option<u32> {
    struct Search {
        frame_pid: u32,
        found: u32,
    }
    unsafe extern "system" fn visit(child: HWND, lparam: LPARAM) -> BOOL {
        let search = unsafe { &mut *(lparam.0 as *mut Search) };
        let mut pid = 0u32;
        unsafe { GetWindowThreadProcessId(child, Some(&mut pid)) };
        if pid != 0 && pid != search.frame_pid {
            search.found = pid;
            return BOOL(0); // encontrada: se detiene el recorrido
        }
        BOOL(1)
    }
    let mut search = Search { frame_pid, found: 0 };
    unsafe {
        let _ = EnumChildWindows(Some(frame), Some(visit), LPARAM(&mut search as *mut Search as isize));
    }
    (search.found != 0).then_some(search.found)
}

impl Default for WindowsCollector {
    fn default() -> Self {
        Self::new()
    }
}

impl Collector for WindowsCollector {
    fn foreground(&mut self) -> Option<WindowInfo> {
        unsafe {
            let hwnd = GetForegroundWindow();
            if hwnd.0.is_null() {
                return None;
            }
            let h = hwnd.0 as isize;
            // ventana colgada ("No responde"): no se toca; se sigue contando con lo último leído
            if IsHungAppWindow(hwnd).as_bool() {
                if let Some((lh, info)) = &self.last {
                    if *lh == h {
                        return Some(info.clone());
                    }
                }
            }
            let mut pid = 0u32;
            GetWindowThreadProcessId(hwnd, Some(&mut pid));
            let mut process_name = Self::process_name(pid);
            // apps de la tienda (Calculadora, Fotos...): la ventana es de ApplicationFrameHost.exe y la
            // app real está en una ventana hija de otro proceso
            if process_name.eq_ignore_ascii_case("applicationframehost.exe") {
                if let Some(real) = store_app_pid(hwnd, pid) {
                    let name = Self::process_name(real);
                    if !name.is_empty() {
                        process_name = name;
                    }
                }
            }
            if process_name.is_empty() || LOCK_PROCESSES.contains(&process_name.to_lowercase().as_str()) {
                return None;
            }
            // GetWindowTextW con búfer fijo: para ventanas de otro proceso no envía mensajes
            let mut buf = [0u16; 1024];
            let n = GetWindowTextW(hwnd, &mut buf);
            let title = String::from_utf16_lossy(&buf[..n.max(0) as usize]);

            let (url, file_path) = self.details((h, title.clone()), pid, &process_name);
            let info = WindowInfo { process_name, window_title: title, file_path, url };
            self.last = Some((h, info.clone()));
            Some(info)
        }
    }

    fn idle_seconds(&mut self) -> f64 {
        unsafe {
            let mut lii = LASTINPUTINFO { cbSize: std::mem::size_of::<LASTINPUTINFO>() as u32, dwTime: 0 };
            if !GetLastInputInfo(&mut lii).as_bool() {
                return 0.0;
            }
            elapsed_tick_ms(GetTickCount64(), lii.dwTime) as f64 / 1000.0
        }
    }

    /// RDP desconectado o pantalla bloqueada, consultando el estado de la sesión (solo lectura).
    fn session_paused(&mut self) -> bool {
        unsafe {
            let mut buf = PWSTR::null();
            let mut bytes = 0u32;
            if WTSQuerySessionInformationW(Some(WTS_CURRENT_SERVER_HANDLE), WTS_CURRENT_SESSION, WTSConnectState, &mut buf, &mut bytes).is_ok()
                && !buf.is_null()
            {
                let state = *(buf.0 as *const WTS_CONNECTSTATE_CLASS);
                WTSFreeMemory(buf.0 as *mut _);
                if state != WTSActive {
                    return true;
                }
            }
            let mut buf = PWSTR::null();
            let mut bytes = 0u32;
            if WTSQuerySessionInformationW(Some(WTS_CURRENT_SERVER_HANDLE), WTS_CURRENT_SESSION, WTSSessionInfoEx, &mut buf, &mut bytes).is_ok()
                && !buf.is_null()
            {
                let info = &*(buf.0 as *const WTSINFOEXW);
                // WTS_SESSIONSTATE_LOCK = 0, WTS_SESSIONSTATE_UNLOCK = 1
                let locked = info.Level == 1 && info.Data.WTSInfoExLevel1.SessionFlags == 0;
                WTSFreeMemory(buf.0 as *mut _);
                return locked;
            }
            false
        }
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn tick_wraparound() {
        assert_eq!(super::elapsed_tick_ms(5_000, 4_000), 1_000);
        assert_eq!(super::elapsed_tick_ms((1u64 << 32) + 500, u32::MAX - 499), 1_000);
    }

}

/// ¿La app corre en una sesión de escritorio remoto (RDP o RemoteApp)?
pub fn is_remote_session() -> bool {
    use windows::Win32::UI::WindowsAndMessaging::{GetSystemMetrics, SM_REMOTESESSION};
    let by_metric = unsafe { GetSystemMetrics(SM_REMOTESESSION) } != 0;
    // respaldo: SESSIONNAME es "RDP-Tcp#N" en sesiones remotas y "Console" en la física
    let by_env = std::env::var("SESSIONNAME").is_ok_and(|s| s.to_ascii_uppercase().starts_with("RDP"));
    by_metric || by_env
}
