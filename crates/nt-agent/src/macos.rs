//! Colector para macOS (AppleScript vía `osascript` + `ioreg`), traducción del colector Python.
//!
//! Permisos que macOS pedirá una vez: Accesibilidad (título y documento de la ventana) y
//! Automatización (URL de la pestaña activa). No pide "Grabación de pantalla": no captura nada visual.

use crate::collector::{Collector, WindowInfo};
use std::process::Command;

const FRONT_SCRIPT: &str = r#"
tell application "System Events"
    set p to first application process whose frontmost is true
    set n to name of p
    set t to ""
    set d to ""
    try
        set w to front window of p
        set t to name of w
        try
            set d to value of attribute "AXDocument" of w
        end try
    end try
end tell
return n & tab & t & tab & d
"#;

fn browser_script(app: &str) -> Option<&'static str> {
    Some(match app {
        "Google Chrome" => r#"tell application "Google Chrome" to return URL of active tab of front window"#,
        "Microsoft Edge" => r#"tell application "Microsoft Edge" to return URL of active tab of front window"#,
        "Brave Browser" => r#"tell application "Brave Browser" to return URL of active tab of front window"#,
        "Safari" => r#"tell application "Safari" to return URL of front document"#,
        _ => return None,
    })
}

fn osa(script: &str) -> String {
    Command::new("osascript")
        .args(["-e", script])
        .output()
        .ok()
        .filter(|o| o.status.success())
        .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string())
        .unwrap_or_default()
}

/// `file:///Users/ana/Clientes/BS%20Ecologico/a.xlsx` -> `/Users/ana/Clientes/BS Ecologico/a.xlsx`
pub fn doc_to_path(doc: &str) -> String {
    if doc.is_empty() || doc == "missing value" {
        return String::new();
    }
    match url::Url::parse(doc) {
        Ok(u) if u.scheme() == "file" => u.to_file_path().map(|p| p.to_string_lossy().to_string()).unwrap_or_else(|_| {
            percent_decode(u.path())
        }),
        _ => doc.to_string(),
    }
}

fn percent_decode(s: &str) -> String {
    let bytes = s.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            if let Ok(b) = u8::from_str_radix(&s[i + 1..i + 3], 16) {
                out.push(b);
                i += 3;
                continue;
            }
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).to_string()
}

/// Segundos de inactividad a partir de la salida de `ioreg -c IOHIDSystem`.
pub fn parse_idle(ioreg: &str) -> f64 {
    ioreg
        .lines()
        .find(|l| l.contains("\"HIDIdleTime\""))
        .and_then(|l| l.split('=').nth(1))
        .and_then(|v| v.trim().parse::<f64>().ok())
        .map(|ns| ns / 1e9)
        .unwrap_or(0.0)
}

pub struct MacCollector;

impl Collector for MacCollector {
    fn foreground(&mut self) -> Option<WindowInfo> {
        let raw = osa(FRONT_SCRIPT);
        if raw.is_empty() {
            return None;
        }
        let mut parts = raw.splitn(3, '\t');
        let app = parts.next().unwrap_or("").to_string();
        let title = parts.next().unwrap_or("").to_string();
        let doc = parts.next().unwrap_or("").to_string();
        if app == "loginwindow" || app == "ScreenSaverEngine" {
            return None;
        }
        let url = browser_script(&app).map(osa).unwrap_or_default();
        Some(WindowInfo { process_name: app, window_title: title, file_path: doc_to_path(&doc), url })
    }

    fn idle_seconds(&mut self) -> f64 {
        Command::new("ioreg")
            .args(["-c", "IOHIDSystem"])
            .output()
            .map(|o| parse_idle(&String::from_utf8_lossy(&o.stdout)))
            .unwrap_or(0.0)
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn parses_ioreg_and_documents() {
        let out = "  |   \"HIDIdleTime\" = 125000000000\n  |   \"Other\" = 1";
        assert_eq!(super::parse_idle(out), 125.0);
        assert_eq!(super::doc_to_path("missing value"), "");
        assert_eq!(super::percent_decode("/Clientes/BS%20Ecol%C3%B3gico/a.xlsx"), "/Clientes/BS Ecológico/a.xlsx");
    }
}
