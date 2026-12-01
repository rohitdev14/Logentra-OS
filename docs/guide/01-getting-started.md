# Getting started

Install Logentra OS, open it for the first time and learn where to go for your daily work.

## Who this is for

Any role can take the tour. If you use a shared installation, your admin gives you the address and a user account.

## Before you start

Choose the Windows installer for a single Windows PC, Docker for a local install with logins, or Python to run from source. For a shared server or phone entry, ask the admin to set up [users mode over HTTPS](../v0.7/OPERATIONS.md) with `LOGENTRA_PUBLIC_HOST` set to the address users open.

## Steps

### Install on Windows

1. Download `Logentra-OS-Setup-x64.exe` and its `.sha256` file from the [latest release](https://github.com/rohitdev14/Logentra-OS/releases/latest).
2. Check the installer against the downloaded checksum, then run it. The beta installs for your Windows user without admin rights.
3. If Windows shows **Windows protected your PC**, select **More info**.
4. Select **Run anyway**.
5. Open **Logentra OS** from the Start menu. Your browser opens the address the console prints, normally `http://127.0.0.1:8787/`. The launcher tries ports 8787–8796 for the regular app and 8797–8806 for the demo.
6. Press Ctrl+C or close the console to stop Logentra.

Data is in `%LOCALAPPDATA%\Logentra`. The uninstaller keeps it unless you answer Yes when asked to remove it.

### Install with Docker

1. Start Docker on Windows, Mac or Linux.
2. Run these commands in a terminal.

```sh
git clone https://github.com/rohitdev14/Logentra-OS.git
cd Logentra-OS
docker compose up -d
docker compose exec app python run.py create-admin --username admin
```

3. Set a password when prompted.
4. Open loopback address `http://127.0.0.1:8787/` on this machine and sign in.

### Run with Python

1. Download or clone the repository.
2. Open a terminal in the repository, create and activate a Python virtual environment, then install `requirements.txt`.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1`.

3. Run `python run.py` for open mode. The default database is `data/logentra.db`, and you open `http://127.0.0.1:8787/` on the same computer.
4. To use logins, set `LOGENTRA_AUTH_MODE=users` in your environment.
5. Run `python run.py create-admin --username admin` to create the first account.
6. Run `python run.py` again with the same users-mode setting.

### Open the demo

1. In Windows, open **Logentra OS demo (fictional data)** from the Start menu. In Python, use `python run.py --demo` with the default local configuration.
2. Check for **Demo data — fictional**. This session uses a separate database that is discarded when you stop it.

![Dashboard with the fictional demo banner and tiles.](images/01-dashboard.png)

### Sign in

1. Enter your **Username** and **Password** if prompted.
2. Select **Sign in**.

![The users-mode sign-in screen.](images/01-login.png)

Open mode opens straight to the app. The sidebar footer shows Local user / Open mode. Shift actions ask for **Your name**.

### Take a ten-minute tour

1. On **Dashboard**, see **Equipment**, **Open work orders**, **Out-of-range alerts** and **Pending approvals**. **+ New work order** takes you to the board. There, select **+ New work order** again to open the form. Use **Review** or **Open approvals** in **My approvals queue**.
2. Select **Equipment** under **Operations** and find P-101 with **Search**.
3. Select **Logs** to open **Log book**. Choose P-101 in **Equipment** to see recent readings.
4. Select **Trends** to see the chart. From **Dashboard**, **Open in trends** takes you there. **Recent alerts** has a **View all** shortcut.
5. Select **Work orders** to find jobs by status.
6. Select **Shift log** and **Handover** to see where shift notes and sign-off live. Follow [Try it in the demo](05-shift-log-and-handover.md#try-it-in-the-demo) to add a roster.
7. Open **Records** for checklists and **Approvals** for document reviews.
8. Look under **Admin** for setup pages. In the top bar, try **Help**, which opens the online guide in a new tab.

![The Operations and Admin menus in the sidebar.](images/01-sidebar.png)

## What happens next

The top bar also has a **Search** box for tags, work orders and documents, your site, API status, the theme toggle and **API docs**. In users mode, **Profile** and **Sign out** are available. **Settings** depends on your access.

## Common mistakes

- If the sign-in screen says your session expired, enter your username and password to continue.
- If a menu is missing, check with your admin. **Shift log**, **Handover**, **Approvals** and several **Admin** pages depend on permissions.
- If you see **Set your site timezone so log times are shown correctly**, use **Settings** to set the time zone or **Dismiss** to close the banner.
- Use the demo shortcut or `python run.py --demo` for practice. **Load fictional demo** on **Backup** replaces the current data with fictional demo data.
- **Help** needs internet access. Read the offline Markdown guide in the download's `docs/guide/` folder, available in the source archive.

## Not in the app yet

Phone access is unavailable with the Windows desktop app and other open-mode installs. Open mode binds to loopback. For phone access, use a network-reachable HTTPS server in users mode.

Next: [Admin setup](02-admin-setup.md) · [Back to the guide](README.md)
