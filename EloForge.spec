# -*- mode: python ; coding: utf-8 -*-
# EloForge PyInstaller Spec (--onedir, sin consola negra, SIN .env ni secretos locales)

from pathlib import Path

block_cipher = None
root = Path(SPECPATH)

datas = [
    (str(root / "templates"), "templates"),
    (str(root / "static"), "static"),
    (str(root / "meta_patch.json"), "."),
    (str(root / "coach.ico"), "."),
]

# Incluir build_config.json opcional (solo configuración pública como WORKER_URL / GITHUB_REPO; NUNCA .env)
build_cfg = root / "build_config.json"
if build_cfg.exists():
    datas.append((str(build_cfg), "."))

hiddenimports = [
    "pystray._win32",
    "PIL.Image",
    "qrcode",
    "edge_tts",
    "meta_loader",
    "champion_builds",
    "champion_data",
    "ddragon_sync",
    "history",
    "item_data",
    "lcu_client",
    "live_client",
    "preferences",
    "riot_api",
    "visual_icons",
    "voice",
]

a = Analysis(
    ["tray_launcher.py"],
    pathex=[str(root)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "pytest", "leer_feedback", "ver_stats", "actualizar_riot_key"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="EloForge",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(root / "coach.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="EloForge",
)
