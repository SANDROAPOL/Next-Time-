"""Icono en la bandeja del sistema (System Tray) para sesiones Windows RDP.

Dibuja programáticamente un icono de reloj mediante `Pillow` y usa `pystray`
para exponer el menú rápido:
  * Abrir Time Tracker / Corte de Día
  * Sincronizar ahora (pendientes en cola: N)
  * Salir

Si el entorno es headless o `pystray`/`Pillow` no están disponibles, degrada
limpiamente a no-op sin interrumpir el agente en segundo plano.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable

log = logging.getLogger("tt-tray")


def create_clock_icon(size: int = 64):
    """Genera un icono RGBA de reloj con acento amarillo/negro estilo Time Tracker."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad = max(2, size // 16)
    # Fondo circular oscuro con borde dorado
    draw.ellipse(
        (pad, pad, size - pad - 1, size - pad - 1),
        fill=(29, 29, 27, 255),
        outline=(242, 210, 48, 255),
        width=max(3, size // 12),
    )
    cx, cy = size // 2, size // 2
    # Manecillas del reloj (10:10)
    w_hand = max(2, size // 16)
    draw.line((cx, cy, cx, int(size * 0.24)), fill=(242, 210, 48, 255), width=w_hand)
    draw.line((cx, cy, int(size * 0.72), cy), fill=(255, 255, 255, 255), width=w_hand)
    r = max(2, size // 18)
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(242, 210, 48, 255))
    return img


class TrayController:
    def __init__(
        self,
        on_open_ui: Callable[[], None],
        on_sync_now: Callable[[], None],
        on_quit: Callable[[], None],
        get_queue_count: Callable[[], int] | None = None,
    ):
        self.on_open_ui = on_open_ui
        self.on_sync_now = on_sync_now
        self.on_quit = on_quit
        self.get_queue_count = get_queue_count or (lambda: 0)
        self._icon = None
        self.available = False

    def _sync_label(self, _item=None) -> str:
        try:
            n = int(self.get_queue_count())
        except Exception:
            n = 0
        return f"Sincronizar ahora (pendientes en cola: {n})"

    def start(self) -> bool:
        try:
            import pystray  # type: ignore

            image = create_clock_icon(64)
            menu = pystray.Menu(
                pystray.MenuItem(
                    "Abrir Time Tracker / Corte de Día",
                    lambda _icon, _item: threading.Thread(target=self.on_open_ui, daemon=True).start(),
                    default=True,
                ),
                pystray.MenuItem(
                    self._sync_label,
                    lambda _icon, _item: threading.Thread(target=self.on_sync_now, daemon=True).start(),
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "Salir",
                    lambda _icon, _item: self._handle_quit(),
                ),
            )
            self._icon = pystray.Icon("TimeTracker", image, "Time Tracker", menu)
            threading.Thread(target=self._run_safe, daemon=True).start()
            self.available = True
            return True
        except Exception as exc:
            log.debug("System Tray no disponible en este entorno (%s); continuando en segundo plano.", exc)
            self._icon = None
            self.available = False
            return False

    def _run_safe(self) -> None:
        try:
            if self._icon is not None:
                self._icon.run()
        except Exception as exc:
            log.debug("Bandeja del sistema finalizó o entorno sin display: %s", exc)
            self.available = False

    def _handle_quit(self) -> None:
        try:
            self.on_quit()
        finally:
            self.stop()

    def stop(self) -> None:
        icon = self._icon
        self._icon = None
        self.available = False
        if icon is not None:
            try:
                icon.stop()
            except Exception:
                pass
