# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for YM Downloader.

Build a Linux/macOS onedir bundle (default) or a single-file executable:

    pyinstaller --clean --noconfirm ymdownloader.spec
    YMD_ONEFILE=1 pyinstaller --clean --noconfirm ymdownloader.spec

Windows uses the same spec; the .ico is embedded automatically. The actual
Windows .exe must be built on Windows (PyInstaller does not cross-compile).
"""

import os
import sys
from pathlib import Path

project_root = Path(SPECPATH).resolve()  # noqa: F821 - provided by PyInstaller
name = os.environ.get("YMD_NAME", "ymdownloader")
onefile = os.environ.get("YMD_ONEFILE", "0") == "1"
icon = project_root / "ymdownloader" / "assets" / "icon.ico"

hiddenimports = [
    "aiofiles",
    "cryptography",
    "cryptography.hazmat.primitives.ciphers",
    "cryptography.hazmat.primitives.ciphers.algorithms",
    "cryptography.hazmat.primitives.ciphers.modes",
    "mutagen",
    "mutagen.flac",
    "mutagen.id3",
    "mutagen.mp3",
    "platformdirs",
    "qasync",
    "yandex_music",
    "PySide6.QtNetwork",
    "PySide6.QtSvg",
    "ymdownloader.app",
    "ymdownloader.auth",
    "ymdownloader.cache",
    "ymdownloader.config",
    "ymdownloader.context",
    "ymdownloader.covers",
    "ymdownloader.downloader",
    "ymdownloader.errors",
    "ymdownloader.logging_setup",
    "ymdownloader.models",
    "ymdownloader.naming",
    "ymdownloader.paths",
    "ymdownloader.queue",
    "ymdownloader.sources",
    "ymdownloader.tagging",
    "ymdownloader.ui",
    "ymdownloader.ui.auth_dialog",
    "ymdownloader.ui.bottom_bar",
    "ymdownloader.ui.collection",
    "ymdownloader.ui.covers",
    "ymdownloader.ui.icons",
    "ymdownloader.ui.info_panel",
    "ymdownloader.ui.main_window",
    "ymdownloader.ui.queue_page",
    "ymdownloader.ui.search_page",
    "ymdownloader.ui.settings_page",
    "ymdownloader.ui.source_page",
    "ymdownloader.ui.theme",
    "ymdownloader.ui.track_model",
    "ymdownloader.ui.track_table",
    "ymdownloader.ui.widgets",
    "ymdownloader.ui.welcome_page",
    "ymdownloader.ym_api",
]

a = Analysis(
    [str(project_root / "run.py")],
    pathex=[str(project_root)],
    binaries=[],
    datas=[],
    hiddenimports=hiddenimports,
    hookspath=None,
    hooks_config=None,
    runtime_hooks=None,
    excludes=["tkinter", "pytest", "_pytest", "pydoc_data"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe_kwargs = {
    "name": name,
    "debug": False,
    "strip": False,
    "upx": False,
    "console": False,
}
if sys.platform == "win32" and icon.exists():
    exe_kwargs["icon"] = str(icon)

if onefile:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        exclude_binaries=False,
        **exe_kwargs,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        **exe_kwargs,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name=name,
    )
