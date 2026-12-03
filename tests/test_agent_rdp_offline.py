from __future__ import annotations

import ctypes
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta

import pytest

from agent import agent as A
from agent import idle_popup, paths, tray, ui_app
from agent.browser_bridge import session_bridge_port
from agent.collectors import WindowInfo
from agent.collectors.windows import (
    LASTINPUTINFO,
    WTS_ACTIVE,
    WindowsCollector,
    elapsed_tick_ms,
)
from agent.single_instance import AlreadyRunningError, SingleInstanceLock
from agent.sync_client import SyncClient, resolve_sync_mode
from core import db as core_db
from core import service as core_service


class ControllableClock:
    def __init__(self, iso: str = "2026-11-24T09:00:00-06:00"):
        self.t = datetime.fromisoformat(iso)

    def __call__(self) -> datetime:
        return self.t

    def adv(self, seconds: float) -> None:
        self.t += timedelta(seconds=seconds)

    def set(self, iso: str) -> None:
        self.t = datetime.fromisoformat(iso)


class RDPFakeCollector:
    def __init__(self):
        self.info: WindowInfo | None = None
        self.idle: float = 0.0
        self.paused: bool = False

    def foreground(self) -> WindowInfo | None:
        return None if self.paused else self.info

    def idle_seconds(self) -> float:
        return self.idle

    def session_paused(self) -> bool:
        return self.paused


# ========================================================================
# 1. Bug #2: GetTickCount 32-bit / 64-bit wraparound (>25d y >50d) + WTS RDP
# ========================================================================
def test_elapsed_tick_ms_wraparound_25_and_50_days():
    day_ms = 86_400 * 1000

    # > 25 días (rebasa 2^31 - 1 = 24.855 días donde un int32 con signo se vuelve negativo)
    uptime_26d = 26 * day_ms  # 2,246,400,000 > 0x7FFFFFFF
    evt_26d = uptime_26d - 420_000  # 7 min de inactividad
    assert elapsed_tick_ms(uptime_26d, evt_26d) == 420_000

    # Incluso si GetTickCount llegara como entero de 32 bits con signo negativo:
    signed_neg_now = ctypes.c_int32(uptime_26d).value
    assert signed_neg_now < 0
    assert elapsed_tick_ms(signed_neg_now, evt_26d) == 420_000

    # Cruce exacto del wraparound de 49.71 días (2^32 ms = 0xFFFFFFFF -> 0x00000000)
    before_wrap = 0xFFFF_0000
    after_wrap_32 = 0x0001_0000
    after_wrap_64 = 0x1_0001_0000  # GetTickCount64 en el día ~49.71
    assert elapsed_tick_ms(after_wrap_32, before_wrap) == 0x0002_0000
    assert elapsed_tick_ms(after_wrap_64, before_wrap) == 0x0002_0000

    # > 50 días y > 105 días de uptime continuo en Windows Server con GetTickCount64
    for days in (52, 105):
        now_64 = days * day_ms + 123_456
        dw_time_32 = (now_64 - 900_000) & 0xFFFFFFFF  # 15 min de inactividad
        ms = elapsed_tick_ms(now_64, dw_time_32)
        assert ms == 900_000
        assert ms >= 0


def test_windows_collector_idle_and_rdp_session_paused():
    state_holder = {"wts_state": WTS_ACTIVE, "desktop_handle": 101, "closed_handles": [], "dw_time": 0, "tick64": 0}
    raw_state = ctypes.c_int(WTS_ACTIVE)

    class MockU32:
        def GetLastInputInfo(self, ptr):
            lii = ctypes.cast(ptr, ctypes.POINTER(LASTINPUTINFO)).contents
            lii.dwTime = state_holder["dw_time"] & 0xFFFFFFFF
            return 1

        def OpenInputDesktop(self, flags, inherit, access):
            return state_holder["desktop_handle"]

        def CloseDesktop(self, h):
            state_holder["closed_handles"].append(h)
            return 1

        def GetForegroundWindow(self):
            return 0

    class MockK32:
        def GetTickCount64(self):
            return state_holder["tick64"]

    class MockWTS:
        def WTSQuerySessionInformationW(self, server, session, info_class, pp_buf, p_bytes):
            raw_state.value = state_holder["wts_state"]
            ptr_void = ctypes.cast(ctypes.pointer(raw_state), ctypes.c_void_p)
            ctypes.cast(pp_buf, ctypes.POINTER(ctypes.c_void_p)).contents.value = ptr_void.value
            return 1

        def WTSFreeMemory(self, ptr):
            pass

    wc = WindowsCollector(_user32=MockU32(), _kernel32=MockK32(), _wtsapi32=MockWTS())

    # Uptime de 55 días con 600s (10 min) sin actividad
    state_holder["tick64"] = 55 * 86_400 * 1000
    state_holder["dw_time"] = (state_holder["tick64"] - 600_000) & 0xFFFFFFFF
    assert wc.idle_seconds() == pytest.approx(600.0)

    # Sesión RDP activa y desbloqueada -> False (y cierra el handle de OpenInputDesktop)
    assert wc.session_paused() is False
    assert state_holder["closed_handles"] == [101]

    # Sesión RDP desconectada (WTSDisconnected = 4) -> True
    state_holder["wts_state"] = 4
    assert wc.session_paused() is True

    # Sesión RDP conectada pero pantalla bloqueada (OpenInputDesktop devuelve 0) -> True
    state_holder["wts_state"] = WTS_ACTIVE
    state_holder["desktop_handle"] = 0
    assert wc.session_paused() is True


# ========================================================================
# 2. Bug #3: BrowserBridge deshabilitado por defecto + prioridad UIA
# ========================================================================
def test_browser_bridge_disabled_by_default_and_uia_priority(tmp_path, monkeypatch):
    cfg_example_path = os.path.join(os.path.dirname(A.__file__), "config.example.json")
    with open(cfg_example_path, encoding="utf-8") as f:
        cfg_example = json.load(f)
    assert cfg_example["enable_browser_bridge"] is False
    assert cfg_example["sync_mode"] == "auto"

    monkeypatch.setenv("TT_AGENT_HOME", str(tmp_path / "home_default"))
    ag = A.Agent({"token": "demo-ana", "disable_popup": True})
    assert ag.bridge is None

    # Si se habilita explícitamente, el puerto se desplaza por ID de sesión RDP
    assert session_bridge_port(47600, session_id=0) == 47600
    assert session_bridge_port(47600, session_id=7) == 47607
    monkeypatch.setenv("TT_SESSION_ID", "12")
    ag_bridge = A.Agent({"token": "demo-ana", "disable_popup": True, "enable_browser_bridge": True})
    assert ag_bridge.bridge is not None
    assert ag_bridge.bridge.port == 47612

    # WindowsCollector._browser_url consulta primero UIA (aislado por HWND) antes del bridge
    class FakeBridge:
        def url_for_title(self, _title: str) -> str:
            return "https://leaked-other-session.example/portal"

    class FakeBar:
        def Exists(self, *_a):
            return True

        def GetValuePattern(self):
            return type("VP", (), {"Value": "portal.sat.gob.mx/declaraciones"})()

    class FakeUIA:
        def ControlFromHandle(self, _hwnd):
            return type("Win", (), {"EditControl": lambda self, searchDepth=12: FakeBar()})()

    import agent.collectors.windows as win_mod

    monkeypatch.setattr(win_mod, "uia", FakeUIA())
    wc = WindowsCollector(browser_bridge=FakeBridge(), _user32=None, _kernel32=None, _wtsapi32=None)
    assert wc._browser_url(12345, "Portal SAT - Chrome") == "https://portal.sat.gob.mx/declaraciones"


# ========================================================================
# 3. Bug #1: Flag --idle-popup sin fork-bomb en PyInstaller
# ========================================================================
def test_idle_popup_cli_flag_no_fork_bomb(tmp_path, monkeypatch, capsys):
    # Verifica construcción de comando cuando está congelado (PyInstaller) vs Python normal
    real_python = sys.executable  # se guarda antes de simular el .exe para el subproceso real del final
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\TimeTracker\TimeTracker.exe")
    cmd_frozen = A.build_popup_cmd(15, r"C:\Users\ana\clients.json")
    assert cmd_frozen == [
        r"C:\Program Files\TimeTracker\TimeTracker.exe",
        "--idle-popup",
        "--minutes",
        "15",
        "--clients",
        r"C:\Users\ana\clients.json",
    ]
    assert "-m" not in cmd_frozen

    monkeypatch.delattr(sys, "frozen", raising=False)
    cmd_dev = A.build_popup_cmd(15, "/tmp/clients.json")
    assert cmd_dev[1:4] == ["-m", "agent.agent", "--idle-popup"]

    # Invocar main(["--idle-popup", ...]) NO debe instanciar ni arrancar el demonio Agent
    daemon_started = False

    def _forbid_run(self):
        nonlocal daemon_started
        daemon_started = True
        raise AssertionError("El demonio NO debe iniciarse en modo --idle-popup")

    monkeypatch.setattr(A.Agent, "run", _forbid_run)
    monkeypatch.setattr(A, "run_popup", lambda minutes, clients_path="": {"action": "keep", "minutes": minutes})

    rc = A.main(["--idle-popup", "--minutes", "9", "--clients", str(tmp_path / "c.json")])
    assert rc == 0
    assert daemon_started is False
    out = json.loads(capsys.readouterr().out.strip())
    assert out == {"action": "keep", "minutes": 9}

    # Subproceso real con --idle-popup --help termina con código 0 inmediatamente
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(A.__file__)))
    proc = subprocess.run(
        [real_python, "-m", "agent.agent", "--idle-popup", "--help"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert proc.returncode == 0
    assert "--idle-popup" in proc.stdout


# ========================================================================
# 4. Bug #4: Rutas por usuario + SingleInstanceLock
# ========================================================================
def test_per_user_paths_and_single_instance_lock(tmp_path, monkeypatch):
    monkeypatch.delenv("TT_AGENT_HOME", raising=False)
    monkeypatch.setenv("USERNAME", "ana.lopez")
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\ana.lopez\AppData\Local")
    win_dir = paths.user_data_dir(platform="win32")
    assert "TimeTracker" in win_dir and win_dir.endswith("ana.lopez")

    linux_dir = paths.user_data_dir(platform="linux")
    assert linux_dir.endswith(os.path.join(".local", "share", "timetracker", "ana.lopez"))

    override_dir = str(tmp_path / "custom_agent_home")
    monkeypatch.setenv("TT_AGENT_HOME", override_dir)
    assert paths.user_data_dir(platform="win32") == override_dir

    # SingleInstanceLock bloquea segunda instancia concurrente
    lock_file = str(tmp_path / "session" / "agent.lock")
    lock1 = SingleInstanceLock(lock_file, username="ana.lopez")
    lock2 = SingleInstanceLock(lock_file, username="ana.lopez")

    assert lock1.acquire() is True
    assert lock2.acquire() is False
    with pytest.raises(AlreadyRunningError):
        with SingleInstanceLock(lock_file, username="ana.lopez"):
            pass

    # `main()` detecta el candado ocupado y sale limpiamente con código 1 sin duplicar el agente
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(json.dumps({"home_dir": str(tmp_path / "session"), "token": "demo-ana"}), encoding="utf-8")
    assert A.main(["--config", str(cfg_path)]) == 1

    lock1.release()
    assert lock2.acquire() is True
    lock2.release()


# ========================================================================
# 5. Bug #5: Microcorte RDP <2m, recuperable 2m-4h, corte >4h / nocturno + Corte de Día
# ========================================================================
def test_rdp_microcut_recoverable_and_overnight_cutoff_with_day_cut(tmp_path, monkeypatch):
    db_file = str(tmp_path / "central.db")
    agent_home = str(tmp_path / "agent_home")
    monkeypatch.setenv("TT_AGENT_HOME", agent_home)
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)

    clock = ControllableClock("2026-11-24T09:00:00-06:00")
    monkeypatch.setattr(A, "now", clock)

    ui_launches: list[bool] = []
    ag = A.Agent(
        {
            "sync_mode": "direct",
            "database_url": db_file,
            "token": "demo-ana",
            "disable_popup": True,
            "idle_threshold_minutes": 5,
        }
    )
    ag.collector = RDPFakeCollector()
    monkeypatch.setattr(ag, "open_ui", lambda day_cut=False: ui_launches.append(day_cut))

    coi = WindowInfo("COI.exe", "Aspel-COI 10.0 - Empresa 04 - BS ECOLOGICO SA DE CV")

    # 1) Trabaja 6 min y sufre un microcorte RDP de 45s (< 2 min) -> se ignora silenciosamente
    ag.collector.info = coi
    ag.tick()
    clock.adv(360)
    ag.collector.paused = True
    ag.tick()  # pausa por desconexión RDP
    clock.adv(45)
    ag.collector.paused = False
    ag.tick()  # reconexión tras 45s
    assert ag.queue.peek("idle") == []

    # 2) Desconexión RDP de 3 min (180s, entre 2m y 4h) -> sí genera idle recuperable
    clock.adv(60)
    ag.collector.paused = True
    ag.tick()
    clock.adv(180)
    ag.collector.paused = False
    ag.tick()
    idles_after_3m = ag.queue.peek("idle")
    assert len(idles_after_3m) == 1
    assert (
        datetime.fromisoformat(idles_after_3m[0]["end"]) - datetime.fromisoformat(idles_after_3m[0]["start"])
    ).total_seconds() == 180

    # 3) Pausa larga el mismo día (> 4h = 5 horas) -> se descarta como fin de turno sin crear idle de 5h
    clock.adv(60)
    ag.collector.paused = True
    ag.tick()
    clock.adv(5 * 3600)
    ag.collector.paused = False
    ag.tick()
    # El corte sincroniza la cola: el idle de 3 min ya no está en cola sino en la BD.
    # Lo importante: entre cola y BD existe solo 1 idle (el de 3 min), nunca uno de 5 horas.
    queued = ag.queue.peek("idle")
    conn_chk = core_db.connect(db_file)
    try:
        stored = conn_chk.execute("SELECT seconds FROM idle_periods").fetchall()
    finally:
        conn_chk.close()
    assert len(queued) + len(stored) == 1
    assert all(r["seconds"] == 180 for r in stored)

    # 4) Olvida cerrar sesión durante la noche (18:00 -> 08:30 del día siguiente, 14.5 horas):
    #    NO crea idle de 14.5h, sincroniza eventos del 2026-11-24 y detecta Corte de Día pendiente
    ag.cfg["disable_popup"] = False
    clock.set("2026-11-24T18:00:00-06:00")
    ag.tick()
    clock.adv(120)
    ag.collector.idle = 300  # entra en inactividad a las 18:02
    ag.tick()

    clock.set("2026-11-25T08:30:00-06:00")
    ag.collector.idle = 52_200  # 14.5 horas acumuladas
    ag.tick()  # sigue inactivo
    ag.collector.idle = 0.0
    ag.tick()  # regresa el 2026-11-25 por la mañana

    # Ningún idle nocturno gigante fue encolado ni guardado en BD
    conn = core_db.connect(db_file)
    try:
        db_idles = conn.execute("SELECT * FROM idle_periods").fetchall()
        assert all(r["seconds"] <= 4 * 3600 for r in db_idles)
        assert ag.pending_cut_days == ["2026-11-24"]
        assert ui_launches == [True]
    finally:
        conn.close()
        ag.sync_client.close()


# ========================================================================
# 6. Cola cifrada offline + recuperación automática hacia BD vía SyncClient
# ========================================================================
def test_offline_encrypted_queue_buffers_and_flushes_on_db_recovery(tmp_path, monkeypatch):
    db_file = str(tmp_path / "supabase_sim.db")
    agent_home = str(tmp_path / "offline_agent")
    monkeypatch.setenv("TT_AGENT_HOME", agent_home)

    clock = ControllableClock("2026-11-24T10:00:00-06:00")
    monkeypatch.setattr(A, "now", clock)

    db_online = {"up": False}

    def flaky_connect(dsn: str | None):
        if not db_online["up"]:
            raise ConnectionError("Supabase / red temporalmente fuera de línea")
        return core_db.connect(dsn or db_file)

    cfg = {
        "sync_mode": "auto",
        "database_url": db_file,
        "token": "demo-ana",
        "disable_popup": True,
        "idle_threshold_minutes": 5,
    }
    assert resolve_sync_mode(cfg) == "direct"

    ag = A.Agent(cfg)
    ag.sync_client = SyncClient(cfg, connect_fn=flaky_connect)
    ag.collector = RDPFakeCollector()

    excel = WindowInfo(
        "EXCEL.EXE",
        "Papeles_Trabajo.xlsx - Excel",
        r"Z:\Despacho\Clientes\PLANETA_VERDE\Papeles_Trabajo.xlsx",
    )
    ag.collector.info = excel
    for _ in range(150):  # 5 min de trabajo
        ag.tick()
        clock.adv(2)

    # 10 min de inactividad + retorno con decisión desde popup simulado
    for step in range(300):
        ag.collector.idle = step * 2 + 2
        ag.tick()
        clock.adv(2)
    ag.collector.idle = 0.0
    ag.tick()
    ag._close(A.now())

    queued_before = ag.queue.count()
    assert queued_before >= 2

    # Verifica que la cola local está cifrada en disco (Fernet)
    raw_rows = sqlite3.connect(os.path.join(agent_home, "queue.db")).execute("SELECT payload FROM queue").fetchall()
    assert len(raw_rows) == queued_before
    assert all(b"PLANETA_VERDE" not in r[0] and b"Papeles_Trabajo" not in r[0] for r in raw_rows)

    # Mientras la BD falla, sync_once lanza error y NO borra un solo registro de queue.db
    with pytest.raises(ConnectionError):
        ag.sync_once()
    assert ag.queue.count() == queued_before

    # Al restablecer conexión, sync_once vacía la cola y consolida bloques en la BD
    db_online["up"] = True
    ag.sync_once()
    assert ag.queue.count() == 0

    conn = core_db.connect(db_file)
    try:
        blocks = core_service.serialize_blocks(conn, 1, "2026-11-24")
        pv = [b for b in blocks if b["client_name"] == "Planeta Verde"]
        assert len(pv) == 1
        assert 290 <= pv[0]["total_seconds"] <= 310
        idles = core_service.pending_idles(conn, 1, "2026-11-24")
        assert len(idles) == 1
    finally:
        conn.close()
        ag.sync_client.close()


# ========================================================================
# 7. Bug #6: UIController (3 roles + Corte de Día + Etapa 2) y System Tray
# ========================================================================
def test_ui_controller_roles_stage2_and_day_cut_plus_tray(tmp_path):
    db_file = str(tmp_path / "ui_test.db")
    conn = core_db.connect(db_file)
    core_db.init_db(conn)

    # Eventos el día anterior con un archivo sin clasificar + hueco muerto de 20 min
    with core_db.tx(conn):
        core_service.ingest_events(
            conn,
            1,
            [
                {
                    "id": "ev-1",
                    "start": "2026-11-24T09:00:00-06:00",
                    "end": "2026-11-24T09:30:00-06:00",
                    "process_name": "EXCEL.EXE",
                    "window_title": "Balanza_Especial_2026.xlsx - Excel",
                    "file_path": r"C:\Temp\SinCarpeta\Balanza_Especial_2026.xlsx",
                    "url": "",
                },
                {
                    "id": "ev-2",
                    "start": "2026-11-24T09:50:00-06:00",
                    "end": "2026-11-24T10:20:00-06:00",
                    "process_name": "NOI.exe",
                    "window_title": "Aspel-NOI 11.0 - Empresa 04 - BS ECOLOGICO SA DE CV",
                    "file_path": "",
                    "url": "",
                },
            ],
        )
    conn.close()

    # 1) Contador (demo-ana): sólo ve Tab 1 y arranca automáticamente en el día pendiente más antiguo
    ctrl_ana = ui_app.UIController({"database_url": db_file, "token": "demo-ana"}, today="2026-11-25")
    try:
        assert ctrl_ana.visible_tabs() == ["mi_track", "sitios"]
        assert ctrl_ana.selected_day == "2026-11-24"
        day_state = ctrl_ana.get_my_day("2026-11-24")
        assert day_state["can_close"] is False
        assert len(day_state["dead_times"]) == 1
        assert len(day_state["unclassified"]) == 1

        # Resolver tiempo muerto + reasignar bloque sin clasificar (entrena Etapa 2 learned_rules)
        ctrl_ana.resolve_dead_time(day_state["dead_times"][0]["id"], "discard")
        unk_block = day_state["unclassified"][0]
        bs_client = next(c for c in ctrl_ana.list_clients() if c["name"] == "BS Ecológico")
        ctrl_ana.reassign_block(unk_block["id"], bs_client["id"], "Contabilidad e Impuestos")

        # Ahora el Corte de Día se cierra limpiamente
        res_close = ctrl_ana.close_day_cut("2026-11-24", notes="Jornada conciliada")
        assert res_close["closed"] is True
        assert ctrl_ana.get_pending_cut_days() == []
    finally:
        ctrl_ana.close()

    # 2) Coordinador (demo-carlos): ve Tab 1 y Tab 2, sólo lectura sobre Ana y bloqueado en vivo hoy
    ctrl_coord = ui_app.UIController({"database_url": db_file, "token": "demo-carlos"}, today="2026-11-25")
    try:
        assert ctrl_coord.visible_tabs() == ["mi_track", "sitios", "auditoria"]
        inspected = ctrl_coord.inspect_member_day(1, "2026-11-24")
        assert inspected["can_view"] is True
        assert inspected["can_edit"] is False
        with pytest.raises(core_service.OpError):
            ctrl_coord.inspect_member_day(1, "2026-11-25")  # día activo no cerrado oculto
    finally:
        ctrl_coord.close()

    # 3) Admin (demo-admin): ve las 3 pestañas, puede auditar/editar días cerrados y ver rentabilidad
    ctrl_admin = ui_app.UIController({"database_url": db_file, "token": "demo-admin"}, today="2026-11-25")
    try:
        assert ctrl_admin.visible_tabs() == ["mi_track", "sitios", "auditoria", "catalogo"]
        inspected_admin = ctrl_admin.inspect_member_day(1, "2026-11-24")
        assert inspected_admin["can_edit"] is True
        rep = ctrl_admin.profitability_report("2026-11-01", "2026-11-30")
        assert len(rep) >= 1
    finally:
        ctrl_admin.close()

    # 4) Icono de reloj y TrayController seguro en entornos sin servidor gráfico
    try:
        img = tray.create_clock_icon(64)
        assert img.size == (64, 64)
    except ImportError:
        pass
    tc = tray.TrayController(lambda: None, lambda: None, lambda: None, get_queue_count=lambda: 3)
    assert "3" in tc._sync_label()
    tc.stop()
    assert callable(idle_popup.run_popup)
