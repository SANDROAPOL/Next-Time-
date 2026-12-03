"""Agente de escritorio del Time Tracker (Windows RDP / servicio por sesión de usuario).

Modos de ejecución (compatible con binario compilado PyInstaller sin consola):
  * Servicio en segundo plano + System Tray:
      TimeTracker.exe [--config config.json]
      python -m agent.agent [--config agent/config.json]
  * Ventana nativa de Mi Track y Corte de Día:
      TimeTracker.exe --ui
      TimeTracker.exe --day-cut
  * Subproceso aislado de popup de inactividad (sin fork-bomb):
      TimeTracker.exe --idle-popup --minutes 12 --clients clients.json
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import threading
import time
import uuid
from datetime import date, datetime, timedelta

import requests

from .browser_bridge import BrowserBridge, session_bridge_port
from .collectors import WindowInfo, get_collector
from .idle_popup import run_popup
from .paths import user_data_dir
from .single_instance import SingleInstanceLock
from .store import EncryptedQueue
from .sync_client import SyncClient

log = logging.getLogger("tt-agent")
DEFAULT_HOME = user_data_dir()
HOME = DEFAULT_HOME
MAX_EVENT_SECONDS = 300
RDP_MICROCUT_SECONDS = 120
DEFAULT_MAX_RECOVERABLE_IDLE_SECONDS = 4 * 3600  # 4 horas


def now() -> datetime:
    return datetime.now().astimezone()


def _resolve_home(cfg: dict) -> str:
    if cfg.get("home_dir"):
        return str(cfg["home_dir"])
    # Si tests o integraciones parchean `agent.HOME`, se respeta estrictamente.
    if HOME != DEFAULT_HOME:
        return HOME
    return user_data_dir()


def build_popup_cmd(minutes: int, clients_path: str = "") -> list[str]:
    """Construye el comando seguro para el popup sin provocar fork-bomb en PyInstaller."""
    args = ["--idle-popup", "--minutes", str(int(minutes)), "--clients", clients_path]
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, "-m", "agent.agent", *args]


def build_ui_cmd(config_path: str = "", day_cut: bool = False) -> list[str]:
    """Construye el comando para abrir la interfaz nativa Tkinter en su propio proceso."""
    flag = "--day-cut" if day_cut else "--ui"
    args = [flag]
    if config_path:
        args.extend(["--config", config_path])
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, "-m", "agent.agent", *args]


class Agent:
    def __init__(self, cfg: dict, config_path: str = ""):
        self.cfg = cfg
        self.config_path = config_path
        self.home = _resolve_home(cfg)
        os.makedirs(self.home, exist_ok=True)

        self.server = str(cfg.get("server_url") or "").rstrip("/")
        token = str(cfg.get("token") or "").strip()
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.excluded = {p.lower() for p in cfg.get("private_processes", [])}
        self.sample = float(cfg.get("sample_seconds", 2))
        self.idle_threshold = float(cfg.get("idle_threshold_minutes", 5)) * 60
        self.rdp_microcut_seconds = float(cfg.get("rdp_microcut_seconds", RDP_MICROCUT_SECONDS))
        max_rec_sec = cfg.get("max_recoverable_idle_seconds")
        if max_rec_sec is not None:
            self.max_recoverable_idle = float(max_rec_sec)
        else:
            self.max_recoverable_idle = float(
                cfg.get("max_recoverable_idle_minutes", DEFAULT_MAX_RECOVERABLE_IDLE_SECONDS / 60)
            ) * 60

        self.queue = EncryptedQueue(
            os.path.join(self.home, "queue.db"),
            os.path.join(self.home, "agent.key"),
        )
        self.sync_client = SyncClient(cfg, headers=self.headers)

        if cfg.get("enable_browser_bridge", False):
            port = session_bridge_port(int(cfg.get("bridge_port", 47600)))
            self.bridge: BrowserBridge | None = BrowserBridge(port)
        else:
            self.bridge = None

        self.collector = get_collector(self.bridge)
        self.current: tuple[WindowInfo, datetime] | None = None
        self.idle_since: datetime | None = None
        self.resumed_at: datetime | None = None
        self.paused = threading.Event()
        self.state_lock = threading.RLock()
        self.idle_prompt_lock = threading.Lock()
        self.idle_prompt_ids: set[str] = set()
        self.idle_reason: str | None = None
        self.last_active_date: date = now().date()
        self.pending_cut_days: list[str] = []
        self._last_cut_prompt_day: str | None = None
        self.clients_cache = os.path.join(self.home, "clients.json")
        self.stop = threading.Event()
        self.tray = None

    # ------------------------------------------------------------ eventos
    def _close(self, end: datetime) -> None:
        with self.state_lock:
            if not self.current:
                return
            info, start = self.current
            self.current = None
            while start.date() < end.date():
                midnight = datetime.combine(start.date() + timedelta(days=1), datetime.min.time(), start.tzinfo)
                self._emit(info, start, midnight)
                start = midnight
            self._emit(info, start, end)

    def set_paused(self, paused: bool) -> None:
        with self.state_lock:
            if paused:
                if self.paused.is_set():
                    return
                paused_at = now()
                if self.idle_since is not None:
                    self._on_idle_return(self.idle_since, paused_at)
                    self.idle_since = None
                self.paused.set()
                self.resumed_at = None
                self._close(paused_at)
            else:
                if not self.paused.is_set():
                    return
                self.paused.clear()
                self.resumed_at = now()

    def _emit(self, info: WindowInfo, start: datetime, end: datetime) -> None:
        if (end - start).total_seconds() < 1:
            return
        private = info.process_name.lower() in self.excluded
        self.queue.put(
            "event",
            {
                "id": uuid.uuid4().hex,
                "start": start.isoformat(timespec="seconds"),
                "end": end.isoformat(timespec="seconds"),
                "process_name": info.process_name,
                # procesos marcados como privados (gestor de contraseñas, banca personal...) sin título
                "window_title": "" if private else info.window_title,
                "file_path": "" if private else info.file_path,
                "url": "" if private else info.url,
            },
        )

    def tick(self) -> None:
        with self.state_lock:
            t = now()
            if self.paused.is_set():
                self._close(t)
                return
            paused = bool(getattr(self.collector, "session_paused", lambda: False)())
            idle = float(self.collector.idle_seconds())

            if self.idle_since is None:
                if paused:
                    self.idle_since = (t - timedelta(seconds=idle)) if idle >= self.idle_threshold else t
                    self.idle_reason = "session_paused"
                    self._close(max(self.idle_since, self.current[1]) if self.current else self.idle_since)
                    log.info("Sesión RDP pausada/bloqueada desde %s", self.idle_since)
                return
                if idle >= self.idle_threshold:
                    # se detiene el reloj en el último momento con actividad real
                    self.idle_since = t - timedelta(seconds=idle)
                    self.idle_reason = "idle"
                    self._close(max(self.idle_since, self.current[1]) if self.current else self.idle_since)
                    log.info("Inactividad detectada desde %s", self.idle_since)
                    return
            else:
                if paused or idle >= self.idle_threshold:
                    return
                start = self.idle_since
                reason = self.idle_reason or "idle"
                end = t if reason == "session_paused" else max(start, t - timedelta(seconds=idle))
                self.idle_since = None
                self.idle_reason = None
                self._handle_pause_return(start, end, reason)

            if t.date() != self.last_active_date:
                if self.current is not None and self.current[1].date() != t.date():
                    self._close(t)
                self.last_active_date = t.date()
                self._check_new_day_cut(today=t.date().isoformat())

            info = self.collector.foreground()
            if info is None:
                self._close(t)
                return
            if self.current is None:
                self.current = (info, t)
            elif self.current[0].key() != info.key():
                self._close(t)
                self.current = (info, t)
            elif (t - self.current[1]).total_seconds() >= MAX_EVENT_SECONDS or t.date() != self.current[1].date():
                self._close(t)
                self.current = (info, t)

    # ------------------------------------------------------------ inactividad y desconexiones RDP
    def _handle_pause_return(self, start: datetime, end: datetime, reason: str = "idle") -> str:
        delta_sec = max(0.0, (end - start).total_seconds())
        # 1. Microcorte de red RDP (< 2 min): reanuda silenciosamente sin hueco ni popup
        if reason == "session_paused" and delta_sec < self.rdp_microcut_seconds:
            log.info("Microcorte RDP de %.1fs ignorado silenciosamente", delta_sec)
            return "microcut"
        # 2. Fin de jornada olvidado (> 4 h o cruce de medianoche): descarta sin crear idle gigante
        if delta_sec > self.max_recoverable_idle or start.date() != end.date():
            log.info(
                "Pausa larga o cambio de día (%.0fs, %s -> %s): descartado como fin de jornada",
                delta_sec,
                start.date(),
                end.date(),
            )
            self.last_active_date = end.date()
            self._check_new_day_cut(today=end.date().isoformat())
            return "cutoff"
        # 3. Inactividad recuperable dentro de la misma jornada (2 min - 4 h en RDP, o >= umbral)
        self._on_idle_return(start, end)
        return "recoverable"

    def _on_idle_return(self, start: datetime, end: datetime) -> None:
        self._record_idle(start, end, show_popup=True)

    def _record_idle(self, start: datetime, end: datetime, show_popup: bool) -> None:
        idle_id = uuid.uuid4().hex
        item = {
            "id": idle_id,
            "start": start.isoformat(timespec="seconds"),
            "end": end.isoformat(timespec="seconds"),
        }
        self.queue.put("idle", item)
        if show_popup:
            minutes = max(1, round((end - start).total_seconds() / 60))
            self.show_idle_prompt(idle_id, minutes)

    def show_idle_prompt(self, idle_id: str, minutes: int) -> bool:
        if self.cfg.get("disable_popup"):
            return False
        with self.idle_prompt_lock:
            if idle_id in self.idle_prompt_ids:
                return True
            self.idle_prompt_ids.add(idle_id)

        def show() -> None:
            try:
                self._popup(idle_id, minutes)
            finally:
                with self.idle_prompt_lock:
                    self.idle_prompt_ids.discard(idle_id)

        thread = threading.Thread(target=show, daemon=True)
        try:
            thread.start()
        except Exception:
            with self.idle_prompt_lock:
                self.idle_prompt_ids.discard(idle_id)
            raise
        return True

    def _popup(self, idle_id: str, minutes: int) -> None:
        if self.cfg.get("disable_popup"):
            return
        try:
            cmd = build_popup_cmd(minutes, self.clients_cache)
            cwd = (
                os.path.dirname(sys.executable)
                if getattr(sys, "frozen", False)
                else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            )
            out = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd).stdout.strip()
        except Exception as exc:
            log.warning("No se pudo mostrar la ventana de inactividad: %s", exc)
            return
        if not out:
            return  # queda pendiente y se puede reabrir desde el panel o Corte de Día
        try:
            choice = json.loads(out.splitlines()[-1])
        except Exception:
            return
        item = self.queue.get(idle_id)
        if item:  # aún no sincronizado: viaja junto con el periodo
            item.update(choice)
            self.queue.put("idle", item)
        else:     # ya sincronizado: se reenvía con la decisión (idempotente)
            self.queue.put("idle", {"id": idle_id, **choice, "resolve_only": True})

    def _check_new_day_cut(self, today: str | None = None) -> list[str]:
        today_str = today or now().date().isoformat()
        try:
            if self.queue.count() > 0:
                self.sync_once()
        except Exception:
            pass
        try:
            days = self.sync_client.pending_cut_days(today=today_str)
        except Exception as exc:
            log.debug("No se pudieron consultar cortes pendientes (%s)", exc)
            return []
        self.pending_cut_days = list(days)
        if days and not self.cfg.get("disable_popup") and self._last_cut_prompt_day != today_str:
            self._last_cut_prompt_day = today_str
            self.open_ui(day_cut=True)
        return self.pending_cut_days

    def open_ui(self, day_cut: bool = False) -> None:
        try:
            cmd = build_ui_cmd(self.config_path, day_cut=day_cut)
            cwd = (
                os.path.dirname(sys.executable)
                if getattr(sys, "frozen", False)
                else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            )
            subprocess.Popen(cmd, cwd=cwd)
        except Exception as exc:
            log.warning("No se pudo abrir la ventana de Time Tracker: %s", exc)

    # ------------------------------------------------------------ sincronización
    def sync_once(self) -> None:
        events = self.queue.peek("event", 300)
        if events:
            self.sync_client.send_events(events)
            self.queue.ack([e["id"] for e in events])
        for idle in self.queue.peek("idle", 50):
            if self.sync_client.send_idle(idle):
                self.queue.ack([idle["id"]])

    def refresh_config(self) -> None:
        cfg_data, clients_list = self.sync_client.fetch_config_and_clients()
        if "idle_threshold_minutes" in cfg_data:
            self.idle_threshold = float(cfg_data["idle_threshold_minutes"]) * 60
        if "max_recoverable_idle_minutes" in cfg_data and "max_recoverable_idle_seconds" not in self.cfg:
            self.max_recoverable_idle = float(cfg_data["max_recoverable_idle_minutes"]) * 60
        if clients_list:
            with open(self.clients_cache, "w", encoding="utf-8") as f:
                json.dump(clients_list, f, ensure_ascii=False)

    def sync_loop(self) -> None:
        backoff, last_cfg = 5, 0.0
        while not self.stop.is_set():
            try:
                if time.time() - last_cfg > 600:
                    self.refresh_config()
                    last_cfg = time.time()
                self.sync_once()
                backoff = 5
            except Exception as exc:  # sin red / Supabase caído: los datos siguen en la cola cifrada
                log.info("Sin conexión (%s). Pendientes en cola: %s", exc.__class__.__name__, self.queue.count())
                backoff = min(backoff * 2, 300)
            self.stop.wait(backoff if backoff > 5 else self.cfg.get("sync_seconds", 15))

    # ------------------------------------------------------------ ciclo principal
    def shutdown(self) -> None:
        self.stop.set()
        if self.tray is not None:
            self.tray.stop()
        if self.bridge is not None:
            self.bridge.stop()

    def run(self, background: bool = False) -> None:
        os.makedirs(self.home, exist_ok=True)
        if self.bridge is not None:
            self.bridge.start()
        if background and sys.platform == "win32":
            from .tray import AgentTray
            self.tray = AgentTray(self)
            self.tray.start()
        threading.Thread(target=self.sync_loop, daemon=True).start()
        threading.Thread(target=self._check_new_day_cut, daemon=True).start()
        log.info(
            "Agente iniciado en %s (modo sync=%s). Muestreo cada %ss, inactividad a los %s min",
            self.home,
            self.sync_client.mode,
            self.sample,
            self.idle_threshold / 60,
        )
        try:
            while not self.stop.is_set():
                try:
                    self.tick()
                except Exception:
                    log.exception("Error al leer el foco activo")
                self.stop.wait(self.sample)
        finally:
            self._close(now())
            try:
                self.sync_once()
            except Exception:
                pass
            self.sync_client.close()
            if self.tray is not None:
                self.tray.stop()
            if self.bridge is not None:
                self.bridge.stop()

    def _safe_sync_now(self) -> None:
        try:
            self.sync_once()
        except Exception as exc:
            log.info("Sincronización manual diferida (%s)", exc)


def _load_config(config_path: str) -> dict:
    candidates = [config_path]
    if getattr(sys, "frozen", False):
        candidates.append(os.path.join(os.path.dirname(sys.executable), "config.json"))
    candidates.append(os.path.join(os.path.dirname(__file__), "config.example.json"))
    for path in candidates:
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
    return {}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Agente de escritorio del Time Tracker")
    ap.add_argument("--config", default=os.path.join(os.path.dirname(__file__), "config.json"))
    ap.add_argument("--tray", action="store_true", help="Ejecutar en segundo plano con icono de bandeja (Windows)")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--idle-popup", action="store_true", help="Muestra únicamente el popup de inactividad y termina")
    ap.add_argument("--minutes", type=int, default=5, help="Minutos de inactividad para --idle-popup")
    ap.add_argument("--clients", default="", help="Ruta al JSON de clientes para --idle-popup")
    ap.add_argument("--ui", action="store_true", help="Abre la ventana nativa de Time Tracker")
    ap.add_argument("--day-cut", action="store_true", help="Abre la ventana nativa enfocada en el Corte de Día")
    a = ap.parse_args(argv)

    # CRÍTICO: Los subprocesos de UI/popup retornan ANTES de iniciar el demonio (evita fork-bomb en PyInstaller).
    if a.idle_popup:
        choice = run_popup(a.minutes, a.clients)
        if choice is not None:
            print(json.dumps(choice, ensure_ascii=False))
            sys.stdout.flush()
        return 0

    logging.basicConfig(
        level=logging.DEBUG if a.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    cfg = _load_config(a.config)

    if a.ui or a.day_cut:
        from .ui_app import run_ui

        run_ui(cfg, focus_day_cut=bool(a.day_cut))
        return 0

    home = _resolve_home(cfg)
    lock = SingleInstanceLock(os.path.join(home, "agent.lock"))
    if not lock.acquire():
        log.warning("El agente Time Tracker ya está en ejecución para esta sesión (%s).", home)
        return 1
    try:
        Agent(cfg, config_path=a.config if os.path.exists(a.config) else "").run(background=a.tray)
    finally:
        lock.release()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
