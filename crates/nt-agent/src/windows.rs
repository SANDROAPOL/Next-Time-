//! Colector para Windows / Windows Server con Escritorio Remoto (RDP).
//!
//! * Ventana activa y proceso: `GetForegroundWindow` + `QueryFullProcessImageNameW`.
//! * Inactividad: `GetLastInputInfo` (aritmética de 32 bits para equipos encendidos > 49 días).
//! * Sesión pausada: RDP desconectado (`WTSQuerySessionInformationW`) o escritorio bloqueado.
//! * URL del navegador: UI Automation sobre la barra de direcciones de esa ventana (aislado por sesión).
//! * Ruta del archivo de Excel/Word: COM (`ActiveWorkbook.FullName` / `ActiveDocument.FullName`).
//! * Carpeta abierta en el Explorador: COM `Shell.Application` (ventana con el mismo HWND).
//! * Otros (visores PDF, Bloc de notas…): argumento de la línea de comando que coincide con el título.
//!
//! Lo costoso (URL y ruta) se resuelve solo cuando cambia la ventana o su título.

use crate::collector::{Collector, WindowInfo};
use std::collections::HashMap;
use windows::core::{BSTR, GUID, PCWSTR, PWSTR};
use windows::Win32::Foundation::{CloseHandle, HWND};
use windows::Win32::System::Com::{
    CLSIDFromProgID, CoCreateInstance, CoInitializeEx, IDispatch, CLSCTX_INPROC_SERVER, CLSCTX_LOCAL_SERVER,
    COINIT_APARTMENTTHREADED, DISPATCH_METHOD, DISPATCH_PROPERTYGET, DISPPARAMS,
};
use windows::Win32::System::Ole::GetActiveObject;
use windows::Win32::System::RemoteDesktop::{
    WTSActive, WTSConnectState, WTSFreeMemory, WTSQuerySessionInformationW, WTS_CONNECTSTATE_CLASS,
    WTS_CURRENT_SERVER_HANDLE, WTS_CURRENT_SESSION,
};
use windows::Win32::System::StationsAndDesktops::{CloseDesktop, OpenInputDesktop, SwitchDesktop, DESKTOP_CONTROL_FLAGS, DESKTOP_SWITCHDESKTOP};
use windows::Win32::System::SystemInformation::GetTickCount64;
use windows::Win32::System::Threading::{OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION};
use windows::Win32::System::Variant::{VARIANT, VT_BSTR, VT_DISPATCH, VT_I4, VT_I8};
use windows::Win32::UI::Accessibility::{
    CUIAutomation, IUIAutomation, TreeScope_Descendants, UIA_ControlTypePropertyId, UIA_EditControlTypeId,
    UIA_ValueValuePropertyId,
};
use windows::Win32::UI::Input::KeyboardAndMouse::{GetLastInputInfo, LASTINPUTINFO};
use windows::Win32::UI::WindowsAndMessaging::{GetForegroundWindow, GetWindowTextLengthW, GetWindowTextW, GetWindowThreadProcessId};

const BROWSERS: [&str; 5] = ["chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe"];
const LOCK_PROCESSES: [&str; 2] = ["lockapp.exe", "logonui.exe"];
const OFFICE: [&str; 2] = ["excel.exe", "winword.exe"];
const BROWSER_URL_REFRESH: std::time::Duration = std::time::Duration::from_secs(10);

pub struct WindowsCollector {
    uia: Option<IUIAutomation>,
    /// (hwnd, título) -> (url, ruta, cuándo se leyó)
    cache: HashMap<(isize, String), (String, String, std::time::Instant)>,
}

/// Milisegundos transcurridos en aritmética modular de 32 bits (como la versión Python).
pub fn elapsed_tick_ms(now_tick: u64, event_tick: u32) -> u32 {
    (now_tick as u32).wrapping_sub(event_tick)
}

impl WindowsCollector {
    pub fn new() -> Self {
        unsafe {
            let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
        }
        let uia: Option<IUIAutomation> = unsafe { CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER).ok() };
        WindowsCollector { uia, cache: HashMap::new() }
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

    fn browser_url(&self, hwnd: HWND) -> String {
        let Some(uia) = &self.uia else { return String::new() };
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

    /// Ruta completa del libro/documento activo de Excel o Word vía COM.
    fn office_path(process: &str) -> String {
        let (prog, prop) = match process.to_lowercase().as_str() {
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
}

impl WindowsCollector {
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

    fn resolve_path(hwnd: HWND, pid: u32, process: &str, title: &str) -> String {
        let lower = process.to_lowercase();
        if OFFICE.contains(&lower.as_str()) {
            return Self::office_path(process);
        }
        if lower == "explorer.exe" {
            return Self::explorer_path(hwnd);
        }
        if BROWSERS.contains(&lower.as_str()) {
            return String::new();
        }
        let args = crate::collector::process_args(pid);
        crate::collector::path_from_args(&args, title, |p| std::path::Path::new(p).is_file())
    }
}

impl Default for WindowsCollector {
    fn default() -> Self {
        Self::new()
    }
}

unsafe fn get_prop(obj: &IDispatch, name: &str) -> Option<VARIANT> {
    let wide: Vec<u16> = name.encode_utf16().chain(Some(0)).collect();
    let names = [PCWSTR(wide.as_ptr())];
    let mut dispid = 0i32;
    obj.GetIDsOfNames(&GUID::zeroed(), names.as_ptr(), 1, 0x0800, &mut dispid).ok()?;
    let mut result = VARIANT::default();
    obj.Invoke(dispid, &GUID::zeroed(), 0, DISPATCH_PROPERTYGET, &DISPPARAMS::default(), Some(&mut result), None, None).ok()?;
    Some(result)
}

/// Llama un método COM con argumentos (en orden normal; COM los recibe al revés).
unsafe fn call(obj: &IDispatch, name: &str, args: &[VARIANT]) -> Option<VARIANT> {
    let wide: Vec<u16> = name.encode_utf16().chain(Some(0)).collect();
    let names = [PCWSTR(wide.as_ptr())];
    let mut dispid = 0i32;
    obj.GetIDsOfNames(&GUID::zeroed(), names.as_ptr(), 1, 0x0800, &mut dispid).ok()?;
    let mut rev: Vec<VARIANT> = args.iter().rev().cloned().collect();
    let params = DISPPARAMS { rgvarg: rev.as_mut_ptr(), rgdispidNamedArgs: std::ptr::null_mut(), cArgs: rev.len() as u32, cNamedArgs: 0 };
    let mut result = VARIANT::default();
    obj.Invoke(dispid, &GUID::zeroed(), 0, DISPATCH_METHOD | DISPATCH_PROPERTYGET, &params, Some(&mut result), None, None).ok()?;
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

impl Collector for WindowsCollector {
    fn foreground(&mut self) -> Option<WindowInfo> {
        unsafe {
            let hwnd = GetForegroundWindow();
            if hwnd.0.is_null() {
                return None;
            }
            let mut pid = 0u32;
            GetWindowThreadProcessId(hwnd, Some(&mut pid));
            let process_name = Self::process_name(pid);
            if process_name.is_empty() || LOCK_PROCESSES.contains(&process_name.to_lowercase().as_str()) {
                return None;
            }
            let len = GetWindowTextLengthW(hwnd);
            let mut buf = vec![0u16; (len as usize) + 1];
            let n = GetWindowTextW(hwnd, &mut buf);
            let title = String::from_utf16_lossy(&buf[..n.max(0) as usize]);

            let key = (hwnd.0 as isize, title.clone());
            let is_browser = BROWSERS.contains(&process_name.to_lowercase().as_str());
            let cached = self.cache.get(&key).cloned();
            let (url, file_path) = match cached {
                // en navegadores la URL se vuelve a leer cada 10 s (portales que no cambian el título)
                Some((u, p, at)) if !is_browser || at.elapsed() < BROWSER_URL_REFRESH => (u, p),
                Some((_, p, _)) => {
                    let u = self.browser_url(hwnd);
                    self.cache.insert(key, (u.clone(), p.clone(), std::time::Instant::now()));
                    (u, p)
                }
                None => {
                    let url = if is_browser { self.browser_url(hwnd) } else { String::new() };
                    let path = Self::resolve_path(hwnd, pid, &process_name, &title);
                    if self.cache.len() > 500 {
                        self.cache.clear();
                    }
                    self.cache.insert(key, (url.clone(), path.clone(), std::time::Instant::now()));
                    (url, path)
                }
            };
            Some(WindowInfo { process_name, window_title: title, file_path, url })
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
            match OpenInputDesktop(DESKTOP_CONTROL_FLAGS(0), false, DESKTOP_SWITCHDESKTOP) {
                Ok(h) => {
                    let unlocked = SwitchDesktop(h).is_ok();
                    let _ = CloseDesktop(h);
                    !unlocked
                }
                Err(_) => true,
            }
        }
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn tick_wraparound() {
        assert_eq!(super::elapsed_tick_ms(5_000, 4_000), 1_000);
        // GetTickCount64 pasó de 2^32 y dwTime se reinició
        assert_eq!(super::elapsed_tick_ms((1u64 << 32) + 500, u32::MAX - 499), 1_000);
    }
}
