"""Rutas aisladas por usuario y sesión para entornos Windows RDP multiusuario."""
from __future__ import annotations

import ctypes
import getpass
import os
import re
import sys


def current_username() -> str:
    """Obtiene el nombre de usuario de la sesión actual sanitizado para rutas y mutex."""
    raw = (
        os.environ.get("USERNAME")
        or os.environ.get("USER")
        or _safe_getuser()
        or "default"
    )
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", raw.strip())
    return cleaned or "default"


def _safe_getuser() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return ""


def windows_session_id() -> int:
    """Devuelve el ID de sesión de Terminal Services / RDP del proceso actual."""
    env_sid = os.environ.get("TT_SESSION_ID")
    if env_sid is not None and env_sid.strip().isdigit():
        return int(env_sid.strip())
    if sys.platform.startswith("win"):
        try:
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            sid = wintypes.DWORD(0)
            if kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid)):
                return int(sid.value)
        except Exception:
            pass
    return 0


def user_data_dir(platform: str | None = None) -> str:
    """Directorio local aislado por usuario para cola cifrada, llave y caché.

    Prioridad:
      1. Variable de entorno `TT_AGENT_HOME` si está definida.
      2. En Windows: `%LOCALAPPDATA%\\TimeTracker\\<username>`.
      3. En Linux/macOS: `~/.local/share/timetracker/<username>`.
    """
    override = os.environ.get("TT_AGENT_HOME", "").strip()
    if override:
        return override

    username = current_username()
    plat = platform or sys.platform
    if plat.startswith("win"):
        local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
        if not local_appdata:
            local_appdata = os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(local_appdata, "TimeTracker", username)

    return os.path.join(os.path.expanduser("~"), ".local", "share", "timetracker", username)
