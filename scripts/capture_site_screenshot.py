"""Capture the fictional P-101 Trends view for the project site."""
from __future__ import annotations

import io
import os
import socket
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import uvicorn
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
TODAY = "2026-11-23"
FIXED_TIME = datetime(2026, 11, 23, 17, tzinfo=timezone.utc)
OUTPUT = ROOT / "site/assets/app-example.png"


def capture(origin: str) -> bytes:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"),
            args=["--disable-gpu"],
        )
        page = browser.new_page(
            viewport={"width": 1280, "height": 800}, device_scale_factor=1,
            color_scheme="light", reduced_motion="reduce", timezone_id="UTC",
            locale="en-US",
        )
        page.clock.set_fixed_time(FIXED_TIME)
        page.add_init_script("localStorage.setItem('logentra.theme', 'light')")
        response = page.request.post(f"{origin}/api/demo")
        if not response.ok:
            raise RuntimeError(f"Demo seed failed: HTTP {response.status}")
        page.goto(origin)
        page.wait_for_function("window.Logbook?.getState()?.equipment?.length > 0")
        page.evaluate("""() => Logbook.goto('trends', {
            logEq: 'eq_p101', trendParam: 'vibration', from: '', to: ''
        })""")
        page.locator("#chart svg").wait_for()
        page.add_style_tag(content="#toast { display: none !important; }")
        page.evaluate("document.fonts.ready")
        main = page.locator("#view").bounding_box()
        if main is None:
            raise RuntimeError("Trends content has no bounding box")
        png = page.screenshot(animations="disabled", full_page=True, clip={
            "x": main["x"], "y": main["y"], "width": main["width"],
            "height": min(main["height"], 800),
        })
        browser.close()
        return png


def main() -> None:
    sys.path.insert(0, str(ROOT))
    from logentra_server.app import create_app
    from logentra_server.config import Settings

    with tempfile.TemporaryDirectory() as temporary, socket.socket() as listener:
        folder = Path(temporary)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        settings = Settings(
            database_url=f"sqlite:///{folder / 'demo.db'}",
            attachments_dir=folder / "attachments", auth_mode="open",
            open_browser=False, host="127.0.0.1", port=port,
        )
        server = uvicorn.Server(uvicorn.Config(
            create_app(settings), host="127.0.0.1", port=port, log_level="warning",
        ))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
        with patch("logentra_server.sitetime.today_local", return_value=TODAY), patch(
            "logentra_server.demo.utcnow_iso", return_value=FIXED_TIME.isoformat().replace("+00:00", "Z")
        ):
            thread.start()
            try:
                deadline = time.monotonic() + 10
                while not server.started:
                    if not thread.is_alive() or time.monotonic() >= deadline:
                        raise RuntimeError("Demo server did not start")
                    time.sleep(0.05)
                png = capture(f"http://127.0.0.1:{port}")
            finally:
                server.should_exit = True
                thread.join()

    with Image.open(io.BytesIO(png)) as image:
        optimized = io.BytesIO()
        image.save(optimized, format="PNG", optimize=True)
        if optimized.tell() > 150_000:
            raise RuntimeError("Optimized screenshot exceeds 150 KB")
        OUTPUT.write_bytes(optimized.getvalue())
        print(f"{OUTPUT.relative_to(ROOT)}: {image.width}x{image.height}, {optimized.tell():,} bytes")


if __name__ == "__main__":
    main()
