"""Check the static Pages source without installing dependencies."""
from __future__ import annotations

import re
import struct
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

SITE = Path(__file__).resolve().parents[1] / "site"
PAGES = "https://rohitdev14.github.io/Logentra-OS"
GITHUB = "https://github.com/rohitdev14/Logentra-OS"
STAR_ASK = "If Logentra saves you time, a star helps other plants find it."
IMAGE_LIMIT = 120_000
TOTAL_LIMIT = 3_000_000
PHONE_IMAGE = "assets/app-phone-example.png"
DOCKER_COMMANDS = (
    f"git clone {GITHUB}.git", "cd Logentra-OS", "docker compose up -d",
    "docker compose exec app python run.py create-admin --username admin",
)
ROADMAP = (
    "Chat notifications, an in-app inbox and daily digests",
    "Failure codes with MTBF and MTTR",
    "Spare parts tracking",
    "A temporary-repair register",
    "A signed Windows installer",
    "Mobile app (installable from the browser), Q1 2027",
)
CSP = (
    "default-src 'none'; img-src 'self'; font-src 'self'; style-src 'self'; "
    "script-src 'self'; connect-src 'none'; base-uri 'none'; form-action 'none'"
)
BLOCKED_HOSTS = re.compile(
    r"fonts\.googleapis|fonts\.gstatic|googleapis|gstatic|jsdelivr|unpkg|cdnjs|"
    r"cloudflare|bootstrapcdn|analytics|api\.github\.com|shields\.io|buttons\.github\.io", re.I,
)
CLAIMS = re.compile(
    r"cannot be edited|immutable|tamper[- ]proof|\b(?:compliant|compliance|certified|"
    r"21 cfr|gxp|guarantee|enterprise-grade)\b|raises a work order|opens a work order|WO-00", re.I,
)
REQUIRED_META = {
    "description", "viewport", "og:title", "og:description", "og:type", "og:url",
    "og:site_name", "og:image", "og:image:width", "og:image:height", "og:image:alt",
    "twitter:card", "twitter:title", "twitter:description", "twitter:image",
}


def under(url: str, base: str) -> bool:
    parsed = urlsplit(url)
    root = urlsplit(base)
    path = unquote(parsed.path)
    return (
        (parsed.scheme, parsed.netloc) == (root.scheme, root.netloc)
        and (path == root.path or path.startswith(root.path + "/"))
        and ".." not in path.split("/")
    )


def check_url(url: str, path: Path, root: Path, allowed: tuple[str, ...] = ()) -> list[str]:
    url = url.strip()
    try:
        parsed = urlsplit(url)
    except ValueError:
        return [f"Invalid URL: {url}"]

    if parsed.scheme or parsed.netloc or url.startswith(("//", "\\")) or allowed == (PAGES,):
        if any(under(url, base) for base in allowed):
            return []
        return [f"Disallowed URL: {url}"]
    if not parsed.path:
        return []

    relative = unquote(parsed.path)
    target = (path.parent / relative).resolve()
    if relative.startswith(("/", "\\")) or not target.is_relative_to(root.resolve()):
        return [f"Expected a relative site URL: {url}"]
    if not (target.is_file() or (target / "index.html").is_file()):
        return [f"Missing target: {url}"]
    return []


class SiteHTML(HTMLParser):
    def __init__(self, path: Path, root: Path):
        super().__init__()
        self.path = path
        self.root = root
        self.problems: list[str] = []
        self.ids: set[str] = set()
        self.fragments: list[str] = []
        self.visible: list[str] = []
        self.metadata: set[str] = set()
        self.in_head = False
        self.raw_tag = ""
        self.h1_count = 0
        self.has_lang = False
        self.has_csp = False
        self.section = ""
        self.install: list[str] = []
        self.roadmap: list[list[str]] = []
        self.in_roadmap_item = False
        self.has_star_link = False
        self.has_phone_image = False
        self.links: set[str] = set()
        self.images: list[dict[str, str]] = []

    def handle_starttag(self, tag, pairs):
        attrs = {name: value or "" for name, value in pairs}
        if tag == "head":
            self.in_head = True
        if tag == "section":
            self.section = attrs.get("id") or attrs.get("aria-labelledby", "")
        if tag == "li" and self.section == "next-h":
            self.in_roadmap_item = True
            self.roadmap.append([])
        if attrs.get("id") == "star-link":
            self.has_star_link = tag == "a" and attrs.get("href") == GITHUB and not attrs.get("target")
        if tag == "a" and not attrs.get("target"):
            self.links.add(attrs.get("href", ""))
        if tag == "img":
            self.images.append(attrs)
        if tag == "img" and attrs.get("src") == PHONE_IMAGE:
            self.has_phone_image = attrs.get("width") == "390" and bool(attrs.get("alt", "").strip())
        if tag == "html":
            self.has_lang = bool(attrs.get("lang", "").strip())
        if tag == "h1":
            self.h1_count += 1
        if tag in {"style", "script", "title"}:
            self.raw_tag = tag
        if tag == "style" or tag == "script" and not attrs.get("src"):
            self.problems.append(f"Inline <{tag}>")
        if tag == "form":
            self.problems.append("Unexpected form")
        if any(name == "style" or name.startswith("on") for name in attrs):
            self.problems.append("Inline style or event handler")
        if "id" in attrs:
            if attrs["id"] in self.ids:
                self.problems.append(f"Duplicate ID: {attrs['id']}")
            self.ids.add(attrs["id"])
        if tag == "img" and not (
            attrs.get("alt", "").strip()
            and all(re.fullmatch(r"[1-9]\d*", attrs.get(key, "")) for key in ("width", "height"))
        ):
            self.problems.append("Image needs alt text, width and height")

        for attr in ("src", "href", "action", "poster", "srcset"):
            if attr not in attrs:
                continue
            allowed = ()
            if attr == "href":
                if tag == "a":
                    allowed = (GITHUB, PAGES)
                    fragment = attrs[attr].strip()
                    if fragment.startswith("#"):
                        self.fragments.append(unquote(fragment[1:]))
                    if attrs.get("target") == "_blank":
                        self.problems.append("Links must open in the same tab")
                elif tag == "link" and attrs.get("rel") == "canonical":
                    allowed = (PAGES,)
                    if self.in_head and attrs[attr] == PAGES + "/":
                        self.metadata.add("canonical")
            urls = [attrs[attr]]
            if attr == "srcset":
                urls = [candidate.split()[0] for candidate in attrs[attr].split(",") if candidate.strip()]
            for url in urls:
                if (self.path == self.root / "404.html" and tag == "link" and attr == "href"
                        and attrs.get("rel") == "stylesheet" and url == "/Logentra-OS/assets/site.css"):
                    url = "assets/site.css"
                self.problems.extend(check_url(url, self.path, self.root, allowed))

        if tag == "meta":
            key = attrs.get("name") or attrs.get("property", "")
            content = attrs.get("content", "").strip()
            if self.in_head and content:
                self.metadata.add(key)
            if key.startswith(("og:", "twitter:")):
                if key in {"og:url", "og:image", "twitter:image"} or re.search(r"https?://|^//", content, re.I):
                    self.problems.extend(check_url(content, self.path, self.root, (PAGES,)))
            if self.in_head and attrs.get("http-equiv", "").lower() == "content-security-policy":
                self.has_csp |= content == CSP or content == CSP + ";"

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "section":
            self.section = ""
        if tag == "li":
            self.in_roadmap_item = False
        if tag == "head":
            self.in_head = False
        if tag == self.raw_tag:
            self.raw_tag = ""

    def handle_data(self, data):
        if self.raw_tag in {"style", "script"} and data.strip():
            self.problems.append(f"Inline <{self.raw_tag}> body")
        if self.in_head and self.raw_tag == "title" and data.strip():
            self.metadata.add("title")
        if not self.in_head and not self.raw_tag:
            self.visible.append(data)
            if self.section == "install":
                self.install.append(data)
            if self.in_roadmap_item:
                self.roadmap[-1].append(data)


def check_html(text: str, path: Path, root: Path) -> list[str]:
    parser = SiteHTML(path, root)
    parser.feed(text)
    parser.close()
    problems = parser.problems
    visible = " ".join(" ".join(parser.visible).split())
    missing = {"title", "viewport"} - parser.metadata
    if path == root / "index.html":
        if "guide/" not in parser.links:
            problems.append("Missing same-tab guide/ link")
        missing |= (REQUIRED_META | {"canonical"}) - parser.metadata
        if "Example data" not in visible:
            problems.append("Missing Example data label")
        if visible.count(STAR_ASK) != 1 or not parser.has_star_link:
            problems.append("Expected one star ask and a same-tab repository link")
        if not parser.has_phone_image or "Example data: QR quick entry on a phone" not in visible:
            problems.append("Missing labelled 390 px phone example")
        if tuple(" ".join("".join(item).split()) for item in parser.roadmap) != ROADMAP:
            problems.append("Unexpected roadmap items")
        install = " ".join(" ".join(parser.install).split())
        for text in ("Windows", "Mac", "Linux", " ".join(DOCKER_COMMANDS),
                     "http://127.0.0.1:8787/", "python run.py --demo"):
            if text not in install:
                problems.append(f"Install section is missing {text}")
    if missing:
        problems.append("Missing head metadata: " + ", ".join(sorted(missing)))
    if not parser.has_csp:
        problems.append("Missing or incorrect Content-Security-Policy")
    if not parser.has_lang:
        problems.append("Missing html lang")
    if parser.h1_count != 1:
        problems.append("Expected exactly one h1")
    for fragment in parser.fragments:
        if fragment and fragment not in parser.ids:
            problems.append(f"Missing fragment target: #{fragment}")
    problems.extend(f"Forbidden claim: {match[0]}" for match in CLAIMS.finditer(visible))
    return problems


CSS_URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)'"]*))\s*\)""", re.I)
CSS_IMPORT = re.compile(r"""@import\s+(?:"([^"]*)"|'([^']*)')""", re.I)
FONT_LICENSES = {
    "barlow": "OFL-barlow.txt",
    "barlow condensed": "OFL-barlow-condensed.txt",
    "ibm plex mono": "OFL-ibm-plex-mono.txt",
}


def css_urls(pattern: re.Pattern, text: str):
    return (next(value for value in match.groups() if value is not None).strip()
            for match in pattern.finditer(text))


def check_css(text: str, path: Path, root: Path) -> list[str]:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    problems = []
    for pattern in (CSS_URL, CSS_IMPORT):
        for url in css_urls(pattern, text):
            problems.extend(check_url(url, path, root))
    for face in re.findall(r"@font-face\s*\{([^}]+)\}", text, re.I):
        sources = list(css_urls(CSS_URL, face))
        if not sources or any(not url.lower().endswith(".woff2") for url in sources):
            problems.append("Font sources must be local .woff2 files")
        family = re.search(r"font-family\s*:\s*([^;]+)", face, re.I)
        name = family[1].strip().strip("\"'").lower() if family else ""
        license_name = FONT_LICENSES.get(name)
        if not license_name or not (root / "assets/fonts" / license_name).is_file():
            problems.append(f"Missing font licence: {name}")
    return problems


def png_size(path: Path) -> tuple[int, int]:
    with path.open("rb") as png:
        header = png.read(24)
    if len(header) != 24 or header[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
        raise ValueError(f"Invalid PNG header: {path}")
    width, height = struct.unpack(">II", header[16:])
    if not width or not height:
        raise ValueError(f"Invalid PNG dimensions: {path}")
    return width, height


def check_guide(folder: Path) -> list[str]:
    index = folder / "index.html"
    if not index.is_file():
        return ["guide/index.html is missing"]
    pages = {}
    for path in sorted(folder.glob("*.html")):
        parser = SiteHTML(path, folder.parent)
        parser.feed(path.read_text(encoding="utf-8"))
        parser.close()
        pages[path.name] = parser

    expected = {"index.html" if path.name == "README.md" else path.with_suffix(".html").name
                for path in (folder.parent.parent / "docs/guide").glob("*.md")}
    problems = [f"guide/{name}: Missing generated page" for name in sorted(expected - pages.keys())]
    index_links = pages["index.html"].links
    if "./" not in index_links and "index.html" not in index_links:
        problems.append("guide/index.html: Missing guide home link")
    images = folder / "images"
    referenced = set()
    for name, page in pages.items():
        if name != "index.html" and name not in index_links:
            problems.append(f"guide/{name}: Missing link from guide home")
        for link in sorted(page.links):
            parsed = urlsplit(link)
            if parsed.path in pages and parsed.fragment and unquote(parsed.fragment) not in pages[parsed.path].ids:
                problems.append(f"guide/{name}: Missing fragment target: {link}")
        for attrs in page.images:
            src = attrs.get("src", "")
            path = folder / src
            if not re.fullmatch(r"images/[a-z0-9-]+\.png", src) or not path.is_file():
                problems.append(f"guide/{name}: Missing or invalid guide image: {src}")
                continue
            referenced.add(path)
            try:
                if tuple(map(str, png_size(path))) != (attrs.get("width"), attrs.get("height")):
                    problems.append(f"guide/{name}: Incorrect image dimensions: {src}")
            except ValueError as error:
                problems.append(str(error))
    total = 0
    for path in sorted(item for item in images.rglob("*") if item.is_file()):
        size = path.stat().st_size
        total += size
        if size > IMAGE_LIMIT:
            problems.append(f"{path.name}: Guide image exceeds {IMAGE_LIMIT:,} bytes")
        if path not in referenced:
            problems.append(f"{path.name}: Unreferenced guide image")
    if total > TOTAL_LIMIT:
        problems.append(f"Guide image folder exceeds {TOTAL_LIMIT:,} bytes")
    return problems


def check_site(root: Path = SITE) -> list[str]:
    root = root.resolve()
    problems = [f"Missing {name}" for name in ("index.html", "404.html", "robots.txt", "sitemap.xml")
                if not (root / name).is_file()]
    phone = root / PHONE_IMAGE
    if not phone.is_file() or phone.stat().st_size > 150_000:
        problems.append("Missing phone screenshot or it exceeds 150 KB")
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            if path.suffix in {".html", ".css", ".js", ".svg", ".txt", ".md", ".xml"}:
                problems.append(f"{path.relative_to(root)}: Expected UTF-8 text")
            continue
        issues = [f"Forbidden reference: {match[0]}" for match in BLOCKED_HOSTS.finditer(text)]
        if path.suffix == ".html":
            issues.extend(check_html(text, path, root))
        if path.suffix == ".css":
            issues.extend(check_css(text, path, root))
        if path.suffix == ".js":
            issues.extend(f"Forbidden claim: {match[0]}" for match in CLAIMS.finditer(text))
        problems.extend(f"{path.relative_to(root)}: {issue}" for issue in issues)
    if (root / "guide").exists():
        problems.extend(check_guide(root / "guide"))
    return problems


if __name__ == "__main__":
    problems = check_site()
    for problem in problems:
        print(problem, file=sys.stderr)
    sys.exit(bool(problems))
