#!/usr/bin/env python3
"""Assemble the self-contained Logentra OS HTML file from ui/src."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from logentra_server.branding import APP_VERSION, PRODUCT_INITIALS, PRODUCT_NAME, PRODUCT_SHORT, PRODUCT_TAGLINE, RELEASE_LABEL

SRC = ROOT / "ui" / "src"
OUT = ROOT / "ui" / "Logentra.html"
OUT2 = ROOT / "ui" / "index.html"
OUT_ALIAS = ROOT / "ui" / "Logbook.html"  # compatibility copy
PACKS = SRC / "starter_packs.json"


def main() -> None:
    packs = json.loads(PACKS.read_text(encoding="utf-8"))
    packs_js = "window.STARTER_PACKS = " + json.dumps(packs, ensure_ascii=False) + ";\n"
    css = (SRC / "styles.css").read_text(encoding="utf-8")
    xlsx = (SRC / "xlsx.js").read_text(encoding="utf-8")
    api = (SRC / "api.js").read_text(encoding="utf-8")
    modules = (SRC / "modules.js").read_text(encoding="utf-8")
    js = (SRC / "app.js").read_text(encoding="utf-8")
    admin = (SRC / "admin.js").read_text(encoding="utf-8")
    v4 = (SRC / "v4.js").read_text(encoding="utf-8")
    theme = (SRC / "theme.js").read_text(encoding="utf-8")
    shifts = (SRC / "shifts.js").read_text(encoding="utf-8")
    qr = (SRC / "qr.js").read_text(encoding="utf-8")
    v5 = (SRC / "v5.js").read_text(encoding="utf-8")
    shell = (SRC / "shell.html").read_text(encoding="utf-8")
    html = (
        shell.replace("__PRODUCT_NAME__", PRODUCT_NAME)
        .replace("__PRODUCT_SHORT__", PRODUCT_SHORT)
        .replace("__PRODUCT_INITIALS__", PRODUCT_INITIALS)
        .replace("__PRODUCT_TAGLINE__", PRODUCT_TAGLINE)
        .replace("__APP_VERSION__", APP_VERSION)
        .replace("__RELEASE_LABEL__", RELEASE_LABEL)
        .replace("__CSS__", css)
        .replace("__THEME__", theme)
        .replace("__XLSX__", xlsx)
        .replace("__PACKS__", packs_js)
        .replace("__API__", api)
        .replace("__MODULES__", modules)
        .replace("__JS__", js)
        .replace("__ADMIN__", admin)
        .replace("__V4__", v4)
        .replace("__V5__", v5)
        .replace("__QR__", qr)
        .replace("__SHIFTS__", shifts)
    )
    OUT.write_text(html, encoding="utf-8")
    OUT2.write_text(html, encoding="utf-8")
    OUT_ALIAS.write_text(html, encoding="utf-8")
    print(f"Wrote {OUT}, {OUT2} and {OUT_ALIAS} ({OUT.stat().st_size} bytes), packs={len(packs)}")


if __name__ == "__main__":
    main()
