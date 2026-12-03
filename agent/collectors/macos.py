"""Colector para macOS (AppleScript vía osascript + ioreg; sin dependencias extra).

Permisos que macOS pedirá una vez: Accesibilidad (título y documento de la ventana)
y Automatización (URL de la pestaña activa de Chrome/Safari/Edge). No requiere
"Grabación de pantalla" porque no captura nada visual.
"""
from __future__ import annotations

import re
import subprocess
from urllib.parse import unquote, urlparse

from . import BaseCollector, WindowInfo

FRONT_SCRIPT = r'''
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
'''

BROWSER_SCRIPTS = {
    "Google Chrome": 'tell application "Google Chrome" to return URL of active tab of front window',
    "Microsoft Edge": 'tell application "Microsoft Edge" to return URL of active tab of front window',
    "Brave Browser": 'tell application "Brave Browser" to return URL of active tab of front window',
    "Safari": 'tell application "Safari" to return URL of front document',
}


def _osa(script: str, timeout: float = 1.5) -> str:
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


class MacCollector(BaseCollector):
    def __init__(self, browser_bridge=None):
        self.bridge = browser_bridge

    def idle_seconds(self) -> float:
        try:
            out = subprocess.run(["ioreg", "-c", "IOHIDSystem"], capture_output=True, text=True, timeout=2).stdout
            m = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', out)
            return int(m.group(1)) / 1e9 if m else 0.0
        except Exception:
            return 0.0

    def foreground(self) -> WindowInfo | None:
        raw = _osa(FRONT_SCRIPT)
        if not raw:
            return None
        parts = (raw.split("\t") + ["", "", ""])[:3]
        app, title, doc = parts
        if app in ("loginwindow", "ScreenSaverEngine"):
            return None
        path = ""
        if doc and doc != "missing value":
            u = urlparse(doc)
            path = unquote(u.path) if u.scheme == "file" else doc
        url = ""
        if app in BROWSER_SCRIPTS:
            url = (self.bridge.url_for_title(title) if self.bridge else "") or _osa(BROWSER_SCRIPTS[app])
        return WindowInfo(app, title, path, url)
