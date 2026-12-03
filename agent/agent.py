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
        self.clients_cache = os.path.join(HOME, "clients.json")
        self.stop = threading.Event()

    # ------------------------------------------------------------ eventos
    def _close(self, end: datetime) -> None:
        if not self.current:
            return
        info, start = self.current
        self.current = None
        # un evento nunca cruza la medianoche: se parte en dos días
        while start.date() < end.date():
            midnight = datetime.combine(start.date() + timedelta(days=1), datetime.min.time(), start.tzinfo)
            self._emit(info, start, midnight)
            start = midnight
        self._emit(info, start, end)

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
        t = now()
        idle = self.collector.idle_seconds()
        if self.idle_since is None and idle >= self.idle_threshold:
            # se detiene el reloj en el último momento con actividad real
            self.idle_since = t - timedelta(seconds=idle)
            self._close(max(self.idle_since, self.current[1]) if self.current else self.idle_since)
            log.info("Inactividad detectada desde %s", self.idle_since)
            return
        if self.idle_since is not None:
            if idle >= self.idle_threshold:
                return
            start, end = self.idle_since, t - timedelta(seconds=idle)
            self.idle_since = None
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
        idle_id = uuid.uuid4().hex
        item = {"id": idle_id, "start": start.isoformat(timespec="seconds"),
                "end": end.isoformat(timespec="seconds")}
        self.queue.put("idle", item)
        minutes = max(1, round((end - start).total_seconds() / 60))
        threading.Thread(target=self._popup, args=(idle_id, minutes), daemon=True).start()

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
            return  # se resolverá desde la bandeja web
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
    def run(self) -> None:
        os.makedirs(HOME, exist_ok=True)
        self.bridge.start()
        threading.Thread(target=self.sync_loop, daemon=True).start()
        log.info("Agente iniciado. Muestreo cada %ss, inactividad a los %s min",
                 self.sample, self.idle_threshold / 60)
        try:
            while not self.stop.is_set():
                try:
                    self.tick()
                except Exception:
                    log.exception("Error al leer el foco activo")
                time.sleep(self.sample)
        finally:
            self._close(now())


def main() -> None:
    ap = argparse.ArgumentParser(description="Agente local del Time Tracker")
    ap.add_argument("--config", default=os.path.join(os.path.dirname(__file__), "config.json"))
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    with open(a.config, encoding="utf-8") as f:
        cfg = json.load(f)
    Agent(cfg).run()


if __name__ == "__main__":
    main()
