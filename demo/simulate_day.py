"""Simula la jornada de un contador enviando eventos por la misma API que usa el agente.

    python demo/simulate_day.py                       # hoy, contra http://localhost:8000
    python demo/simulate_day.py --day 2026-12-01 --server http://localhost:8000

Incluye: Caso A (interrupción de otro cliente), Caso B (mismo cliente, otro proceso),
los 4 niveles de detección, WhatsApp/Outlook heredados, YouTube personal, un Excel
sin cliente, inactividad de 14 min y la hora de comida. También deja confirmado el
día anterior para que el reporte tenga datos.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta

import requests

Z = r"Z:\Despacho\Clientes"
TZ = "-06:00"

# (minutos, proceso, título, ruta, url)   |   ("IDLE", minutos)
ANA = [
    (3, "OUTLOOK.EXE", "Bandeja de entrada - ana@despacho.mx - Outlook", "", ""),
    (4, "WhatsApp.exe", "WhatsApp", "", ""),
    (22, "EXCEL.EXE", "Prenomina_BS_Sem47.xlsx - Excel", r"C:\Users\ana\Downloads\Prenomina_BS_Sem47.xlsx", ""),
    (8, "EXCEL.EXE", "Incidencias.xlsx - Excel", Z + r"\BS_ECOLOGICO\2026\11_Noviembre\Incidencias.xlsx", ""),
    # Caso A: llama Planeta Verde y hay que emitirle una factura
    (20, "chrome.exe", "Emitir CFDI 4.0 - Planeta Verde - Google Chrome", "",
     "https://facturacion.midespacho.mx/cfdi/emitir?receptor=PVD180901QW3"),
    (25, "NOI.exe", "Aspel-NOI 11.0 - Empresa 04 - BS ECOLOGICO SA DE CV", "", ""),
    (6, "Acrobat.exe", "Recibos_Nomina_Sem47.pdf - Adobe Acrobat", Z + r"\BS_ECOLOGICO\2026\11_Noviembre\Recibos_Nomina_Sem47.pdf", ""),
    (3, "WhatsApp.exe", "WhatsApp", "", ""),
    # Caso B: mismo cliente, ahora la declaración mensual
    (30, "chrome.exe", "Declaraciones y pagos - BEC150312AB1 - Google Chrome", "",
     "https://ptscdecprov.clouda.sat.gob.mx/"),
    (20, "EXCEL.EXE", "Papel_Trabajo_Impuestos_BS_Ecologico_Nov2026.xlsx - Excel",
     Z + r"\BS_ECOLOGICO\2026\11_Noviembre\Papel_Trabajo_Impuestos_BS_Ecologico_Nov2026.xlsx", ""),
    ("IDLE", 14),  # revisó estados de cuenta impresos
    (6, "chrome.exe", "Resumen de la jornada - YouTube - Google Chrome", "", "https://www.youtube.com/watch?v=abc"),
    (2, "explorer.exe", Z + r"\RENACIDO\2026", Z + r"\RENACIDO\2026", ""),
    (35, "COI.exe", "Aspel-COI 10.0 - Empresa 11 - RENACIDO CONSTRUCCIONES S DE RL DE CV", "", ""),
    (12, "EXCEL.EXE", "Conciliacion bancaria nov.xlsx - Excel", r"C:\Users\ana\Documents\Conciliacion bancaria nov.xlsx", ""),
    (2, "OUTLOOK.EXE", "RE: Pólizas de octubre - Outlook", "", ""),
    (15, "chrome.exe", "IDSE - Movimientos afiliatorios - FNO990707KL2 - Google Chrome", "",
     "https://idse.imss.gob.mx/imss/Movimientos.idse"),
    ("IDLE", 60),  # comida
    (25, "SAE.exe", "Aspel-SAE 9.0 - Empresa 07 - PLANETA VERDE DISTRIBUCIONES", "", ""),
    (4, "chrome.exe", "Complemento de pago Planeta - Gmail - Google Chrome", "", "https://mail.google.com/mail/u/0/#inbox"),
    (12, "WhatsApp.exe", "WhatsApp", "", ""),
]

CARLOS = [
    (40, "NOI.exe", "Aspel-NOI 11.0 - Empresa 02 - FERRETERA DEL NORTE SA DE CV", "", ""),
    (15, "EXCEL.EXE", "Finiquito_FerreNorte.xlsx - Excel", r"C:\Users\carlos\Desktop\Finiquito_FerreNorte.xlsx", ""),
    (20, "COI.exe", "Aspel-COI 10.0 - Empresa 07 - PLANETA VERDE DISTRIBUCIONES", "", ""),
]

AYER = [
    (50, "NOI.exe", "Aspel-NOI 11.0 - Empresa 07 - PLANETA VERDE DISTRIBUCIONES", "", ""),
    (40, "COI.exe", "Aspel-COI 10.0 - Empresa 04 - BS ECOLOGICO SA DE CV", "", ""),
    (35, "chrome.exe", "DIOT - RCO200115TT8 - Google Chrome", "", "https://www.sat.gob.mx/declaracion/diot"),
    (25, "SAE.exe", "Aspel-SAE 9.0 - Empresa 02 - FERRETERA DEL NORTE SA DE CV", "", ""),
]


def build(day: str, tag: str, plan: list, start: str = "08:55"):
    t = datetime.fromisoformat(f"{day}T{start}:00{TZ}")
    events, idles = [], []
    for n, item in enumerate(plan):
        if item[0] == "IDLE":
            end = t + timedelta(minutes=item[1])
            idles.append({"id": f"{tag}-{day}-idle{n}", "start": t.isoformat(), "end": end.isoformat()})
            t = end
            continue
        mins, proc, title, path, url = item
        # el agente corta eventos largos cada 5 min; aquí se imita
        remaining = mins * 60
        k = 0
        while remaining > 0:
            chunk = min(300, remaining)
            end = t + timedelta(seconds=chunk)
            events.append({"id": f"{tag}-{day}-{n}-{k}", "start": t.isoformat(), "end": end.isoformat(),
                           "process_name": proc, "window_title": title, "file_path": path, "url": url})
            t, remaining, k = end, remaining - chunk, k + 1
    return events, idles


def push(server: str, token: str, events: list, idles: list) -> None:
    h = {"Authorization": f"Bearer {token}"}
    r = requests.post(f"{server}/api/agent/events", json={"events": events}, headers=h, timeout=30)
    r.raise_for_status()
    for i in idles:
        requests.post(f"{server}/api/agent/idle", json=i, headers=h, timeout=30).raise_for_status()
    print(f"  {token}: {r.json()['inserted']} eventos nuevos, {len(idles)} periodos de inactividad")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://localhost:8000")
    ap.add_argument("--day", default=date.today().isoformat())
    a = ap.parse_args()
    s = a.server.rstrip("/")
    ayer = (date.fromisoformat(a.day) - timedelta(days=1)).isoformat()
    print(f"Simulando {ayer} (confirmado) y {a.day} (por revisar)…")
    push(s, "demo-ana", *build(ayer, "ana", AYER, "09:00"))
    requests.post(f"{s}/api/day/{ayer}/confirm", headers={"Authorization": "Bearer demo-ana"}, timeout=30)
    push(s, "demo-ana", *build(a.day, "ana", ANA))
    push(s, "demo-carlos", *build(a.day, "carlos", CARLOS, "09:30"))
    print(f"Listo. Abre {s}/ y revisa el Resumen de Actividades del Día.")


if __name__ == "__main__":
    main()
