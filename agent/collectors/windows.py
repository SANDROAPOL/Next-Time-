"""Colector para Windows (ctypes + psutil; pywin32/uiautomation opcionales).

Ruta del archivo, en orden:
  1. COM de Office (Excel/Word): ActiveWorkbook.FullName / ActiveDocument.FullName
  2. Explorador: Shell.Application -> carpeta abierta en esa ventana
  3. Handles abiertos del proceso (psutil.open_files) que coincidan con el nombre del título
  4. Argumentos de línea de comando que sean archivos existentes
URL del navegador: puente local con la extensión de Chrome ya existente; si no está,
UI Automation (barra de direcciones) cuando el paquete `uiautomation` está instalado.
"""
from __future__ import annotations

import ctypes
import os
import re
from ctypes import wintypes

import psutil

from . import BaseCollector, WindowInfo

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe"}
OFFICE = {"excel.exe": ("Excel.Application", "ActiveWorkbook"),
          "winword.exe": ("Word.Application", "ActiveDocument")}


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


try:
    import win32com.client  # type: ignore
    import pythoncom  # type: ignore
except Exception:  # pywin32 es opcional
    win32com = None
    pythoncom = None

try:
    import uiautomation as uia  # type: ignore
except Exception:
    uia = None


class WindowsCollector(BaseCollector):
    def __init__(self, browser_bridge=None):
        self.bridge = browser_bridge
        self._cache: dict[tuple, str] = {}  # (hwnd, título) -> ruta resuelta
        if pythoncom:
            pythoncom.CoInitialize()

    # ------------------------------------------------------------ inactividad
    def idle_seconds(self) -> float:
        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        return max(0, (kernel32.GetTickCount() - lii.dwTime)) / 1000.0

    # ------------------------------------------------------------ foco
    def foreground(self) -> WindowInfo | None:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            proc = psutil.Process(pid.value)
            pname = proc.name()
        except Exception:
            return WindowInfo("desconocido", title)
        low = pname.lower()
        if low in ("lockapp.exe", "logonui.exe"):
            return None  # pantalla bloqueada: no es trabajo
        url = ""
        if low in BROWSERS:
            url = self._browser_url(hwnd, title)
        key = (hwnd, title)
        if key not in self._cache:
            self._cache[key] = self._file_path(hwnd, proc, low, title)
            if len(self._cache) > 500:
                self._cache.clear()
        return WindowInfo(pname, title, self._cache[key], url)

    # ------------------------------------------------------------ ruta de archivo
    def _file_path(self, hwnd, proc, low: str, title: str) -> str:
        try:
            if low in OFFICE and win32com:
                app_id, attr = OFFICE[low]
                doc = getattr(win32com.client.GetActiveObject(app_id), attr)
                if doc is not None:
                    return str(doc.FullName)
            if low == "explorer.exe":
                p = self._explorer_path(hwnd) or (title if re.match(r"^[a-zA-Z]:\\|^\\\\", title) else "")
                if p:
                    return p
        except Exception:
            pass
        name = title.split(" - ")[0].strip(" *●")
        if not name or "." not in name:
            return ""
        try:
            for f in proc.open_files():
                if os.path.basename(f.path).lower() == name.lower():
                    return f.path
        except Exception:
            pass
        try:
            for arg in proc.cmdline()[1:]:
                if os.path.basename(arg).lower() == name.lower() and os.path.exists(arg):
                    return os.path.abspath(arg)
        except Exception:
            pass
        return ""

    def _explorer_path(self, hwnd) -> str:
        if not win32com:
            return ""
        for w in win32com.client.Dispatch("Shell.Application").Windows():
            try:
                if int(w.HWND) == int(hwnd):
                    return str(w.Document.Folder.Self.Path)
            except Exception:
                continue
        return ""

    # ------------------------------------------------------------ URL
    def _browser_url(self, hwnd, title: str) -> str:
        if self.bridge:
            url = self.bridge.url_for_title(title)
            if url:
                return url
        if uia:
            try:
                win = uia.ControlFromHandle(hwnd)
                bar = win.EditControl(searchDepth=12)
                val = bar.GetValuePattern().Value if bar.Exists(0, 0) else ""
                if val:
                    return val if "://" in val else "https://" + val
            except Exception:
                pass
        return ""
