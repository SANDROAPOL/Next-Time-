from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from datetime import datetime
from urllib.parse import urlsplit

import pystray
import requests
from PIL import Image, ImageDraw

from .agent import HOME

log = logging.getLogger("tt-agent")
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class AgentTray:
    def __init__(self, agent):
        self.agent = agent
        self.panel_process = None
        self.server_process = None
        self.icon = pystray.Icon(
            "TimeTracker",
            self._make_icon(),
            self._icon_title(),
            menu=pystray.Menu(
                pystray.MenuItem("Abrir panel", self._open_dashboard, default=True),
                pystray.MenuItem(
                    lambda item: "Reanudar seguimiento" if self.agent.paused.is_set()
                    else "Pausar seguimiento",
                    self._toggle_pause,
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Salir", self._quit),
            ),
        )

    def _icon_title(self) -> str:
        state = "Pausado" if self.agent.paused.is_set() else "Seguimiento activo"
        return f"Tempo · {state}"

    @staticmethod
    def _make_icon():
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((5, 5, 59, 59), radius=16, fill="#6858a6")
        draw.ellipse((18, 18, 46, 46), outline="#ffffff", width=3)
        draw.line((32, 24, 32, 32, 39, 36), fill="#ffffff", width=3)
        draw.ellipse((29, 29, 35, 35), fill="#ffffff")
        return image

    def start(self) -> None:
        self.icon.title = self._icon_title()
        self.icon.run_detached()

    def stop(self) -> None:
        self.icon.stop()
        self._stop_process(self.panel_process)
        self._stop_process(self.server_process)

    def _toggle_pause(self, icon, item) -> None:
        self.agent.set_paused(not self.agent.paused.is_set())
        self.icon.title = self._icon_title()

    def _open_dashboard(self, icon, item) -> None:
        try:
            self._start_local_server()
            try:
                pending_idle = self._pending_idle()
            except requests.RequestException:
                log.warning("No se pudieron consultar periodos de inactividad pendientes", exc_info=True)
                pending_idle = None
            if pending_idle and self.agent.show_idle_prompt(*pending_idle):
                return
            if self.panel_process and self.panel_process.poll() is None:
                return
            self.panel_process = self._start_process(
                [sys.executable, "-m", "agent.panel", "--url",
                 f"{self.agent.server}/static/spa/index.html"],
                os.path.join(HOME, "panel.log"),
            )
        except Exception:
            log.exception("No se pudo abrir el panel de Time Tracker")

    def _pending_idle(self) -> tuple[str, int] | None:
        queued_idles = self.agent.queue.peek("idle", 50)
        for idle in reversed(queued_idles):
            if not idle.get("action"):
                seconds = (
                    datetime.fromisoformat(idle["end"]) - datetime.fromisoformat(idle["start"])
                ).total_seconds()
                return str(idle["id"]), max(1, round(seconds / 60))

        resolved_ids = {str(idle["id"]) for idle in queued_idles if idle.get("action")}
        today = datetime.now().astimezone().date().isoformat()
        response = requests.get(
            f"{self.agent.server}/api/day",
            params={"day": today},
            headers=self.agent.headers,
            timeout=5,
        )
        response.raise_for_status()
        for idle in reversed(response.json()["idle"]):
            idle_id = str(idle["agent_idle_id"])
            if idle_id not in resolved_ids:
                return idle_id, max(1, round(idle["seconds"] / 60))
        return None

    def _start_local_server(self) -> None:
        parsed = urlsplit(self.agent.server)
        if parsed.scheme != "http" or parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
            return

        endpoint = f"{self.agent.server}/api/processes"
        if self._server_is_ready(endpoint):
            return
        if self.server_process and self.server_process.poll() is None:
            self._wait_for_server(endpoint)
            return

        port = parsed.port or 80
        self.server_process = self._start_process(
            [sys.executable, "-m", "uvicorn", "server.main:app",
             "--host", "127.0.0.1", "--port", str(port)],
            os.path.join(HOME, "server.log"),
        )
        self._wait_for_server(endpoint)

    @staticmethod
    def _server_is_ready(endpoint: str) -> bool:
        try:
            return requests.get(endpoint, timeout=0.5).status_code == 200
        except requests.RequestException:
            return False

    def _wait_for_server(self, endpoint: str) -> None:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if self._server_is_ready(endpoint):
                return
            if self.server_process and self.server_process.poll() is not None:
                raise RuntimeError("El servidor local terminó antes de estar disponible.")
            time.sleep(0.25)
        raise TimeoutError("El servidor local no respondió en 20 segundos.")

    @staticmethod
    def _start_process(command: list[str], log_path: str) -> subprocess.Popen:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        with open(log_path, "ab") as output:
            return subprocess.Popen(
                command,
                cwd=PROJECT_DIR,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

    @staticmethod
    def _stop_process(process) -> None:
        if not process or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)

    def _quit(self, icon, item) -> None:
        self.agent.stop.set()
