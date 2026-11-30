# Project site

Run `python scripts/check_site.py` from the repository root to check the Pages source. To preview it, run `python -m http.server 8000 --bind 127.0.0.1 --directory site` and open `http://127.0.0.1:8000/`.

## Regenerate the Trends screenshot

From a development environment with the repository dependencies installed, install Pillow and Playwright's Chromium, then run the capture from the repository root.

```sh
python -m pip install Pillow
python -m playwright install chromium
python scripts/capture_site_screenshot.py
```

The script seeds the fictional demo into a temporary SQLite database and pins the demo date and browser clock to November 23, 2026. To check reproducibility, copy the generated PNG to a temporary location, run the script again, and compare the two files byte for byte. Pixel output can differ across operating systems and installed fonts, so regenerate the screenshot by hand. CI checks the committed site.

Use the same setup to regenerate the phone screenshot with
`python scripts/capture_site_phone_screenshot.py`. It opens a fresh P-101 QR
quick-entry page at 390 × 844. Regenerate it by hand and compare two runs byte
for byte. Pixels can differ across operating systems and installed fonts.
