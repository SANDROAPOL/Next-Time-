"""Puente local para reaprovechar la extensión de Chrome que ya existe.

La extensión deja de ser el tracker y se vuelve un "sensor de URL": cada vez que
cambia la pestaña activa hace un POST a http://127.0.0.1:47600/tab con
{"url": ..., "title": ...}. El agente lo asocia a la ventana del navegador en foco.
Sólo escucha en localhost.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class BrowserBridge:
    def __init__(self, port: int = 47600):
        self.port = port
        self.last: dict = {}
        self._lock = threading.Lock()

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

    def start(self) -> None:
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
                        bridge.last = {"url": str(data.get("url", ""))[:2048],
                                       "title": str(data.get("title", ""))[:512], "ts": time.time()}
                    self.send_response(204)
                except Exception:
                    self.send_response(400)
                self._cors()
                self.end_headers()

        try:
            srv = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        except OSError:
            return  # puerto ocupado: se sigue sin puente
        threading.Thread(target=srv.serve_forever, daemon=True).start()


# Fragmento para la extensión existente (background.js / service worker):
EXTENSION_SNIPPET = """
async function report(tabId) {
  const tab = await chrome.tabs.get(tabId);
  fetch("http://127.0.0.1:47600/tab", {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({url: tab.url, title: tab.title})}).catch(() => {});
}
chrome.tabs.onActivated.addListener(({tabId}) => report(tabId));
chrome.tabs.onUpdated.addListener((tabId, info, tab) => { if (tab.active && (info.url || info.title)) report(tabId); });
chrome.windows.onFocusChanged.addListener(async (w) => {
  if (w < 0) return; const [t] = await chrome.tabs.query({active: true, windowId: w}); if (t) report(t.id);
});
"""
