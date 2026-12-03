import os
import sqlite3
import sys
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from agent import agent as A
from agent.collectors import WindowInfo


class FakeCollector:
    def __init__(self):
        self.info, self.idle = None, 0.0

    def foreground(self):
        return self.info

    def idle_seconds(self):
        return self.idle


class Clock:
    def __init__(self):
        self.t = datetime.fromisoformat("2026-11-24T09:00:00-06:00")

    def __call__(self):
        return self.t

    def adv(self, s):
        self.t += timedelta(seconds=s)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("TT_DB", str(tmp_path / "server.db"))
    monkeypatch.setattr(A, "HOME", str(tmp_path / "agent"))
    os.makedirs(tmp_path / "agent")
    clock = Clock()
    monkeypatch.setattr(A, "now", clock)
    ag = A.Agent({"server_url": "http://testserver", "token": "demo-ana", "disable_popup": True,
                  "idle_threshold_minutes": 5, "private_processes": ["KeePass.exe"]})
    ag.collector = FakeCollector()
    return ag, clock, tmp_path


def run(ag, clock, info, seconds, idle_from=None):
    for s in range(0, seconds, 2):
        ag.collector.info = info
        ag.collector.idle = 0 if idle_from is None or s < idle_from else s - idle_from
        ag.tick()
        clock.adv(2)


def test_agent_events_idle_and_sync(env, monkeypatch):
    ag, clock, tmp = env
    noi = WindowInfo("NOI.exe", "Aspel-NOI 11.0 - Empresa 04 - BS ECOLOGICO SA DE CV")
    xls = WindowInfo("EXCEL.EXE", "Incidencias.xlsx - Excel",
                     r"Z:\Despacho\Clientes\BS_ECOLOGICO\Incidencias.xlsx")
    run(ag, clock, noi, 600)                       # 10 min en NOI
    run(ag, clock, xls, 1200, idle_from=300)       # 5 min de Excel y luego se va
    run(ag, clock, xls, 60)                        # regresa
    run(ag, clock, WindowInfo("KeePass.exe", "Banco personal - KeePass"), 30)
    ag._close(A.now())

    events = ag.queue.peek("event", 1000)
    idles = ag.queue.peek("idle")
    assert len(idles) == 1
    idle_min = (datetime.fromisoformat(idles[0]["end"]) - datetime.fromisoformat(idles[0]["start"])).seconds / 60
    assert 14 <= idle_min <= 16
    excel = sum((datetime.fromisoformat(e["end"]) - datetime.fromisoformat(e["start"])).seconds
                for e in events if e["process_name"] == "EXCEL.EXE")
    assert 6 * 60 - 10 <= excel <= 6 * 60 + 10     # 5 min antes de la pausa + 1 min después
    assert all(e["window_title"] == "" for e in events if e["process_name"] == "KeePass.exe")
    # la cola en disco está cifrada: no aparece el nombre del archivo en claro
    raw = sqlite3.connect(os.path.join(A.HOME, "queue.db")).execute("SELECT payload FROM queue").fetchall()
    assert all(b"Incidencias" not in r[0] for r in raw)

    # ---- sincronización contra la API real (TestClient)
    from fastapi.testclient import TestClient
    from server import main
    client = TestClient(main.app)
    monkeypatch.setattr(A.requests, "post", lambda url, **kw: client.post(url.replace("http://testserver", ""), **kw))
    ag.sync_once()
    assert ag.queue.count() == 0
    day = client.get("/api/day?day=2026-11-24", headers={"Authorization": "Bearer demo-ana"}).json()
    nom = [b for b in day["blocks"] if b["client_name"] == "BS Ecológico"]
    assert len(nom) == 1 and abs(nom[0]["total_seconds"] - 16 * 60) <= 20
    assert len(day["idle"]) == 1
    r = client.post(f"/api/idle/{day['idle'][0]['id']}/resolve", json={"action": "keep"},
                    headers={"Authorization": "Bearer demo-ana"})
    assert r.status_code == 200


def test_pause_excludes_paused_time_from_events(env):
    ag, clock, _ = env
    info = WindowInfo("EXCEL.EXE", "Libro.xlsx - Excel")
    ag.collector.info = info

    ag.tick()
    clock.adv(2)
    ag.set_paused(True)
    clock.adv(60)
    ag.tick()
    ag.set_paused(False)
    ag.tick()
    clock.adv(2)
    ag._close(clock())

    events = ag.queue.peek("event", 10)
    assert len(events) == 2
    assert sum((datetime.fromisoformat(e["end"]) - datetime.fromisoformat(e["start"])).total_seconds()
               for e in events) == 4


def test_tray_controls_pause_dashboard_and_exit(env, monkeypatch):
    pytest.importorskip("pystray")
    pytest.importorskip("PIL")
    from agent import tray as T

    ag, _, _ = env
    tray = T.AgentTray(ag)
    opened = []
    monkeypatch.setattr(tray, "_start_local_server", lambda: None)
    monkeypatch.setattr(tray, "_pending_idle", lambda: None)
    monkeypatch.setattr(tray, "_start_process", lambda command, log_path: opened.append(command))
    menu_items = tray.icon.menu.items
    assert menu_items[0].text == "Abrir panel"
    assert menu_items[0].default
    assert menu_items[-1].text == "Salir"
    assert tray.icon.title == "Tempo · Seguimiento activo"

    tray._toggle_pause(None, None)
    assert ag.paused.is_set()
    assert tray.icon.title == "Tempo · Pausado"
    tray._toggle_pause(None, None)
    assert not ag.paused.is_set()
    assert tray.icon.title == "Tempo · Seguimiento activo"
    tray._open_dashboard(None, None)
    tray._quit(None, None)
    assert opened == [[A.sys.executable, "-m", "agent.panel", "--url",
                       f"{ag.server}/static/spa/index.html"]]
    assert ag.stop.is_set()


def test_tray_opens_pending_local_idle_prompt(env, monkeypatch):
    from agent import tray as T

    ag, _, _ = env
    tray = T.AgentTray(ag)
    ag.queue.put("idle", {
        "id": "local-idle",
        "start": "2026-11-24T09:00:00-06:00",
        "end": "2026-11-24T09:08:00-06:00",
    })
    prompts = []
    opened = []
    monkeypatch.setattr(tray, "_start_local_server", lambda: None)
    monkeypatch.setattr(ag, "show_idle_prompt",
                        lambda idle_id, minutes: prompts.append((idle_id, minutes)) or True)
    monkeypatch.setattr(tray, "_start_process", lambda command, log_path: opened.append(command))

    tray._open_dashboard(None, None)

    assert prompts == [("local-idle", 8)]
    assert not opened


def test_tray_finds_server_idle_and_skips_already_resolved(env, monkeypatch):
    from agent import tray as T

    ag, _, _ = env
    tray = T.AgentTray(ag)

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"idle": [{"agent_idle_id": "server-idle", "seconds": 660}]}

    requests = []
    monkeypatch.setattr(T.requests, "get", lambda url, **kwargs: requests.append((url, kwargs)) or Response())

    assert tray._pending_idle() == ("server-idle", 11)
    assert requests[0][0] == f"{ag.server}/api/day"
    assert requests[0][1]["params"]["day"] == datetime.now().astimezone().date().isoformat()
    assert requests[0][1]["headers"] == ag.headers

    ag.queue.put("idle", {"id": "server-idle", "action": "keep", "resolve_only": True})
    assert tray._pending_idle() is None


def test_tray_starts_local_api_only_for_loopback_url(env, monkeypatch):
    from agent import tray as T

    ag, _, _ = env
    ag.server = "http://localhost:8123"
    tray = T.AgentTray(ag)
    starts = []

    class RunningProcess:
        def poll(self):
            return None

    monkeypatch.setattr(tray, "_server_is_ready", lambda endpoint: False)
    monkeypatch.setattr(tray, "_wait_for_server", lambda endpoint: None)
    monkeypatch.setattr(tray, "_start_process",
                        lambda command, log_path: starts.append((command, log_path)) or RunningProcess())

    tray._start_local_server()

    assert starts[0][0] == [A.sys.executable, "-m", "uvicorn", "server.main:app",
                            "--host", "127.0.0.1", "--port", "8123"]


def test_panel_uses_embedded_desktop_window(monkeypatch, tmp_path):
    from agent import panel as P

    calls = []
    screen = SimpleNamespace(x=100, y=50, width=1920, height=1080)
    fake_webview = SimpleNamespace(
        screens=[screen],
        create_window=lambda *args, **kwargs: calls.append((args, kwargs)),
        start=lambda **kwargs: calls.append(("start", kwargs)),
    )
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    monkeypatch.setattr(P, "HOME", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["panel", "--url", "http://localhost:8000"])

    P.main()

    assert calls[0][0] == ("Tempo · Panel de tiempo", "http://localhost:8000")
    assert calls[0][1] == {
        "width": 440,
        "height": 480,
        "x": 1556,
        "y": 570,
        "screen": screen,
        "min_size": (360, 320),
        "background_color": "#f5f6f8",
        "zoomable": True,
        "on_top": True,
    }
    assert calls[1] == ("start", {"gui": "edgechromium"})


def test_pause_does_not_count_paused_time_as_idle(env):
    ag, clock, _ = env
    ag.collector.idle = 400

    ag.set_paused(True)
    clock.adv(120)
    ag.set_paused(False)
    ag.collector.idle = 360
    ag.tick()
    clock.adv(60)
    ag.collector.idle = 420
    ag.tick()
    ag.collector.idle = 0
    ag.tick()

    idles = ag.queue.peek("idle")
    assert len(idles) == 1
    duration = datetime.fromisoformat(idles[0]["end"]) - datetime.fromisoformat(idles[0]["start"])
    assert duration.total_seconds() == 60


def test_agent_does_not_open_duplicate_prompt_for_same_idle(env, monkeypatch):
    ag, _, _ = env
    ag.cfg["disable_popup"] = False
    started = threading.Event()
    finish = threading.Event()
    prompts = []

    def show_popup(idle_id, minutes):
        prompts.append((idle_id, minutes))
        started.set()
        finish.wait(timeout=2)

    monkeypatch.setattr(ag, "_popup", show_popup)

    assert ag.show_idle_prompt("idle-1", 8)
    assert started.wait(timeout=1)
    assert ag.show_idle_prompt("idle-1", 8)
    assert prompts == [("idle-1", 8)]
    finish.set()
