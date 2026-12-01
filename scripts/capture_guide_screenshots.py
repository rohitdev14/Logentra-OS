"""Capture the user guide against disposable instances of the real app."""
from __future__ import annotations

import argparse
import io
import os
import re
import socket
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from secrets import token_urlsafe
from unittest.mock import patch

import uvicorn
from PIL import Image
from playwright.sync_api import expect, sync_playwright

if __package__:
    from .build_guide import IMAGE, IMAGE_LIMIT, ROOT, TOTAL_LIMIT
    from .capture_site_screenshot import FIXED_TIME, TODAY
else:
    from build_guide import IMAGE, IMAGE_LIMIT, ROOT, TOTAL_LIMIT
    from capture_site_screenshot import FIXED_TIME, TODAY
    sys.path.insert(0, str(ROOT))

from logentra_server.app import create_app
from logentra_server.config import Settings
from logentra_server.demo_mode import _temporary_parent, isolated_settings, seed_demo

SOURCE = ROOT / "docs/guide"
USERNAME = "training-admin"
PASSWORD = token_urlsafe(18)
SHIFT_NAMES = (
    "02-add-area", "05-pattern", "05-crews", "05-roster-assign-crew", "05-shift-entry",
    "05-sign-off", "05-handover-review", "05-return", "05-handover-history",
    "05-escalation", "05-categories",
)
OPEN_NAMES = (
    "01-dashboard", "01-sidebar", "02-sites", "02-equipment", "03-parameters", "03-entry",
    "03-history", "03-trends", "03-annotation", "03-auto-rules", "03-import", "04-print-tags", "06-board",
    "06-new-work-order", "06-detail", "07-template", "07-record", "07-punch", "08-approvals",
    "08-document", "08-routes", "09-storage", "10-backup",
)
USERS_NAMES = (
    "01-login", "02-users", "04-phone-login", "04-phone-entry", "04-phone-work-order", "04-phone-sessions",
)
NAMES = frozenset(OPEN_NAMES + SHIFT_NAMES + USERS_NAMES)


@contextmanager
def demo_server(*, users=False):
    with tempfile.TemporaryDirectory(prefix="logentra-guide-", dir=_temporary_parent()) as directory, socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        preferences = Settings(host="127.0.0.1", port=port, open_browser=False)
        settings = isolated_settings(preferences, Path(directory))
        if users:
            settings = settings.model_copy(update={
                "auth_mode": "users",
                "bootstrap_admin_username": USERNAME,
                "bootstrap_admin_password": PASSWORD,
            })
        server = uvicorn.Server(uvicorn.Config(create_app(settings), log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
        with patch("logentra_server.sitetime.today_local", return_value=TODAY), patch(
            "logentra_server.demo.utcnow_iso", return_value=FIXED_TIME.isoformat().replace("+00:00", "Z")
        ):
            seed_demo(settings)
            thread.start()
            try:
                deadline = time.monotonic() + 15
                while not server.started:
                    if not thread.is_alive() or time.monotonic() >= deadline:
                        raise RuntimeError("Demo server did not start")
                    time.sleep(0.05)
                yield f"http://127.0.0.1:{port}"
            finally:
                server.should_exit = True
                thread.join()


def new_page(browser, *, phone=False, instant=FIXED_TIME):
    page = browser.new_page(
        viewport={"width": 390, "height": 844} if phone else {"width": 1360, "height": 950},
        device_scale_factor=1, color_scheme="light", reduced_motion="reduce",
        timezone_id="UTC", locale="en-US", is_mobile=phone, has_touch=phone,
    )
    page.set_default_timeout(8000)
    page.clock.set_fixed_time(instant)
    page.add_init_script("localStorage.setItem('logentra.theme', 'light')")
    return page


def button(host, name):
    if name in {"Approvals", "Handover", "Work orders"}:
        return host.locator(".sidebar").get_by_role("button", name=re.compile(rf"^{name}( \d+)?$"))
    return host.get_by_role("button", name=name, exact=True)


def heading(host, name):
    return host.get_by_role("heading", name=name, exact=True)


def capture_png(page, target, *, height=820):
    """Clip the target to the available viewport before lossless PNG optimisation."""
    if not page.locator("#guide-capture-style").count():
        page.evaluate("""() => {
            const style = document.createElement('style');
            style.id = 'guide-capture-style';
            style.textContent = '#toast { visibility: hidden !important }'
                + '.topbar, .demo-banner { position: static !important }'
                + 'main#view { flex: 0 0 auto !important }';
            document.head.append(style);
        }""")
    page.evaluate("document.fonts.ready")
    target.evaluate("element => element.scrollIntoView({block: 'start'})")
    bounds = target.bounding_box()
    if bounds is None:
        raise RuntimeError("Screenshot target has no bounding box")
    x = max(0, round(bounds["x"]))
    y = max(0, round(bounds["y"]))
    png = page.screenshot(animations="disabled", clip={
        "x": x, "y": y,
        "width": min(round(bounds["width"]), page.viewport_size["width"] - x),
        "height": min(round(bounds["height"]), page.viewport_size["height"] - y, height),
    })
    with Image.open(io.BytesIO(png)) as image:
        optimized = io.BytesIO()
        image.save(optimized, format="PNG", optimize=True)
        if optimized.tell() > IMAGE_LIMIT:
            optimized = io.BytesIO()
            image.convert("RGB").quantize(colors=192).save(optimized, format="PNG", optimize=True)
        return optimized.getvalue()


def roster_walkthrough(page, origin, shot, *, return_first=False):
    """Exercise the guide's open-mode roster, log, sign-off and acknowledgement steps."""
    now = datetime.now(timezone.utc)
    first = (now - timedelta(minutes=2)).replace(second=0, microsecond=0)
    periods = (("A", "Outgoing", first), ("B", "Incoming", first + timedelta(minutes=30)))
    page.clock.set_fixed_time(now)
    page.goto(origin)
    expect(page.locator("#dash-chart svg")).to_be_visible()
    button(page, "Shifts & rosters").click()
    admin = page.locator("#shift-admin-content")
    site = page.locator("#shift-view").get_by_role("combobox", name="Site", exact=True)
    expect(site.locator("option:checked")).to_have_text("Northbrook Works")
    expect(button(page, "Shift pattern")).to_have_attribute("aria-pressed", "true")
    pattern = admin.locator("#new-pattern")
    pattern.get_by_label("Pattern name").fill("Training")
    pattern.get_by_label("IANA timezone").fill("UTC")
    button(pattern, "Create pattern").click()
    definition = admin.locator("#new-definition")
    for code, name, start in periods:
        definition.get_by_label("Code").fill(code)
        definition.get_by_label("Shift name").fill(name)
        definition.get_by_label("Start time").fill(start.strftime("%H:%M"))
        definition.get_by_label("Duration in minutes").fill("30")
        button(definition, "Add shift").click()
        expect(admin.get_by_role("cell", name=name, exact=True)).to_be_visible()
    shot("05-pattern", page, admin)

    button(page, "Crews").click()
    admin.get_by_label("Crew name").fill("Training crew")
    button(admin, "Create crew").click()
    expect(admin.get_by_role("combobox", name="Crew", exact=True)).to_be_visible()
    shot("05-crews", page, admin)

    button(page, "Roster").click()
    assign = admin.locator("#roster-assign")
    for _, name, start in periods:
        assign.get_by_label("Date", exact=True).fill(start.date().isoformat())
        assign.get_by_role("combobox", name="Shift", exact=True).select_option(label=name)
        assign.get_by_role("combobox", name="Area", exact=True).select_option(label="Whole site")
        assign.get_by_role("combobox", name="Crew", exact=True).select_option(label="Training crew")
        button(assign, "Save roster entry").click()
        expect(admin.get_by_role("cell", name=name, exact=True)).to_be_visible()
    grid = admin.locator("#roster-range")
    grid.get_by_label("From", exact=True).fill(first.date().isoformat())
    grid.get_by_label("To", exact=True).fill(periods[-1][2].date().isoformat())
    button(grid, "Show roster").click()
    expect(admin.get_by_role("cell", name="Incoming", exact=True)).to_be_visible()
    shot("05-roster-assign-crew", page, admin)

    button(admin, "Add area").click()
    area = page.get_by_role("dialog").filter(has=heading(page, "Add roster area"))
    area.get_by_label("Area name").fill("Utilities")
    shot("02-add-area", page, area)
    button(area, "Save").click()
    expect(area).to_be_hidden()

    button(page, "Handover & escalation").click()
    expect(admin.get_by_label("Acknowledge within (minutes)")).to_have_value("30")
    shot("05-escalation", page, admin)
    button(page, "Log categories").click()
    expect(heading(admin, "Add category")).to_be_visible()
    shot("05-categories", page, admin)

    button(page, "Shift log").click()
    composer = page.locator("#shift-entry-form")
    composer.get_by_label("Your name").fill("Outgoing lead")
    composer.get_by_label("Title").fill("Cooling pump inspection")
    composer.get_by_label("Shift entry").fill("Check the guard on P-101 during the next round.")
    composer.get_by_role("combobox", name="Category", exact=True).select_option(label="Safety")
    composer.get_by_role("combobox", name="Severity", exact=True).select_option("high")
    composer.get_by_label("Add to handover").check()
    shot("05-shift-entry", page, composer.locator(".."))
    button(composer, "Add entry").click()
    expect(page.locator(".shift-timeline").get_by_text("Cooling pump inspection")).to_be_visible()
    summary = page.get_by_label("Outgoing summary")
    summary.fill("Check P-101 on the next round.")
    shot("05-sign-off", page, page.locator("aside.shift-handover"))
    sign = page.locator("#shift-sign-form")
    sign.get_by_label("Your name").fill("Outgoing lead")
    button(sign, "Sign off and hand over").click()
    ack = page.locator("#shift-ack-form")
    expect(button(ack, "Acknowledge")).to_be_visible()
    if return_first:
        ack.get_by_label("Your name").fill("Incoming lead")
        returned = page.locator("#shift-return-form")
        returned.get_by_label("Return to outgoing lead · reason required").fill("Include the inspection result.")
        shot("05-return", page, returned)
        button(returned, "Return handover").click()
        button(page, "Open shift log").click()
        sign.get_by_label("Your name").fill("Outgoing lead")
        summary.fill("P-101 guard is in place. Check it again on your next round.")
        button(sign, "Sign off and hand over").click()
    seen = button(page, "Mark seen")
    expect(seen.first).to_be_visible()
    for remaining in range(seen.count(), 0, -1):
        ack.get_by_label("Your name").fill("Incoming lead")
        seen.first.click()
        expect(seen).to_have_count(remaining - 1)
    shot("05-handover-review", page, page.locator("#shift-view"))
    ack.get_by_label("Your name").fill("Incoming lead")
    button(ack, "Acknowledge").click()
    expect(page.get_by_text("Unseen at acknowledgement · 0", exact=True)).to_be_visible()
    button(page, "Handover").click()
    expect(button(page, "Open handover").first).to_be_visible()
    shot("05-handover-history", page, page.locator("#shift-view"))


def open_screens(page, origin, shot):
    page.goto(origin)
    view = page.locator("#view")
    expect(page.get_by_text("Demo data — fictional", exact=True)).to_be_visible()
    expect(view.locator("#dash-chart svg")).to_be_visible()
    shot("01-dashboard", page, page.locator("#demo-banner").locator(".."), height=680)
    shot("01-sidebar", page, page.locator(".sidebar"))

    button(page, "Settings").click()
    sites = page.locator("#site-settings")
    expect(sites.get_by_label("Site name")).to_be_visible()
    shot("02-sites", page, sites.locator(".."))

    button(page, "Equipment").click()
    shot("02-equipment", page, view)
    button(view.get_by_role("row", name=re.compile("P-101")), "Logs params").click()
    modal = page.locator(".modal").filter(visible=True)
    expect(modal.get_by_text("Log parameters for P-101")).to_be_visible()
    shot("03-parameters", page, modal)
    button(modal, "Cancel").click()

    button(page, "Logs").click()
    view.get_by_role("combobox", name="Equipment", exact=True).select_option("eq_p101")
    entry = view.get_by_label("Entered by").locator("xpath=ancestor::*[contains(@class, 'card')][1]")
    shot("03-entry", page, entry)
    history = view.get_by_role("heading", name=re.compile(r"^History")).locator(
        "xpath=ancestor::*[contains(@class, 'card')][1]")
    shot("03-history", page, history, height=490)
    button(view, "View trends").click()
    view.locator("#tr-param").select_option("vibration")
    unacknowledged = view.get_by_role("button", name=re.compile("unacknowledged; click to add a note")).first
    expect(unacknowledged).to_be_visible()
    shot("03-trends", page, view, height=635)
    unacknowledged.press("Enter")
    expect(modal.get_by_role("heading", name=re.compile("annotation"))).to_be_visible()
    shot("03-annotation", page, modal)
    button(modal, "Cancel").click()

    button(page, "Work orders").click()
    expect(button(view, "+ New work order")).to_be_visible()
    shot("06-board", page, view)
    button(view, "+ New work order").click()
    expect(heading(view, "New work order")).to_be_visible()
    shot("06-new-work-order", page, view)
    button(page, "Work orders").click()
    view.locator(".wocard").first.click()
    expect(button(view, "Save changes")).to_be_visible()
    shot("06-detail", page, view)
    button(page, "Work orders").click()
    button(view, "Auto-create rules").click()
    expect(button(view, "Add rule")).to_be_visible()
    shot("03-auto-rules", page, view)

    button(page, "Import").click()
    view.locator("#im-file").set_input_files({
        "name": "equipment.csv", "mimeType": "text/csv",
        "buffer": b"Tag,Category,Description\nP-105,Pump,Training pump\n",
    })
    expect(heading(view, "Column mapping")).to_be_visible()
    shot("03-import", page, view)

    button(page, "Equipment").click()
    button(view, "QR tags").click()
    view.get_by_role("checkbox", name="Select P-101", exact=True).check()
    expect(page.frame_locator('iframe[title="Label sheet preview"]').locator(".label").first).to_contain_text("P-101")
    shot("04-print-tags", page, view)

    button(page, "Templates").click()
    expect(heading(view, "Items (rows)")).to_be_visible()
    shot("07-template", page, view)
    button(page, "Records").click()
    view.locator('[data-act="rec-open"][data-id="rec_demo_2"]').first.click()
    punches = heading(view, "Punch list")
    expect(punches).to_be_visible()
    shot("07-record", page, punches.locator("xpath=ancestor::div[contains(@class, 'card')][1]"))
    button(view, "Add punch").click()
    expect(heading(modal, "Add punch")).to_be_visible()
    shot("07-punch", page, modal)
    button(modal, "Cancel").click()

    button(page, "Approvals").click()
    document = button(view, "P-101 Commissioning Test Sheet — Rev B")
    expect(document).to_be_visible()
    shot("08-approvals", page, view)
    document.click()
    expect(heading(view, "Comment thread")).to_be_visible()
    shot("08-document", page, view)
    button(page, "Approval routes").click()
    button(view, "New route").click()
    expect(heading(modal, "New route")).to_be_visible()
    shot("08-routes", page, modal)
    button(modal, "Cancel").click()

    button(page, "Backup").click()
    expect(heading(view, "Attachment storage")).to_be_visible()
    shot("09-storage", page, view.locator("#qr-storage"))
    shot("10-backup", page, heading(view, "Backup").locator("xpath=ancestor::div[contains(@class,'card')][1]"))


def sign_in(page):
    page.get_by_label("Username", exact=True).fill(USERNAME)
    page.get_by_label("Password", exact=True).fill(PASSWORD)
    button(page, "Sign in").click()


def users_screens(browser, origin, shot):
    desktop = new_page(browser)
    desktop.goto(origin)
    expect(button(desktop, "Sign in")).to_be_visible()
    shot("01-login", desktop, desktop.locator(".login-card"))
    sign_in(desktop)
    button(desktop, "Users & roles").click()
    view = desktop.locator("#view")
    expect(heading(view, "Users and roles")).to_be_visible()
    shot("02-users", desktop, heading(view, "Users").locator("xpath=ancestor::div[contains(@class,'card')][1]"))
    code = desktop.evaluate("""async () =>
        (await LogbookAPI.issueQRCodes(['eq_p101'], false)).codes.eq_p101
    """)

    phone = new_page(browser, phone=True)
    phone.goto(f"{origin}/q/{code}")
    expect(heading(phone, "Sign in to log readings")).to_be_visible()
    shot("04-phone-login", phone, phone.locator("body"))
    sign_in(phone)
    phone.get_by_label("Vibration", exact=True).fill("6.2")
    phone.get_by_label("Note (optional)", exact=True).fill("Check P-101 during the next round.")
    expect(phone.get_by_text("Out of range", exact=True).last).to_be_visible()
    shot("04-phone-entry", phone, phone.locator("body"))
    button(phone, "Save 1 reading").click()
    expect(heading(phone, "Readings saved")).to_be_visible()
    button(phone, "Raise work order").click()
    expect(button(phone, "Create work order")).to_be_visible()
    shot("04-phone-work-order", phone, phone.locator("body"))

    button(desktop, "Profile").click()
    expect(button(view, "Sign out")).to_be_visible()
    shot("04-phone-sessions", desktop, view)


def write_shot(path, page, locator, **options):
    data = capture_png(page, locator, **options)
    if len(data) > IMAGE_LIMIT:
        raise RuntimeError(f"{path.name} exceeds the {IMAGE_LIMIT:,} byte limit ({len(data):,})")
    path.write_bytes(data)
    print(f"{path.name}: {len(data):,} bytes", flush=True)


def capture(selected, directory):
    produced = set()

    def shot(name, page, locator, **options):
        if name in selected:
            write_shot(directory / f"{name}.png", page, locator, **options)
            produced.add(name)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"), args=["--disable-gpu"],
        )
        if selected.intersection(OPEN_NAMES):
            with demo_server() as origin:
                open_screens(new_page(browser), origin, shot)
        if selected.intersection(SHIFT_NAMES):
            with demo_server() as origin:
                roster_walkthrough(new_page(browser), origin, shot, return_first=True)
        if selected.intersection(USERS_NAMES):
            with demo_server(users=True) as origin:
                users_screens(browser, origin, shot)
        browser.close()

    if produced != selected:
        raise RuntimeError(f"Missing screenshots: {sorted(selected - produced)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", metavar="NAME-PREFIX", default="")
    parser.add_argument("--out", type=Path, default=SOURCE / "images")
    args = parser.parse_args()
    selected = {name for name in NAMES if name.startswith(args.only)}
    if not selected:
        parser.error(f"No screenshot matches {args.only!r}")
    referenced = {
        Path(match[2]).stem for path in SOURCE.glob("*.md")
        for line in path.read_text(encoding="utf-8").splitlines()
        if (match := IMAGE.fullmatch(line))
    }
    if referenced - NAMES:
        parser.error(f"Markdown references screenshots outside the manifest: {sorted(referenced - NAMES)}")

    if args.out.resolve().is_relative_to((ROOT / "data").resolve()):
        parser.error("Screenshot output must be outside the app data directory")
    args.out.mkdir(parents=True, exist_ok=True)
    manifest = args.out / ".guide-screenshots"
    previous = set(manifest.read_text(encoding="utf-8").splitlines()) if manifest.exists() else set()
    with tempfile.TemporaryDirectory(prefix="capture-", dir=args.out) as staging:
        staging = Path(staging)
        capture(selected, staging)
        stale = {name for name in previous - NAMES if re.fullmatch(r"[a-z0-9-]+", name)}
        replacing = {f"{name}.png" for name in stale | selected}
        total = sum(path.stat().st_size for path in args.out.glob("*.png") if path.name not in replacing)
        total += sum(path.stat().st_size for path in staging.glob("*.png"))
        if total > TOTAL_LIMIT:
            raise RuntimeError(f"Guide screenshots exceed the {TOTAL_LIMIT:,} byte limit ({total:,})")
        for name in sorted(stale):
            (args.out / f"{name}.png").unlink(missing_ok=True)
        for path in sorted(staging.glob("*.png")):
            path.replace(args.out / path.name)
    owned = (previous & NAMES) | selected
    manifest.write_text("".join(f"{name}\n" for name in sorted(owned)), encoding="utf-8")
    print(f"Total: {total:,} bytes")


if __name__ == "__main__":
    main()
