"""Aplicación nativa de escritorio (Tkinter/TTK) para Time Tracker y Corte de Día.

Funciona 100% compilada dentro de sesiones Windows RDP sin navegador web, conectándose
directamente a `core.db` + `core.service` (Supabase PostgreSQL o SQLite).

Pestañas creadas dinámicamente según el rol del usuario autenticado:
  * Tab 1 — Mi Track y Corte de Día (`contador`, `coordinador`, `admin`)
  * Tab 2 — Auditoría al Cierre del Día (`coordinador` sólo lectura; `admin` edición + rentabilidad)
  * Tab 3 — Catálogo y Configuración (`admin` exclusivamente)
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import date, datetime, timedelta
from typing import Any

from core import classifier as C
from core import service as S
from core.db import (
    connect,
    get_settings,
    get_user_by_id,
    get_user_by_token,
    init_db,
    insert_id,
    load_clients,
    load_users,
    tx,
)

ROLE_LABELS = {
    "contador": "CONTADOR",
    "coordinador": "COORDINADOR",
    "admin": "ADMINISTRADOR",
}
STATUS_LABELS = {
    "pending": "Pendiente",
    "confirmed": "✓ Confirmado",
    "discarded": "Descartado",
}


def fmt_hhmm(seconds: int | None) -> str:
    if seconds is None:
        return "Oculto (en curso)"
    mins = max(0, int(round(seconds / 60)))
    return f"{mins // 60:02d}:{mins % 60:02d}"


def fmt_clock(iso_ts: str | None) -> str:
    if not iso_ts:
        return ""
    if "T" in iso_ts and len(iso_ts) >= 16:
        return iso_ts[11:16]
    return iso_ts[:16]


def hm_to_seconds(hours: int, minutes: int) -> int:
    return max(0, (int(hours) * 60 + int(minutes)) * 60)


class UIController:
    """Controlador desacoplado de widgets para lógica de vistas, roles y Corte de Día."""

    def __init__(self, cfg: dict | None = None, conn: Any = None, today: str | None = None):
        self.cfg = cfg or {}
        self.today = today
        dsn = (
            str(self.cfg.get("database_url") or "").strip()
            or os.environ.get("SUPABASE_DB_URL", "").strip()
            or os.environ.get("TT_DB", "").strip()
            or None
        )
        self.conn = conn if conn is not None else connect(dsn)
        init_db(self.conn)

        token = str(self.cfg.get("token") or "").strip()
        fixed_user = get_user_by_token(self.conn, token) if token else None
        # Sin token fijo se pide correo y contraseña. El selector libre de usuarios solo existe
        # si se activa a propósito `autonomous_mode` (demo), porque permitía entrar como admin.
        self.can_switch_user = bool(self.cfg.get("autonomous_mode"))
        self.needs_login = fixed_user is None and not self.can_switch_user
        users = load_users(self.conn, only_active=True)
        if fixed_user is not None:
            self.user = fixed_user
        elif users:
            self.user = users[0]
        else:
            raise RuntimeError("No existen usuarios activos en la base de datos")

        pending = self.get_pending_cut_days()
        self.selected_day = pending[0] if pending else (self.today or date.today().isoformat())

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass

    def list_users(self) -> list[dict]:
        return load_users(self.conn, only_active=True)

    def login(self, email: str, password: str) -> dict:
        with tx(self.conn):
            res = S.login(self.conn, email, password)
        self.user = get_user_by_id(self.conn, res["user"]["id"])
        self.needs_login = False
        pending = self.get_pending_cut_days()
        self.selected_day = pending[0] if pending else (self.today or date.today().isoformat())
        return self.user

    # ------------------------------------------------------------ Reuniones
    def current_meeting(self) -> dict | None:
        return S.running_meeting(self.conn, self.user["id"])

    def start_meeting(self, client_id: int | None, notes: str = "", process: str = C.LLAMADAS) -> dict:
        with tx(self.conn):
            return S.start_meeting(self.conn, self.user["id"], client_id, process, notes)

    def stop_meeting(self, client_id: Any = S._UNSET, notes: str | None = None) -> dict:
        with tx(self.conn):
            return S.stop_meeting(self.conn, self.user["id"], client_id=client_id, notes=notes)

    # ------------------------------------------------------------ Páginas y apps
    def sites(self, date_from: str, date_to: str, user_id: int | None = None, everyone: bool = False) -> list[dict]:
        return S.sites(self.conn, self.user, date_from, date_to, user_id=user_id, everyone=everyone, today=self.today)

    def client_profitability(self, date_from: str, date_to: str) -> list[dict]:
        if self.user["role"] != "admin":
            raise S.OpError("Sólo administradores pueden consultar rentabilidad y costos", 403)
        return S.profitability(self.conn, date_from, date_to)

    def switch_user(self, user_id: int) -> dict:
        if not self.can_switch_user:
            raise S.OpError("El cambio de usuario está deshabilitado cuando hay token fijo", 403)
        u = get_user_by_id(self.conn, int(user_id))
        if not u:
            raise S.OpError("Usuario no encontrado", 404)
        self.user = u
        pending = self.get_pending_cut_days()
        self.selected_day = pending[0] if pending else (self.today or date.today().isoformat())
        return self.user

    def visible_tabs(self) -> list[str]:
        tabs = ["mi_track", "sitios"]
        if self.user["role"] in ("coordinador", "admin"):
            tabs.append("auditoria")
        if self.user["role"] == "admin":
            tabs.append("catalogo")
        return tabs

    def list_clients(self, only_active: bool = True) -> list[dict]:
        return load_clients(self.conn, only_active=only_active)

    def list_processes(self) -> list[str]:
        return list(C.PROCESSES)

    def get_pending_cut_days(self) -> list[str]:
        return S.pending_cut_days(self.conn, self.user["id"], today=self.today)

    # ------------------------------------------------------------ Tab 1: Mi Track y Corte
    def get_my_day(self, day: str | None = None) -> dict:
        d = day or self.selected_day
        self.selected_day = d
        with tx(self.conn):
            return S.get_day_for_viewer(self.conn, self.user, self.user["id"], d, today=self.today)

    def resolve_dead_time(
        self,
        idle_id: int,
        action: str,
        client_id: int | None = None,
        process: str | None = None,
        notes: str | None = None,
        target_user_id: int | None = None,
    ) -> dict:
        uid = target_user_id or self.user["id"]
        with tx(self.conn):
            return S.resolve_idle(
                self.conn,
                uid,
                int(idle_id),
                action,
                client_id=client_id,
                process=process,
                notes=notes,
                actor_user=self.user,
                today=self.today,
            )

    def reassign_block(
        self,
        block_id: int,
        client_id: int | None,
        process: str,
        target_user_id: int | None = None,
    ) -> int:
        uid = target_user_id or self.user["id"]
        with tx(self.conn):
            return S.reassign(
                self.conn,
                uid,
                int(block_id),
                client_id,
                process,
                actor_user=self.user,
                today=self.today,
            )

    def adjust_block_time(
        self,
        block_id: int,
        total_seconds: int,
        notes: str | None = None,
        phone: bool = False,
        target_user_id: int | None = None,
    ) -> None:
        uid = target_user_id or self.user["id"]
        with tx(self.conn):
            S.set_total(
                self.conn,
                uid,
                int(block_id),
                int(total_seconds),
                notes,
                phone=phone,
                actor_user=self.user,
                today=self.today,
            )

    def add_manual_activity(
        self,
        day: str,
        client_id: int | None,
        process: str,
        seconds: int,
        notes: str = "",
        phone: bool = False,
        target_user_id: int | None = None,
    ) -> int:
        uid = target_user_id or self.user["id"]
        with tx(self.conn):
            return S.add_manual(
                self.conn,
                uid,
                day,
                client_id,
                process,
                int(seconds),
                notes,
                tool="Teléfono" if phone else "Manual",
                actor_user=self.user,
                today=self.today,
            )

    def merge_blocks(self, block_ids: list[int], target_user_id: int | None = None) -> int:
        uid = target_user_id or self.user["id"]
        with tx(self.conn):
            return S.merge(self.conn, uid, [int(i) for i in block_ids], actor_user=self.user, today=self.today)

    def split_block(
        self,
        block_id: int,
        seconds: int,
        client_id: int | None,
        process: str,
        notes: str | None = None,
        target_user_id: int | None = None,
    ) -> int:
        uid = target_user_id or self.user["id"]
        with tx(self.conn):
            return S.split(
                self.conn,
                uid,
                int(block_id),
                int(seconds),
                client_id,
                process,
                notes,
                actor_user=self.user,
                today=self.today,
            )

    def discard_blocks(self, block_ids: list[int], target_user_id: int | None = None) -> None:
        uid = target_user_id or self.user["id"]
        with tx(self.conn):
            S.discard(self.conn, uid, [int(i) for i in block_ids], actor_user=self.user, today=self.today)

    def confirm_blocks(self, block_ids: list[int], target_user_id: int | None = None) -> dict:
        uid = target_user_id or self.user["id"]
        with tx(self.conn):
            return S.confirm(self.conn, uid, [int(i) for i in block_ids], actor_user=self.user, today=self.today)

    def close_day_cut(self, day: str, notes: str = "", target_user_id: int | None = None) -> dict:
        uid = target_user_id or self.user["id"]
        with tx(self.conn):
            return S.close_day_cut(self.conn, self.user, uid, day, notes=notes, today=self.today)

    # ------------------------------------------------------------ Tab 2: Auditoría al Cierre
    def team_day_status(self, day: str) -> list[dict]:
        return S.list_team_day_status(self.conn, self.user, day, today=self.today)

    def inspect_member_day(self, target_user_id: int, day: str) -> dict:
        with tx(self.conn):
            return S.get_day_for_viewer(self.conn, self.user, int(target_user_id), day, today=self.today)

    def profitability_report(self, date_from: str, date_to: str) -> list[dict]:
        if self.user["role"] != "admin":
            raise S.OpError("Sólo administradores pueden consultar rentabilidad y costos", 403)
        return S.report(self.conn, date_from, date_to)

    # ------------------------------------------------------------ Tab 3: Catálogo y Configuración
    def get_global_settings(self) -> dict[str, str]:
        return get_settings(self.conn)

    def save_global_settings(
        self,
        idle_threshold_minutes: int,
        context_window_minutes: int,
        dead_time_min_minutes: int,
    ) -> dict[str, str]:
        if self.user["role"] != "admin":
            raise S.OpError("Sólo administradores pueden modificar la configuración global", 403)
        updates = {
            "idle_threshold_minutes": str(max(1, int(idle_threshold_minutes))),
            "context_window_minutes": str(max(1, int(context_window_minutes))),
            "dead_time_min_minutes": str(max(1, int(dead_time_min_minutes))),
        }
        with tx(self.conn):
            for k, v in updates.items():
                self.conn.execute(
                    """INSERT INTO settings(key, value) VALUES (?, ?)
                       ON CONFLICT(key) DO UPDATE SET value = EXCLUDED.value""",
                    (k, v),
                )
        return get_settings(self.conn)

    def save_client(
        self,
        client_id: int | None,
        name: str,
        razon_social: str,
        rfc: str,
        aspel_empresas: list[str],
        paths: list[str],
        keywords: list[str],
        active: bool = True,
        hourly_rate: float | None = None,
    ) -> dict:
        if self.user["role"] != "admin":
            raise S.OpError("Sólo administradores pueden editar el catálogo de clientes", 403)
        clean_name = name.strip()
        if not clean_name:
            raise S.OpError("El nombre del cliente es obligatorio", 400)
        vals = (
            clean_name,
            razon_social.strip(),
            rfc.upper().strip(),
            json.dumps([x.strip() for x in aspel_empresas if x.strip()], ensure_ascii=False),
            json.dumps([x.strip() for x in paths if x.strip()], ensure_ascii=False),
            json.dumps([x.strip() for x in keywords if x.strip()], ensure_ascii=False),
            1 if active else 0,
        )
        with tx(self.conn):
            if client_id is None:
                cid = insert_id(
                    self.conn,
                    """INSERT INTO clients(name, razon_social, rfc, aspel_empresas, paths, keywords, active)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    vals,
                )
            else:
                self.conn.execute(
                    """UPDATE clients SET name = ?, razon_social = ?, rfc = ?, aspel_empresas = ?,
                       paths = ?, keywords = ?, active = ? WHERE id = ?""",
                    vals + (int(client_id),),
                )
                cid = int(client_id)
            if hourly_rate is not None:
                if hourly_rate < 0:
                    raise S.OpError("La tarifa no puede ser negativa", 400)
                self.conn.execute("UPDATE clients SET hourly_rate = ? WHERE id = ?", (float(hourly_rate), cid))
            reclassified = S.reclassify_pending(self.conn)
        return {"id": cid, "reclassified_events": reclassified}


def _login_window(root: Any, ctrl: UIController) -> bool:
    """Pide correo y contraseña. Devuelve True si inició sesión."""
    import tkinter as tk
    from tkinter import ttk

    root.withdraw()
    win = tk.Toplevel(root)
    win.title("Time Tracker · Iniciar sesión")
    win.geometry("360x250")
    win.resizable(False, False)
    frm = ttk.Frame(win, padding=20)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text="⏱ Time Tracker", font=("Segoe UI", 14, "bold")).pack(anchor="w")
    ttk.Label(frm, text="Correo").pack(anchor="w", pady=(12, 0))
    email_v = tk.StringVar()
    e1 = ttk.Entry(frm, textvariable=email_v)
    e1.pack(fill="x")
    ttk.Label(frm, text="Contraseña").pack(anchor="w", pady=(8, 0))
    pw_v = tk.StringVar()
    ttk.Entry(frm, textvariable=pw_v, show="•").pack(fill="x")
    err_v = tk.StringVar()
    ttk.Label(frm, textvariable=err_v, foreground="#b91c1c").pack(anchor="w", pady=(6, 0))
    ok = [False]

    def _go(_evt=None) -> None:
        try:
            ctrl.login(email_v.get(), pw_v.get())
        except Exception as exc:
            err_v.set(str(exc))
            pw_v.set("")
            return
        ok[0] = True
        win.destroy()

    ttk.Button(frm, text="Entrar", command=_go).pack(anchor="e", pady=(8, 0))
    win.bind("<Return>", _go)
    win.protocol("WM_DELETE_WINDOW", win.destroy)
    e1.focus_set()
    root.wait_window(win)
    if ok[0]:
        root.deiconify()
    return ok[0]


def run_ui(cfg: dict | None = None, focus_day_cut: bool = False) -> None:
    """Inicia la ventana nativa Tkinter del Time Tracker."""
    import tkinter as tk
    from tkinter import messagebox, ttk

    ctrl = UIController(cfg)
    root = tk.Tk()
    if ctrl.needs_login and not _login_window(root, ctrl):
        ctrl.close()
        root.destroy()
        return
    root.title("Time Tracker · Conciliación y Corte de Día")
    root.geometry("1140x760")
    root.minsize(920, 620)
    if focus_day_cut:
        root.attributes("-topmost", True)
        root.after(1500, lambda: root.attributes("-topmost", False))

    style = ttk.Style(root)
    try:
        if "vista" in style.theme_names():
            style.theme_use("vista")
        elif "clam" in style.theme_names():
            style.theme_use("clam")
    except Exception:
        pass
    style.configure("Header.TLabel", font=("Segoe UI", 13, "bold"))
    style.configure("Sub.TLabel", font=("Segoe UI", 9))
    style.configure("KPIVal.TLabel", font=("Segoe UI", 15, "bold"))
    style.configure("Primary.TButton", font=("Segoe UI", 10, "bold"))

    # ================================================================ Header + Banner
    header = ttk.Frame(root, padding=(16, 10))
    header.pack(fill="x")
    ttk.Label(header, text="⏱ Time Tracker", style="Header.TLabel").pack(side="left")

    user_badge_var = tk.StringVar()
    ttk.Label(header, textvariable=user_badge_var, font=("Segoe UI", 10, "bold")).pack(side="left", padx=16)

    meeting_btn_var = tk.StringVar(value="● Iniciar reunión")

    def _client_choices() -> tuple[list[str], list[int | None]]:
        cl = ctrl.list_clients()
        return ["(sin cliente)"] + [c["name"] for c in cl], [None] + [c["id"] for c in cl]

    def _meeting_dialog(title: str, button: str, initial_cid: int | None, on_ok) -> None:
        dlg = _modal(title, 400, 230)
        labels, ids = _client_choices()
        ttk.Label(dlg, text="Cliente:").pack(anchor="w", padx=14, pady=(12, 0))
        cv = tk.StringVar(value=labels[ids.index(initial_cid)] if initial_cid in ids else labels[0])
        ttk.Combobox(dlg, values=labels, textvariable=cv, state="readonly").pack(fill="x", padx=14)
        ttk.Label(dlg, text="Notas (opcional):").pack(anchor="w", padx=14, pady=(8, 0))
        nv = tk.StringVar()
        ttk.Entry(dlg, textvariable=nv).pack(fill="x", padx=14)

        def _ok() -> None:
            try:
                on_ok(ids[labels.index(cv.get())], nv.get().strip())
            except Exception as exc:
                messagebox.showerror(title, str(exc), parent=dlg)
                return
            dlg.destroy()

        ttk.Button(dlg, text=button, style="Primary.TButton", command=_ok).pack(anchor="e", padx=14, pady=12)

    def _toggle_meeting() -> None:
        m = ctrl.current_meeting()
        if not m:
            _meeting_dialog("Iniciar reunión o llamada", "Iniciar",
                            None, lambda cid, notes: ctrl.start_meeting(cid, notes))
        else:
            def _stop(cid, notes):
                res = ctrl.stop_meeting(cid, notes or None)
                refresh_my_day()
                # se muestra después de cerrar el diálogo para que no quede detrás del aviso
                root.after(50, lambda: messagebox.showinfo(
                    "Reunión registrada", f"Se agregó un bloque de {fmt_hhmm(res['seconds'])} a tu día.",
                    parent=root))
            _meeting_dialog("Terminar reunión", "Detener y guardar", m["client_id"], _stop)
        _tick_meeting()

    def _tick_meeting() -> None:
        try:
            m = ctrl.current_meeting()
        except Exception:
            m = None
        if m:
            start = datetime.fromisoformat(m["start_ts"])
            secs = int((datetime.now(start.tzinfo) - start).total_seconds())
            meeting_btn_var.set(f"■ Detener reunión  {secs // 3600:02d}:{secs % 3600 // 60:02d}:{secs % 60:02d}")
        else:
            meeting_btn_var.set("● Iniciar reunión")

    def _meeting_loop() -> None:
        _tick_meeting()
        root.after(1000, _meeting_loop)

    ttk.Button(header, textvariable=meeting_btn_var, command=_toggle_meeting).pack(side="left", padx=8)
    root.after(500, _meeting_loop)

    if ctrl.can_switch_user:
        users = ctrl.list_users()
        user_labels = [f"{u['name']} ({u['role']})" for u in users]
        user_var = tk.StringVar()
        ttk.Label(header, text="Usuario (modo autónomo):", style="Sub.TLabel").pack(side="right", padx=(0, 6))
        user_cb = ttk.Combobox(header, values=user_labels, textvariable=user_var, state="readonly", width=28)
        user_cb.pack(side="right", padx=(0, 8))

        def _on_switch_user(_evt=None) -> None:
            idx = user_cb.current()
            if 0 <= idx < len(users):
                ctrl.switch_user(users[idx]["id"])
                rebuild_all()

        user_cb.bind("<<ComboboxSelected>>", _on_switch_user)
    else:
        users = []
        user_cb = None

    banner_frame = tk.Frame(root, bg="#fff4e0", highlightbackground="#f1c58a", highlightthickness=1, padx=14, pady=8)
    banner_lbl = tk.Label(
        banner_frame,
        text="",
        bg="#fff4e0",
        fg="#92400e",
        font=("Segoe UI", 9, "bold"),
        anchor="w",
        justify="left",
    )
    banner_lbl.pack(side="left", fill="x", expand=True)

    def _jump_oldest_pending() -> None:
        p = ctrl.get_pending_cut_days()
        if p:
            day_var.set(p[0])
            notebook.select(0)
            refresh_my_day()

    tk.Button(
        banner_frame,
        text="Ir al corte pendiente",
        command=_jump_oldest_pending,
        bg="#f2d230",
        fg="#4a3f00",
        relief="flat",
        padx=10,
        pady=3,
        font=("Segoe UI", 9, "bold"),
    ).pack(side="right")

    notebook = ttk.Notebook(root)
    notebook.pack(fill="both", expand=True, padx=14, pady=(4, 14))

    day_var = tk.StringVar(value=ctrl.selected_day)
    my_day_data: dict[str, Any] = {}
    audit_day_var = tk.StringVar(value=(date.today() - timedelta(days=1)).isoformat())
    audit_target_uid: list[int | None] = [None]
    audit_day_data: dict[str, Any] = {}

    # ================================================================ Diálogos modales reutilizables
    def _modal(title: str, width: int = 440, height: int = 290) -> tk.Toplevel:
        dlg = tk.Toplevel(root)
        dlg.title(title)
        dlg.transient(root)
        dlg.grab_set()
        dlg.resizable(False, False)
        dlg.geometry(f"{width}x{height}+{root.winfo_rootx() + 180}+{root.winfo_rooty() + 120}")
        return dlg

    def open_reassign_dialog(block: dict, target_uid: int | None, on_done) -> None:
        clients = ctrl.list_clients(only_active=True)
        processes = ctrl.list_processes()
        dlg = _modal("Reasignar Cliente y Proceso", 440, 230)
        frm = ttk.Frame(dlg, padding=16)
        frm.pack(fill="both", expand=True)

        client_opts = ["⚠ Sin clasificar"] + [c["name"] for c in clients]
        cur_cname = block.get("client_name") or "⚠ Sin clasificar"
        cvar = tk.StringVar(value=cur_cname if cur_cname in client_opts else client_opts[0])
        pvar = tk.StringVar(value=block.get("process") or processes[0])

        ttk.Label(frm, text="Cliente (activa aprendizaje automático Etapa 2):").pack(anchor="w")
        ttk.Combobox(frm, values=client_opts, textvariable=cvar, state="readonly").pack(fill="x", pady=(2, 10))
        ttk.Label(frm, text="Proceso contable:").pack(anchor="w")
        ttk.Combobox(frm, values=processes, textvariable=pvar, state="readonly").pack(fill="x", pady=(2, 14))

        def _save() -> None:
            sel = cvar.get()
            cid = None if sel == "⚠ Sin clasificar" else next((c["id"] for c in clients if c["name"] == sel), None)
            try:
                ctrl.reassign_block(block["id"], cid, pvar.get(), target_user_id=target_uid)
                dlg.destroy()
                on_done()
            except Exception as exc:
                messagebox.showerror("No se pudo reasignar", str(exc), parent=dlg)

        btns = ttk.Frame(frm)
        btns.pack(fill="x")
        ttk.Button(btns, text="Guardar", style="Primary.TButton", command=_save).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Cancelar", command=dlg.destroy).pack(side="right")

    def open_adjust_time_dialog(block: dict, target_uid: int | None, on_done) -> None:
        dlg = _modal("Ajustar Tiempo / Llamada", 440, 275)
        frm = ttk.Frame(dlg, padding=16)
        frm.pack(fill="both", expand=True)

        total = int(block.get("total_seconds", 0))
        hvar = tk.IntVar(value=total // 3600)
        mvar = tk.IntVar(value=(total % 3600) // 60)
        nvar = tk.StringVar()
        phone_var = tk.BooleanVar(value="Teléfono" in (block.get("tools") or []))

        ttk.Label(
            frm,
            text=f"{block.get('client_name') or 'Sin clasificar'} · {block.get('process')}\n"
            f"Medido automático: {fmt_hhmm(block.get('auto_seconds', 0))}",
            style="Sub.TLabel",
        ).pack(anchor="w", pady=(0, 8))

        hm = ttk.Frame(frm)
        hm.pack(fill="x", pady=4)
        ttk.Label(hm, text="Horas:").pack(side="left")
        ttk.Spinbox(hm, from_=0, to=23, textvariable=hvar, width=6).pack(side="left", padx=(4, 12))
        ttk.Label(hm, text="Minutos:").pack(side="left")
        ttk.Spinbox(hm, from_=0, to=59, textvariable=mvar, width=6).pack(side="left", padx=4)

        ttk.Label(frm, text="Motivo / Notas:").pack(anchor="w", pady=(8, 2))
        ttk.Entry(frm, textvariable=nvar).pack(fill="x")
        ttk.Checkbutton(frm, text="Incluye llamada telefónica", variable=phone_var).pack(anchor="w", pady=8)

        def _save() -> None:
            try:
                secs = hm_to_seconds(hvar.get(), mvar.get())
                ctrl.adjust_block_time(
                    block["id"],
                    secs,
                    notes=nvar.get().strip() or None,
                    phone=bool(phone_var.get()),
                    target_user_id=target_uid,
                )
                dlg.destroy()
                on_done()
            except Exception as exc:
                messagebox.showerror("Error al ajustar tiempo", str(exc), parent=dlg)

        btns = ttk.Frame(frm)
        btns.pack(fill="x")
        ttk.Button(btns, text="Guardar", style="Primary.TButton", command=_save).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Cancelar", command=dlg.destroy).pack(side="right")

    def open_manual_dialog(day_str: str, target_uid: int | None, on_done) -> None:
        clients = ctrl.list_clients(only_active=True)
        processes = ctrl.list_processes()
        dlg = _modal("Agregar Actividad Manual", 460, 330)
        frm = ttk.Frame(dlg, padding=16)
        frm.pack(fill="both", expand=True)

        names = [c["name"] for c in clients]
        cvar = tk.StringVar(value=names[0] if names else "")
        pvar = tk.StringVar(value=C.LLAMADAS)
        hvar = tk.IntVar(value=0)
        mvar = tk.IntVar(value=30)
        nvar = tk.StringVar()
        phone_var = tk.BooleanVar(value=True)

        ttk.Label(frm, text="Cliente:").pack(anchor="w")
        ttk.Combobox(frm, values=names, textvariable=cvar, state="readonly").pack(fill="x", pady=(2, 8))
        ttk.Label(frm, text="Proceso:").pack(anchor="w")
        ttk.Combobox(frm, values=processes, textvariable=pvar, state="readonly").pack(fill="x", pady=(2, 8))

        hm = ttk.Frame(frm)
        hm.pack(fill="x", pady=4)
        ttk.Label(hm, text="Duración — Horas:").pack(side="left")
        ttk.Spinbox(hm, from_=0, to=23, textvariable=hvar, width=5).pack(side="left", padx=(4, 10))
        ttk.Label(hm, text="Min:").pack(side="left")
        ttk.Spinbox(hm, from_=0, to=59, textvariable=mvar, width=5).pack(side="left", padx=4)

        ttk.Label(frm, text="Descripción / Notas:").pack(anchor="w", pady=(8, 2))
        ttk.Entry(frm, textvariable=nvar).pack(fill="x")
        ttk.Checkbutton(frm, text="Llamada o reunión telefónica", variable=phone_var).pack(anchor="w", pady=8)

        def _save() -> None:
            cid = next((c["id"] for c in clients if c["name"] == cvar.get()), None)
            try:
                ctrl.add_manual_activity(
                    day_str,
                    cid,
                    pvar.get(),
                    hm_to_seconds(hvar.get(), mvar.get()),
                    notes=nvar.get().strip(),
                    phone=bool(phone_var.get()),
                    target_user_id=target_uid,
                )
                dlg.destroy()
                on_done()
            except Exception as exc:
                messagebox.showerror("Error al registrar actividad", str(exc), parent=dlg)

        btns = ttk.Frame(frm)
        btns.pack(fill="x")
        ttk.Button(btns, text="Agregar", style="Primary.TButton", command=_save).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Cancelar", command=dlg.destroy).pack(side="right")

    def open_split_dialog(block: dict, target_uid: int | None, on_done) -> None:
        clients = ctrl.list_clients(only_active=True)
        processes = ctrl.list_processes()
        dlg = _modal("Dividir Bloque", 460, 310)
        frm = ttk.Frame(dlg, padding=16)
        frm.pack(fill="both", expand=True)

        names = [c["name"] for c in clients]
        cvar = tk.StringVar(value=names[0] if names else "")
        pvar = tk.StringVar(value=block.get("process") or processes[0])
        hvar = tk.IntVar(value=0)
        mvar = tk.IntVar(value=max(1, min(30, int(block.get("total_seconds", 120)) // 120)))
        nvar = tk.StringVar()

        ttk.Label(
            frm,
            text=f"Tiempo actual del bloque: {fmt_hhmm(block.get('total_seconds', 0))}",
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w", pady=(0, 8))

        hm = ttk.Frame(frm)
        hm.pack(fill="x", pady=4)
        ttk.Label(hm, text="Separar — Horas:").pack(side="left")
        ttk.Spinbox(hm, from_=0, to=23, textvariable=hvar, width=5).pack(side="left", padx=(4, 10))
        ttk.Label(hm, text="Min:").pack(side="left")
        ttk.Spinbox(hm, from_=0, to=59, textvariable=mvar, width=5).pack(side="left", padx=4)

        ttk.Label(frm, text="Cliente destino:").pack(anchor="w", pady=(8, 2))
        ttk.Combobox(frm, values=names, textvariable=cvar, state="readonly").pack(fill="x")
        ttk.Label(frm, text="Proceso destino:").pack(anchor="w", pady=(8, 2))
        ttk.Combobox(frm, values=processes, textvariable=pvar, state="readonly").pack(fill="x")
        ttk.Label(frm, text="Notas:").pack(anchor="w", pady=(8, 2))
        ttk.Entry(frm, textvariable=nvar).pack(fill="x")

        def _save() -> None:
            cid = next((c["id"] for c in clients if c["name"] == cvar.get()), None)
            try:
                ctrl.split_block(
                    block["id"],
                    hm_to_seconds(hvar.get(), mvar.get()),
                    cid,
                    pvar.get(),
                    notes=nvar.get().strip() or None,
                    target_user_id=target_uid,
                )
                dlg.destroy()
                on_done()
            except Exception as exc:
                messagebox.showerror("No se pudo dividir el bloque", str(exc), parent=dlg)

        btns = ttk.Frame(frm)
        btns.pack(fill="x", pady=(10, 0))
        ttk.Button(btns, text="Dividir", style="Primary.TButton", command=_save).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Cancelar", command=dlg.destroy).pack(side="right")

    def open_idle_reassign_dialog(idle_row: dict, target_uid: int | None, on_done) -> None:
        clients = ctrl.list_clients(only_active=True)
        processes = ctrl.list_processes()
        dlg = _modal("Reasignar Tiempo Muerto a Llamada / Reunión", 450, 270)
        frm = ttk.Frame(dlg, padding=16)
        frm.pack(fill="both", expand=True)

        mins = max(1, round(int(idle_row.get("seconds", 0)) / 60))
        names = [c["name"] for c in clients]
        cvar = tk.StringVar(value=names[0] if names else "")
        pvar = tk.StringVar(value=C.LLAMADAS)
        nvar = tk.StringVar()

        ttk.Label(
            frm,
            text=f"Hueco de {mins} min ({fmt_clock(idle_row.get('start_ts'))}–{fmt_clock(idle_row.get('end_ts'))})",
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w", pady=(0, 8))
        ttk.Label(frm, text="Cliente:").pack(anchor="w")
        ttk.Combobox(frm, values=names, textvariable=cvar, state="readonly").pack(fill="x", pady=(2, 8))
        ttk.Label(frm, text="Proceso:").pack(anchor="w")
        ttk.Combobox(frm, values=processes, textvariable=pvar, state="readonly").pack(fill="x", pady=(2, 8))
        ttk.Label(frm, text="Notas:").pack(anchor="w")
        ttk.Entry(frm, textvariable=nvar).pack(fill="x", pady=(2, 10))

        def _save() -> None:
            cid = next((c["id"] for c in clients if c["name"] == cvar.get()), None)
            try:
                ctrl.resolve_dead_time(
                    idle_row["id"],
                    "reassign",
                    client_id=cid,
                    process=pvar.get(),
                    notes=nvar.get().strip() or "Llamada / reunión",
                    target_user_id=target_uid,
                )
                dlg.destroy()
                on_done()
            except Exception as exc:
                messagebox.showerror("Error al resolver hueco", str(exc), parent=dlg)

        btns = ttk.Frame(frm)
        btns.pack(fill="x")
        ttk.Button(btns, text="Guardar", style="Primary.TButton", command=_save).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Cancelar", command=dlg.destroy).pack(side="right")

    # ================================================================ Constructores de Pestañas
    tab1_refs: dict[str, Any] = {}
    tab2_refs: dict[str, Any] = {}
    tab3_refs: dict[str, Any] = {}

    def build_tab1(parent: ttk.Frame) -> None:
        top = ttk.Frame(parent, padding=(10, 10, 10, 6))
        top.pack(fill="x")

        def _step_day(delta: int) -> None:
            try:
                d = date.fromisoformat(day_var.get().strip()) + timedelta(days=delta)
                day_var.set(d.isoformat())
                refresh_my_day()
            except ValueError:
                pass

        ttk.Button(top, text="◀", width=3, command=lambda: _step_day(-1)).pack(side="left")
        day_entry = ttk.Entry(top, textvariable=day_var, width=12)
        day_entry.pack(side="left", padx=4)
        ttk.Button(top, text="Ir", width=4, command=lambda: refresh_my_day()).pack(side="left", padx=2)
        ttk.Button(top, text="▶", width=3, command=lambda: _step_day(1)).pack(side="left", padx=2)
        ttk.Button(
            top,
            text="Hoy",
            command=lambda: (day_var.set(date.today().isoformat()), refresh_my_day()),
        ).pack(side="left", padx=6)
        ttk.Button(top, text="↻ Actualizar", command=lambda: refresh_my_day()).pack(side="left")

        cut_status_var = tk.StringVar()
        ttk.Label(top, textvariable=cut_status_var, font=("Segoe UI", 10, "bold")).pack(side="left", padx=14)

        close_cut_btn = tk.Button(
            top,
            text="✓ Cerrar Corte de Día",
            bg="#15803d",
            fg="#ffffff",
            activebackground="#166534",
            activeforeground="#ffffff",
            relief="flat",
            padx=14,
            pady=5,
            font=("Segoe UI", 10, "bold"),
            command=lambda: on_close_my_cut(),
        )
        close_cut_btn.pack(side="right")

        # KPIs
        kpi_row = ttk.Frame(parent, padding=(10, 4))
        kpi_row.pack(fill="x")
        kpi_vars = [tk.StringVar(value="00:00") for _ in range(4)]
        for title, var in zip(
            ("Tiempo Registrado", "Confirmado", "Pendiente de Revisar", "⚠ Sin Clasificar"),
            kpi_vars,
        ):
            card = ttk.LabelFrame(kpi_row, text=title, padding=(12, 6))
            card.pack(side="left", fill="x", expand=True, padx=4)
            ttk.Label(card, textvariable=var, style="KPIVal.TLabel").pack(anchor="w")

        # Tiempos muertos / Huecos pendientes
        dead_box = ttk.LabelFrame(parent, text="Tiempos Muertos / Huecos Pendientes de Justificar", padding=8)
        dead_box.pack(fill="x", padx=10, pady=4)
        dead_inner = ttk.Frame(dead_box)
        dead_inner.pack(fill="x")

        # Barra de acciones de bloques
        bar = ttk.Frame(parent, padding=(10, 4))
        bar.pack(fill="x")
        btn_manual = ttk.Button(
            bar,
            text="+ Actividad Manual",
            style="Primary.TButton",
            command=lambda: open_manual_dialog(day_var.get().strip(), None, refresh_my_day),
        )
        btn_manual.pack(side="left", padx=(0, 6))
        btn_reassign = ttk.Button(bar, text="Reasignar Cliente/Proceso", command=lambda: act_tab1("reassign"))
        btn_reassign.pack(side="left", padx=2)
        btn_adjust = ttk.Button(bar, text="Ajustar Tiempo / Llamada", command=lambda: act_tab1("adjust"))
        btn_adjust.pack(side="left", padx=2)
        btn_merge = ttk.Button(bar, text="Fusionar", command=lambda: act_tab1("merge"))
        btn_merge.pack(side="left", padx=2)
        btn_split = ttk.Button(bar, text="Dividir", command=lambda: act_tab1("split"))
        btn_split.pack(side="left", padx=2)
        btn_confirm = ttk.Button(bar, text="Confirmar", command=lambda: act_tab1("confirm"))
        btn_confirm.pack(side="left", padx=2)
        btn_discard = ttk.Button(bar, text="Descartar", command=lambda: act_tab1("discard"))
        btn_discard.pack(side="left", padx=2)

        show_discarded_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            bar,
            text="Ver descartados",
            variable=show_discarded_var,
            command=lambda: refresh_my_day(),
        ).pack(side="right")

        # Tabla Treeview de bloques
        tree_frame = ttk.Frame(parent, padding=(10, 2))
        tree_frame.pack(fill="both", expand=True)
        cols = ("id", "span", "client", "process", "tools", "total", "origin", "status")
        tree = ttk.Treeview(tree_frame, columns=cols, show="headings", selectmode="extended", height=12)
        headings = [
            ("id", "#", 46),
            ("span", "Horario", 105),
            ("client", "Cliente", 210),
            ("process", "Proceso Contable", 210),
            ("tools", "Herramientas", 175),
            ("total", "Tiempo", 80),
            ("origin", "Origen", 95),
            ("status", "Estado", 105),
        ]
        for cid, label, width in headings:
            tree.heading(cid, text=label)
            tree.column(cid, width=width, anchor="center" if cid in ("id", "span", "total") else "w")
        tree.tag_configure("unclassified", background="#fff4e0", foreground="#92400e")
        tree.tag_configure("confirmed", background="#f0fdf4", foreground="#166534")
        tree.tag_configure("discarded", foreground="#9ca3af")

        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        detail_var = tk.StringVar(value="Selecciona un bloque para inspeccionar trazabilidad de archivos y reglas.")
        ttk.Label(parent, textvariable=detail_var, style="Sub.TLabel", padding=(12, 6)).pack(fill="x")

        def _on_select(_evt=None) -> None:
            sel = tree.selection()
            if not sel:
                return
            bid = int(sel[0])
            blk = next((b for b in my_day_data.get("blocks", []) if b["id"] == bid), None)
            if not blk:
                return
            files_txt = ", ".join(f"{f['label']} ({fmt_hhmm(f['seconds'])})" for f in blk.get("files", [])[:4])
            det = blk.get("detection") or "Sin regla automática"
            notes = f" · Notas: {blk['notes']}" if blk.get("notes") else ""
            detail_var.set(f"Detección: {det} · Archivos/Ventanas: {files_txt or 'Registro manual'}{notes}")

        tree.bind("<<TreeviewSelect>>", _on_select)

        tab1_refs.update(
            {
                "cut_status_var": cut_status_var,
                "close_cut_btn": close_cut_btn,
                "kpi_vars": kpi_vars,
                "dead_inner": dead_inner,
                "tree": tree,
                "show_discarded_var": show_discarded_var,
                "edit_buttons": [
                    btn_manual,
                    btn_reassign,
                    btn_adjust,
                    btn_merge,
                    btn_split,
                    btn_confirm,
                    btn_discard,
                ],
            }
        )

    def _selected_blocks(tree, blocks: list[dict]) -> list[dict]:
        ids = [int(i) for i in tree.selection()]
        by_id = {b["id"]: b for b in blocks}
        return [by_id[i] for i in ids if i in by_id]

    def act_tab1(kind: str) -> None:
        sel = _selected_blocks(tab1_refs["tree"], my_day_data.get("blocks", []))
        if not sel:
            messagebox.showinfo("Selección requerida", "Selecciona al menos un bloque en la tabla.", parent=root)
            return
        try:
            if kind == "reassign":
                open_reassign_dialog(sel[0], None, refresh_my_day)
            elif kind == "adjust":
                open_adjust_time_dialog(sel[0], None, refresh_my_day)
            elif kind == "split":
                open_split_dialog(sel[0], None, refresh_my_day)
            elif kind == "merge":
                ctrl.merge_blocks([b["id"] for b in sel])
                refresh_my_day()
            elif kind == "confirm":
                res = ctrl.confirm_blocks([b["id"] for b in sel])
                if res.get("skipped_unclassified"):
                    messagebox.showwarning(
                        "Sin clasificar",
                        "Asigna un cliente a los bloques sin clasificar antes de confirmarlos.",
                        parent=root,
                    )
                refresh_my_day()
            elif kind == "discard":
                ctrl.discard_blocks([b["id"] for b in sel])
                refresh_my_day()
        except Exception as exc:
            messagebox.showerror("Operación no permitida", str(exc), parent=root)

    def on_close_my_cut() -> None:
        d = day_var.get().strip()
        status = ctrl.get_my_day(d)
        if status.get("blocking_reasons"):
            messagebox.showwarning(
                "No es posible cerrar el Corte de Día",
                "Resuelve primero lo siguiente:\n\n• " + "\n• ".join(status["blocking_reasons"]),
                parent=root,
            )
            refresh_my_day()
            return
        if not messagebox.askyesno(
            "Confirmar Cierre de Corte de Día",
            f"¿Deseas cerrar formalmente el Corte de Día {d}?\n"
            "Todos los bloques clasificados quedarán confirmados y visibles para coordinación/administración.",
            parent=root,
        ):
            return
        try:
            ctrl.close_day_cut(d)
            refresh_my_day()
            messagebox.showinfo("Corte Cerrado", f"El Corte de Día {d} se cerró correctamente.", parent=root)
        except Exception as exc:
            messagebox.showerror("Error al cerrar corte", str(exc), parent=root)

    def refresh_header_and_banner() -> None:
        role_txt = ROLE_LABELS.get(ctrl.user["role"], ctrl.user["role"].upper())
        user_badge_var.set(f"{ctrl.user['name']} · Rol: {role_txt}")
        pending = ctrl.get_pending_cut_days()
        if pending:
            banner_lbl.config(
                text=f"⚠ Tienes {len(pending)} Corte(s) de Día anterior(es) sin cerrar: {', '.join(pending[:5])}"
            )
            banner_frame.pack(fill="x", padx=14, pady=(0, 6), before=notebook)
        else:
            banner_frame.pack_forget()

    def refresh_my_day() -> None:
        refresh_header_and_banner()
        if not tab1_refs:
            return
        d = day_var.get().strip()
        try:
            data = ctrl.get_my_day(d)
        except Exception as exc:
            messagebox.showerror("Error al cargar día", str(exc), parent=root)
            return
        my_day_data.clear()
        my_day_data.update(data)

        totals = data.get("totals", {})
        for var, key in zip(tab1_refs["kpi_vars"], ("tracked", "confirmed", "pending", "unclassified")):
            var.set(fmt_hhmm(totals.get(key, 0)))

        closed = bool(data.get("closed"))
        can_edit = bool(data.get("can_edit", True))
        tab1_refs["cut_status_var"].set(
            "✓ CORTE CERRADO" if closed else ("● LISTO PARA CERRAR" if data.get("can_close") else "● PENDIENTE DE CONCILIACIÓN")
        )
        tab1_refs["close_cut_btn"].config(state="disabled" if closed else "normal")
        for b in tab1_refs["edit_buttons"]:
            b.config(state="normal" if can_edit else "disabled")

        # Renderizar tiempos muertos
        dead_inner = tab1_refs["dead_inner"]
        for child in dead_inner.winfo_children():
            child.destroy()
        dead_times = data.get("dead_times", [])
        if not dead_times:
            ttk.Label(
                dead_inner,
                text="✓ Sin tiempos muertos ni huecos pendientes en este día.",
                style="Sub.TLabel",
            ).pack(anchor="w")
        else:
            for item in dead_times:
                row = ttk.Frame(dead_inner, padding=(2, 3))
                row.pack(fill="x")
                mins = max(1, round(int(item["seconds"]) / 60))
                src = "Hueco entre actividades" if item.get("source") == "gap" else "Inactividad detectada"
                ttk.Label(
                    row,
                    text=f"⏸ {src}: {mins} min ({fmt_clock(item.get('start_ts'))}–{fmt_clock(item.get('end_ts'))})",
                    font=("Segoe UI", 9, "bold"),
                ).pack(side="left")
                if can_edit:
                    ttk.Button(
                        row,
                        text="Reasignar a llamada/reunión…",
                        command=lambda it=item: open_idle_reassign_dialog(it, None, refresh_my_day),
                    ).pack(side="right", padx=2)
                    ttk.Button(
                        row,
                        text="Mantener en actividad anterior",
                        command=lambda iid=item["id"]: (
                            ctrl.resolve_dead_time(iid, "keep"),
                            refresh_my_day(),
                        ),
                    ).pack(side="right", padx=2)
                    ttk.Button(
                        row,
                        text="Descartar",
                        command=lambda iid=item["id"]: (
                            ctrl.resolve_dead_time(iid, "discard"),
                            refresh_my_day(),
                        ),
                    ).pack(side="right", padx=2)

        # Renderizar bloques
        tree = tab1_refs["tree"]
        tree.delete(*tree.get_children())
        show_disc = bool(tab1_refs["show_discarded_var"].get())
        for b in data.get("blocks", []):
            if b["status"] == "discarded" and not show_disc:
                continue
            span = (
                f"{fmt_clock(b.get('first_start'))}–{fmt_clock(b.get('last_end'))}"
                if b.get("first_start")
                else "Manual"
            )
            cname = b.get("client_name") or "⚠ Sin clasificar"
            tags = ()
            if b["status"] == "discarded":
                tags = ("discarded",)
            elif b["status"] == "confirmed":
                tags = ("confirmed",)
            elif b.get("client_id") is None:
                tags = ("unclassified",)
            tree.insert(
                "",
                "end",
                iid=str(b["id"]),
                values=(
                    b["id"],
                    span,
                    cname,
                    b["process"],
                    ", ".join(b.get("tools", [])),
                    fmt_hhmm(b["total_seconds"]),
                    b.get("origin_label", b["origin"]),
                    STATUS_LABELS.get(b["status"], b["status"]),
                ),
                tags=tags,
            )

    # ================================================================ Tab 2: Auditoría al Cierre
    def build_tab2(parent: ttk.Frame) -> None:
        is_admin = ctrl.user["role"] == "admin"

        notice = tk.Frame(parent, bg="#eef2ff", highlightbackground="#c7d2fe", highlightthickness=1, padx=12, pady=7)
        notice.pack(fill="x", padx=10, pady=(10, 4))
        tk.Label(
            notice,
            text="🔒 Privacidad No-Tiempo-Real: El día activo en curso de otros colaboradores permanece oculto "
            "hasta que cierren su Corte de Día. Coordinación tiene acceso estrictamente de lectura.",
            bg="#eef2ff",
            fg="#1e3a8a",
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x")

        top = ttk.Frame(parent, padding=(10, 6))
        top.pack(fill="x")
        ttk.Label(top, text="Fecha a auditar:").pack(side="left")
        ttk.Entry(top, textvariable=audit_day_var, width=12).pack(side="left", padx=6)
        ttk.Button(top, text="Consultar Equipo", command=lambda: refresh_audit_team()).pack(side="left")
        ttk.Button(
            top,
            text="Ayer",
            command=lambda: (
                audit_day_var.set((date.today() - timedelta(days=1)).isoformat()),
                refresh_audit_team(),
            ),
        ).pack(side="left", padx=6)

        perm_lbl_var = tk.StringVar(
            value="Modo Administrador: Auditoría + Edición sobre días cerrados/anteriores"
            if is_admin
            else "Modo Coordinador: Sólo lectura (sin permisos de edición)"
        )
        ttk.Label(top, textvariable=perm_lbl_var, font=("Segoe UI", 9, "bold")).pack(side="right")

        team_box = ttk.LabelFrame(parent, text="Estado del Equipo", padding=6)
        team_box.pack(fill="x", padx=10, pady=4)
        tcols = ("uid", "name", "role", "closed", "total", "confirmed", "access")
        team_tree = ttk.Treeview(team_box, columns=tcols, show="headings", height=5)
        for cid, lbl, w in (
            ("uid", "ID", 44),
            ("name", "Colaborador", 210),
            ("role", "Rol", 110),
            ("closed", "Corte de Día", 150),
            ("total", "Tiempo Registrado", 145),
            ("confirmed", "Confirmado", 120),
            ("access", "Acceso", 180),
        ):
            team_tree.heading(cid, text=lbl)
            team_tree.column(cid, width=w, anchor="w")
        team_tree.pack(fill="x")

        member_box = ttk.LabelFrame(parent, text="Detalle de Bloques del Colaborador Seleccionado", padding=6)
        member_box.pack(fill="both", expand=True, padx=10, pady=4)

        abar = ttk.Frame(member_box)
        abar.pack(fill="x", pady=(0, 4))
        abtn_reassign = ttk.Button(abar, text="Reasignar", state="disabled", command=lambda: act_tab2("reassign"))
        abtn_reassign.pack(side="left", padx=2)
        abtn_adjust = ttk.Button(abar, text="Ajustar Tiempo", state="disabled", command=lambda: act_tab2("adjust"))
        abtn_adjust.pack(side="left", padx=2)
        abtn_manual = ttk.Button(abar, text="+ Actividad Manual", state="disabled", command=lambda: act_tab2("manual"))
        abtn_manual.pack(side="left", padx=2)
        abtn_discard = ttk.Button(abar, text="Descartar", state="disabled", command=lambda: act_tab2("discard"))
        abtn_discard.pack(side="left", padx=2)
        abtn_close = ttk.Button(abar, text="Cerrar Corte", state="disabled", command=lambda: act_tab2("close"))
        abtn_close.pack(side="left", padx=2)
        audit_msg_var = tk.StringVar(value="Selecciona un colaborador en la tabla superior.")
        ttk.Label(abar, textvariable=audit_msg_var, style="Sub.TLabel").pack(side="right")

        mcols = ("id", "client", "process", "tools", "total", "origin", "status", "notes")
        member_tree = ttk.Treeview(member_box, columns=mcols, show="headings", height=7 if is_admin else 10)
        for cid, lbl, w in (
            ("id", "#", 46),
            ("client", "Cliente", 190),
            ("process", "Proceso", 190),
            ("tools", "Herramientas", 150),
            ("total", "Tiempo", 80),
            ("origin", "Origen", 90),
            ("status", "Estado", 100),
            ("notes", "Notas", 220),
        ):
            member_tree.heading(cid, text=lbl)
            member_tree.column(cid, width=w, anchor="w")
        member_tree.pack(fill="both", expand=True)

        def _on_team_select(_evt=None) -> None:
            sel = team_tree.selection()
            if not sel:
                return
            audit_target_uid[0] = int(sel[0])
            load_audited_member()

        team_tree.bind("<<TreeviewSelect>>", _on_team_select)

        tab2_refs.update(
            {
                "team_tree": team_tree,
                "member_tree": member_tree,
                "audit_msg_var": audit_msg_var,
                "audit_buttons": [abtn_reassign, abtn_adjust, abtn_manual, abtn_discard, abtn_close],
            }
        )

        if is_admin:
            rep_box = ttk.LabelFrame(parent, text="Resumen de Rentabilidad Confirmada (Sólo Admin)", padding=6)
            rep_box.pack(fill="x", padx=10, pady=(0, 8))
            rbar = ttk.Frame(rep_box)
            rbar.pack(fill="x", pady=(0, 4))
            rfrom_var = tk.StringVar(value=(date.today() - timedelta(days=30)).isoformat())
            rto_var = tk.StringVar(value=date.today().isoformat())
            ttk.Label(rbar, text="Desde:").pack(side="left")
            ttk.Entry(rbar, textvariable=rfrom_var, width=12).pack(side="left", padx=4)
            ttk.Label(rbar, text="Hasta:").pack(side="left")
            ttk.Entry(rbar, textvariable=rto_var, width=12).pack(side="left", padx=4)

            rcols = ("client", "hours", "revenue", "cost", "margin", "pct")
            rep_tree = ttk.Treeview(rep_box, columns=rcols, show="headings", height=4)
            for cid, lbl, w in (
                ("client", "Cliente", 230),
                ("hours", "Horas confirmadas", 120),
                ("revenue", "Ingreso ($MXN)", 130),
                ("cost", "Costo ($MXN)", 120),
                ("margin", "Margen ($MXN)", 120),
                ("pct", "Margen %", 80),
            ):
                rep_tree.heading(cid, text=lbl)
                rep_tree.column(cid, width=w, anchor="w")
            rep_tree.pack(fill="x")

            def _run_report() -> None:
                rep_tree.delete(*rep_tree.get_children())
                for r in ctrl.client_profitability(rfrom_var.get().strip(), rto_var.get().strip()):
                    rep_tree.insert(
                        "",
                        "end",
                        values=(
                            r["client"],
                            fmt_hhmm(r["seconds"]),
                            f"${r['revenue']:,.2f}",
                            f"${r['cost']:,.2f}",
                            f"${r['margin']:,.2f}",
                            "—" if r["margin_pct"] is None else f"{r['margin_pct']}%",
                        ),
                    )

            ttk.Button(rbar, text="Calcular Rentabilidad", command=_run_report).pack(side="left", padx=8)
            _run_report()

    def refresh_audit_team() -> None:
        if not tab2_refs:
            return
        d = audit_day_var.get().strip()
        team_tree = tab2_refs["team_tree"]
        team_tree.delete(*team_tree.get_children())
        try:
            rows = ctrl.team_day_status(d)
        except Exception as exc:
            messagebox.showerror("Acceso denegado", str(exc), parent=root)
            return
        for r in rows:
            access_txt = (
                "Lectura + Edición"
                if r["can_edit"]
                else ("Sólo lectura" if r["can_inspect"] else "🔒 Oculto (jornada activa)")
            )
            team_tree.insert(
                "",
                "end",
                iid=str(r["user_id"]),
                values=(
                    r["user_id"],
                    r["name"],
                    r["role"],
                    "✓ Cerrado" if r["closed"] else "Abierto",
                    fmt_hhmm(r["total_seconds"]),
                    fmt_hhmm(r["confirmed_seconds"]),
                    access_txt,
                ),
            )
        if audit_target_uid[0] is not None:
            load_audited_member()

    def load_audited_member() -> None:
        uid = audit_target_uid[0]
        if uid is None or not tab2_refs:
            return
        d = audit_day_var.get().strip()
        mtree = tab2_refs["member_tree"]
        mtree.delete(*mtree.get_children())
        try:
            data = ctrl.inspect_member_day(uid, d)
        except S.OpError as exc:
            audit_day_data.clear()
            tab2_refs["audit_msg_var"].set(f"🔒 {exc}")
            for b in tab2_refs["audit_buttons"]:
                b.config(state="disabled")
            return
        audit_day_data.clear()
        audit_day_data.update(data)
        can_edit = bool(data.get("can_edit", False))
        for b in tab2_refs["audit_buttons"]:
            b.config(state="normal" if can_edit else "disabled")
        tab2_refs["audit_msg_var"].set(
            f"{data['user']['name']} · {d} · {'Editable (Admin)' if can_edit else 'Sólo lectura'}"
        )
        for blk in data.get("blocks", []):
            if blk["status"] == "discarded":
                continue
            mtree.insert(
                "",
                "end",
                iid=str(blk["id"]),
                values=(
                    blk["id"],
                    blk.get("client_name") or "⚠ Sin clasificar",
                    blk["process"],
                    ", ".join(blk.get("tools", [])),
                    fmt_hhmm(blk["total_seconds"]),
                    blk.get("origin_label", blk["origin"]),
                    STATUS_LABELS.get(blk["status"], blk["status"]),
                    blk.get("notes", ""),
                ),
            )

    def act_tab2(kind: str) -> None:
        uid = audit_target_uid[0]
        if uid is None:
            return
        d = audit_day_var.get().strip()
        if kind == "manual":
            open_manual_dialog(d, uid, refresh_audit_team)
            return
        if kind == "close":
            try:
                ctrl.close_day_cut(d, target_user_id=uid)
                refresh_audit_team()
            except Exception as exc:
                messagebox.showerror("No se pudo cerrar corte", str(exc), parent=root)
            return
        sel = _selected_blocks(tab2_refs["member_tree"], audit_day_data.get("blocks", []))
        if not sel:
            messagebox.showinfo("Selección requerida", "Selecciona un bloque del colaborador.", parent=root)
            return
        try:
            if kind == "reassign":
                open_reassign_dialog(sel[0], uid, refresh_audit_team)
            elif kind == "adjust":
                open_adjust_time_dialog(sel[0], uid, refresh_audit_team)
            elif kind == "discard":
                ctrl.discard_blocks([b["id"] for b in sel], target_user_id=uid)
                refresh_audit_team()
        except Exception as exc:
            messagebox.showerror("Operación denegada", str(exc), parent=root)

    # ================================================================ Tab 3: Catálogo y Configuración
    def build_tab3(parent: ttk.Frame) -> None:
        settings_data = ctrl.get_global_settings()
        sbox = ttk.LabelFrame(parent, text="Parámetros Globales del Despacho", padding=10)
        sbox.pack(fill="x", padx=10, pady=(10, 6))

        idle_var = tk.IntVar(value=int(settings_data.get("idle_threshold_minutes", 5)))
        ctx_var = tk.IntVar(value=int(settings_data.get("context_window_minutes", 5)))
        dead_var = tk.IntVar(value=int(settings_data.get("dead_time_min_minutes", 10)))

        ttk.Label(sbox, text="Umbral de inactividad (min):").pack(side="left")
        ttk.Spinbox(sbox, from_=3, to=15, textvariable=idle_var, width=5).pack(side="left", padx=(4, 16))
        ttk.Label(sbox, text="Ventana herencia mensajería (min):").pack(side="left")
        ttk.Spinbox(sbox, from_=1, to=10, textvariable=ctx_var, width=5).pack(side="left", padx=(4, 16))
        ttk.Label(sbox, text="Hueco mínimo tiempo muerto (min):").pack(side="left")
        ttk.Spinbox(sbox, from_=5, to=60, textvariable=dead_var, width=5).pack(side="left", padx=(4, 16))

        def _save_settings() -> None:
            try:
                ctrl.save_global_settings(idle_var.get(), ctx_var.get(), dead_var.get())
                messagebox.showinfo("Parámetros guardados", "Umbrales globales actualizados.", parent=root)
            except Exception as exc:
                messagebox.showerror("Error", str(exc), parent=root)

        ttk.Button(sbox, text="Guardar Parámetros", style="Primary.TButton", command=_save_settings).pack(side="right")

        split = ttk.Frame(parent, padding=10)
        split.pack(fill="both", expand=True)

        left = ttk.LabelFrame(split, text="Clientes Registrados", padding=6)
        left.pack(side="left", fill="both", expand=True, padx=(0, 6))
        ccols = ("id", "name", "rfc", "aspel", "active")
        ctree = ttk.Treeview(left, columns=ccols, show="headings")
        for cid, lbl, w in (
            ("id", "ID", 40),
            ("name", "Cliente", 170),
            ("rfc", "RFC", 115),
            ("aspel", "Aspel", 75),
            ("active", "Activo", 60),
        ):
            ctree.heading(cid, text=lbl)
            ctree.column(cid, width=w, anchor="w")
        ctree.pack(fill="both", expand=True)

        right = ttk.LabelFrame(split, text="Editor de Reglas del Cliente (Niveles 1–3)", padding=10)
        right.pack(side="right", fill="both", expand=True)

        cur_cid: list[int | None] = [None]
        cname_v = tk.StringVar()
        crs_v = tk.StringVar()
        crfc_v = tk.StringVar()
        caspel_v = tk.StringVar()
        ckw_v = tk.StringVar()
        crate_v = tk.StringVar(value="0")
        cactive_v = tk.BooleanVar(value=True)

        for lbl, var in (
            ("Nombre corto:", cname_v),
            ("Razón Social:", crs_v),
            ("RFC:", crfc_v),
            ("Empresas Aspel (separadas por coma, ej. 04, 07):", caspel_v),
            ("Palabras clave / Alias Nivel 3 (separadas por coma):", ckw_v),
            ("Tarifa por hora que se cobra al cliente ($MXN):", crate_v),
        ):
            ttk.Label(right, text=lbl).pack(anchor="w")
            ttk.Entry(right, textvariable=var).pack(fill="x", pady=(1, 6))

        ttk.Label(right, text="Rutas de carpeta Nivel 1 (una por línea):").pack(anchor="w")
        paths_txt = tk.Text(right, height=4, font=("Consolas", 9))
        paths_txt.pack(fill="x", pady=(1, 6))
        ttk.Checkbutton(right, text="Cliente activo", variable=cactive_v).pack(anchor="w", pady=4)

        def _clear_form() -> None:
            cur_cid[0] = None
            cname_v.set("")
            crs_v.set("")
            crfc_v.set("")
            caspel_v.set("")
            ckw_v.set("")
            crate_v.set("0")
            cactive_v.set(True)
            paths_txt.delete("1.0", "end")

        def _load_clients_table() -> None:
            ctree.delete(*ctree.get_children())
            clients_all = ctrl.list_clients(only_active=False)
            tab3_refs["clients_all"] = clients_all
            for c in clients_all:
                ctree.insert(
                    "",
                    "end",
                    iid=str(c["id"]),
                    values=(
                        c["id"],
                        c["name"],
                        c.get("rfc") or "",
                        ",".join(c.get("aspel_empresas", [])),
                        "Sí" if c.get("active", 1) else "No",
                    ),
                )

        def _on_client_sel(_evt=None) -> None:
            sel = ctree.selection()
            if not sel:
                return
            cid = int(sel[0])
            c = next((x for x in tab3_refs.get("clients_all", []) if x["id"] == cid), None)
            if not c:
                return
            cur_cid[0] = cid
            cname_v.set(c["name"])
            crs_v.set(c.get("razon_social") or "")
            crfc_v.set(c.get("rfc") or "")
            caspel_v.set(", ".join(c.get("aspel_empresas", [])))
            ckw_v.set(", ".join(c.get("keywords", [])))
            crate_v.set(f"{float(c.get('hourly_rate') or 0):g}")
            cactive_v.set(bool(c.get("active", 1)))
            paths_txt.delete("1.0", "end")
            paths_txt.insert("1.0", "\n".join(c.get("paths", [])))

        ctree.bind("<<TreeviewSelect>>", _on_client_sel)

        def _save_client() -> None:
            try:
                try:
                    rate = float((crate_v.get() or "0").replace(",", "").replace("$", ""))
                except ValueError:
                    raise S.OpError("La tarifa debe ser un número, ej. 650") from None
                res = ctrl.save_client(
                    cur_cid[0],
                    cname_v.get(),
                    crs_v.get(),
                    crfc_v.get(),
                    [x.strip() for x in caspel_v.get().split(",") if x.strip()],
                    [x.strip() for x in paths_txt.get("1.0", "end").splitlines() if x.strip()],
                    [x.strip() for x in ckw_v.get().split(",") if x.strip()],
                    active=bool(cactive_v.get()),
                    hourly_rate=rate,
                )
                _load_clients_table()
                refresh_my_day()
                messagebox.showinfo(
                    "Cliente guardado",
                    f"Catálogo actualizado ({res['reclassified_events']} evento(s) pendientes evaluados).",
                    parent=root,
                )
            except Exception as exc:
                messagebox.showerror("Error al guardar cliente", str(exc), parent=root)

        cbtns = ttk.Frame(right)
        cbtns.pack(fill="x", pady=(6, 0))
        ttk.Button(cbtns, text="+ Nuevo Cliente", command=_clear_form).pack(side="left")
        ttk.Button(
            cbtns,
            text="Guardar y Reclasificar Pendientes",
            style="Primary.TButton",
            command=_save_client,
        ).pack(side="right")

        _load_clients_table()

    # ================================================================ Tab: Páginas y apps
    def build_tab_sites(parent: ttk.Frame) -> None:
        bar = ttk.Frame(parent, padding=(10, 10, 10, 4))
        bar.pack(fill="x")
        sfrom_v = tk.StringVar(value=ctrl.selected_day)
        sto_v = tk.StringVar(value=ctrl.selected_day)
        ttk.Label(bar, text="Desde:").pack(side="left")
        ttk.Entry(bar, textvariable=sfrom_v, width=12).pack(side="left", padx=4)
        ttk.Label(bar, text="Hasta:").pack(side="left")
        ttk.Entry(bar, textvariable=sto_v, width=12).pack(side="left", padx=4)
        team_v = tk.BooleanVar(value=False)
        if ctrl.user["role"] in ("coordinador", "admin"):
            ttk.Checkbutton(bar, text="Todo el equipo (solo días cerrados o pasados)",
                            variable=team_v).pack(side="left", padx=8)
        total_v = tk.StringVar()
        ttk.Label(bar, textvariable=total_v, style="Sub.TLabel").pack(side="right")

        cols = ("client", "label", "kind", "time", "top")
        tree = ttk.Treeview(parent, columns=cols, show="headings")
        for cid, lbl, w in (
            ("client", "Cliente", 190),
            ("label", "Página o aplicación", 200),
            ("kind", "Tipo", 70),
            ("time", "Tiempo", 80),
            ("top", "Ventanas más usadas", 520),
        ):
            tree.heading(cid, text=lbl)
            tree.column(cid, width=w, anchor="w")
        tree.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        def _load() -> None:
            tree.delete(*tree.get_children())
            try:
                rows = ctrl.sites(sfrom_v.get().strip(), sto_v.get().strip(), everyone=bool(team_v.get()))
            except Exception as exc:
                messagebox.showerror("Páginas y apps", str(exc), parent=root)
                return
            for r in rows:
                tops = " · ".join(f"{t['title']} ({fmt_hhmm(t['seconds'])})" for t in r["top"])
                tree.insert("", "end", values=(r["client"], r["label"],
                                               "Web" if r["kind"] == "web" else "App",
                                               fmt_hhmm(r["seconds"]), tops))
            total_v.set(f"Total: {fmt_hhmm(sum(r['seconds'] for r in rows))}")

        ttk.Button(bar, text="Consultar", command=_load).pack(side="left", padx=8)
        _load()

    # ================================================================ Construcción inicial por rol
    def rebuild_all() -> None:
        for tab_id in notebook.tabs():
            notebook.forget(tab_id)
        tab1_refs.clear()
        tab2_refs.clear()
        tab3_refs.clear()

        if user_cb is not None and users:
            idx = next((i for i, u in enumerate(users) if u["id"] == ctrl.user["id"]), 0)
            user_cb.current(idx)

        day_var.set(ctrl.selected_day)
        tabs = ctrl.visible_tabs()

        f1 = ttk.Frame(notebook)
        notebook.add(f1, text="  Mi Track y Corte de Día  ")
        build_tab1(f1)

        fs = ttk.Frame(notebook)
        notebook.add(fs, text="  Páginas y Apps  ")
        build_tab_sites(fs)

        if "auditoria" in tabs:
            f2 = ttk.Frame(notebook)
            notebook.add(f2, text="  Auditoría al Cierre del Día  ")
            build_tab2(f2)

        if "catalogo" in tabs:
            f3 = ttk.Frame(notebook)
            notebook.add(f3, text="  Catálogo y Configuración  ")
            build_tab3(f3)

        refresh_my_day()
        if "auditoria" in tabs:
            refresh_audit_team()

    rebuild_all()
    root.protocol("WM_DELETE_WINDOW", lambda: (ctrl.close(), root.destroy()))
    root.mainloop()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Interfaz nativa Time Tracker")
    ap.add_argument("--config", default=os.path.join(os.path.dirname(__file__), "config.json"))
    ap.add_argument("--day-cut", action="store_true")
    a = ap.parse_args(argv)
    cfg = {}
    if a.config and os.path.exists(a.config):
        with open(a.config, encoding="utf-8") as f:
            cfg = json.load(f)
    run_ui(cfg, focus_day_cut=bool(a.day_cut))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
