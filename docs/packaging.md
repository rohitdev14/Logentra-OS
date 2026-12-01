# Packaging Logentra OS as a desktop app

## 1. Windows per-user installer (beta)

PyInstaller builds a console app in `dist/Logentra` from
`packaging/windows/logentra.spec`. The one-folder build keeps the executable and
its bundled UI, migrations, and libraries together on disk. Inno Setup builds
`dist/installer/Logentra-OS-Setup-x64.exe` using `packaging/windows/logentra.iss`.
The launcher puts the database and attachments in `%LOCALAPPDATA%\Logentra`,
separate from the app in `%LOCALAPPDATA%\Programs\Logentra`.

On a Windows x64 development machine with Python 3.12 and Inno Setup 6.7.1,
run these commands in PowerShell from a clean checkout:

```powershell
py -3.12 -m pip install -r requirements.txt -r packaging/windows/requirements-build.txt
py -3.12 ui/build.py
py -3.12 -m PyInstaller --noconfirm --clean packaging/windows/logentra.spec
$version = py -3.12 -c "from logentra_server.branding import APP_VERSION; print(APP_VERSION)"
$iscc = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'
& $iscc "/DAppVersion=$version" packaging/windows/logentra.iss
Get-FileHash dist/installer/Logentra-OS-Setup-x64.exe -Algorithm SHA256
```

Adjust `$iscc` if Inno Setup is installed elsewhere. The
[Windows installer workflow](../.github/workflows/windows-installer.yml) builds
and smoke-tests the installer on Windows. Pull requests produce a workflow
artifact. A matching release tag, or dispatch with that tag, also attaches the
installer and checksum to the existing release.

## 2. Tauri sidecar (nicer window)

- Build the PyInstaller binary as a sidecar.
- A Tauri (Rust) shell starts the sidecar, waits for `GET /api/health`, and opens the UI in a WebView.
- Optional: leave the sidecar running in the tray so MQTT and the API stay up after the window is closed.
- The sidecar still owns the database; Grafana and other tools keep using `http://127.0.0.1:8787/api`.

pywebview is a lighter alternative if you want to stay in Python only.

## 3. Docker (always-on)

A two-service compose file (app + Postgres) is enough for a small plant server. Disable `open_browser`, set `LOGENTRA_API_KEY`, and publish port 8787 on the plant LAN only.
