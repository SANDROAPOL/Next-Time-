"""Colector para Linux/X11 (sólo desarrollo): xdotool + xprintidle si están instalados."""
from __future__ import annotations

import shutil
import subprocess

import psutil

from . import BaseCollector, WindowInfo


def _run(*cmd) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=1).stdout.strip()
    except Exception:
        return ""


class LinuxCollector(BaseCollector):
    def __init__(self, browser_bridge=None):
        self.bridge = browser_bridge
        self.ok = bool(shutil.which("xdotool"))

    def idle_seconds(self) -> float:
        out = _run("xprintidle") if shutil.which("xprintidle") else ""
        return int(out) / 1000 if out.isdigit() else 0.0

    def foreground(self) -> WindowInfo | None:
        if not self.ok:
            return None
        title = _run("xdotool", "getactivewindow", "getwindowname")
        pid = _run("xdotool", "getactivewindow", "getwindowpid")
        name = ""
        if pid.isdigit():
            try:
                name = psutil.Process(int(pid)).name()
            except Exception:
                pass
        url = self.bridge.url_for_title(title) if self.bridge else ""
        return WindowInfo(name or "desconocido", title, "", url)
