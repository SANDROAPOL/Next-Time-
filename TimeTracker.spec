# -*- mode: python ; coding: utf-8 -*-
"""Especificación PyInstaller para compilar TimeTracker.exe (Windows RDP / sin consola)."""

import os
from PyInstaller.utils.hooks import collect_submodules

ROOT_DIR = os.path.abspath(SPECPATH)

hiddenimports = [
    "agent",
    "agent.agent",
    "agent.paths",
    "agent.single_instance",
    "agent.sync_client",
    "agent.store",
    "agent.idle_popup",
    "agent.ui_app",
    "agent.tray",
    "agent.browser_bridge",
    "agent.collectors",
    "agent.collectors.windows",
    "core",
    "core.db",
    "core.classifier",
    "core.consolidation",
    "core.service",
    "psycopg",
    "psycopg.rows",
    "cryptography",
    "cryptography.fernet",
    "pystray",
    "PIL",
    "PIL.Image",
    "PIL.ImageDraw",
    "tkinter",
    "tkinter.ttk",
    "tkinter.messagebox",
    "psutil",
    "requests",
    "dotenv",
]

for opt_pkg in ("psycopg_binary", "pystray"):
    try:
        hiddenimports.extend(collect_submodules(opt_pkg))
    except Exception:
        pass

datas = [
    (os.path.join(ROOT_DIR, "agent", "config.example.json"), "agent"),
]
if os.path.exists(os.path.join(ROOT_DIR, ".env.example")):
    datas.append((os.path.join(ROOT_DIR, ".env.example"), "."))

a = Analysis(
    [os.path.join(ROOT_DIR, "agent", "agent.py")],
    pathex=[ROOT_DIR],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "uvicorn", "httpx"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TimeTracker",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,  # --noconsole: corre silenciosamente en segundo plano en sesiones RDP
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="TimeTracker",
)
