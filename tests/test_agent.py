import os
import sqlite3
from datetime import datetime, timedelta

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
