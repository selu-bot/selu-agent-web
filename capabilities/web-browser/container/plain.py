"""A page read without the browser: the HTML as it came, turned into the
same kind of text the browser's reader gives (headings, lists, tables,
links with their addresses, pictures with theirs).

Used where no page has to be acted on: reading the first results of a
search in one go, and reading a page the browser could not load.  A page
that only builds itself by script says next to nothing this way; that is
told (`thin`), and the browser is the way to read it.
"""

import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

SKIP = {"script", "style", "noscript", "template", "svg", "iframe", "object", "embed", "head", "select", "option"}
BLOCK = {
    "p", "div", "section", "article", "main", "aside", "header", "footer", "nav", "ul", "ol", "li", "dl", "dt", "dd",
    "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "form", "fieldset", "figure", "figcaption", "details",
    "summary", "address", "table", "tr", "br", "hr",
}  # fmt: skip
VOID = {"br", "hr", "img", "input", "meta", "link", "area", "base", "col", "embed", "source", "track", "wbr"}
ICON = re.compile(r"icon|logo|sprite|pixel|spacer|avatar|badge|\.svg(\?|$)", re.IGNORECASE)


class _Reader(HTMLParser):
    def __init__(self, base: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base = base
        self.host = urlparse(base).netloc
        self.lines: list[str] = []
        self.cur = ""
        self.skip = 0
        self.title = ""
        self.description = ""
        self.in_title = False
        self.link: list[tuple[str, int]] = []
        self.cells: list[str] | None = None
        self.cell_start = 0
        self.links = 0
        self.pictures = 0
        self.scripts = 0
        self.password = False

    def address(self, href: str) -> str:
        full = urljoin(self.base, href.strip())
        parsed = urlparse(full)
        if parsed.netloc == self.host:
            path = parsed.path or "/"
            return (
                path
                + (("?" + parsed.query) if parsed.query else "")
                + (("#" + parsed.fragment) if parsed.fragment else "")
            )
        return full

    def flush(self) -> None:
        line = re.sub(r"\s+", " ", self.cur).strip()
        if line and line != "-" and not re.fullmatch(r"#+", line):
            self.lines.append(line)
        self.cur = ""

    def handle_starttag(self, tag: str, attrs: list) -> None:
        a = dict(attrs)
        if tag == "script":
            self.scripts += 1
        if tag == "title":
            self.in_title = True
        if tag == "meta" and (a.get("name") or a.get("property") or "").lower() in ("description", "og:description"):
            self.description = self.description or (a.get("content") or "").strip()[:300]
        if tag in SKIP and tag != "head":
            if tag not in VOID:
                self.skip += 1
            return
        if self.skip:
            return
        if tag == "input" and (a.get("type") or "").lower() == "password":
            self.password = True
        if tag in ("td", "th"):
            if self.cells is not None:
                self.cell_start = len(self.cur)
            return
        if tag == "tr":
            self.flush()
            self.cells = []
            self.cell_start = 0
            return
        if tag in BLOCK:
            if self.cells is None:
                self.flush()
            else:
                self.cur += " "
            if tag == "hr" and self.cells is None:
                self.lines.append("---")
            elif tag == "li" and self.cells is None:
                self.cur = "- "
            elif re.fullmatch(r"h[1-6]", tag) and self.cells is None:
                self.cur = "#" * int(tag[1]) + " "
            return
        if tag == "a":
            self.link.append((a.get("href") or "", len(self.cur)))
            return
        if tag == "img":
            src = a.get("src") or a.get("data-src") or ""
            alt = re.sub(r"\s+", " ", a.get("alt") or "").strip()
            if not src or src.startswith("data:"):
                return
            try:
                small = int(a.get("width") or 0) and int(a.get("width") or 0) < 100
            except ValueError:
                small = False
            if small or (ICON.search(src) and not alt):
                if alt and self.link:
                    self.cur += alt
                return
            self.pictures += 1
            self.cur += f" ![{alt[:80] or 'picture'}]({self.address(src)[:200]}) "

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
        if tag in SKIP and tag != "head":
            if tag not in VOID and self.skip:
                self.skip -= 1
            return
        if self.skip:
            return
        if tag in ("td", "th") and self.cells is not None:
            self.cells.append(re.sub(r"\s+", " ", self.cur[self.cell_start :]).strip().replace("|", "/"))
            self.cur = self.cur[: self.cell_start]
            return
        if tag == "tr" and self.cells is not None:
            if any(self.cells):
                self.lines.append("| " + " | ".join(self.cells) + " |")
            self.cells = None
            self.cur = ""
            return
        if tag == "a" and self.link:
            href, start = self.link.pop()
            label = re.sub(r"\s+", " ", self.cur[start:]).strip()
            if label and href and not re.match(r"\s*(javascript:|#\s*$)", href, re.IGNORECASE):
                self.links += 1
                self.cur = self.cur[:start] + f" [{label}]({self.address(href)[:160]}) "
            return
        if tag in BLOCK and self.cells is None:
            self.flush()

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title += data
            return
        if self.skip:
            return
        self.cur += data


def read(html: str, url: str) -> dict:
    """`title`, `description`, `text`, and `thin` when the page says next
    to nothing as it came (it builds itself by script, or is a wall)."""
    parser = _Reader(url)
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # broken markup: what was read so far counts
        pass
    parser.flush()
    lines: list[str] = []
    for line in parser.lines:
        if lines and lines[-1] == line:
            continue
        lines.append(line)
    text = "\n".join(lines)
    plain = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return {
        "title": re.sub(r"\s+", " ", parser.title).strip(),
        "description": parser.description,
        "text": text,
        "shown": len(plain.strip()),
        "thin": len(plain.strip()) < 400,
        "stats": {
            "scripts": parser.scripts,
            "passwordFields": 1 if parser.password else 0,
            "pictures": parser.pictures,
            "links": parser.links,
        },
    }


def decode(data: bytes, content_type: str) -> str:
    match = re.search(r"charset=([\w-]+)", content_type or "", re.IGNORECASE)
    if not match:
        match = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", data[:4000], re.IGNORECASE)
        charset = match.group(1).decode("ascii", "replace") if match else "utf-8"
    else:
        charset = match.group(1)
    try:
        return data.decode(charset, "replace")
    except LookupError:
        return data.decode("utf-8", "replace")
