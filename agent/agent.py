"""Agente local del Time Tracker (servicio en segundo plano para Windows y macOS).

    python -m agent.agent --config agent/config.json

Ciclo:
  * cada `sample_seconds` (2 s) lee el foco activo; si cambia proceso/título/ruta/URL
    se cierra el evento actual y se abre uno nuevo;
  * eventos largos se cortan cada 5 min para que la bandeja se vea "en vivo";
  * si no hay mouse/teclado por `idle_threshold_minutes` el reloj se detiene
    (el evento se cierra en el último momento con actividad);
  * todo va a una cola local cifrada y un hilo aparte la sincroniza con el servidor.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta

import requests

from .browser_bridge import BrowserBridge
from .collectors import WindowInfo, get_collector
from .store import EncryptedQueue

log = logging.getLogger("tt-agent")
HOME = os.path.join(os.path.expanduser("~"), ".timetracker")
MAX_EVENT_SECONDS = 300


def now() -> datetime:
    return datetime.now().astimezone()


class Agent:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.server = cfg["server_url"].rstrip("/")
        self.headers = {"Authorization": f"Bearer {cfg['token']}"}
        self.excluded = {p.lower() for p in cfg.get("private_processes", [])}
        self.sample = float(cfg.get("sample_seconds", 2))
        self.idle_threshold = float(cfg.get("idle_threshold_minutes", 5)) * 60
        self.queue = EncryptedQueue(os.path.join(HOME, "queue.db"), os.path.join(HOME, "agent.key"))
        self.bridge = BrowserBridge(cfg.get("bridge_port", 47600))
        self.collector = get_collector(self.bridge)
        self.current: tuple[WindowInfo, datetime] | None = None
        self.idle_since: datetime | None = None
        self.resumed_at: datetime | None = None
        self.paused = threading.Event()
        self.state_lock = threading.RLock()
        self.idle_prompt_lock = threading.Lock()
        self.idle_prompt_ids: set[str] = set()
        self.clients_cache = os.path.join(HOME, "clients.json")
        self.stop = threading.Event()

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
                    self._record_idle(self.idle_since, paused_at, show_popup=False)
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
        self.queue.put("event", {
            "id": uuid.uuid4().hex, "start": start.isoformat(timespec="seconds"),
            "end": end.isoformat(timespec="seconds"), "process_name": info.process_name,
            # procesos marcados como privados (gestor de contraseñas, banca personal...) sin título
            "window_title": "" if private else info.window_title,
            "file_path": "" if private else info.file_path,
            "url": "" if private else info.url,
        })

    def tick(self) -> None:
        with self.state_lock:
            t = now()
            if self.paused.is_set():
                self._close(t)
                return
            idle = self.collector.idle_seconds()
            if self.idle_since is None and idle >= self.idle_threshold:
                self.idle_since = t - timedelta(seconds=idle)
                if self.resumed_at is not None:
                    self.idle_since = max(self.idle_since, self.resumed_at)
                self.resumed_at = None
                self._close(max(self.idle_since, self.current[1]) if self.current else self.idle_since)
                log.info("Inactividad detectada desde %s", self.idle_since)
                return
            if self.idle_since is None:
                self.resumed_at = None
            if self.idle_since is not None:
                if idle >= self.idle_threshold:
                    return
                start, end = self.idle_since, t - timedelta(seconds=idle)
                self.idle_since = None
                self.resumed_at = None
                self._on_idle_return(start, end)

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

    # ------------------------------------------------------------ inactividad
    def _on_idle_return(self, start: datetime, end: datetime) -> None:
        self._record_idle(start, end, show_popup=True)

    def _record_idle(self, start: datetime, end: datetime, show_popup: bool) -> None:
        idle_id = uuid.uuid4().hex
        item = {"id": idle_id, "start": start.isoformat(timespec="seconds"),
                "end": end.isoformat(timespec="seconds")}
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
            out = subprocess.run(
                [sys.executable, "-m", "agent.idle_popup", "--minutes", str(minutes), "--clients", self.clients_cache],
                capture_output=True, text=True, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            ).stdout.strip()
        except Exception as exc:
            log.warning("No se pudo mostrar la ventana de inactividad: %s", exc)
            return
        if not out:
            return  # queda pendiente y se puede reabrir desde el panel de bandeja
        choice = json.loads(out.splitlines()[-1])
        item = self.queue.get(idle_id)
        if item:  # aún no sincronizado: viaja junto con el periodo
            item.update(choice)
            self.queue.put("idle", item)
        else:     # ya sincronizado: se reenvía con la decisión (el servidor es idempotente)
            self.queue.put("idle", {"id": idle_id, **choice, "resolve_only": True})

    # ------------------------------------------------------------ sincronización
    def sync_once(self) -> None:
        events = self.queue.peek("event", 300)
        if events:
            r = requests.post(f"{self.server}/api/agent/events", json={"events": events},
                              headers=self.headers, timeout=15)
            r.raise_for_status()
            self.queue.ack([e["id"] for e in events])
        for idle in self.queue.peek("idle", 50):
            r = requests.post(f"{self.server}/api/agent/idle", json=idle, headers=self.headers, timeout=15)
            if r.status_code < 500:
                self.queue.ack([idle["id"]])

    def refresh_config(self) -> None:
        r = requests.get(f"{self.server}/api/agent/config", headers=self.headers, timeout=10)
        r.raise_for_status()
        self.idle_threshold = r.json()["idle_threshold_minutes"] * 60
        r = requests.get(f"{self.server}/api/clients", headers=self.headers, timeout=10)
        if r.ok:
            with open(self.clients_cache, "w", encoding="utf-8") as f:
                json.dump([{"id": c["id"], "name": c["name"]} for c in r.json() if c["active"]], f)

    def sync_loop(self) -> None:
        backoff, last_cfg = 5, 0.0
        while not self.stop.is_set():
            try:
                if time.time() - last_cfg > 600:
                    self.refresh_config()
                    last_cfg = time.time()
                self.sync_once()
                backoff = 5
            except Exception as exc:  # sin red / servidor caído: los datos siguen en la cola cifrada
                log.info("Sin conexión (%s). Pendientes en cola: %s", exc.__class__.__name__, self.queue.count())
                backoff = min(backoff * 2, 300)
            self.stop.wait(backoff if backoff > 5 else self.cfg.get("sync_seconds", 15))

    # ------------------------------------------------------------ ciclo
    def run(self, background: bool = False) -> None:
        os.makedirs(HOME, exist_ok=True)
        tray = None
        if background:
            if sys.platform != "win32":
                raise RuntimeError("El modo de bandeja sólo está disponible en Windows.")
            from .tray import AgentTray

            tray = AgentTray(self)
        tray_started = False
        try:
            if tray:
                tray.start()
                tray_started = True
            self.bridge.start()
            threading.Thread(target=self.sync_loop, daemon=True).start()
            log.info("Agente iniciado. Muestreo cada %ss, inactividad a los %s min",
                     self.sample, self.idle_threshold / 60)
            while not self.stop.is_set():
                try:
                    self.tick()
                except Exception:
                    log.exception("Error al leer el foco activo")
                self.stop.wait(self.sample)
        finally:
            self._close(now())
            if tray_started:
                tray.stop()


def main() -> None:
    ap = argparse.ArgumentParser(description="Agente local del Time Tracker")
    ap.add_argument("--config", default=os.path.join(os.path.dirname(__file__), "config.json"))
    ap.add_argument("--tray", action="store_true", help="Ejecutar en segundo plano con icono de bandeja (Windows)")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    if a.tray:
        os.makedirs(HOME, exist_ok=True)
        logging.basicConfig(filename=os.path.join(HOME, "agent.log"), level=logging.DEBUG if a.verbose else logging.INFO,
                            format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
    else:
        logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                            format="%(asctime)s %(levelname)s %(message)s")
    try:
        with open(a.config, encoding="utf-8") as f:
            cfg = json.load(f)
        Agent(cfg).run(background=a.tray)
    except Exception:
        if a.tray:
            log.exception("No se pudo iniciar Time Tracker en segundo plano")
        raise


if __name__ == "__main__":
    main()
