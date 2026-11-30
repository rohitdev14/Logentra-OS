"""Validate the Pages source and its browser behavior under the project prefix."""
from __future__ import annotations

import os
import re
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml
from playwright.sync_api import expect, sync_playwright

from scripts.check_site import SITE, check_css, check_html, check_site


def test_site_source():
    assert check_site() == []


@pytest.mark.parametrize(("source", "message"), [
    ('<link rel="stylesheet" href="https://fonts.googleapis.com/css2">', "Disallowed URL"),
    ('<script src="//cdn.example/demo.js"></script>', "Disallowed URL"),
    ('<p style="color:red">Text</p>', "Inline style"),
    ('<script src="assets/demo.js">alert(1)</script>', "Inline <script> body"),
    ('<img src="assets/app-example.png" width="10" height="10">', "Image needs alt"),
    ('<p>The records are <strong>tamper-proof</strong>.</p>', "Forbidden claim"),
    ('<a href="https://github.com/rohitdev14/Logentra-OS-other">Link</a>', "Disallowed URL"),
    ('<img srcset="assets/app-example.png 1x, //cdn.example/img.png 2x">', "Disallowed URL"),
    ('<link href="missing.css">', "Missing target"),
    ('<p id="dup">One</p><p id="dup">Two</p>', "Duplicate ID"),
])
def test_invalid_html(source, message):
    assert any(message in issue for issue in check_html(source, SITE / "index.html", SITE))


@pytest.mark.parametrize("source", [
    '@import "https://cdn.example/style.css";',
    '@import url(//cdn.example/style.css);',
    'body { background: url("https://cdn.example/image.png"); }',
])
def test_external_css(source):
    assert any("Disallowed URL" in issue for issue in check_css(source, SITE / "assets/site.css", SITE))


def test_site_assets():
    fonts = SITE / "assets/fonts"
    assert {item.name for item in fonts.glob("OFL-*.txt")} == {
        "OFL-barlow.txt", "OFL-barlow-condensed.txt", "OFL-ibm-plex-mono.txt",
    }
    faces = list(fonts.glob("*.woff2"))
    assert len(faces) == 7
    assert all(face.read_bytes().startswith(b"wOF2") for face in faces)
    assert all((SITE / name).is_file() for name in ("404.html", "robots.txt", "sitemap.xml"))
    assert (SITE / "assets/app-example.png").stat().st_size <= 150_000


def test_pages_workflow():
    workflow = yaml.safe_load((SITE.parent / ".github/workflows/pages.yml").read_text())
    jobs = workflow["jobs"]
    assert workflow["permissions"] == {"contents": "read"}
    assert jobs["build"]["permissions"] == {"contents": "read"}
    assert jobs["deploy"]["permissions"] == {"pages": "write", "id-token": "write"}
    assert jobs["deploy"]["if"] == "github.event_name != 'pull_request'"
    assert jobs["deploy"]["needs"] == "build"
    actions = {}
    for name, job in jobs.items():
        for step in job["steps"]:
            if "uses" in step:
                action, sha = step["uses"].split("@")
                assert re.fullmatch(r"[0-9a-f]{40}", sha)
                actions[action] = name
                if action == "actions/upload-pages-artifact":
                    assert step["if"] == "github.event_name != 'pull_request'"
                    assert step["with"]["path"] == "site"
    assert actions == {
        "actions/checkout": "build", "actions/upload-pages-artifact": "build",
        "actions/deploy-pages": "deploy",
    }


@pytest.fixture
def site_origin(tmp_path: Path):
    (tmp_path / "Logentra-OS").symlink_to(SITE, target_is_directory=True)

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args):
            super().__init__(*args, directory=str(tmp_path))

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.skipif(os.getenv("PLAYWRIGHT_SKIP") == "1", reason="PLAYWRIGHT_SKIP=1")
def test_site_browser(site_origin):
    requests, failures, errors = [], [], []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"), headless=True, args=["--disable-gpu"],
        )
        page = browser.new_page(viewport={"width": 320, "height": 640}, reduced_motion="reduce")
        page.on("request", lambda request: requests.append(request.url))
        page.on("requestfailed", lambda request: failures.append(request.url))
        page.on("response", lambda response: failures.append(response.url) if response.status >= 400 else None)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
        page.add_init_script("""window.cspViolations = [];
          document.addEventListener('securitypolicyviolation', event => {
            window.cspViolations.push(event.violatedDirective);
          });""")
        page.goto(site_origin + "/Logentra-OS/")
        page.evaluate("document.fonts.ready")
        for font in ('700 1rem "Barlow Condensed"', '400 1rem Barlow', '400 1rem "IBM Plex Mono"'):
            assert page.evaluate("font => document.fonts.check(font)", font)
        expect(page.locator(".badge")).to_have_text("Example data")
        page.keyboard.press("Tab")
        expect(page.get_by_role("link", name="Skip to content")).to_be_focused()
        page.keyboard.press("Enter")
        expect(page.locator("main")).to_be_focused()
        page.get_by_role("button", name="6.2", exact=True).click()
        page.keyboard.press("Enter")
        result = page.locator("#result")
        expect(result).to_contain_text("Out of range")
        assert "WO-" not in result.inner_text()
        expect(page.get_by_role("img", name=re.compile("Latest vibration reading 6.2"))).to_be_visible()
        reading = page.get_by_label("New reading (mm/s)")
        reading.fill("2,1")
        page.get_by_role("button", name="Log reading").click()
        expect(result).to_contain_text("Within limits")
        reading.fill("2.1x")
        reading.press("Enter")
        expect(result).to_contain_text("Enter a number between 0 and 10")
        page.get_by_role("button", name="Start over").click()
        expect(reading).to_have_value("2.1")
        page.locator(".app-example img").scroll_into_view_if_needed()
        assert page.locator(".app-example img").evaluate("img => img.decode().then(() => img.naturalWidth)")
        assert page.evaluate("document.documentElement.scrollWidth") <= 320
        assert requests and all(url.startswith(site_origin + "/Logentra-OS/") for url in requests)
        assert not failures
        assert not errors
        assert page.evaluate("window.cspViolations") == []
        browser.close()
