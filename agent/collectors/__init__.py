"""Colectores de foco activo por sistema operativo.

Cada colector sólo lee METADATOS de la ventana en primer plano:
proceso, título, ruta del archivo y URL. Nunca toma capturas ni lee teclas.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class WindowInfo:
    process_name: str
    window_title: str = ""
    file_path: str = ""
    url: str = ""

    def key(self) -> tuple:
        return (self.process_name, self.window_title, self.file_path, self.url)


class BaseCollector:
    def foreground(self) -> WindowInfo | None:  # pragma: no cover - interfaz
        raise NotImplementedError

    def idle_seconds(self) -> float:  # pragma: no cover - interfaz
        raise NotImplementedError

    def session_paused(self) -> bool:
        """Indica si la sesión de usuario está bloqueada o desconectada (p. ej. RDP)."""
        return False


def get_collector(browser_bridge=None) -> BaseCollector:
    if sys.platform.startswith("win"):
        from .windows import WindowsCollector
        return WindowsCollector(browser_bridge)
    if sys.platform == "darwin":
        from .macos import MacCollector
        return MacCollector(browser_bridge)
    from .linux import LinuxCollector  # útil para desarrollo
    return LinuxCollector(browser_bridge)
