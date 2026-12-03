"""Colector para Windows / RDP (ctypes + psutil; pywin32/uiautomation opcionales).

Ruta del archivo, en orden:
  1. COM de Office (Excel/Word): ActiveWorkbook.FullName / ActiveDocument.FullName
  2. Explorador: Shell.Application -> carpeta abierta en esa ventana
  3. Handles abiertos del proceso (psutil.open_files) que coincidan con el nombre del título
  4. Argumentos de línea de comando que sean archivos existentes
URL del navegador:
  1. Windows UI Automation (barra de direcciones del HWND activo, 100% aislado por sesión RDP)
  2. Puente local BrowserBridge sólo si está explícitamente habilitado.
"""
from __future__ import annotations

import ctypes
import os
import re
import sys

import psutil

from . import BaseCollector, WindowInfo

if sys.platform.startswith("win"):
    from ctypes import wintypes

    UINT_T = wintypes.UINT
    DWORD_T = wintypes.DWORD
    HANDLE_T = wintypes.HANDLE
    BOOL_T = wintypes.BOOL
else:
    wintypes = None  # type: ignore[assignment]
    UINT_T = ctypes.c_uint32
    DWORD_T = ctypes.c_uint32
    HANDLE_T = ctypes.c_void_p
    BOOL_T = ctypes.c_int

BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe"}
OFFICE = {
    "excel.exe": ("Excel.Application", "ActiveWorkbook"),
    "winword.exe": ("Word.Application", "ActiveDocument"),
}
LOCK_PROCESSES = {"lockapp.exe", "logonui.exe"}

# Constantes Win32 / Terminal Services (WTS)
WTS_CURRENT_SERVER_HANDLE = 0
WTS_CURRENT_SESSION = 0xFFFFFFFF
WTS_CONNECT_STATE = 8  # WTSConnectState: 0=WTSActive, 4=WTSDisconnected, etc.
WTS_ACTIVE = 0
DESKTOP_SWITCHDESKTOP = 0x0100


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", UINT_T), ("dwTime", DWORD_T)]


def elapsed_tick_ms(now_tick: int, event_dwtime: int) -> int:
    """Calcula milisegundos transcurridos en aritmética modular de 32 bits sin signo.

    Evita lecturas negativas o desbordamientos cuando el servidor Windows lleva
    más de 24.85 días (límite con signo de 32 bits) o cruza 49.71 días (2^32 ms),
    funcionando tanto con `GetTickCount64()` como con `GetTickCount()`.
    """
    return ((int(now_tick) & 0xFFFFFFFF) - (int(event_dwtime) & 0xFFFFFFFF)) & 0xFFFFFFFF


def _init_win32_dlls():
    if not sys.platform.startswith("win"):
        return None, None, None
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        wts = ctypes.WinDLL("wtsapi32", use_last_error=True)
    except Exception:
        wts = None

    k32.GetTickCount.argtypes = []
    k32.GetTickCount.restype = DWORD_T
    if hasattr(k32, "GetTickCount64"):
        k32.GetTickCount64.argtypes = []
        k32.GetTickCount64.restype = ctypes.c_ulonglong

    u32.OpenInputDesktop.argtypes = [DWORD_T, BOOL_T, DWORD_T]
    u32.OpenInputDesktop.restype = HANDLE_T
    u32.CloseDesktop.argtypes = [HANDLE_T]
    u32.CloseDesktop.restype = BOOL_T

    if wts is not None:
        wts.WTSQuerySessionInformationW.argtypes = [
            HANDLE_T,
            DWORD_T,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(DWORD_T),
        ]
        wts.WTSQuerySessionInformationW.restype = BOOL_T
        wts.WTSFreeMemory.argtypes = [ctypes.c_void_p]
        wts.WTSFreeMemory.restype = None

    return u32, k32, wts


user32, kernel32, wtsapi32 = _init_win32_dlls()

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
    def __init__(self, browser_bridge=None, _user32=None, _kernel32=None, _wtsapi32=None):
        self.bridge = browser_bridge
        self._u32 = _user32 if _user32 is not None else user32
        self._k32 = _kernel32 if _kernel32 is not None else kernel32
        self._wts = _wtsapi32 if _wtsapi32 is not None else wtsapi32
        self._cache: dict[tuple, str] = {}  # (hwnd, título) -> ruta resuelta
        if pythoncom:
            try:
                pythoncom.CoInitialize()
            except Exception:
                pass

    # ------------------------------------------------------------ inactividad y sesión RDP
    def idle_seconds(self) -> float:
        if self._u32 is None or self._k32 is None:
            return 0.0
        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not self._u32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        if hasattr(self._k32, "GetTickCount64"):
            now_tick = int(self._k32.GetTickCount64())
        else:
            now_tick = int(self._k32.GetTickCount())
        return elapsed_tick_ms(now_tick, int(lii.dwTime)) / 1000.0

    def session_paused(self) -> bool:
        """Detecta sesión RDP desconectada o escritorio bloqueado en Windows."""
        if self._u32 is None:
            return False

        # 1. Estado de conexión de Terminal Services / Escritorio Remoto (WTSConnectState)
        if self._wts is not None:
            try:
                buf_ptr = ctypes.c_void_p()
                bytes_ret = DWORD_T(0)
                ok = self._wts.WTSQuerySessionInformationW(
                    WTS_CURRENT_SERVER_HANDLE,
                    WTS_CURRENT_SESSION,
                    WTS_CONNECT_STATE,
                    ctypes.byref(buf_ptr),
                    ctypes.byref(bytes_ret),
                )
                if ok and buf_ptr.value:
                    try:
                        state = ctypes.cast(buf_ptr, ctypes.POINTER(ctypes.c_int)).contents.value
                    finally:
                        self._wts.WTSFreeMemory(buf_ptr)
                    if state != WTS_ACTIVE:
                        return True
            except Exception:
                pass

        # 2. Escritorio de entrada bloqueado (Winlogon / Lock screen / sesión sin desktop activo)
        if hasattr(self._u32, "OpenInputDesktop"):
            try:
                hdesk = self._u32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
                if not hdesk:
                    return True
                if hasattr(self._u32, "CloseDesktop"):
                    self._u32.CloseDesktop(hdesk)
            except Exception:
                pass

        # 3. Proceso de bloqueo en primer plano (LockApp.exe / LogonUI.exe)
        try:
            hwnd = self._u32.GetForegroundWindow()
            if hwnd:
                pid = DWORD_T(0)
                self._u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value and psutil.Process(pid.value).name().lower() in LOCK_PROCESSES:
                    return True
        except Exception:
            pass

        return False

    # ------------------------------------------------------------ foco
    def foreground(self) -> WindowInfo | None:
        if self._u32 is None:
            return None
        hwnd = self._u32.GetForegroundWindow()
        if not hwnd:
            return None
        length = self._u32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        self._u32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        pid = DWORD_T(0)
        self._u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            proc = psutil.Process(pid.value)
            pname = proc.name()
        except Exception:
            return WindowInfo("desconocido", title)
        low = pname.lower()
        if low in LOCK_PROCESSES:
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

    # ------------------------------------------------------------ URL (UIA primero, aislado por sesión)
    def _browser_url(self, hwnd, title: str) -> str:
        if uia:
            try:
                win = uia.ControlFromHandle(hwnd)
                bar = win.EditControl(searchDepth=12)
                val = bar.GetValuePattern().Value if bar.Exists(0, 0) else ""
                if val:
                    return val if "://" in val else "https://" + val
            except Exception:
                pass
        if self.bridge:
            url = self.bridge.url_for_title(title)
            if url:
                return url
        return ""
