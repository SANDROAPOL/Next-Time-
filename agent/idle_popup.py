"""Ventana emergente discreta de regreso de inactividad (sección 5.1).

Se ejecuta como subproceso:  python -m agent.idle_popup --minutes 12 --clients clientes.json
Imprime en stdout un JSON con la decisión:
  {"action": "discard"} | {"action": "keep"} |
  {"action": "reassign", "client_id": 3, "process": "Llamadas y Reuniones", "notes": "..."}
Si el usuario la cierra sin elegir, no imprime nada y el periodo queda pendiente
para volver a resolverlo desde el panel de bandeja.
"""
from __future__ import annotations

import argparse
import json
import sys

PROCESSES = ["Llamadas y Reuniones", "Nóminas y Seguridad Social", "Contabilidad e Impuestos",
             "Facturación", "Envío / Gestión de Información", "Trámites presenciales", "Administración interna"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=int, required=True)
    ap.add_argument("--clients", default="")
    a = ap.parse_args()
    clients = []
    if a.clients:
        try:
            clients = json.load(open(a.clients, encoding="utf-8"))
        except Exception:
            clients = []

    import tkinter as tk
    from tkinter import ttk

    root = tk.Tk()
    root.title("Time Tracker")
    root.attributes("-topmost", True)
    root.resizable(False, False)
    w, h = 400, 210
    root.geometry(f"{w}x{h}+{root.winfo_screenwidth() - w - 24}+{root.winfo_screenheight() - h - 80}")
    frm = ttk.Frame(root, padding=16)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text=f"Estuviste inactivo durante {a.minutes} minutos.",
              font=("Segoe UI", 11, "bold")).pack(anchor="w")
    ttk.Label(frm, text="¿Qué deseas hacer con este tiempo?").pack(anchor="w", pady=(2, 10))

    def done(obj):
        print(json.dumps(obj, ensure_ascii=False))
        sys.stdout.flush()
        root.destroy()

    def reassign_view():
        for wdg in frm.winfo_children():
            wdg.destroy()
        ttk.Label(frm, text="Registrar como llamada o reunión", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        names = [c["name"] for c in clients]
        cvar, pvar, nvar = tk.StringVar(), tk.StringVar(value=PROCESSES[0]), tk.StringVar()
        ttk.Combobox(frm, values=names, textvariable=cvar, state="readonly").pack(fill="x", pady=3)
        ttk.Combobox(frm, values=PROCESSES, textvariable=pvar, state="readonly").pack(fill="x", pady=3)
        ttk.Entry(frm, textvariable=nvar).pack(fill="x", pady=3)

        def ok():
            cid = next((c["id"] for c in clients if c["name"] == cvar.get()), None)
            done({"action": "reassign", "client_id": cid, "process": pvar.get(),
                  "notes": nvar.get() or "Llamada / reunión"})
        ttk.Button(frm, text="Guardar", command=ok).pack(anchor="e", pady=4)

    btns = ttk.Frame(frm)
    btns.pack(fill="x")
    ttk.Button(btns, text="Descartar tiempo", command=lambda: done({"action": "discard"})).pack(fill="x", pady=2)
    ttk.Button(btns, text="Mantener en la actividad anterior",
               command=lambda: done({"action": "keep"})).pack(fill="x", pady=2)
    ttk.Button(btns, text="Reasignar a llamada o reunión…", command=reassign_view).pack(fill="x", pady=2)
    root.after(10 * 60 * 1000, root.destroy)  # se cierra sola; queda pendiente en la bandeja
    root.mainloop()


if __name__ == "__main__":
    main()
