"""Ventana emergente discreta de regreso de inactividad (sección 5.1).

Se puede invocar directamente con `run_popup(minutes, clients_path)` o como CLI:
    TimeTracker.exe --idle-popup --minutes 12 --clients clientes.json
    python -m agent.agent --idle-popup --minutes 12 --clients clientes.json

Devuelve / imprime en stdout un JSON con la decisión:
  {"action": "discard"} | {"action": "keep"} |
  {"action": "reassign", "client_id": 3, "process": "Llamadas y Reuniones", "notes": "..."}
Si el usuario la cierra sin elegir, devuelve `None` (no imprime nada) y el periodo
queda pendiente para resolverse en el panel o en el Corte de Día.
"""
from __future__ import annotations

import argparse
import json
import sys

PROCESSES = [
    "Llamadas y Reuniones",
    "Nóminas y Seguridad Social",
    "Contabilidad e Impuestos",
    "Facturación",
    "Envío / Gestión de Información",
    "Trámites presenciales",
    "Administración interna",
]


def _load_clients(clients_path: str) -> list[dict]:
    if not clients_path:
        return []
    try:
        with open(clients_path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def run_popup(minutes: int, clients_path: str = "") -> dict | None:
    """Muestra la ventana nativa de retorno de inactividad y devuelve la elección o `None`."""
    clients = _load_clients(clients_path)
    try:
        import tkinter as tk
        from tkinter import ttk
    except Exception:
        return None

    result: list[dict | None] = [None]
    try:
        root = tk.Tk()
    except Exception:
        return None

    root.title("Time Tracker · Tiempo Inactivo")
    root.attributes("-topmost", True)
    root.resizable(False, False)
    w, h = 420, 225
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry(f"{w}x{h}+{max(0, sw - w - 24)}+{max(0, sh - h - 80)}")

    frm = ttk.Frame(root, padding=16)
    frm.pack(fill="both", expand=True)
    ttk.Label(
        frm,
        text=f"Estuviste inactivo durante {minutes} minutos.",
        font=("Segoe UI", 11, "bold"),
    ).pack(anchor="w")
    ttk.Label(frm, text="¿Qué deseas hacer con este tiempo?").pack(anchor="w", pady=(2, 10))

    def done(obj: dict) -> None:
        result[0] = obj
        root.destroy()

    def reassign_view() -> None:
        for wdg in frm.winfo_children():
            wdg.destroy()
        ttk.Label(
            frm,
            text="Registrar como llamada o reunión",
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w")
        names = [c["name"] for c in clients]
        cvar = tk.StringVar(value=names[0] if names else "")
        pvar = tk.StringVar(value=PROCESSES[0])
        nvar = tk.StringVar()

        ttk.Label(frm, text="Cliente:").pack(anchor="w")
        ttk.Combobox(frm, values=names, textvariable=cvar, state="readonly").pack(fill="x", pady=2)
        ttk.Label(frm, text="Proceso:").pack(anchor="w")
        ttk.Combobox(frm, values=PROCESSES, textvariable=pvar, state="readonly").pack(fill="x", pady=2)
        ttk.Entry(frm, textvariable=nvar).pack(fill="x", pady=3)

        def ok() -> None:
            cid = next((c["id"] for c in clients if c["name"] == cvar.get()), None)
            done({
                "action": "reassign",
                "client_id": cid,
                "process": pvar.get() or PROCESSES[0],
                "notes": nvar.get().strip() or "Llamada / reunión",
            })

        ttk.Button(frm, text="Guardar", command=ok).pack(anchor="e", pady=4)

    btns = ttk.Frame(frm)
    btns.pack(fill="x")
    ttk.Button(btns, text="Descartar tiempo", command=lambda: done({"action": "discard"})).pack(fill="x", pady=2)
    ttk.Button(
        btns,
        text="Mantener en la actividad anterior",
        command=lambda: done({"action": "keep"}),
    ).pack(fill="x", pady=2)
    ttk.Button(btns, text="Reasignar a llamada o reunión…", command=reassign_view).pack(fill="x", pady=2)

    root.after(10 * 60 * 1000, root.destroy)  # se cierra sola; queda pendiente en el Corte de Día
    root.mainloop()
    return result[0]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Popup nativo de retorno de inactividad")
    ap.add_argument("--minutes", type=int, required=True)
    ap.add_argument("--clients", default="")
    a = ap.parse_args(argv)
    choice = run_popup(a.minutes, a.clients)
    if choice is not None:
        print(json.dumps(choice, ensure_ascii=False))
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
