"""Puente local opcional para extensión de navegador (deshabilitado por defecto en RDP).

En servidores Windows RDP multiusuario la lectura de URLs se hace primero mediante
Windows UI Automation sobre el HWND activo (100% aislado por sesión). Si se habilita
explícitamente `enable_browser_bridge`, el puerto se desplaza por ID de sesión RDP
(`base_port + session_id` vía `ProcessIdToSessionId`) para evitar colisiones o fugas
entre sesiones de distintos usuarios en `127.0.0.1`.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .paths import windows_session_id


def session_bridge_port(base_port: int = 47600, session_id: int | None = None) -> int:
    """Calcula un puerto único por sesión RDP a partir de `base_port`."""
    sid = windows_session_id() if session_id is None else max(0, int(session_id))
    port = int(base_port) + (sid % 1000)
    return min(max(port, 1024), 65535)


class BrowserBridge:
    def __init__(self, port: int = 47600):
        self.port = int(port)
        self.last: dict = {}
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None

    def url_for_title(self, window_title: str) -> str:
        """Devuelve la URL si la pestaña reportada coincide con el título de la ventana."""
        with self._lock:
            info = dict(self.last)
        if not info or time.time() - info.get("ts", 0) > 3600:
            return ""
        tab_title = (info.get("title") or "").strip()
        if not tab_title or tab_title in window_title:
            return info.get("url", "")
        return ""

    def start(self) -> bool:
        if self._server is not None:
            return True
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _cors(self):
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")

            def do_OPTIONS(self):
                self.send_response(204)
                self._cors()
                self.end_headers()

            def do_POST(self):
                if self.path != "/tab":
                    self.send_response(404)
                    self.end_headers()
                    return
                try:
                    n = int(self.headers.get("Content-Length", 0))
                    data = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
                    with bridge._lock:
                        bridge.last = {
                            "url": str(data.get("url", ""))[:2048],
                            "title": str(data.get("title", ""))[:512],
                            "ts": time.time(),
                        }
                    self.send_response(204)
                except Exception:
                    self.send_response(400)
                self._cors()
                self.end_headers()

        try:
            srv = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        except OSError:
            return False  # puerto ocupado: se sigue sin puente
        self._server = srv
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return True

    def stop(self) -> None:
        srv = self._server
        self._server = None
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass
