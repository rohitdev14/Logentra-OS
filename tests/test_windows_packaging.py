from __future__ import annotations

import re
from pathlib import Path

import yaml

from logentra_server.desktop import MUTEX_NAME

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = ROOT / "packaging/windows"


def test_inno_is_per_user_and_keeps_data_by_default():
    installer = (WINDOWS / "logentra.iss").read_text()
    assert "PrivilegesRequired=lowest" in installer
    assert "PrivilegesRequiredOverridesAllowed" not in installer
    assert r"DefaultDirName={localappdata}\Programs\Logentra" in installer
    assert re.search(r"(?m)^AppId=\{\{[A-F0-9-]{36}\}$", installer)
    assert f"AppMutex={MUTEX_NAME.split(chr(92))[-1]}" in installer
    assert "OutputBaseFilename=Logentra-OS-Setup-x64" in installer
    assert "[UninstallDelete]" not in installer
    assert "or UninstallSilent then" in installer
    assert "MB_YESNO or MB_DEFBUTTON2) = IDYES" in installer
    assert r'Name: "{app}\_internal"' in installer


def test_pyinstaller_spec_includes_runtime_assets():
    spec = (WINDOWS / "logentra.spec").read_text()
    assert "COLLECT(" in spec and "exclude_binaries=True" in spec
    assert spec.count("upx=False") == 2
    for asset in ("alembic.ini", "migrations/env.py", "migrations/versions/*.py", "migrations/versions/*.sql",
                  "ui/static", "index.html", "Logentra.html", "Logbook.html",
                  "logentra_server/templates/qr_phone.html",
                  "logentra_server/modules/pm_schedules/__init__.py",
                  "logentra_server/modules/pm_schedules/versions/*.py",
                  "logentra_server/modules/pm_schedules/assets/*.js",
                  "logentra_server/modules/reliability/__init__.py",
                  "logentra_server/modules/reliability/versions/*.py",
                  "logentra_server/modules/reliability/assets/*.js",
                  "logentra_server/modules/spares/__init__.py",
                  "logentra_server/modules/spares/versions/*.py",
                  "logentra_server/modules/spares/assets/*.js"):
        assert asset in spec
    assert "APP_VERSION" in spec


def test_workflow_is_pinned_and_limits_release_permissions():
    source = (ROOT / ".github/workflows/windows-installer.yml").read_text()
    workflow = yaml.load(source, Loader=yaml.BaseLoader)
    assert workflow["on"]["push"]["tags"] == ["v*"]
    assert "tag" in workflow["on"]["workflow_dispatch"]["inputs"]
    assert "pull_request" in workflow["on"]
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["jobs"]["build"]["runs-on"] == "windows-latest"
    assert workflow["jobs"]["attach"]["permissions"] == {"contents": "write"}
    assert workflow["jobs"]["attach"]["needs"] == "build"
    assert "permissions" not in workflow["jobs"]["build"]
    steps = [step["uses"] for job in workflow["jobs"].values() for step in job["steps"] if "uses" in step]
    assert len(steps) == 4
    assert all(re.fullmatch(r"[^@]+@[0-9a-f]{40}", action) for action in steps)
    assert len(re.findall(r"uses: \S+@[0-9a-f]{40} # v\d", source)) == len(steps)
    assert "refs/tags/{0}" in source and "--clobber" in source


def test_build_requirements_are_exact_pins():
    pins = (WINDOWS / "requirements-build.txt").read_text().splitlines()
    assert all(re.fullmatch(r"[A-Za-z-]+==[\d.]+", pin) for pin in pins)
    assert {"pyinstaller", "pyinstaller-hooks-contrib"} <= {
        line.split("==")[0].lower() for line in pins
    }
