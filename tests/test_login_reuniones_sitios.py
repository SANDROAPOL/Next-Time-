"""Login con correo, temporizador de reuniones, páginas/apps por cliente y rentabilidad."""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from core import classifier as C
from core import db as core_db
from core import service as S


def _ev(eid: str, start: datetime, minutes: int, proc: str, title: str, url: str = "") -> dict:
    return {
        "id": eid,
        "start": start.isoformat(timespec="seconds"),
        "end": (start + timedelta(minutes=minutes)).isoformat(timespec="seconds"),
        "process_name": proc,
        "window_title": title,
        "file_path": "",
        "url": url,
    }


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("TT_DB", str(tmp_path / "nt.db"))
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
    from fastapi.testclient import TestClient
    from server import main

    return TestClient(main.app)


def _login(api, email: str) -> dict:
    r = api.post("/api/login", json={"email": email, "password": core_db.DEMO_PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


# ---------------------------------------------------------------- login
def test_password_hash_roundtrip():
    h = core_db.hash_password("secreta123")
    assert h.startswith("pbkdf2$") and "secreta123" not in h
    assert core_db.check_password("secreta123", h)
    assert not core_db.check_password("otra", h)
    assert not core_db.check_password("x", None)


def test_login_logout_and_bad_password(api):
    assert api.post("/api/login", json={"email": "ana@despacho.mx", "password": "mal"}).status_code == 401
    assert api.post("/api/login", json={"email": "nadie@x.mx", "password": "x"}).status_code == 401

    h = _login(api, "ANA@despacho.mx")  # el correo no distingue mayúsculas
    me = api.get("/api/me", headers=h).json()
    assert me["name"] == "Ana López" and me["role"] == "contador" and me["email"] == "ana@despacho.mx"

    # los tokens demo siguen funcionando para el agente
    assert api.get("/api/me", headers={"Authorization": "Bearer demo-ana"}).status_code == 200

    assert api.post("/api/logout", headers=h).status_code == 200
    assert api.get("/api/me", headers=h).status_code == 401


def test_change_password_closes_sessions(api):
    h = _login(api, "carlos@despacho.mx")
    assert api.put("/api/me/password", json={"new_password": "corta"}, headers=h).status_code == 422
    assert api.put("/api/me/password", json={"new_password": "NuevaClave2026"}, headers=h).status_code == 200
    assert api.get("/api/me", headers=h).status_code == 401  # se cierran las sesiones abiertas
    r = api.post("/api/login", json={"email": "carlos@despacho.mx", "password": "NuevaClave2026"})
    assert r.status_code == 200


# ---------------------------------------------------------------- reuniones
def test_meeting_timer_creates_manual_block():
    conn = core_db.connect(":memory:")
    core_db.init_db(conn)
    start = datetime(2026, 12, 3, 10, 0).astimezone()

    m = S.start_meeting(conn, 1, 2, C.LLAMADAS, "Revisión de declaración anual", now=start)
    assert m["end_ts"] is None and m["client_id"] == 2
    with pytest.raises(S.OpError) as e:
        S.start_meeting(conn, 1, 2, now=start)
    assert e.value.status == 409

    out = S.stop_meeting(conn, 1, now=start + timedelta(minutes=47))
    assert out["seconds"] == 47 * 60
    blocks = S.serialize_blocks(conn, 1, "2026-12-03")
    b = next(x for x in blocks if x["id"] == out["block_id"])
    assert b["client_id"] == 2 and b["process"] == C.LLAMADAS
    assert b["total_seconds"] == 47 * 60
    assert "Reunión 10:00–10:47" in b["notes"]
    assert S.running_meeting(conn, 1) is None
    with pytest.raises(S.OpError):
        S.stop_meeting(conn, 1)


def test_meeting_client_can_be_set_when_stopping():
    conn = core_db.connect(":memory:")
    core_db.init_db(conn)
    start = datetime(2026, 12, 3, 16, 0).astimezone()
    S.start_meeting(conn, 1, None, now=start)  # se le olvidó elegir cliente al iniciar
    out = S.stop_meeting(conn, 1, client_id=3, notes="Llamada con el contador del cliente",
                         now=start + timedelta(seconds=20))
    assert out["seconds"] == 60  # mínimo un minuto
    b = next(x for x in S.serialize_blocks(conn, 1, "2026-12-03") if x["id"] == out["block_id"])
    assert b["client_id"] == 3


def test_meeting_endpoints(api):
    h = _login(api, "ana@despacho.mx")
    assert api.get("/api/meetings/current", headers=h).json()["meeting"] is None
    r = api.post("/api/meetings/start", json={"client_id": 1, "notes": "Junta"}, headers=h)
    assert r.status_code == 200 and r.json()["meeting"]["client_id"] == 1
    assert api.post("/api/meetings/start", json={}, headers=h).status_code == 409
    r = api.post("/api/meetings/stop", json={}, headers=h)
    assert r.status_code == 200 and r.json()["seconds"] >= 60
    assert api.post("/api/meetings/stop", json={}, headers=h).status_code == 404


# ---------------------------------------------------------------- páginas y apps
def test_site_label():
    assert S.site_label("Chrome", "chrome.exe", "https://www.sat.gob.mx/aplicacion/x") == ("Portal SAT", "web")
    assert S.site_label("Chrome", "chrome.exe", "https://idse.imss.gob.mx/imss/") == ("IMSS IDSE", "web")
    assert S.site_label("Chrome", "chrome.exe", "https://www.facturama.mx/") == ("facturama.mx", "web")
    assert S.site_label("Excel", "EXCEL.EXE", "") == ("Excel", "app")


def test_sites_grouped_by_client_and_privacy():
    conn = core_db.connect(":memory:")
    core_db.init_db(conn)
    past = "2026-12-01"
    t = datetime.fromisoformat(past + "T09:00:00-06:00")
    S.ingest_events(conn, 1, [
        _ev("s1", t, 20, "chrome.exe", "Declaraciones - BS ECOLOGICO", "https://www.sat.gob.mx/declaracion"),
        _ev("s2", t + timedelta(minutes=20), 15, "EXCEL.EXE", "Papel de trabajo IVA BS Ecologico.xlsx"),
        _ev("s3", t + timedelta(minutes=35), 10, "chrome.exe", "IDSE Planeta Verde", "https://idse.imss.gob.mx/"),
    ])
    ana = core_db.get_user_by_id(conn, 1)
    rows = S.sites(conn, ana, past, past)
    by = {(r["client"], r["label"]): r for r in rows}
    assert by[("BS Ecológico", "Portal SAT")]["seconds"] == 20 * 60
    assert by[("BS Ecológico", "Portal SAT")]["kind"] == "web"
    assert by[("BS Ecológico", "Excel")]["kind"] == "app"
    assert by[("Planeta Verde", "IMSS IDSE")]["seconds"] == 10 * 60
    assert by[("BS Ecológico", "Excel")]["top"][0]["title"].startswith("Papel de trabajo")

    # El contador no ve a otros; el coordinador sí, pero solo días pasados o cerrados
    with pytest.raises(S.OpError):
        S.sites(conn, core_db.get_user_by_id(conn, 2) | {"role": "contador"}, past, past, user_id=1)
    carlos = core_db.get_user_by_id(conn, 2)
    assert len(S.sites(conn, carlos, past, past, user_id=1)) == len(rows)

    today = date.today().isoformat()
    tt = datetime.fromisoformat(today + "T09:00:00").astimezone()
    S.ingest_events(conn, 1, [_ev("s4", tt, 5, "EXCEL.EXE", "Nómina Renacido.xlsx")])
    assert S.sites(conn, carlos, today, today, user_id=1, today=today) == []   # día en curso: oculto
    assert len(S.sites(conn, ana, today, today, today=today)) == 1             # Ana sí ve su día


def test_sites_endpoint(api):
    h = _login(api, "ana@despacho.mx")
    today = date.today().isoformat()
    t = datetime.fromisoformat(today + "T09:00:00").astimezone()
    ev = [_ev("w1", t, 12, "chrome.exe", "SAT BS ECOLOGICO", "https://www.sat.gob.mx/x")]
    assert api.post("/api/agent/events", json={"events": ev}, headers=h).status_code == 200
    r = api.get(f"/api/sites?date_from={today}&date_to={today}", headers=h)
    assert r.status_code == 200 and r.json()[0]["label"] == "Portal SAT"
    assert api.get(f"/api/sites?date_from={today}&date_to={today}&everyone=true", headers=h).status_code == 403


# ---------------------------------------------------------------- rentabilidad
def test_profitability_revenue_cost_margin():
    conn = core_db.connect(":memory:")
    core_db.init_db(conn)
    day = "2026-12-02"
    S.add_manual(conn, 1, day, 1, C.IMPUESTOS, 2 * 3600, "Declaración", today="2026-12-03")
    S.confirm_day(conn, 1, day, actor_user=1, today="2026-12-03")
    rows = S.profitability(conn, day, day)
    assert rows == [{
        "client": "BS Ecológico", "seconds": 7200, "hours": 2.0,
        "revenue": 1300.0,   # 2 h × $650 tarifa del cliente
        "cost": 360.0,       # 2 h × $180 costo de Ana
        "margin": 940.0, "margin_pct": 72.3,
    }]


def test_profitability_and_rates_endpoints(api):
    h_admin = _login(api, "admin@despacho.mx")
    h_ana = _login(api, "ana@despacho.mx")
    q = "date_from=2026-01-01&date_to=2026-12-31"
    assert api.get(f"/api/reports/profitability?{q}", headers=h_ana).status_code == 403
    assert api.get(f"/api/reports/profitability?{q}", headers=h_admin).status_code == 200

    cli = next(c for c in api.get("/api/clients", headers=h_admin).json() if c["id"] == 2)
    assert cli["hourly_rate"] == 550.0
    body = {k: cli[k] for k in ("name", "razon_social", "rfc", "aspel_empresas", "paths", "keywords")}
    assert api.put("/api/clients/2", json=body | {"hourly_rate": 800}, headers=h_admin).status_code == 200
    cli = next(c for c in api.get("/api/clients", headers=h_admin).json() if c["id"] == 2)
    assert cli["hourly_rate"] == 800.0

    assert api.put("/api/users/1/cost", json={"hourly_cost": 210}, headers=h_admin).status_code == 200
    users = {u["id"]: u for u in api.get("/api/users", headers=h_admin).json()}
    assert users[1]["hourly_cost"] == 210 and "password_hash" not in users[1]
    assert api.get("/api/users", headers=h_ana).status_code == 403
