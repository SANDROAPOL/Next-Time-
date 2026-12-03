from datetime import datetime, timedelta

import pytest

from server import classifier as C
from server import service as S
from server.db import connect, init_db, load_clients

BS, PLANETA, RENACIDO, FERRE = 1, 2, 3, 4
DAY = "2026-11-24"


@pytest.fixture
def db():
    conn = connect(":memory:")
    init_db(conn)
    return conn


@pytest.fixture
def cat(db):
    return C.compile_catalog(load_clients(db))


class Timeline:
    """Genera eventos consecutivos como los mandaría el agente."""

    def __init__(self, start="09:00"):
        self.t = datetime.fromisoformat(f"{DAY}T{start}:00-06:00")
        self.events, self.n = [], 0

    def add(self, minutes, process_name, title="", file_path="", url=""):
        end = self.t + timedelta(minutes=minutes)
        self.n += 1
        self.events.append(dict(id=f"e{self.n}", start=self.t.isoformat(), end=end.isoformat(),
                                process_name=process_name, window_title=title, file_path=file_path, url=url))
        self.t = end
        return self

    def gap(self, minutes):
        self.t += timedelta(minutes=minutes)
        return self


def blocks(db, user=1):
    return {(b["client_id"], b["process"]): b for b in S.serialize_blocks(db, user, DAY)
            if b["status"] != "discarded"}


# ------------------------------------------------------------------ clasificador
def test_level1_path_wins_over_keywords(cat):
    r = C.classify("EXCEL.EXE", "Prenomina_Planeta.xlsx - Excel",
                   r"Z:\Despacho\Clientes\BS_ECOLOGICO\2026\11_Noviembre\Prenomina_Planeta.xlsx", "", cat)
    assert (r.client_id, r.level, r.process, r.tool) == (BS, 1, C.NOMINAS, "Excel")


def test_level1_mac_path_case_insensitive(cat):
    r = C.classify("Microsoft Excel", "x", "/volumes/despacho/clientes/ferretera_norte/a.xlsx", "", cat)
    assert (r.client_id, r.level) == (FERRE, 1)


def test_level2_aspel_header(cat):
    r = C.classify("NOI.exe", "Aspel-NOI 11.0 - Empresa 04 - BS ECOLOGICO SA DE CV", "", "", cat)
    assert (r.client_id, r.level, r.process) == (BS, 2, C.NOMINAS)


def test_level2_aspel_number_only(cat):
    r = C.classify("COI.exe", "Aspel-COI 10.0 - Empresa 07", "", "", cat)
    assert (r.client_id, r.level, r.process) == (PLANETA, 2, C.IMPUESTOS)


def test_level2_sat_rfc(cat):
    r = C.classify("chrome.exe", "Declaraciones - RCO200115TT8 - Google Chrome", "",
                   "https://ptscdecprov.clouda.sat.gob.mx/", cat)
    assert (r.client_id, r.level, r.process) == (RENACIDO, 2, C.IMPUESTOS)


def test_level3_keyword_boundaries(cat):
    assert C.classify("EXCEL.EXE", "Prenomina_BS.xlsx - Excel", r"C:\Users\ana\Downloads\Prenomina_BS.xlsx",
                      "", cat).client_id == BS
    # "BS" dentro de otra palabra no cuenta
    assert C.classify("EXCEL.EXE", "Obsoletos.xlsx - Excel", r"C:\tmp\Obsoletos.xlsx", "", cat).client_id is None


def test_process_detection(cat):
    assert C.classify("chrome.exe", "IDSE", "", "https://idse.imss.gob.mx/imss/", cat).process == C.NOMINAS
    assert C.classify("chrome.exe", "Factura electrónica - SAT", "",
                      "https://portal.facturaelectronica.sat.gob.mx/Factura/GeneraFactura", cat).process == C.FACTURACION
    assert C.classify("chrome.exe", "DIOT", "", "https://www.sat.gob.mx/declaracion/diot", cat).process == C.IMPUESTOS
    assert C.classify("WhatsApp.exe", "WhatsApp", "", "", cat).process == C.ENVIO
    assert C.classify("chrome.exe", "Inbox", "", "https://mail.google.com/mail/u/0/", cat).tool == "Gmail"


# ------------------------------------------------------------------ englobe
def test_caso_a_interrupcion_otro_cliente(db):
    tl = (Timeline()
          .add(4, "WhatsApp.exe", "WhatsApp")  # descarga de prenómina (nivel 4)
          .add(26, "EXCEL.EXE", "Prenomina_BS.xlsx - Excel", r"Z:\Despacho\Clientes\BS_ECOLOGICO\Prenomina_BS.xlsx")
          .add(20, "chrome.exe", "Emitir CFDI - Planeta", "", "https://facturacion.midespacho.mx/emitir?cliente=planeta")
          .add(25, "NOI.exe", "Aspel-NOI 11.0 - Empresa 04 - BS ECOLOGICO SA DE CV")
          .add(10, "EXCEL.EXE", "Incidencias.xlsx - Excel", r"Z:\Despacho\Clientes\BS_ECOLOGICO\Incidencias.xlsx"))
    S.ingest_events(db, 1, tl.events)
    b = blocks(db)
    assert set(b) == {(BS, C.NOMINAS), (PLANETA, C.FACTURACION)}
    assert b[(BS, C.NOMINAS)]["total_seconds"] == 65 * 60          # 1 h 05 min
    assert b[(PLANETA, C.FACTURACION)]["total_seconds"] == 20 * 60
    assert set(b[(BS, C.NOMINAS)]["tools"]) == {"WhatsApp", "Excel", "NOI"}


def test_caso_b_mismo_cliente_otro_proceso(db):
    tl = (Timeline()
          .add(45, "NOI.exe", "Aspel-NOI 11.0 - Empresa 04 - BS ECOLOGICO SA DE CV")
          .add(30, "chrome.exe", "Declaración provisional - BEC150312AB1", "",
               "https://ptscdecprov.clouda.sat.gob.mx/")
          .add(20, "EXCEL.EXE", "Papel_Trabajo_Impuestos_BS_Ecologico_Nov2026.xlsx - Excel",
               r"Z:\Despacho\Clientes\BS_ECOLOGICO\2026\11_Noviembre\Papel_Trabajo_Impuestos_BS_Ecologico_Nov2026.xlsx"))
    S.ingest_events(db, 1, tl.events)
    b = blocks(db)
    assert b[(BS, C.NOMINAS)]["total_seconds"] == 45 * 60
    assert b[(BS, C.IMPUESTOS)]["total_seconds"] == 50 * 60


def test_level4_needs_neighbor_and_short_duration(db):
    tl = (Timeline()
          .add(30, "COI.exe", "Aspel-COI - Empresa 11 - RENACIDO CONSTRUCCIONES")
          .add(3, "OUTLOOK.EXE", "Bandeja de entrada - Outlook")      # hereda Renacido
          .gap(60)
          .add(15, "WhatsApp.exe", "WhatsApp"))                      # lejos y largo: sin clasificar
    S.ingest_events(db, 1, tl.events)
    b = blocks(db)
    assert b[(RENACIDO, C.IMPUESTOS)]["total_seconds"] == 33 * 60
    assert b[(None, C.ENVIO)]["total_seconds"] == 15 * 60


def test_late_events_reclassify_previous_comm(db):
    """El WhatsApp llega antes que el trabajo del cliente (otro lote de sincronización)."""
    tl = Timeline().add(4, "WhatsApp.exe", "WhatsApp").add(20, "NOI.exe", "Empresa 04 - BS ECOLOGICO SA DE CV")
    S.ingest_events(db, 1, tl.events[:1])
    assert (None, C.ENVIO) in blocks(db)
    S.ingest_events(db, 1, tl.events[1:])
    assert blocks(db)[(BS, C.NOMINAS)]["total_seconds"] == 24 * 60


def test_idempotent_sync(db):
    tl = Timeline().add(10, "NOI.exe", "Empresa 04 - BS ECOLOGICO SA DE CV")
    S.ingest_events(db, 1, tl.events)
    r = S.ingest_events(db, 1, tl.events)
    assert r["inserted"] == 0
    assert blocks(db)[(BS, C.NOMINAS)]["total_seconds"] == 600


# ------------------------------------------------------------------ bandeja
def test_edit_time_marks_adjusted_and_survives_new_events(db):
    tl = Timeline().add(40, "NOI.exe", "Empresa 04 - BS ECOLOGICO SA DE CV")
    S.ingest_events(db, 1, tl.events)
    bid = blocks(db)[(BS, C.NOMINAS)]["id"]
    S.set_total(db, 1, bid, 3600, "Llamada para validar incidencias", phone=True)
    tl.add(10, "NOI.exe", "Empresa 04 - BS ECOLOGICO SA DE CV")
    S.ingest_events(db, 1, tl.events[1:])
    b = blocks(db)[(BS, C.NOMINAS)]
    assert b["origin"] == "adjusted" and "Teléfono" in b["tools"]
    assert b["total_seconds"] == 70 * 60


def test_reassign_unclassified_merges_with_existing(db):
    tl = (Timeline().add(30, "NOI.exe", "Empresa 04 - BS ECOLOGICO SA DE CV")
          .add(10, "AcroRd32.exe", "recibos.pdf - Adobe Acrobat Reader", r"C:\Users\ana\Downloads\recibos.pdf"))
    S.ingest_events(db, 1, tl.events)
    unk = [b for b in blocks(db).values() if b["client_id"] is None][0]
    S.reassign(db, 1, unk["id"], BS, C.NOMINAS)
    b = blocks(db)
    assert len(b) == 1 and b[(BS, C.NOMINAS)]["total_seconds"] == 40 * 60


def test_merge_split_discard_confirm(db):
    tl = (Timeline().add(30, "NOI.exe", "Empresa 04 - BS ECOLOGICO SA DE CV")
          .add(20, "COI.exe", "Empresa 07 - PLANETA VERDE")
          .add(5, "chrome.exe", "YouTube", "", "https://www.youtube.com/watch?v=x"))
    S.ingest_events(db, 1, tl.events)
    b = blocks(db)
    new = S.split(db, 1, b[(BS, C.NOMINAS)]["id"], 600, RENACIDO, C.NOMINAS, "llamada")
    b = blocks(db)
    assert b[(BS, C.NOMINAS)]["total_seconds"] == 20 * 60 and b[(RENACIDO, C.NOMINAS)]["origin"] == "manual"
    yt = [x for x in b.values() if x["client_id"] is None][0]
    S.discard(db, 1, [yt["id"]])
    tid = S.merge(db, 1, [b[(PLANETA, C.IMPUESTOS)]["id"], new])
    res = S.confirm_day(db, 1, DAY)
    assert tid in res["confirmed"] and res["skipped_unclassified"] == []
    with pytest.raises(S.OpError):
        S.set_total(db, 1, tid, 100, None)


def test_confirm_skips_unclassified(db):
    S.ingest_events(db, 1, Timeline().add(5, "chrome.exe", "YouTube", "", "https://youtube.com").events)
    res = S.confirm_day(db, 1, DAY)
    assert res["confirmed"] == [] and len(res["skipped_unclassified"]) == 1


def test_idle_actions(db):
    tl = Timeline().add(30, "NOI.exe", "Empresa 04 - BS ECOLOGICO SA DE CV")
    S.ingest_events(db, 1, tl.events)
    end = tl.t
    mk = lambda i, a, m: S.ingest_idle(db, 1, dict(id=i, start=(end + timedelta(minutes=a)).isoformat(),
                                                    end=(end + timedelta(minutes=a + m)).isoformat()))["id"]
    keep, drop, call = mk("i1", 0, 12), mk("i2", 20, 45), mk("i3", 70, 15)
    S.resolve_idle(db, 1, keep, "keep")
    S.resolve_idle(db, 1, drop, "discard")
    S.resolve_idle(db, 1, call, "reassign", PLANETA, C.LLAMADAS)
    b = blocks(db)
    assert b[(BS, C.NOMINAS)]["total_seconds"] == 42 * 60 and b[(BS, C.NOMINAS)]["origin"] == "adjusted"
    assert b[(PLANETA, C.LLAMADAS)]["total_seconds"] == 15 * 60
    assert S.pending_idles(db, 1) == []


def test_level4_long_comm_split_in_chunks_is_not_inherited(db):
    tl = Timeline().add(20, "NOI.exe", "Empresa 04 - BS ECOLOGICO SA DE CV")
    for _ in range(3):  # 12 min de WhatsApp en tramos de 4 min (como los corta el agente)
        tl.add(4, "WhatsApp.exe", "WhatsApp")
    S.ingest_events(db, 1, tl.events)
    b = blocks(db)
    assert b[(BS, C.NOMINAS)]["total_seconds"] == 20 * 60
    assert b[(None, C.ENVIO)]["total_seconds"] == 12 * 60
