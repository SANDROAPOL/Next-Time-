from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from core import classifier as C
from core import consolidation as K
from core import service as S
from core.db import connect, get_day_closure, init_db, load_clients, load_learned_rules

BS, PLANETA, RENACIDO, FERRE = 1, 2, 3, 4
CONTADOR_ID, COORD_ID, ADMIN_ID = 1, 2, 3
YESTERDAY = "2026-11-23"
TODAY = "2026-11-24"


@pytest.fixture
def db():
    conn = connect(":memory:")
    init_db(conn)
    return conn


@pytest.fixture
def cat(db):
    return C.compile_catalog(load_clients(db))


class DayBuilder:
    def __init__(self, day: str, start: str = "09:00", tag: str = "ev"):
        self.day = day
        self.tag = tag
        self.t = datetime.fromisoformat(f"{day}T{start}:00-06:00")
        self.events: list[dict] = []
        self.n = 0

    def add(self, minutes: int, process_name: str, title: str = "", file_path: str = "", url: str = ""):
        end = self.t + timedelta(minutes=minutes)
        self.n += 1
        self.events.append(
            {
                "id": f"{self.tag}-{self.day}-{self.n}",
                "start": self.t.isoformat(),
                "end": end.isoformat(),
                "process_name": process_name,
                "window_title": title,
                "file_path": file_path,
                "url": url,
            }
        )
        self.t = end
        return self

    def gap(self, minutes: int):
        self.t += timedelta(minutes=minutes)
        return self


# ================================================================ Etapa 2: firmas y reglas aprendidas
def test_signature_extraction_filters_generic_windows_and_urls():
    # Ruta específica -> file_path estable sin importar mayúsculas o diagonales
    s1 = C.signature_for_event("EXCEL.EXE", "Auxiliar.xlsx - Excel", r"C:\Users\Ana\Downloads\Auxiliar_Oct.xlsx", "")
    s2 = C.signature_for_event("EXCEL.EXE", "Otro título", "c:/users/ana/downloads/auxiliar_oct.xlsx", "")
    assert s1 is not None and s2 is not None
    assert s1[0] == s2[0] and s1[1] == "file_path"

    # URL específica (Google Sheets / ERP) -> firma tipo url
    su = C.signature_for_event(
        "chrome.exe",
        "Hoja cálculo - Google Chrome",
        "",
        "https://docs.google.com/spreadsheets/d/1AbCdEf999/edit",
    )
    assert su is not None and su[1] == "url"

    # Ventanas y bandejas genéricas NUNCA generan firma (evita contaminar learned_rules)
    assert C.signature_for_event("WhatsApp.exe", "WhatsApp", "", "") is None
    assert C.signature_for_event("chrome.exe", "(4) WhatsApp - Google Chrome", "", "https://web.whatsapp.com/") is None
    assert C.signature_for_event("OUTLOOK.EXE", "Outlook", "", "") is None
    assert C.signature_for_event(
        "OUTLOOK.EXE", "Bandeja de entrada - ana@despacho.mx - Microsoft Outlook", "", ""
    ) is None
    assert C.signature_for_event(
        "chrome.exe", "Inbox - Google Chrome", "", "https://mail.google.com/mail/u/0/#inbox"
    ) is None
    assert C.signature_for_event("chrome.exe", "Google Chrome", "", "https://www.google.com/") is None
    assert C.signature_for_event("notepad.exe", "Sin título - Bloc de notas", "", "") is None
    assert C.signature_for_event("explorer.exe", "Inicio", "", "") is None

    # En cambio, un chat o ventana con nombre específico del contacto/documento SÍ genera firma
    sc = C.signature_for_event("WhatsApp.exe", "Tesoreria Constructora Sur - WhatsApp", "", "")
    assert sc is not None and sc[1] == "window_title"


def test_stage2_reassign_learns_specific_file_and_reclassifies_pending_without_whatsapp_pollution(db):
    specific_file = r"C:\Users\ana\Downloads\Cedula_Especial_Arrendamiento_2026.xlsx"

    # Día 1: archivo específico sin pistas de cliente + WhatsApp genérico aislado
    d1 = (
        DayBuilder("2026-11-20", tag="d1")
        .add(25, "EXCEL.EXE", "Cedula_Especial_Arrendamiento_2026.xlsx - Excel", specific_file)
        .gap(30)
        .add(15, "WhatsApp.exe", "WhatsApp")
    )
    S.ingest_events(db, CONTADOR_ID, d1.events)

    # Día 2: el mismo archivo vuelve a abrirse y está pendiente sin tocar
    d2 = DayBuilder("2026-11-21", tag="d2").add(
        20, "EXCEL.EXE", "Cedula_Especial_Arrendamiento_2026.xlsx - Excel", specific_file
    )
    S.ingest_events(db, CONTADOR_ID, d2.events)

    b_d1 = S.serialize_blocks(db, CONTADOR_ID, "2026-11-20")
    excel_b1 = next(b for b in b_d1 if "Excel" in b["tools"])
    wa_b1 = next(b for b in b_d1 if "WhatsApp" in b["tools"])
    assert excel_b1["client_id"] is None
    assert wa_b1["client_id"] is None

    # 1) Al reasignar el archivo específico -> aprende regla y reclasifica al instante el pendiente del Día 2
    S.reassign(db, CONTADOR_ID, excel_b1["id"], RENACIDO, C.IMPUESTOS)
    rules = load_learned_rules(db)
    assert len(rules) == 1

    b_d2 = S.serialize_blocks(db, CONTADOR_ID, "2026-11-21")
    assert len(b_d2) == 1
    assert b_d2[0]["client_id"] == RENACIDO
    assert b_d2[0]["process"] == C.IMPUESTOS
    assert b_d2[0]["detection"] == "Regla aprendida (historial)"

    # 2) Al reasignar un WhatsApp genérico -> NO crea regla aprendida global
    S.reassign(db, CONTADOR_ID, wa_b1["id"], PLANETA, C.ENVIO)
    assert len(load_learned_rules(db)) == 1

    # 3) Eventos futuros: el archivo específico entra ya clasificado (nivel 5), pero WhatsApp genérico sigue libre
    d3 = (
        DayBuilder("2026-11-22", tag="d3")
        .add(18, "EXCEL.EXE", "Cedula_Especial_Arrendamiento_2026.xlsx - Excel", specific_file)
        .gap(30)
        .add(15, "WhatsApp.exe", "WhatsApp")
    )
    S.ingest_events(db, CONTADOR_ID, d3.events)
    b_d3 = S.serialize_blocks(db, CONTADOR_ID, "2026-11-22")
    by_tool = {b["tools"][0]: b for b in b_d3}
    assert by_tool["Excel"]["client_id"] == RENACIDO
    assert by_tool["Excel"]["detection"] == "Regla aprendida (historial)"
    assert by_tool["WhatsApp"]["client_id"] is None


def test_stage2_priority_order_between_levels(cat):
    sig = C.signature_for_event("EXCEL.EXE", "Reporte_Planeta.xlsx - Excel", r"C:\tmp\Reporte_Planeta.xlsx", "")
    assert sig is not None
    learned = {
        sig[0]: {
            "signature_hash": sig[0],
            "client_id": RENACIDO,
            "process": C.IMPUESTOS,
            "confidence_hits": 2,
        }
    }
    # Nivel 2.5 (level=5) gana sobre Nivel 3 (palabra clave "Planeta" en nombre de archivo)
    r_learned = C.classify(
        "EXCEL.EXE", "Reporte_Planeta.xlsx - Excel", r"C:\tmp\Reporte_Planeta.xlsx", "", cat, learned_rules=learned
    )
    assert (r_learned.client_id, r_learned.level, r_learned.process) == (RENACIDO, 5, C.IMPUESTOS)

    # Pero Nivel 1 (ruta raíz del cliente BS) gana sobre cualquier regla aprendida
    bs_path = r"Z:\Despacho\Clientes\BS_ECOLOGICO\Reporte_Planeta.xlsx"
    bs_sig = C.signature_for_event("EXCEL.EXE", "Reporte_Planeta.xlsx - Excel", bs_path, "")
    assert bs_sig is not None
    learned[bs_sig[0]] = {
        "signature_hash": bs_sig[0],
        "client_id": RENACIDO,
        "process": C.IMPUESTOS,
        "confidence_hits": 5,
    }
    r_l1 = C.classify("EXCEL.EXE", "Reporte_Planeta.xlsx - Excel", bs_path, "", cat, learned_rules=learned)
    assert (r_l1.client_id, r_l1.level) == (BS, 1)


# ================================================================ Tiempos Muertos y Corte de Día
def test_dead_time_detection_and_day_cut_workflow(db):
    tl = (
        DayBuilder(YESTERDAY, start="09:00", tag="cut")
        .add(30, "NOI.exe", "Empresa 04 - BS ECOLOGICO SA DE CV")
        .gap(4)  # < 10 min: no es tiempo muerto
        .add(20, "COI.exe", "Empresa 07 - PLANETA VERDE")
        .gap(25)  # 25 min sin idle del agente -> debe detectarse como source='gap'
        .add(15, "chrome.exe", "Portal Noticias", "", "https://noticias.ejemplo.mx/nota1")  # sin clasificar
        .gap(20)  # este hueco SÍ tendrá un idle reportado por el agente -> no duplicar
        .add(15, "NOI.exe", "Empresa 04 - BS ECOLOGICO SA DE CV")
    )
    S.ingest_events(db, CONTADOR_ID, tl.events)
    # Registrar el idle del agente para el segundo hueco (10:34 -> 10:54)
    agent_idle_start = datetime.fromisoformat(f"{YESTERDAY}T10:34:00-06:00")
    agent_idle_end = agent_idle_start + timedelta(minutes=20)
    S.ingest_idle(
        db,
        CONTADOR_ID,
        {"id": "agent-idle-1", "start": agent_idle_start.isoformat(), "end": agent_idle_end.isoformat()},
    )

    # Idempotencia de detect_dead_times
    d_first = K.detect_dead_times(db, CONTADOR_ID, YESTERDAY)
    d_second = K.detect_dead_times(db, CONTADOR_ID, YESTERDAY)
    assert len(d_first) == 2 and len(d_second) == 2
    sources = {d["source"] for d in d_second}
    assert sources == {"gap", "agent"}

    # pending_cut_days detecta YESTERDAY como pendiente de corte antes de TODAY
    assert S.pending_cut_days(db, CONTADOR_ID, today=TODAY) == [YESTERDAY]

    # El estado del corte bloquea el cierre por 2 tiempos muertos y 1 bloque sin clasificar
    st = S.day_cut_status(db, CONTADOR_ID, YESTERDAY)
    assert st["can_close"] is False
    assert len(st["dead_times"]) == 2
    assert len(st["unclassified"]) == 1
    assert len(st["blocking_reasons"]) == 2

    with pytest.raises(S.OpError) as exc:
        S.close_day_cut(db, CONTADOR_ID, CONTADOR_ID, YESTERDAY, today=TODAY)
    assert exc.value.status == 400

    # Resolver los dos tiempos muertos (uno mantenido en actividad previa, otro reasignado a llamada)
    gap_idle = next(i for i in st["dead_times"] if i["source"] == "gap")
    ag_idle = next(i for i in st["dead_times"] if i["source"] == "agent")
    S.resolve_idle(db, CONTADOR_ID, gap_idle["id"], "keep")
    S.resolve_idle(db, CONTADOR_ID, ag_idle["id"], "reassign", client_id=RENACIDO, process=C.LLAMADAS)

    # Aún falta el bloque sin clasificar -> todavía no deja cerrar
    with pytest.raises(S.OpError):
        S.close_day_cut(db, CONTADOR_ID, CONTADOR_ID, YESTERDAY, today=TODAY)

    # Descartar el bloque personal sin clasificar
    S.discard(db, CONTADOR_ID, [st["unclassified"][0]["id"]])

    st_ready = S.day_cut_status(db, CONTADOR_ID, YESTERDAY)
    assert st_ready["can_close"] is True
    assert st_ready["blocking_reasons"] == []

    # Cerrar Corte de Día
    closed_res = S.close_day_cut(db, CONTADOR_ID, CONTADOR_ID, YESTERDAY, notes="Jornada conciliada", today=TODAY)
    assert closed_res["closed"] is True
    # 45m BS + (20m Planeta + 25m keep) + 20m llamada Renacido = 110 min = 6600 s
    assert closed_res["total_seconds"] == 110 * 60
    assert get_day_closure(db, CONTADOR_ID, YESTERDAY) is not None
    assert S.pending_cut_days(db, CONTADOR_ID, today=TODAY) == []

    # Una vez cerrado el corte, el contador ya NO puede alterar ese día
    any_block_id = S.serialize_blocks(db, CONTADOR_ID, YESTERDAY)[0]["id"]
    with pytest.raises(S.OpError) as edit_exc:
        S.set_total(db, CONTADOR_ID, any_block_id, 1200, "intento post-cierre", today=TODAY)
    assert edit_exc.value.status == 403


# ================================================================ Matriz de 3 roles y privacidad NO en tiempo real
def test_three_roles_and_strict_non_realtime_privacy_matrix(db):
    # Actividad de Ana (contador, id=1) en YESTERDAY (pasado sin cerrar) y TODAY (activo en curso)
    S.ingest_events(
        db,
        CONTADOR_ID,
        DayBuilder(YESTERDAY, tag="y").add(30, "NOI.exe", "Empresa 04 - BS ECOLOGICO SA DE CV").events,
    )
    S.ingest_events(
        db,
        CONTADOR_ID,
        DayBuilder(TODAY, tag="t").add(40, "COI.exe", "Empresa 07 - PLANETA VERDE").events,
    )
    # Actividad de Carlos (coordinador, id=2) en TODAY
    S.ingest_events(
        db,
        COORD_ID,
        DayBuilder(TODAY, tag="c").add(25, "NOI.exe", "Empresa 02 - FERRETERA DEL NORTE SA DE CV").events,
    )

    # ---- 1. CONTADOR (id=1): ve y edita su propio día, 403 sobre cualquier otro usuario y panel de equipo
    own_today = S.get_day_for_viewer(db, CONTADOR_ID, CONTADOR_ID, TODAY, today=TODAY)
    assert own_today["can_view"] is True and own_today["can_edit"] is True

    for d in (YESTERDAY, TODAY):
        with pytest.raises(S.OpError) as e_cnt:
            S.get_day_for_viewer(db, CONTADOR_ID, COORD_ID, d, today=TODAY)
        assert e_cnt.value.status == 403

    with pytest.raises(S.OpError) as e_team:
        S.list_team_day_status(db, CONTADOR_ID, TODAY, today=TODAY)
    assert e_team.value.status == 403

    # ---- 2. PRIVACIDAD EN VIVO (TODAY sin cerrar): NI coordinador NI admin pueden espiar a Ana en tiempo real
    for supervisor_id in (COORD_ID, ADMIN_ID):
        with pytest.raises(S.OpError) as e_live:
            S.get_day_for_viewer(db, supervisor_id, CONTADOR_ID, TODAY, today=TODAY)
        assert e_live.value.status == 403

        team_today = {u["user_id"]: u for u in S.list_team_day_status(db, supervisor_id, TODAY, today=TODAY)}
        assert team_today[CONTADOR_ID]["can_inspect"] is False
        assert team_today[CONTADOR_ID]["total_seconds"] is None  # horas en vivo ocultas

    # Admin tampoco puede editar en vivo el día no cerrado de Ana
    ana_today_block = S.serialize_blocks(db, CONTADOR_ID, TODAY)[0]["id"]
    with pytest.raises(S.OpError) as e_admin_live:
        S.admin_reassign_or_adjust(db, ADMIN_ID, CONTADOR_ID, ana_today_block, total_seconds=3000, today=TODAY)
    assert e_admin_live.value.status == 403

    # ---- 3. DÍA PASADO (YESTERDAY < TODAY): coordinador solo lee; admin lee y edita
    coord_yest = S.get_day_for_viewer(db, COORD_ID, CONTADOR_ID, YESTERDAY, today=TODAY)
    assert coord_yest["can_view"] is True and coord_yest["can_edit"] is False

    ana_yest_block = coord_yest["blocks"][0]["id"]
    with pytest.raises(S.OpError) as e_coord_write:
        S.set_total(db, CONTADOR_ID, ana_yest_block, 2400, "intento coord", actor_user=COORD_ID, today=TODAY)
    assert e_coord_write.value.status == 403

    admin_yest = S.get_day_for_viewer(db, ADMIN_ID, CONTADOR_ID, YESTERDAY, today=TODAY)
    assert admin_yest["can_view"] is True and admin_yest["can_edit"] is True

    # ---- 4. UNA VEZ QUE ANA CIERRA SU CORTE DE HOY: coordinador puede leer (403 editar); admin puede leer Y editar
    S.close_day_cut(db, CONTADOR_ID, CONTADOR_ID, TODAY, notes="Fin de turno", today=TODAY)

    coord_after_close = S.get_day_for_viewer(db, COORD_ID, CONTADOR_ID, TODAY, today=TODAY)
    assert coord_after_close["can_view"] is True and coord_after_close["can_edit"] is False
    assert coord_after_close["totals"]["confirmed"] == 40 * 60

    with pytest.raises(S.OpError) as e_coord_after:
        S.admin_reassign_or_adjust(
            db, COORD_ID, CONTADOR_ID, ana_today_block, total_seconds=3000, notes="no permitido", today=TODAY
        )
    assert e_coord_after.value.status == 403

    admin_after_close = S.get_day_for_viewer(db, ADMIN_ID, CONTADOR_ID, TODAY, today=TODAY)
    assert admin_after_close["can_view"] is True and admin_after_close["can_edit"] is True

    # Admin corrige tiempo y cliente del bloque ya cerrado y el total del cierre se actualiza
    res_adj = S.admin_reassign_or_adjust(
        db,
        ADMIN_ID,
        CONTADOR_ID,
        ana_today_block,
        client_id=BS,
        process=C.IMPUESTOS,
        total_seconds=50 * 60,
        notes="Ajuste de auditoría",
        today=TODAY,
    )
    assert res_adj["block"]["client_id"] == BS
    assert res_adj["block"]["total_seconds"] == 50 * 60
    closure = get_day_closure(db, CONTADOR_ID, TODAY)
    assert closure is not None and closure["total_seconds"] == 50 * 60

    team_after = {u["user_id"]: u for u in S.list_team_day_status(db, COORD_ID, TODAY, today=TODAY)}
    assert team_after[CONTADOR_ID]["can_inspect"] is True
    assert team_after[CONTADOR_ID]["total_seconds"] == 50 * 60


def test_fastapi_endpoints_roles_and_day_cut(tmp_path, monkeypatch):
    monkeypatch.setenv("TT_DB", str(tmp_path / "api_roles.db"))
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
    from fastapi.testclient import TestClient
    from server import main

    client = TestClient(main.app)
    today_iso = datetime.now().date().isoformat()

    h_ana = {"Authorization": "Bearer demo-ana"}
    h_carlos = {"Authorization": "Bearer demo-carlos"}
    h_admin = {"Authorization": "Bearer demo-admin"}

    ev = DayBuilder(today_iso, tag="http").add(30, "NOI.exe", "Empresa 04 - BS ECOLOGICO SA DE CV").events
    assert client.post("/api/agent/events", json={"events": ev}, headers=h_ana).status_code == 200

    # Ni coordinador ni admin pueden ver el día activo en curso de Ana por HTTP
    assert client.get(f"/api/team/users/1/day?day={today_iso}", headers=h_carlos).status_code == 403
    assert client.get(f"/api/team/users/1/day?day={today_iso}", headers=h_admin).status_code == 403

    # Ana cierra su propio corte del día
    r_close = client.post(f"/api/day/{today_iso}/close", json={"notes": "Cierre HTTP"}, headers=h_ana)
    assert r_close.status_code == 200 and r_close.json()["closed"] is True

    # Ahora ambos pueden consultarlo; solo admin puede parchar el bloque
    r_view = client.get(f"/api/team/users/1/day?day={today_iso}", headers=h_carlos)
    assert r_view.status_code == 200 and r_view.json()["can_edit"] is False
    bid = r_view.json()["blocks"][0]["id"]

    assert client.patch(f"/api/blocks/{bid}", json={"total_seconds": 2400}, headers=h_carlos).status_code == 403
    assert client.patch(f"/api/blocks/{bid}", json={"total_seconds": 2400}, headers=h_admin).status_code == 200
