//! Sensores del sistema operativo: ventana activa, inactividad y estado de la sesión.

/// Lo que el usuario tiene al frente en este instante.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct WindowInfo {
    pub process_name: String,
    pub window_title: String,
    pub file_path: String,
    pub url: String,
}

impl WindowInfo {
    /// Dos muestras con la misma llave forman parte del mismo evento.
    pub fn key(&self) -> (&str, &str, &str, &str) {
        (&self.process_name, &self.window_title, &self.file_path, &self.url)
    }
}

/// No exige `Send`: los objetos COM de Windows viven en el hilo del agente que los crea.
pub trait Collector {
    /// Ventana en primer plano (None si no hay, p. ej. escritorio vacío o pantalla bloqueada).
    fn foreground(&mut self) -> Option<WindowInfo>;
    /// Segundos desde la última entrada de teclado/ratón.
    fn idle_seconds(&mut self) -> f64;
    /// Sesión RDP desconectada o escritorio bloqueado.
    fn session_paused(&mut self) -> bool {
        false
    }
}

/// Colector vacío para sistemas sin implementación (desarrollo en Linux).
pub struct NullCollector;

impl Collector for NullCollector {
    fn foreground(&mut self) -> Option<WindowInfo> {
        None
    }
    fn idle_seconds(&mut self) -> f64 {
        0.0
    }
}

/// Colector del sistema operativo actual.
pub fn system_collector() -> Box<dyn Collector> {
    #[cfg(windows)]
    {
        Box::new(crate::windows::WindowsCollector::new())
    }
    #[cfg(target_os = "macos")]
    {
        Box::new(crate::macos::MacCollector)
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        Box::new(NullCollector)
    }
}

/// ¿Es un programa de Aspel (COI, NOI, SAE, BANCO…)? Con ellos el agente solo lee el nombre
/// del ejecutable y el título de la ventana: nunca rutas, argumentos, COM ni archivos de datos.
pub fn is_aspel(process: &str) -> bool {
    let p = process.to_lowercase();
    let stem = p.trim_end_matches(".exe");
    p.starts_with("aspel") || ["coi", "noi", "sae", "banco", "prod", "caja", "fact", "adm"].contains(&stem)
}

/// Ruta del archivo abierto a partir de los argumentos del proceso (visores PDF, Bloc de
/// notas, etc.): el primer argumento que sea un archivo existente y cuyo nombre aparezca en el título.
pub fn path_from_args(args: &[String], title: &str, exists: impl Fn(&str) -> bool) -> String {
    let t = title.to_lowercase();
    for a in args.iter().skip(1) {
        let a = a.trim_matches('"');
        if a.starts_with('-') || a.starts_with('/') && a.len() < 4 {
            continue;
        }
        let name = a.rsplit(['\\', '/']).next().unwrap_or("").to_lowercase();
        if name.len() >= 3 && t.contains(&name) && exists(a) {
            return a.to_string();
        }
    }
    String::new()
}

/// Argumentos de línea de comando de un proceso (vacío si no se pueden leer).
pub fn process_args(pid: u32) -> Vec<String> {
    use sysinfo::{Pid, ProcessRefreshKind, ProcessesToUpdate, System, UpdateKind};
    let mut sys = System::new();
    let pid = Pid::from_u32(pid);
    sys.refresh_processes_specifics(ProcessesToUpdate::Some(&[pid]), true, ProcessRefreshKind::nothing().with_cmd(UpdateKind::Always));
    sys.process(pid)
        .map(|p| p.cmd().iter().map(|s| s.to_string_lossy().to_string()).collect())
        .unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn aspel_family() {
        for p in ["COI.exe", "NOI.EXE", "sae.exe", "AspelBanco.exe", "PROD.exe"] {
            assert!(is_aspel(p), "{p}");
        }
        for p in ["EXCEL.EXE", "chrome.exe", "explorer.exe", "Coincidir.exe"] {
            assert!(!is_aspel(p), "{p}");
        }
    }

    #[test]
    fn path_from_command_line() {
        let args: Vec<String> = ["AcroRd32.exe", "/A", r"Z:\Despacho\Clientes\RENACIDO\Recibos_Sem47.pdf"].iter().map(|s| s.to_string()).collect();
        let p = path_from_args(&args, "Recibos_Sem47.pdf - Adobe Acrobat Reader", |_| true);
        assert_eq!(p, r"Z:\Despacho\Clientes\RENACIDO\Recibos_Sem47.pdf");
        assert_eq!(path_from_args(&args, "Otro.pdf - Adobe", |_| true), "");
        assert_eq!(path_from_args(&args, "Recibos_Sem47.pdf - Adobe", |_| false), "");
    }
}
