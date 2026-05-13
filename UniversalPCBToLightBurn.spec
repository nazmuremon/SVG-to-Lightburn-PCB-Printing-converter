# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path


GRAPHVIZ_BIN = Path(r"C:\Program Files\Graphviz\bin")
CAIRO_DLLS = [
    "cairo-2.dll",
    "zlib1.dll",
    "VCRUNTIME140.dll",
    "libpng16.dll",
    "fontconfig-1.dll",
    "freetype.dll",
    "bz2.dll",
    "brotlidec.dll",
    "brotlicommon.dll",
    "libexpat.dll",
    "pixman-1-0.dll",
    "VCRUNTIME140_1.dll",
]

missing_cairo_dlls = [dll_name for dll_name in CAIRO_DLLS if not (GRAPHVIZ_BIN / dll_name).exists()]
if missing_cairo_dlls:
    raise SystemExit(
        "Missing Cairo DLLs for the standalone build. Install Graphviz or update "
        f"GRAPHVIZ_BIN in UniversalPCBToLightBurn.spec. Missing: {', '.join(missing_cairo_dlls)}"
    )

binaries = [(str(GRAPHVIZ_BIN / dll_name), ".") for dll_name in CAIRO_DLLS]


a = Analysis(
    ["pcb_svg_to_lightburn.py"],
    pathex=[],
    binaries=binaries,
    datas=[],
    hiddenimports=["PIL._tkinter_finder"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "IPython",
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6",
        "jinja2",
        "lxml",
        "matplotlib",
        "openpyxl",
        "pandas",
        "pytest",
        "scipy",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="UniversalPCBToLightBurn",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
