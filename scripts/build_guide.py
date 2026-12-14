"""Render the end-user guide using the standard library."""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from html import escape
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

if __package__:
    from .check_site import CSP, GITHUB, IMAGE_LIMIT, PAGES, TOTAL_LIMIT, png_size, under
else:
    from check_site import CSP, GITHUB, IMAGE_LIMIT, PAGES, TOTAL_LIMIT, png_size, under

ROOT = Path(__file__).resolve().parents[1]
# Published module guides are built with the core guide without importing the app.
HOSTED_MODULE_GUIDES = ("11-pm-schedules.md", "13-failure-codes-and-reliability.md", "14-spare-parts.md")
HEADING = re.compile(r"(#{1,3}) (\S.*)")
FENCE = re.compile(r"```[a-zA-Z0-9_-]*")
IMAGE = re.compile(r"!\[([^\[\]]+)\]\((images/[a-z0-9-]+\.png)\)")
TOKEN = re.compile(r"`([^`]+)`|\*\*([^*]+)\*\*|\[([^\[\]]+)\]\(([^()\s]+)\)")
UNSUPPORTED = re.compile(r"<(?:[!/?]|[a-z][^<>]*>)|[`*\[\]]|~~|(?<!\w)_[^_]+_(?!\w)", re.I)
LIST_ITEM = re.compile(r"( {0,3})(-|[1-9][0-9]*\.) (\S.*)")
TABLE_RULE = re.compile(r":?-{3,}:?")


class GuideError(ValueError):
    """Invalid guide source or asset."""


def plain(text: str) -> str:
    if UNSUPPORTED.search(text):
        raise GuideError(f"Unsupported Markdown or raw HTML: {text}")
    return escape(text)


def slug(title: str) -> str:
    return re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")


def filename(name: str) -> str:
    return "index.html" if name == "README.md" else Path(name).with_suffix(".html").name


@dataclass
class Page:
    path: Path
    lines: list[str]
    title: str
    anchors: set[str]


def read_page(path: Path) -> Page:
    lines = path.read_text(encoding="utf-8").splitlines()
    anchors = set()
    titles = []
    fenced = False
    for line in lines:
        if fenced:
            fenced = line != "```"
            continue
        if FENCE.fullmatch(line):
            fenced = True
            continue
        heading = HEADING.fullmatch(line)
        if heading:
            level, title = heading.groups()
            anchor = slug(title)
            if not anchor or anchor in anchors:
                raise GuideError(f"{path.name}: Duplicate or empty heading ID: {anchor}")
            anchors.add(anchor)
            if level == "#":
                titles.append(title)
    if fenced or len(titles) != 1 or not lines[0].startswith("# "):
        raise GuideError(f"{path.name}: Expected one leading H1 and closed code fences")
    return Page(path, lines, titles[0], anchors)


class Guide:
    def __init__(self, root: Path, *, module_pages: tuple[Path, ...] = ()):
        self.root = root.resolve()
        self.source = self.root / "docs/guide"
        paths = sorted(self.source.glob("*.md"))
        self.pages = {path.name: read_page(path) for path in paths if path.name not in HOSTED_MODULE_GUIDES}
        if "README.md" not in self.pages:
            raise GuideError("Missing guide README.md")
        extensions = {path.name: read_page(path) for path in paths if path.name in HOSTED_MODULE_GUIDES}
        for path in module_pages:
            if path.name in extensions and extensions[path.name].path.resolve() == path.resolve():
                continue
            if path.suffix != ".md" or path.name in self.pages or path.name in extensions:
                raise GuideError(f"Invalid or duplicate module guide page: {path.name}")
            extensions[path.name] = read_page(path.resolve())
        self.published_pages = dict(sorted((self.pages | extensions).items()))
        self.images: dict[Path, bytes] = {}

    def link(self, page: Page, url: str) -> str:
        parsed = urlsplit(url)
        if parsed.scheme or parsed.netloc:
            if not any(under(url, base) for base in (GITHUB, PAGES)):
                raise GuideError(f"Disallowed external link: {url}")
            return url
        if parsed.query or url.startswith(("/", "\\")) or "\\" in unquote(url):
            raise GuideError(f"Unsupported local link: {url}")
        fragment = unquote(parsed.fragment)
        target = (self.source / unquote(parsed.path)).resolve() if parsed.path else page.path
        if target.name in self.published_pages and (target.parent == self.source or target == page.path):
            if fragment and fragment not in self.published_pages[target.name].anchors:
                raise GuideError(f"Missing anchor: {url}")
            prefix = filename(target.name) if parsed.path else ""
            return prefix + (f"#{quote(fragment)}" if fragment else "")
        if not target.is_relative_to(self.root) or target.is_relative_to(self.source) or not target.is_file():
            raise GuideError(f"Missing page or repository file: {url}")
        if fragment:
            if target.suffix.lower() != ".md":
                raise GuideError(f"Unsupported repository anchor: {url}")
            headings = re.findall(r"^#{1,6} (.+)$", target.read_text(encoding="utf-8"), re.M)
            if fragment not in {slug(title) for title in headings}:
                raise GuideError(f"Missing anchor: {url}")
        return f"{GITHUB}/blob/main/{quote(target.relative_to(self.root).as_posix())}" + (
            f"#{quote(fragment)}" if fragment else ""
        )

    def inline(self, page: Page, text: str) -> str:
        result = []
        end = 0
        for match in TOKEN.finditer(text):
            result.append(plain(text[end:match.start()]))
            code, bold, label, url = match.groups()
            if code is not None:
                result.append(f"<code>{escape(code)}</code>")
            elif bold is not None:
                result.append(f"<strong>{plain(bold)}</strong>")
            else:
                result.append(f'<a href="{escape(self.link(page, url))}">{plain(label)}</a>')
            end = match.end()
        result.append(plain(text[end:]))
        return "".join(result)

    def image(self, alt: str, name: str) -> str:
        relative = Path(name)
        path = self.source / relative
        if not path.is_file():
            raise GuideError(f"Missing image: {name}")
        width, height = png_size(path)
        data = path.read_bytes()
        if len(data) > IMAGE_LIMIT:
            raise GuideError(f"Image exceeds {IMAGE_LIMIT:,} bytes: {name}")
        self.images[relative] = data
        caption = plain(alt)
        return (f'<figure><img src="{name}" alt="{caption}" width="{width}" height="{height}" '
                f'loading="lazy"><figcaption>{caption}</figcaption></figure>')

    def list_html(self, page: Page, items: list[re.Match], indent: int = 0) -> str:
        marker = items[0][2]
        ordered = marker != "-"
        tag = "ol" if ordered else "ul"
        start = int(marker[:-1]) if ordered else 1
        attr = f' start="{start}"' if start != 1 else ""
        html = [f"<{tag}{attr}>"]
        index = 0
        while index < len(items):
            item = items[index]
            if len(item[1]) != indent or (item[2] != "-") != ordered:
                raise GuideError("Invalid list indentation or mixed list markers")
            index += 1
            content = self.inline(page, item[3])
            child_end = index
            while child_end < len(items) and len(items[child_end][1]) > indent:
                child_end += 1
            if child_end > index:
                if indent:
                    raise GuideError("Lists may nest one level")
                content += "\n" + self.list_html(page, items[index:child_end], len(items[index][1]))
                index = child_end
            html.append(f"<li>{content}</li>")
        html.append(f"</{tag}>")
        return "\n".join(html)

    def table(self, page: Page, lines: list[str]) -> str:
        if any(not line.endswith("|") for line in lines):
            raise GuideError("Table rows must start and end with a pipe")
        cells = [[cell.strip() for cell in line[1:-1].split("|")] for line in lines]
        if (len(cells) < 2 or not all(TABLE_RULE.fullmatch(cell) for cell in cells[1])
                or any(len(row) != len(cells[0]) for row in cells)):
            raise GuideError("Invalid table header or row")
        head = "".join(f'<th scope="col">{self.inline(page, cell)}</th>' for cell in cells[0])
        body = ["<tr>" + "".join(f"<td>{self.inline(page, cell)}</td>" for cell in row) + "</tr>"
                for row in cells[2:]]
        return ("<div class=\"guide-table\" tabindex=\"0\" role=\"region\" aria-label=\"Table\">"
                f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table></div>")

    def render(self, page: Page) -> str:
        lines = iter(enumerate(page.lines, 1))
        blocks = []
        pending = []

        def flush():
            if not pending:
                return
            first = pending[0]
            if LIST_ITEM.fullmatch(first):
                matches = [LIST_ITEM.fullmatch(line) for line in pending]
                blocks.append(self.list_html(page, matches))
            elif first.startswith("|"):
                blocks.append(self.table(page, pending))
            elif first.startswith("> "):
                content = self.inline(page, " ".join(line[2:] for line in pending))
                blocks.append(f"<blockquote><p>{content}</p></blockquote>")
            else:
                blocks.append(f"<p>{self.inline(page, ' '.join(pending))}</p>")
            pending.clear()

        for number, line in lines:
            try:
                heading = HEADING.fullmatch(line)
                image = IMAGE.fullmatch(line)
                if heading:
                    flush()
                    level, title = heading.groups()
                    tag = f"h{len(level)}"
                    blocks.append(f'<{tag} id="{escape(slug(title))}">{plain(title)}</{tag}>')
                elif image:
                    flush()
                    blocks.append(self.image(*image.groups()))
                elif FENCE.fullmatch(line):
                    flush()
                    code = []
                    for _, entry in lines:
                        if entry == "```":
                            break
                        code.append(entry)
                    blocks.append(f"<pre><code>{escape(chr(10).join(code))}</code></pre>")
                elif not line.strip():
                    flush()
                else:
                    kind = block_kind(line)
                    if pending and kind != block_kind(pending[0]):
                        flush()
                    pending.append(line)
            except (ValueError, OSError) as error:
                raise GuideError(f"{page.path.name}:{number}: {error}") from error
        try:
            flush()
        except GuideError as error:
            raise GuideError(f"{page.path.name}: {error}") from error
        return "\n".join(blocks)

    def build(self) -> dict[Path, bytes]:
        output = {}
        for name, page in self.published_pages.items():
            current = {name: ' aria-current="page"'}
            nav = "\n".join(
                f'<li><a href="{filename(other)}"{current.get(other, "")}>'
                f'{plain(item.title)}</a></li>'
                for other, item in self.published_pages.items() if other != "README.md"
            )
            output[Path(filename(name))] = template(page.title, nav, self.render(page)).encode("utf-8")
        if sum(map(len, self.images.values())) > TOTAL_LIMIT:
            raise GuideError(f"Guide images exceed {TOTAL_LIMIT:,} bytes")
        return output | self.images


def block_kind(line: str) -> str:
    if LIST_ITEM.fullmatch(line):
        return "list"
    if line.startswith(("|", "> ")):
        return line[0]
    if (line.startswith(("#", ">", "!", " ", "\t", "+ ", "- ", "~~~", "---", "----"))
            or re.match(r"^\d+[.)] ", line)):
        raise GuideError(f"Unsupported block: {line}")
    return "paragraph"


def template(title: str, nav: str, content: str) -> str:
    title = escape(title)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{CSP}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="{title} in the Logentra OS user guide.">
<title>{title} | Logentra OS</title>
<link rel="icon" href="../assets/favicon.ico" sizes="any">
<link rel="stylesheet" href="../assets/site.css">
<link rel="stylesheet" href="../assets/guide.css">
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<div class="wrap">
<header class="top">
  <a class="mark" href="../">Logentra OS</a>
  <nav aria-label="Main"><a href="./">User guide</a></nav>
</header>
<div class="guide-layout">
<main id="main" tabindex="-1" class="guide-content">
{content}
</main>
<nav class="guide-nav" aria-label="Guide pages">
<h2>Guide pages</h2>
<ul>
{nav}
</ul>
</nav>
</div>
<footer><span>Logentra OS · MIT licence</span> · <a href="{GITHUB}">GitHub</a></footer>
</div>
</body>
</html>
"""


def sync_output(output: Path, files: dict[Path, bytes], *, check: bool) -> list[str]:
    existing = {path.relative_to(output) for path in output.rglob("*") if path.is_file()}
    stale = existing - files.keys()
    changed = {path for path, data in files.items() if path not in existing or (output / path).read_bytes() != data}
    if not check:
        for path in sorted(stale):
            (output / path).unlink()
        for path in sorted(changed):
            target = output / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(files[path])
    return [path.as_posix() for path in sorted(stale | changed)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check committed output without writing")
    parser.add_argument("--output", type=Path, help="Write to a separate guide directory")
    parser.add_argument("--include-modules", action="store_true", help="Include enabled modules from Logentra settings")
    args = parser.parse_args()
    if args.include_modules and args.output is None:
        parser.error("--include-modules requires --output")
    try:
        module_pages = ()
        if args.include_modules:
            if str(ROOT) not in sys.path:
                sys.path.insert(0, str(ROOT))
            from logentra_server import modules
            from logentra_server.config import load_settings

            module_pages = tuple(page for manifest in modules.load(load_settings()) for page in manifest.guide_pages)
        changes = sync_output(args.output or ROOT / "site/guide", Guide(ROOT, module_pages=module_pages).build(),
                              check=args.check)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    if args.check and changes:
        print("Guide output differs: " + ", ".join(changes), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
