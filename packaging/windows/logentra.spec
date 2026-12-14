# -*- mode: python ; coding: utf-8 -*-
import runpy
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

root = Path(SPECPATH).resolve().parents[1]
brand = runpy.run_path(str(root / "logentra_server/branding.py"))
version = brand["APP_VERSION"]
version_tuple = tuple(map(int, version.split("."))) + (0,)
metadata = VSVersionInfo(
    ffi=FixedFileInfo(filevers=version_tuple, prodvers=version_tuple, mask=0x3f, flags=0,
                      OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("CompanyName", "Rohit Khurana"),
            StringStruct("FileDescription", brand["PRODUCT_NAME"]),
            StringStruct("FileVersion", version),
            StringStruct("OriginalFilename", "Logentra.exe"),
            StringStruct("ProductName", brand["PRODUCT_NAME"]),
            StringStruct("ProductVersion", version),
        ])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)

datas = [(str(root / "ui" / name), "ui") for name in ("index.html", "Logentra.html", "Logbook.html")]
datas += [
    (str(root / "ui/static"), "ui/static"),
    (str(root / "logentra_server/templates/qr_phone.html"), "logentra_server/templates"),
    (str(root / "alembic.ini"), "."),
    (str(root / "migrations/env.py"), "migrations"),
    (str(root / "migrations/script.py.mako"), "migrations"),
    (str(root / "migrations/versions/*.py"), "migrations/versions"),
    (str(root / "migrations/versions/*.sql"), "migrations/versions"),
    # The built-in module discovery checks for a package marker on disk.
    (str(root / "logentra_server/modules/pm_schedules/__init__.py"), "logentra_server/modules/pm_schedules"),
    (str(root / "logentra_server/modules/pm_schedules/versions/*.py"), "logentra_server/modules/pm_schedules/versions"),
    (str(root / "logentra_server/modules/pm_schedules/assets/*.js"), "logentra_server/modules/pm_schedules/assets"),
    (str(root / "logentra_server/modules/reliability/__init__.py"), "logentra_server/modules/reliability"),
    (str(root / "logentra_server/modules/reliability/versions/*.py"), "logentra_server/modules/reliability/versions"),
    (str(root / "logentra_server/modules/reliability/assets/*.js"), "logentra_server/modules/reliability/assets"),
    (str(root / "logentra_server/modules/spares/__init__.py"), "logentra_server/modules/spares"),
    (str(root / "logentra_server/modules/spares/versions/*.py"), "logentra_server/modules/spares/versions"),
    (str(root / "logentra_server/modules/spares/assets/*.js"), "logentra_server/modules/spares/assets"),
]
datas += collect_data_files("tzdata")
hidden = ["sqlalchemy.dialects.sqlite", "sqlalchemy.dialects.sqlite.pysqlite", "tzdata"]
for package in ("logentra_server", "uvicorn", "alembic"):
    hidden.extend(collect_submodules(package))

analysis = Analysis(
    [str(root / "packaging/windows/launcher.py")],
    pathex=[str(root)],
    datas=datas,
    hiddenimports=hidden,
    excludes=[
        "pytest", "playwright", "tkinter", "psycopg", "psycopg2", "logentra_mcp", "logentra_edge",
        "sqlalchemy.dialects.mysql",
        "sqlalchemy.dialects.mssql", "sqlalchemy.dialects.oracle",
    ],
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz, analysis.scripts, [("X utf8", None, "OPTION")], exclude_binaries=True, name="Logentra", console=True, upx=False,
    icon=str(root / "ui/static/favicon.ico"), version=metadata,
)
dist = COLLECT(exe, analysis.binaries, analysis.datas, name="Logentra", upx=False)
