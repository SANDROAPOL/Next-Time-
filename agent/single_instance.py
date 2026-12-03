"""Candado de instancia única por sesión de usuario (POSIX flock + Windows msvcrt/Mutex)."""
from __future__ import annotations

import ctypes
import hashlib
import os
import sys
from typing import IO

from .paths import current_username

ERROR_ALREADY_EXISTS = 183


class AlreadyRunningError(RuntimeError):
    """Se lanza cuando ya existe otra instancia activa del agente en la misma sesión."""


class SingleInstanceLock:
    """Evita procesos duplicados del agente dentro de la misma sesión de usuario.

    Usa bloqueo de archivo a nivel de SO (`fcntl.flock` en POSIX, `msvcrt.locking` en Windows)
    y adicionalmente un Mutex en el namespace por sesión `Local\\TimeTrackerAgent_<username>`
    en Windows RDP para aislamiento estricto entre sesiones.
    """

    def __init__(
        self,
        lock_path: str,
        username: str | None = None,
        mutex_name: str | None = None,
        use_mutex: bool = True,
    ):
        self.lock_path = os.path.abspath(lock_path)
        self.username = username or current_username()
        # Si no se especifica mutex_name, se deriva por usuario + hash corto de lock_path
        # para aislar tanto sesiones RDP distintas como rutas independientes.
        if mutex_name is None:
            path_tag = hashlib.sha1(self.lock_path.encode("utf-8")).hexdigest()[:8]
            self.mutex_name = f"Local\\TimeTrackerAgent_{self.username}_{path_tag}"
        else:
            self.mutex_name = mutex_name
        self.use_mutex = use_mutex
        self._fp: IO[bytes] | None = None
        self._mutex_handle: int | None = None
        self._locked = False

    @property
    def locked(self) -> bool:
        return self._locked

    def acquire(self) -> bool:
        if self._locked:
            return True

        os.makedirs(os.path.dirname(self.lock_path) or ".", exist_ok=True)

        if sys.platform.startswith("win") and self.use_mutex:
            if not self._acquire_windows_mutex():
                return False

        try:
            fp = open(self.lock_path, "a+b")
        except OSError:
            self._release_windows_mutex()
            return False

        try:
            if sys.platform.startswith("win"):
                import msvcrt  # type: ignore

                fp.seek(0, os.SEEK_END)
                if fp.tell() == 0:
                    fp.write(b"0")
                    fp.flush()
                fp.seek(0)
                msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

            fp.seek(0)
            fp.truncate()
            fp.write(f"{os.getpid()}\n".encode("ascii"))
            fp.flush()
        except (OSError, BlockingIOError):
            try:
                fp.close()
            except Exception:
                pass
            self._release_windows_mutex()
            return False

        self._fp = fp
        self._locked = True
        return True

    def release(self) -> None:
        if not self._locked:
            return
        fp = self._fp
        self._fp = None
        self._locked = False
        if fp is not None:
            try:
                if sys.platform.startswith("win"):
                    import msvcrt  # type: ignore

                    fp.seek(0)
                    msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            finally:
                try:
                    fp.close()
                except Exception:
                    pass
        self._release_windows_mutex()

    def _acquire_windows_mutex(self) -> bool:
        try:
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
            kernel32.CreateMutexW.restype = wintypes.HANDLE
            ctypes.set_last_error(0)
            handle = kernel32.CreateMutexW(None, False, self.mutex_name)
            err = ctypes.get_last_error()
            if not handle:
                return True  # si el entorno restringe mutex, cae al bloqueo de archivo
            if err == ERROR_ALREADY_EXISTS:
                kernel32.CloseHandle(handle)
                return False
            self._mutex_handle = int(handle)
            return True
        except Exception:
            return True

    def _release_windows_mutex(self) -> None:
        if self._mutex_handle is not None and sys.platform.startswith("win"):
            try:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CloseHandle(self._mutex_handle)
            except Exception:
                pass
        self._mutex_handle = None

    def __enter__(self) -> SingleInstanceLock:
        if not self.acquire():
            raise AlreadyRunningError(
                f"Ya existe una instancia activa del agente Time Tracker ({self.lock_path})"
            )
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()
