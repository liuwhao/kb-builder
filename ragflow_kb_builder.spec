# -*- mode: python ; coding: utf-8 -*-

import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_delvewheel_libs_directory

PROJECT_ROOT = Path(SPECPATH).resolve()
SRC_ROOT = PROJECT_ROOT / "src"
sys.path.insert(0, str(SRC_ROOT))

version_resource = None
if sys.platform == "win32":
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
    )
    from ragflow_kb_builder import __version__

    release = tuple(int(segment) for segment in __version__.split(".")) + (0,)
    strings = {"FileDescription": "KB Builder 知识库工作台", "ProductName": "KB Builder",
               "FileVersion": __version__, "ProductVersion": __version__,
               "InternalName": "ragflow-kb-builder", "OriginalFilename": "ragflow-kb-builder.exe"}
    version_resource = VSVersionInfo(
        ffi=FixedFileInfo(filevers=release, prodvers=release, fileType=1),
        kids=[StringFileInfo([StringTable("080404B0", [StringStruct(k, v) for k, v in strings.items()])]),
              VarFileInfo([VarStruct("Translation", [0x0804, 1200])])],
    )

# pandas selects Excel engines at runtime. The remaining modules use static imports.
hiddenimports = ["xlrd", "pandas.io.excel._openpyxl", "pandas.io.excel._xlrd",
                 "psycopg_binary.pq", "psycopg_binary._psycopg"]
driver_data, driver_binaries = collect_delvewheel_libs_directory("psycopg_binary")


a = Analysis(
    ["build_kb.py"],
    pathex=[str(PROJECT_ROOT), str(SRC_ROOT)],
    binaries=driver_binaries,
    datas=[
        *driver_data,
        (str(SRC_ROOT / "ragflow_kb_builder" / "report_template.html"), "ragflow_kb_builder"),
        (str(SRC_ROOT / "ragflow_kb_builder" / "workbench.ico"), "ragflow_kb_builder"),
        (str(SRC_ROOT / "ragflow_kb_builder" / "workbench-mark.png"), "ragflow_kb_builder"),
        (str(PROJECT_ROOT / "examples" / "demo.yaml"), "examples"),
        *((str(PROJECT_ROOT / "examples" / "handbook" / name), "examples/handbook") for name in
          ("外采任务.xlsx", "设备借用手册.md", "预约问答.csv", "馆藏设备.csv")),
    ],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
    name="ragflow-kb-builder",
    icon=str(SRC_ROOT / "ragflow_kb_builder" / "workbench.ico"),
    version=version_resource,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    hide_console="hide-early",
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
