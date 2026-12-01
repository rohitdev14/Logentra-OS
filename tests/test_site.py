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

from scripts.check_site import DOCKER_COMMANDS, GITHUB, PHONE_IMAGE, SITE, STAR_ASK, check_css, check_html, check_site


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
    ('<link rel="stylesheet" href="/Logentra-OS/assets/site.css">', "Expected a relative site URL"),
    ('<a id="star-link" href="https://github.com/rohitdev14/Logentra-OS" target="_blank">Star</a>',
     "Expected one star ask and a same-tab repository link"),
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
    assert (SITE / "guide/index.html").is_file()
    fonts = SITE / "assets/fonts"
    assert {item.name for item in fonts.glob("OFL-*.txt")} == {
        "OFL-barlow.txt", "OFL-barlow-condensed.txt", "OFL-ibm-plex-mono.txt",
    }
    faces = list(fonts.glob("*.woff2"))
    assert len(faces) == 7
    assert all(face.read_bytes().startswith(b"wOF2") for face in faces)
    assert all((SITE / name).is_file() for name in ("404.html", "robots.txt", "sitemap.xml"))
    assert (SITE / "assets/app-example.png").stat().st_size <= 150_000
    phone = (SITE / PHONE_IMAGE).read_bytes()
    assert phone.startswith(b"\x89PNG\r\n\x1a\n") and len(phone) <= 150_000
    readme = (SITE.parent / "README.md").read_text()
    before_quick_start, quick_start = readme.split("## Quick start", 1)
    assert readme.count(STAR_ASK) == 2
    assert STAR_ASK in before_quick_start
    assert quick_start.split("## Try the sample backup", 1)[0].rstrip().endswith(STAR_ASK)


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

        def do_GET(self):
            if self.path == "/Logentra-OS/foo/bar":
                self.send_response(404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write((SITE / "404.html").read_bytes())
                return
            super().do_GET()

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
        star = page.get_by_role("link", name="Star on GitHub")
        expect(star).to_have_attribute("href", GITHUB)
        assert star.evaluate("a => !a.target && !a.onclick")
        for image in page.locator(".app-example img").all():
            image.scroll_into_view_if_needed()
            assert image.evaluate("img => img.decode().then(() => img.naturalWidth)")

        tabs = page.get_by_role("tablist")
        windows = tabs.get_by_role("tab", name="Windows")
        linux = tabs.get_by_role("tab", name="Linux")
        expect(windows).to_have_attribute("aria-selected", "true")
        expect(windows).to_have_attribute("aria-controls", "install-windows")
        windows.focus()
        page.keyboard.press("ArrowRight")
        expect(tabs.get_by_role("tab", name="Mac")).to_be_focused()
        page.keyboard.press("End")
        expect(linux).to_be_focused()
        expect(linux).to_have_attribute("aria-selected", "true")
        expect(page.get_by_role("tabpanel", name="Linux")).to_be_visible()
        expect(page.locator("#install-windows")).to_be_hidden()
        assert linux.evaluate("tab => getComputedStyle(tab).outlineStyle") == "solid"
        page.keyboard.press("Home")
        expect(windows).to_be_focused()
        page.keyboard.press("ArrowLeft")
        expect(linux).to_be_focused()
        page.keyboard.press("Tab")
        expect(page.locator("#install-linux pre").first).to_be_focused()

        page.context.grant_permissions(["clipboard-read", "clipboard-write"])
        docker = page.locator("#install-linux .cmd").first
        docker.get_by_role("button", name="Copy").click()
        expect(page.locator("#install-linux .copy-status").first).to_have_text("Commands copied.")
        assert page.evaluate("navigator.clipboard.readText()") == docker.locator("pre").text_content()

        # An explicit denial exercises the selection and status fallback.
        page.evaluate("""Object.defineProperty(navigator, 'clipboard', {
            value: {writeText: () => Promise.reject(new Error('denied'))}
        })""")
        for block in page.locator("#install-linux .cmd").all():
            block.get_by_role("button", name="Copy").click()
            expect(block.locator("xpath=following-sibling::*[1]")).to_contain_text("Commands selected.")
            assert page.evaluate("window.getSelection().toString()") == block.locator("pre").text_content()
        assert page.evaluate("document.documentElement.scrollWidth") <= 320
        assert requests and all(url.startswith(site_origin + "/Logentra-OS/") for url in requests)
        assert not failures
        assert not errors
        assert page.evaluate("window.cspViolations") == []
        no_js = browser.new_page(java_script_enabled=False)
        no_js.on("request", lambda request: requests.append(request.url))
        no_js.goto(site_origin + "/Logentra-OS/")
        panes = no_js.locator(".install-pane").all()
        assert len(panes) == 3
        previous_bottom = 0
        for name, pane in zip(("Windows", "Mac", "Linux"), panes):
            expect(pane.get_by_role("heading", name=name, exact=True)).to_be_visible()
            box = pane.bounding_box()
            assert box["y"] >= previous_bottom
            previous_bottom = box["y"] + box["height"]
            blocks = pane.locator("pre").all()
            assert blocks[0].text_content().splitlines() == list(DOCKER_COMMANDS)
            expect(pane.get_by_role("button", name="Copy")).to_have_count(0)
        assert blocks[1].text_content().splitlines() == [
            *DOCKER_COMMANDS[:2], "python3 -m venv venv", "source venv/bin/activate",
            "pip install -r requirements.txt", "python run.py",
        ]
        with no_js.expect_response("**/Logentra-OS/assets/site.css") as stylesheet:
            assert no_js.goto(site_origin + "/Logentra-OS/foo/bar").status == 404
        assert stylesheet.value.status in (200, 304)
        assert all(url.startswith(site_origin + "/Logentra-OS/") for url in requests)
        browser.close()


@pytest.mark.skipif(os.getenv("PLAYWRIGHT_SKIP") == "1", reason="PLAYWRIGHT_SKIP=1")
def test_guide_at_phone_width(site_origin):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"))
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.goto(site_origin + "/Logentra-OS/")
        guide = page.get_by_role("link", name="User guide")
        expect(guide).to_have_attribute("href", "guide/")
        assert guide.evaluate("link => !link.target")
        guide.click()
        expect(page.get_by_role("heading", name="Logentra OS user guide", exact=True)).to_be_visible()
        page.get_by_role("main").get_by_role("link", name="Shift log and handover", exact=True).click()
        expect(page.get_by_role("heading", name="Try it in the demo")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth") <= 390
        screenshot = page.get_by_role("img", name="A roster crew in open mode, where members are optional.")
        screenshot.scroll_into_view_if_needed()
        assert screenshot.evaluate("image => image.decode().then(() => image.naturalWidth)")
        browser.close()
