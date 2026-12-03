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
    #[cfg(not(windows))]
    {
        Box::new(NullCollector)
    }
}
