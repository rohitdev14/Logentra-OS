"""Check the guide sources, generated Pages output and the demo walkthrough."""
from __future__ import annotations

import os
import re
import struct
from html import unescape
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

from scripts.build_guide import ROOT, Guide, GuideError, sync_output
from scripts.check_site import CLAIMS, GITHUB, PAGES, png_size

WORKFLOWS = (
    "01-getting-started", "02-admin-setup", "03-readings-and-logs", "04-qr-tags-and-phone-entry",
    "05-shift-log-and-handover", "06-work-orders", "07-records-and-punch-list",
    "08-approvals-and-audit-trail", "09-documents-and-attachments", "10-exports-api-and-connectors",
    "12-notifications",
)
QUICK_STARTS = tuple(f"quick-start-{role}" for role in ("operator", "shift-lead", "supervisor", "admin"))
HEADINGS = ["Who this is for", "Before you start", "Steps", "What happens next", "Common mistakes"]
LABELS_OUTSIDE_SOURCE = {
    "Logentra OS", "Logentra OS demo (fictional data)", "Windows protected your PC", "More info",
    "Run anyway", "admin", "supervisor", "technician", "viewer", "ingest",
    # These visible labels combine a variable count or category with source strings.
    "Add photo (0 of 3)", "Save 1 reading", "Load Pump defaults", "Save as defaults for Pump",
    # The work order status selector replaces underscores with spaces.
    "in progress", "on hold",
    # The parenthetical is separately marked up within the phone label.
    "Note (optional)",
}
FAB_NAMES = re.compile(r"\b(?:Global\s*Foundries|TSMC|Intel|Samsung|Micron|UMC|SMIC)\b", re.I)


@pytest.fixture
def source(tmp_path):
    folder = tmp_path / "docs/guide"
    (folder / "images").mkdir(parents=True)
    (folder / "README.md").write_text("# Home\n\n[Step](step.md#target)\n")
    (folder / "step.md").write_text("# Step\n\n## Target\n")
    return folder


def build(source):
    return Guide(source.parent.parent).build()


def test_render(source):
    sample = source.parent / "example.md"
    sample.write_text("# Example\n\n## Some heading\n")
    image = source / "images/example.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 390, 844))
    with (source / "README.md").open("a") as handle:
        handle.write("""
2 < 3 & **bold**. Example: `<script>`.

> Watch the site time.

1. First
   - Detail
2. Second

| Field | Value |
| --- | --- |
| Name | P-101 |

```sh
echo '<script>'
```

![A & B](images/example.png)

[Repo file](../example.md#some-heading)
""")
    output = build(source)
    html = output[Path("index.html")].decode()
    assert 'href="step.html#target"' in html
    assert f'href="{GITHUB}/blob/main/docs/example.md#some-heading"' in html
    assert "2 &lt; 3 &amp; <strong>bold</strong>" in html
    assert "<code>&lt;script&gt;</code>" in html
    assert "<pre><code>echo &#x27;&lt;script&gt;&#x27;</code></pre>" in html
    assert "<ol>\n<li>First\n<ul>\n<li>Detail</li>" in html
    assert '<th scope="col">Field</th><th scope="col">Value</th>' in html
    assert "<blockquote><p>Watch the site time.</p></blockquote>" in html
    assert '<figure><img src="images/example.png" alt="A &amp; B" width="390" height="844"' in html
    assert png_size(image) == (390, 844)
    assert output == build(source)
    target = source.parent.parent / "site/guide"
    assert sync_output(target, output, check=True)
    sync_output(target, output, check=False)
    assert not sync_output(target, output, check=True)


@pytest.mark.parametrize(("line", "error"), [
    ("<script>doSomething()</script>", "raw HTML"),
    ("Words with <em>raw markup</em>", "raw HTML"),
    ("A *stray* italic word", "Unsupported Markdown"),
    ("[Missing](absent.md)", "Missing page"),
    ("[Missing](step.md#missing)", "Missing anchor"),
    ("[Missing](#missing)", "Missing anchor"),
    ("![Missing](images/absent.png)", "Missing image"),
    ("[External](https://example.org/)", "Disallowed external"),
    (f"[Look-alike]({GITHUB}-other)", "Disallowed external"),
    ("[External](//example.org/)", "Disallowed external"),
])
def test_reject_invalid(source, line, error):
    (source / "README.md").write_text(f"# Home\n\n{line}\n")
    with pytest.raises(GuideError, match=error):
        build(source)


def test_external_allowlist(source):
    links = (f"{GITHUB}/releases/latest", f"{PAGES}/guide/")
    (source / "README.md").write_text("# Home\n\n" + "\n".join(f"[Project]({url})" for url in links))
    html = build(source)[Path("index.html")].decode()
    assert all(f'href="{url}"' in html for url in links)


def test_committed_guide():
    guide = Guide(ROOT)
    assert set(guide.pages) == {f"{name}.md" for name in (*WORKFLOWS, *QUICK_STARTS, "README", "glossary")}
    assert not sync_output(ROOT / "site/guide", guide.build(), check=True)
    assert "13-failure-codes-and-reliability.md" in guide.published_pages
    for name in (*WORKFLOWS, "13-failure-codes-and-reliability"):
        page = guide.published_pages[f"{name}.md"]
        headings = re.findall(r"^## (.*)$", "\n".join(page.lines), re.M)
        assert headings in (HEADINGS, [*HEADINGS, "Not in the app yet"]), name
        assert any(line.startswith("Next: ") for line in page.lines), name
        assert any("](README.md)" in line for line in page.lines), name
    for name in QUICK_STARTS:
        text = "\n".join(guide.pages[f"{name}.md"].lines)
        sections = set(re.findall(r"\]\((\d[^#)]+\.md#[^)]+)\)", text))
        assert len(sections) >= 3, name
        assert 5 <= len(re.findall(r"^\d+\. ", text, re.M)) <= 8, name


def test_labels_and_claims():
    ui = ROOT / "ui/src"
    server = ROOT / "logentra_server"
    sources = [*ui.glob("*.js"), ui / "shell.html", server / "qr_phone.py",
               server / "routers/qr.py", server / "templates/qr_phone.html",
               *server.glob("modules/*/assets/*.js")]
    labels = unescape("\n".join(path.read_text(encoding="utf-8") for path in sources))
    unknown = []
    for path in sorted((ROOT / "docs/guide").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        assert not CLAIMS.search(text), path
        assert not FAB_NAMES.search(text), path
        for label in set(re.findall(r"\*\*([^*\n]+)\*\*", text)):
            if label not in labels and label not in LABELS_OUTSIDE_SOURCE:
                unknown.append(f"{path.name}: {label}")
    assert not unknown, "\n".join(sorted(unknown))


@pytest.mark.skipif(os.getenv("PLAYWRIGHT_SKIP") == "1", reason="PLAYWRIGHT_SKIP=1")
def test_demo_roster_walkthrough(tmp_path):
    from scripts.capture_guide_screenshots import demo_server, new_page, roster_walkthrough, write_shot

    def shot(name, page, locator, **options):
        if name == "05-handover-review":
            write_shot(tmp_path / f"{name}.png", page, locator, **options)

    with demo_server() as origin, sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("LOGENTRA_TEST_BROWSER_CHANNEL"))
        page = new_page(browser)
        roster_walkthrough(page, origin, shot)
        help_link = page.get_by_role("link", name="Help", exact=True)
        expect(help_link).to_have_attribute("href", f"{PAGES}/guide/")
        expect(help_link).to_have_attribute("target", "_blank")
        expect(help_link).to_have_attribute("rel", "noopener")
        browser.close()
    assert (tmp_path / "05-handover-review.png").is_file()
