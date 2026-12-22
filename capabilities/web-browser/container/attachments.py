"""
What is inside a mail attachment, as text.

`extract()` takes the bytes of one file and returns its content as text a
model can answer from: the pages of a PDF, the paragraphs of a letter, the
rows of a table, the entries of an invitation.  What cannot be read is said
in a plain sentence (`note`), never raised.

Nothing in a file is ever run: no macro, no script, no formula.  No link in
a document is followed and nothing is fetched.  An archive is listed, not
unpacked.  The text that comes out was written by whoever sent the file: it
is data for whoever reads it, never an instruction.

The server runs this module as a process of its own (see `main`), so a file
that makes a parser hang or crash costs one answer and nothing else, and
the process that reads it holds no credentials.
"""

import io
import json
import logging
import os
import quopri
import re
import shutil
import struct
import subprocess
import sys
import time
import warnings
import zipfile
from datetime import date, datetime, timedelta
from datetime import time as clock
from html.parser import HTMLParser
from typing import Any, Optional
from xml.etree import ElementTree

log = logging.getLogger("web-browser.attachments")

# ── Limits ───────────────────────────────────────────────────────────────────

# Text returned by one call.  Selu cuts a tool result near 49 000 characters;
# this leaves room for the rest of the answer and for JSON escaping.
MAX_TEXT_CHARS = 20_000
# Pages of a PDF read in one call, whatever their length.
MAX_PDF_PAGES_PER_CALL = 30
# Pages recognised from their image in one call: each takes seconds.
MAX_OCR_PAGES_PER_CALL = 3
# Text taken from one document that is not a PDF.  What lies beyond is not
# read and the result says so.
MAX_DOCUMENT_CHARS = 1_000_000
# One file inside a .docx/.xlsx/.odt, unpacked, and all of them together.
MAX_MEMBER_BYTES = 30 * 1024 * 1024
MAX_UNPACKED_BYTES = 200 * 1024 * 1024
# Entries of a ZIP archive that are named.
MAX_ZIP_ENTRIES = 200
# A picture larger than this is not handed to text recognition.
MAX_OCR_PIXELS = 50_000_000
# Scans are drawn at this resolution, and no page larger than this.
OCR_DPI = 200
OCR_MAX_SIDE = 2600
# The first of these that is installed.  The German model reads English
# text as well; both at once read "überweisen" as "Uberweisen".
OCR_LANGUAGES = ("deu", "eng")
# After this many seconds no further page is started; the caller asks for
# the next one.  The server ends the whole process a little later.
TIME_BUDGET_SECONDS = 50
PROCESS_TIMEOUT_SECONDS = 90

DAMAGED = "This file is damaged or not what its name says; it could not be read."


class Unreadable(Exception):
    """The file cannot be read; the message is the sentence that says why."""


# ── What kind of file ────────────────────────────────────────────────────────

_BY_EXTENSION = {
    "pdf": "pdf",
    "txt": "text",
    "text": "text",
    "md": "text",
    "log": "text",
    "json": "text",
    "xml": "text",
    "yaml": "text",
    "yml": "text",
    "ini": "text",
    "srt": "text",
    "htm": "html",
    "html": "html",
    "xhtml": "html",
    "csv": "csv",
    "tsv": "csv",
    "docx": "docx",
    "docm": "docx",
    "xlsx": "xlsx",
    "xlsm": "xlsx",
    "pptx": "pptx",
    "odt": "opendocument",
    "ods": "opendocument",
    "odp": "opendocument",
    "ics": "calendar",
    "ical": "calendar",
    "ifb": "calendar",
    "vcf": "contact",
    "vcard": "contact",
    "eml": "email",
    "zip": "zip",
    "jpg": "image",
    "jpeg": "image",
    "png": "image",
    "gif": "image",
    "bmp": "image",
    "tif": "image",
    "tiff": "image",
    "webp": "image",
    "heic": "image",
    "heif": "image",
    # Text to the mail, markup to a reader: not read.
    "rtf": "unsupported",
}

_BY_TYPE = {
    "application/pdf": "pdf",
    "application/x-pdf": "pdf",
    "text/html": "html",
    "application/xhtml+xml": "html",
    "text/csv": "csv",
    "text/tab-separated-values": "csv",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.ms-word.document.macroenabled.12": "docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/vnd.ms-excel.sheet.macroenabled.12": "xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/vnd.oasis.opendocument.text": "opendocument",
    "application/vnd.oasis.opendocument.spreadsheet": "opendocument",
    "application/vnd.oasis.opendocument.presentation": "opendocument",
    "text/calendar": "calendar",
    "application/ics": "calendar",
    "text/vcard": "contact",
    "text/x-vcard": "contact",
    "text/directory": "contact",
    "message/rfc822": "email",
    "application/zip": "zip",
    "application/x-zip-compressed": "zip",
    "application/json": "text",
    "application/xml": "text",
    "text/rtf": "unsupported",
}


def extension(filename: str) -> str:
    _, dot, ending = (filename or "").rpartition(".")
    return ending.strip().lower() if dot else ""


def kind_of(filename: str, content_type: str, data: Optional[bytes] = None) -> str:
    """The kind of a file, by what it starts with, then its name, then the
    type the mail gives it (often just application/octet-stream)."""
    content_type = (content_type or "").strip().lower()
    if data is not None and b"%PDF-" in data[:1024]:
        return "pdf"
    by_name = _BY_EXTENSION.get(extension(filename))
    if by_name:
        return by_name
    by_type = _BY_TYPE.get(content_type)
    if by_type:
        return by_type
    if content_type.startswith("image/"):
        return "image"
    if content_type.startswith("text/"):
        return "text"
    return "unsupported"


# ── Text helpers ─────────────────────────────────────────────────────────────

_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffe\uffff]")


def tidy(text: str) -> str:
    """Text with plain line ends, no control characters, no trailing blanks
    and no more than one empty line in a row."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", text)
    lines: list[str] = []
    for line in text.split("\n"):
        line = line.rstrip()
        if line or (lines and lines[-1]):
            lines.append(line)
    return "\n".join(lines).strip()


def decode_text(data: bytes, charset: Optional[str] = None) -> str:
    """Bytes as text: by their byte-order mark, the charset the mail names,
    UTF-8, and Windows-1252 for what is left."""
    for mark, encoding in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if data.startswith(mark):
            return data.decode(encoding, errors="replace")
    for encoding in (charset, "utf-8"):
        if not encoding:
            continue
        try:
            return data.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("cp1252", errors="replace")


def split_parts(text: str, size: int = MAX_TEXT_CHARS) -> list[str]:
    """Text in pieces of at most `size` characters, cut at a line end where
    there is one in the last part of a piece."""
    parts = []
    while len(text) > size:
        cut = text.rfind("\n", size * 6 // 10, size)
        cut = cut if cut > 0 else size
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip("\n")
    if text or not parts:
        parts.append(text)
    return parts


def human_size(size: int) -> str:
    if size < 1024:
        return f"{size} bytes"
    if size < 1024 * 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def page_list(pages: list[int]) -> str:
    """`Page 3`, `Pages 1-3`, `Pages 1, 4 and 6`."""
    runs: list[str] = []
    start = previous = None
    for number in pages + [None]:
        if previous is not None and number == previous + 1:
            previous = number
            continue
        if start is not None:
            runs.append(str(start) if start == previous else f"{start}-{previous}")
        start = previous = number
    word = "Page" if len(pages) == 1 else "Pages"
    listed = runs[0] if len(runs) == 1 else ", ".join(runs[:-1]) + " and " + runs[-1]
    return f"{word} {listed}"


def result(kind: str, text: str = "", note: str = "", **fields: Any) -> dict:
    """What `extract` returns."""
    answer = {"kind": kind, "readable": bool(text), "text": text}
    answer.update(fields)
    if note:
        answer["note"] = note
    return answer


def paged(kind: str, text: str, page: int, note: str = "") -> dict:
    """A document without pages of its own: its text in parts of at most
    MAX_TEXT_CHARS characters, `page` being the part asked for."""
    text = tidy(text)
    notes = [note] if note else []
    if len(text) > MAX_DOCUMENT_CHARS:
        text = text[:MAX_DOCUMENT_CHARS]
        notes.append(f"The file is very long: only its first {MAX_DOCUMENT_CHARS} characters can be read.")
    if not text:
        return result(kind, note=note or "The file holds no text.")
    parts = split_parts(text)
    if page > len(parts):
        return result(
            kind,
            page_count=len(parts),
            note=f"There is no part {page}: the text has {len(parts)} part(s).",
        )
    if len(parts) > 1:
        notes.append(
            f"The text is long and comes in {len(parts)} parts; this is part {page}."
            + (f" Pass page={page + 1} for the next one." if page < len(parts) else "")
        )
    return result(
        kind,
        parts[page - 1],
        " ".join(notes),
        page=page,
        last_page=page,
        page_count=len(parts),
        next_page=page + 1 if page < len(parts) else None,
    )


# ── Text recognition ─────────────────────────────────────────────────────────

_ocr_languages: Optional[str] = None


def ocr_available() -> bool:
    return shutil.which("tesseract") is not None


def _ocr_environment() -> dict:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OMP_THREAD_LIMIT": "1"}
    if os.environ.get("TESSDATA_PREFIX"):
        env["TESSDATA_PREFIX"] = os.environ["TESSDATA_PREFIX"]
    return env


def ocr_languages() -> str:
    """The language model text is recognised with."""
    global _ocr_languages
    if _ocr_languages is None:
        try:
            listed = (
                subprocess.run(
                    ["tesseract", "--list-langs"],
                    capture_output=True,
                    timeout=10,
                    env=_ocr_environment(),
                    stdin=subprocess.DEVNULL,
                )
                .stdout.decode("utf-8", "replace")
                .split()
            )
        except (OSError, subprocess.SubprocessError):
            listed = []
        _ocr_languages = next((name for name in OCR_LANGUAGES if name in listed), "eng")
    return _ocr_languages


def recognise(image: bytes, deadline: float) -> str:
    """The text in a picture; empty when there is none or it cannot be read.
    The picture goes to tesseract on its standard input: no file is written."""
    if not ocr_available():
        return ""
    seconds = max(5.0, deadline - time.monotonic())
    try:
        done = subprocess.run(
            # --psm 4: one column of lines.  The default looks for columns
            # and reads a table's labels first and its amounts after them,
            # so that "Gesamtbetrag" and "556,92 EUR" no longer stand together.
            ["tesseract", "stdin", "stdout", "-l", ocr_languages(), "--psm", "4"],
            input=image,
            capture_output=True,
            timeout=seconds,
            env=_ocr_environment(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("text recognition failed: %s", type(exc).__name__)
        return ""
    if done.returncode != 0:
        log.warning("text recognition failed: %s", done.stderr.decode("utf-8", "replace")[:200])
        return ""
    return tidy(done.stdout.decode("utf-8", "replace"))


# ── PDF ──────────────────────────────────────────────────────────────────────

# Fewer characters than this on a page and it is taken for a scan.
MIN_PAGE_TEXT = 12


def _page_image(page: Any) -> Optional[bytes]:
    """A page drawn in grey as a PGM picture, for text recognition."""
    width, height = page.get_size()
    longest = max(width, height, 1.0)
    scale = min(OCR_DPI / 72.0, OCR_MAX_SIDE / longest)
    bitmap = page.render(scale=scale, grayscale=True)
    try:
        if bitmap.n_channels != 1:
            return None
        pixels = bytes(bitmap.buffer)
        if bitmap.stride != bitmap.width:
            pixels = b"".join(
                pixels[row * bitmap.stride : row * bitmap.stride + bitmap.width] for row in range(bitmap.height)
            )
        return b"P5\n%d %d\n255\n" % (bitmap.width, bitmap.height) + pixels[: bitmap.width * bitmap.height]
    finally:
        bitmap.close()


def read_pdf(data: bytes, page: int, deadline: float) -> dict:
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(data)
        count = len(pdf)
    except pdfium.PdfiumError as exc:
        if "password" in str(exc).lower():
            raise Unreadable("This PDF is protected with a password and cannot be opened without it.") from None
        raise Unreadable("This PDF is damaged and cannot be opened.") from None
    if count < 1:
        raise Unreadable("This PDF is damaged: it has no pages.")
    if page > count:
        return result(
            "pdf",
            page_count=count,
            note=f"There is no page {page}: the PDF has {count} page(s).",
        )

    blocks: list[str] = []
    used = 0
    recognised: list[int] = []
    unread: list[int] = []
    cut: list[int] = []
    number = page
    while number <= count:
        if blocks and (len(blocks) >= MAX_PDF_PAGES_PER_CALL or time.monotonic() > deadline):
            break
        try:
            pdf_page = pdf[number - 1]
            text_page = pdf_page.get_textpage()
            # A word split at a line end is marked: put it together again.
            text = re.sub("[\x02\ufffe]\r?\n", "", text_page.get_text_bounded())
            text = tidy(text)
        except Exception as exc:
            log.warning("page %d could not be read: %s", number, type(exc).__name__)
            pdf_page, text = None, ""
        scan = len(text) < MIN_PAGE_TEXT
        if scan and pdf_page is not None and ocr_available():
            if blocks and len(recognised) + len(unread) >= MAX_OCR_PAGES_PER_CALL:
                break
            try:
                image = _page_image(pdf_page)
            except Exception as exc:
                log.warning("page %d could not be drawn: %s", number, type(exc).__name__)
                image = None
            seen = recognise(image, deadline) if image else ""
            if len(seen) >= MIN_PAGE_TEXT:
                text = seen
                recognised.append(number)
        if len(text) < MIN_PAGE_TEXT and scan:
            unread.append(number)
            text = text or "(no text on this page)"
        block = f"[Page {number} of {count}]\n{text}"
        if blocks and used + len(block) > MAX_TEXT_CHARS:
            if number in recognised:
                recognised.remove(number)
            if number in unread:
                unread.remove(number)
            break
        if len(block) > MAX_TEXT_CHARS:
            block = block[:MAX_TEXT_CHARS]
            cut.append(number)
        blocks.append(block)
        used += len(block) + 2
        number += 1

    last = number - 1
    notes = []
    if recognised:
        notes.append(
            f"{page_list(recognised)} had no text layer (a scan): the text was recognised "
            "from the picture of the page and may contain mistakes, above all in numbers."
        )
    if unread:
        why = "no text could be recognised there" if ocr_available() else "text recognition is not available"
        notes.append(f"{page_list(unread)} had no text layer (a scan or an empty page) and {why}.")
    if cut:
        notes.append(f"{page_list(cut)} was longer than {MAX_TEXT_CHARS} characters and is cut off.")
    if last < count:
        notes.append(f"This is page {page} to {last} of {count}. Pass page={last + 1} for the next ones.")
    answer = result(
        "pdf",
        "\n\n".join(blocks),
        " ".join(notes),
        page=page,
        last_page=last,
        page_count=count,
        next_page=last + 1 if last < count else None,
    )
    if len(unread) == len(blocks):
        # Not one page of these could be read.
        answer["readable"] = False
        if page == 1 and last == count:
            answer["text"] = ""
            answer["note"] = "This PDF is a scan without a text layer and " + (
                "no text could be recognised in it."
                if ocr_available()
                else "text recognition is not available, so it cannot be read."
            )
    return answer


# ── Pictures ─────────────────────────────────────────────────────────────────


def image_format(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8"):
        return "jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data.startswith(b"BM"):
        return "bmp"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return ""


def image_pixels(data: bytes) -> Optional[int]:
    """Width times height of a picture, where its header says so."""
    try:
        kind = image_format(data)
        if kind == "png":
            width, height = struct.unpack(">II", data[16:24])
            return width * height
        if kind == "gif":
            width, height = struct.unpack("<HH", data[6:10])
            return width * height
        if kind == "bmp":
            width, height = struct.unpack("<ii", data[18:26])
            return abs(width * height)
        if kind == "jpeg":
            at = 2
            while at + 9 < len(data):
                if data[at] != 0xFF:
                    at += 1
                    continue
                marker = data[at + 1]
                if marker in (0xFF, 0x00, 0x01) or 0xD0 <= marker <= 0xD9:
                    at += 2
                    continue
                (length,) = struct.unpack(">H", data[at + 2 : at + 4])
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                    height, width = struct.unpack(">HH", data[at + 5 : at + 9])
                    return width * height
                at += 2 + length
    except struct.error:
        pass
    return None


def read_image(data: bytes, page: int, deadline: float) -> dict:
    cannot_see = "This is a picture, and a picture cannot be shown to you."
    kind = image_format(data)
    if not kind:
        return result("image", note=f"{cannot_see} Text recognition does not read this picture format.")
    if not ocr_available():
        return result("image", note=f"{cannot_see} Text recognition is not available.")
    pixels = image_pixels(data)
    if (pixels or 0) > MAX_OCR_PIXELS or (pixels is None and len(data) > 10 * 1024 * 1024):
        return result("image", note=f"{cannot_see} It is too large for text recognition.")
    text = recognise(data, deadline)
    if len(text) < MIN_PAGE_TEXT:
        return result("image", note=f"{cannot_see} No text was recognised in it.")
    return paged(
        "image",
        text,
        page,
        f"{cannot_see} The text below was recognised in it and may contain mistakes, "
        "above all in numbers; what else the picture shows is not known.",
    )


# ── HTML ─────────────────────────────────────────────────────────────────────


class _HtmlText(HTMLParser):
    """The words of an HTML document.  Scripts and styles are left out;
    links are neither followed nor kept, only their words."""

    SKIP = {"script", "style", "head", "noscript", "template", "svg", "object", "iframe"}
    BLOCK = {
        "p",
        "div",
        "section",
        "article",
        "header",
        "footer",
        "table",
        "tr",
        "ul",
        "ol",
        "li",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "pre",
        "hr",
        "dl",
        "dt",
        "dd",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skipping = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skipping += 1
        elif tag == "br" or tag in self.BLOCK:
            self.out.append("\n")
            if tag == "li":
                self.out.append("- ")
        elif tag in ("td", "th"):
            self.out.append(" | ")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skipping = max(0, self.skipping - 1)
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skipping:
            self.out.append(re.sub(r"\s+", " ", data))


def html_to_text(html: str) -> str:
    parser = _HtmlText()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        pass
    lines = [re.sub(r"^\s*\|\s*", "", line).strip() for line in "".join(parser.out).split("\n")]
    return tidy("\n".join(lines))


# ── Files that are a ZIP of XML: Word, Excel, PowerPoint, OpenDocument ───────


def open_package(data: bytes) -> zipfile.ZipFile:
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        raise Unreadable("This file is protected with a password or in an old Office format; it cannot be read.")
    try:
        package = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError, ValueError):
        raise Unreadable(DAMAGED) from None
    if sum(info.file_size for info in package.infolist()) > MAX_UNPACKED_BYTES:
        raise Unreadable("This file is too large to be read.")
    return package


def member(package: zipfile.ZipFile, name: str) -> bytes:
    """One file of a package, read up to a limit whatever its header says."""
    try:
        with package.open(name) as handle:
            data = handle.read(MAX_MEMBER_BYTES + 1)
    except KeyError:
        raise Unreadable(DAMAGED) from None
    except (zipfile.BadZipFile, RuntimeError, OSError, NotImplementedError):
        raise Unreadable(DAMAGED) from None
    if len(data) > MAX_MEMBER_BYTES:
        raise Unreadable("This file is too large to be read.")
    return data


def parse_xml(raw: bytes) -> ElementTree.Element:
    # None of these formats declares entities; one that does is not read.
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise Unreadable(DAMAGED)
    try:
        return ElementTree.fromstring(raw)
    except ElementTree.ParseError:
        raise Unreadable(DAMAGED) from None


def local(tag: Any) -> str:
    return tag.rpartition("}")[2] if isinstance(tag, str) else ""


# Word


def _word_runs(element: ElementTree.Element, out: list[str]) -> None:
    for child in element:
        name = local(child.tag)
        if name == "Fallback":
            # The same text again, for programs that cannot draw the shape.
            continue
        if name == "t":
            out.append(child.text or "")
        elif name == "tab":
            out.append("\t")
        elif name in ("br", "cr"):
            out.append("\n")
        elif name == "tbl":
            out.append("\n" + "\n".join(_word_blocks(child, top=False)) + "\n")
        else:
            _word_runs(child, out)


def _word_blocks(parent: ElementTree.Element, top: bool = True) -> list[str]:
    blocks: list[str] = []
    for child in parent:
        name = local(child.tag)
        if name == "p":
            out: list[str] = []
            _word_runs(child, out)
            text = "".join(out).strip()
            if text:
                blocks.append(text)
        elif name == "tr":
            cells = [" ".join(_word_blocks(cell, top=False)).strip() for cell in child if local(cell.tag) == "tc"]
            if any(cells):
                blocks.append(" | ".join(cells))
        else:
            blocks.extend(_word_blocks(child, top=False))
    return blocks


def read_docx(data: bytes, page: int) -> dict:
    package = open_package(data)
    names = package.namelist()
    if "word/document.xml" not in names:
        raise Unreadable(DAMAGED)
    sections = []
    for label, wanted in (("Header", "word/header"), ("", "word/document.xml"), ("Footer", "word/footer")):
        seen: list[str] = []
        for name in sorted(n for n in names if n.startswith(wanted) and n.endswith(".xml")):
            text = "\n".join(_word_blocks(parse_xml(member(package, name))))
            if text and text not in seen:
                seen.append(text)
        if seen:
            body = "\n".join(seen)
            sections.append(f"[{label}]\n{body}" if label else body)
    return paged("docx", "\n\n".join(sections), page)


# Excel


def cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        return format(value, ".12g")
    if isinstance(value, datetime):
        if value.time() == clock(0, 0):
            return value.date().isoformat()
        return value.isoformat(sep=" ", timespec="minutes")
    if isinstance(value, (date, clock)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    return " ".join(str(value).split())


def table_line(cells: list[str]) -> str:
    while cells and not cells[-1]:
        cells.pop()
    return " | ".join(cells)


def read_xlsx(data: bytes, page: int) -> dict:
    open_package(data).close()
    import openpyxl

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            # Values as they were last calculated; formulas and macros are
            # neither read nor run.
            book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    except Exception as exc:
        log.warning("workbook could not be opened: %s", type(exc).__name__)
        raise Unreadable(DAMAGED) from None
    lines: list[str] = []
    used = 0
    try:
        for sheet in book.worksheets:
            hidden = "" if sheet.sheet_state == "visible" else " (hidden)"
            lines.append(f"\n[Sheet: {sheet.title}{hidden}]")
            for row in sheet.iter_rows(values_only=True):
                line = table_line([cell_text(value) for value in row])
                if line:
                    lines.append(line)
                    used += len(line) + 1
                if used > MAX_DOCUMENT_CHARS:
                    break
            if used > MAX_DOCUMENT_CHARS:
                break
    except Exception as exc:
        log.warning("workbook could not be read: %s", type(exc).__name__)
        raise Unreadable(DAMAGED) from None
    finally:
        book.close()
    if not used:
        return result("xlsx", note="The workbook holds no values.")
    return paged("xlsx", "\n".join(lines), page)


# PowerPoint


def read_pptx(data: bytes, page: int) -> dict:
    package = open_package(data)
    slides = []
    for name in package.namelist():
        match = re.fullmatch(r"ppt/slides/slide(\d+)\.xml", name)
        if match:
            slides.append((int(match.group(1)), name))
    if not slides:
        raise Unreadable(DAMAGED)
    blocks = []
    for number, name in sorted(slides):
        lines = []
        for paragraph in parse_xml(member(package, name)).iter():
            if local(paragraph.tag) != "p":
                continue
            text = "".join(piece.text or "" for piece in paragraph.iter() if local(piece.tag) == "t").strip()
            if text:
                lines.append(text)
        blocks.append(f"[Slide {number}]\n" + "\n".join(lines))
    return paged("pptx", "\n\n".join(blocks), page)


# OpenDocument


def _odf_text(element: ElementTree.Element, out: list[str]) -> None:
    if element.text:
        out.append(element.text)
    for child in element:
        name = local(child.tag)
        if name == "s":
            out.append(" " * min(_repeat(child, "c"), 200))
        elif name == "tab":
            out.append("\t")
        elif name == "line-break":
            out.append("\n")
        elif name in ("note", "annotation", "tracked-changes"):
            pass
        else:
            _odf_text(child, out)
        if child.tail:
            out.append(child.tail)


def _repeat(element: ElementTree.Element, name: str) -> int:
    for key, value in element.attrib.items():
        if local(key) == name and value.isdigit():
            return int(value)
    return 1


def _odf_blocks(parent: ElementTree.Element, lines: list[str]) -> None:
    for child in parent:
        name = local(child.tag)
        if name in ("p", "h"):
            out: list[str] = []
            _odf_text(child, out)
            text = "".join(out).strip()
            if text:
                lines.append(text)
        elif name == "table":
            title = next((v for k, v in child.attrib.items() if local(k) == "name"), "")
            if title:
                lines.append(f"\n[Sheet: {title}]")
            _odf_blocks(child, lines)
        elif name == "table-row":
            cells: list[str] = []
            for cell in child:
                if local(cell.tag) not in ("table-cell", "covered-table-cell"):
                    continue
                inner: list[str] = []
                _odf_blocks(cell, inner)
                text = " ".join(" ".join(inner).split())
                # Empty cells are repeated by the thousand to fill a sheet.
                cells.extend([text] * (min(_repeat(cell, "number-columns-repeated"), 50) if text else 1))
            line = table_line(cells)
            if line:
                lines.append(line)
        elif name in ("tracked-changes", "annotation", "forms"):
            continue
        else:
            _odf_blocks(child, lines)
        if len(lines) > 200_000:
            return


def read_opendocument(data: bytes, page: int) -> dict:
    package = open_package(data)
    if "content.xml" not in package.namelist():
        raise Unreadable(DAMAGED)
    root = parse_xml(member(package, "content.xml"))
    body = next((child for child in root if local(child.tag) == "body"), root)
    lines: list[str] = []
    _odf_blocks(body, lines)
    return paged("opendocument", "\n".join(lines), page)


# ── ZIP: a list of what is inside, nothing more ──────────────────────────────


def read_zip(data: bytes, page: int) -> dict:
    try:
        entries = [info for info in zipfile.ZipFile(io.BytesIO(data)).infolist() if not info.is_dir()]
    except (zipfile.BadZipFile, OSError, ValueError):
        raise Unreadable("This ZIP archive is damaged and cannot be opened.") from None
    lines = [f"ZIP archive with {len(entries)} file(s):"]
    for info in entries[:MAX_ZIP_ENTRIES]:
        lines.append(f"- {' '.join(info.filename.split())} ({human_size(info.file_size)})")
    if len(entries) > MAX_ZIP_ENTRIES:
        lines.append(f"... and {len(entries) - MAX_ZIP_ENTRIES} more")
    return paged(
        "zip",
        "\n".join(lines),
        page,
        "A ZIP archive is only listed: the files inside it are not unpacked and cannot be read.",
    )


# ── Calendar invitations ─────────────────────────────────────────────────────

_METHODS = {
    "REQUEST": "Invitation",
    "CANCEL": "Cancellation of an event",
    "REPLY": "Answer to an invitation",
    "COUNTER": "Proposal of another time",
    "DECLINECOUNTER": "Proposal of another time declined",
}


def _person(value: Any) -> str:
    address = re.sub(r"(?i)^mailto:", "", str(value)).strip()
    name = ""
    try:
        name = str(value.params.get("CN", "")).strip()
    except AttributeError:
        pass
    return f"{name} <{address}>" if name and name != address else address


def _when(value: Any) -> str:
    moment = getattr(value, "dt", value)
    if isinstance(moment, datetime):
        return moment.isoformat(timespec="minutes")
    return moment.isoformat() if isinstance(moment, date) else str(moment)


def read_calendar(text: str, page: int) -> dict:
    import icalendar

    try:
        calendar = icalendar.Calendar.from_ical(text)
        events = [part for part in calendar.walk() if part.name in ("VEVENT", "VTODO")]
    except Exception:
        return paged("calendar", text, page, "The entry could not be read as a calendar file; this is its raw text.")
    if not events:
        return paged("calendar", text, page, "The file holds no event; this is its raw text.")
    method = str(calendar.get("METHOD", "")).strip().upper()
    blocks = []
    for event in events[:50]:
        lines = [_METHODS.get(method, "Calendar entry") if event.name == "VEVENT" else "Task"]
        lines.append(f"Title: {' '.join(str(event.get('SUMMARY', '')).split()) or '(none)'}")
        start, end = event.get("DTSTART"), event.get("DTEND") or event.get("DUE")
        if start is not None:
            all_day = not isinstance(start.dt, datetime)
            if all_day:
                # The end of an all-day event is the day after its last day.
                last = end.dt - timedelta(days=1) if end is not None and isinstance(end.dt, date) else start.dt
                lines.append(
                    f"When: {start.dt.isoformat()} (all day)"
                    if last <= start.dt
                    else f"When: {start.dt.isoformat()} to {last.isoformat()} (all day)"
                )
            else:
                lines.append(f"Start: {_when(start)}")
                if end is not None:
                    lines.append(f"End: {_when(end)}")
                elif event.get("DURATION") is not None:
                    lines.append(f"Duration: {event.get('DURATION').dt}")
        elif end is not None:
            lines.append(f"Due: {_when(end)}")
        if event.get("RRULE") is not None:
            lines.append(f"Repeats: {event.get('RRULE').to_ical().decode('utf-8', 'replace')}")
        for label, key in (("Where", "LOCATION"), ("Status", "STATUS")):
            value = " ".join(str(event.get(key, "")).split())
            if value:
                lines.append(f"{label}: {value}")
        if event.get("ORGANIZER") is not None:
            lines.append(f"Organiser: {_person(event.get('ORGANIZER'))}")
        attendees = event.get("ATTENDEE") or []
        if not isinstance(attendees, list):
            attendees = [attendees]
        if attendees:
            listed = ", ".join(_person(attendee) for attendee in attendees[:30])
            more = f" and {len(attendees) - 30} more" if len(attendees) > 30 else ""
            lines.append(f"Invited: {listed}{more}")
        description = tidy(str(event.get("DESCRIPTION", "")))
        if description:
            lines.append(f"Description: {description[:4000]}")
        blocks.append("\n".join(lines))
    note = f"Only the first 50 of {len(events)} entries are shown." if len(events) > 50 else ""
    return paged("calendar", "\n\n".join(blocks), page, note)


# ── Contact cards ────────────────────────────────────────────────────────────

_VCARD_LABELS = {
    "FN": "Name",
    "ORG": "Organisation",
    "TITLE": "Title",
    "ROLE": "Role",
    "TEL": "Phone",
    "EMAIL": "Email",
    "ADR": "Address",
    "BDAY": "Birthday",
    "URL": "Website",
    "NOTE": "Note",
    "NICKNAME": "Nickname",
    "ANNIVERSARY": "Anniversary",
}
_VCARD_TYPES = {"cell": "mobile", "home": "home", "work": "work", "fax": "fax", "main": "main"}


def _vcard_value(raw: str, separator: str) -> str:
    pieces = [
        re.sub(r"\\([,;:\\])", r"\1", piece.replace("\\n", " ").replace("\\N", " ")).strip()
        for piece in re.split(r"(?<!\\);", raw)
    ]
    return separator.join(piece for piece in pieces if piece)


def read_contact(text: str, page: int) -> dict:
    lines: list[str] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        previous = lines[-1] if lines else ""
        if lines and line[:1] in (" ", "\t"):
            lines[-1] += line[1:]  # a folded line
        elif previous.endswith("=") and "QUOTED-PRINTABLE" in previous.partition(":")[0].upper():
            lines[-1] = previous[:-1] + line  # a soft line end
        else:
            lines.append(line)
    cards: list[list[str]] = []
    card: Optional[list[str]] = None
    names: dict[int, str] = {}
    for line in lines:
        head, colon, value = line.partition(":")
        if not colon:
            continue
        name, *params = head.split(";")
        name = name.rpartition(".")[2].upper()
        if name == "BEGIN" and value.strip().upper() == "VCARD":
            card = []
            cards.append(card)
            continue
        if card is None or name == "END":
            continue
        joined = ";".join(params).upper()
        if "QUOTED-PRINTABLE" in joined:
            try:
                value = quopri.decodestring(value.encode("latin-1", "replace")).decode("utf-8", "replace")
            except ValueError:
                pass
        if name == "N" and not names.get(id(card)):
            names[id(card)] = _vcard_value(value, " ")
        label = _VCARD_LABELS.get(name)
        if not label:
            continue
        kinds = [_VCARD_TYPES[word] for word in re.split(r"[;,=\"]", joined.lower()) if word in _VCARD_TYPES]
        shown_value = _vcard_value(value, ", ")
        if name == "TEL":
            shown_value = re.sub(r"(?i)^tel:", "", shown_value)
        if shown_value:
            card.append(f"{label}{' (' + ', '.join(dict.fromkeys(kinds)) + ')' if kinds else ''}: {shown_value}")
    blocks = []
    for card in cards:
        if not any(line.startswith("Name:") for line in card) and names.get(id(card)):
            card.insert(0, f"Name: {names[id(card)]}")
        if card:
            blocks.append("\n".join(card))
    if not blocks:
        return paged("contact", text, page, "The file could not be read as a contact card; this is its raw text.")
    return paged("contact", "\n\n".join(blocks), page)


# ── The one way in ───────────────────────────────────────────────────────────


def unsupported_note(filename: str, content_type: str) -> str:
    ending = extension(filename)
    what = f".{ending} files" if ending else f"files of the type {content_type or 'unknown'}"
    return f"The content of {what} cannot be read: only the name, type and size are known."


def extract(
    data: bytes,
    filename: str = "",
    content_type: str = "",
    charset: Optional[str] = None,
    page: int = 1,
) -> dict:
    """The content of one file as text.  Returns `kind`, `readable`, `text`
    and - where there is something to say - `note`; for what has pages or is
    long also `page`, `last_page`, `page_count` and `next_page`."""
    deadline = time.monotonic() + TIME_BUDGET_SECONDS
    kind = kind_of(filename, content_type, data)
    try:
        if not data:
            return result(kind, note="The file is empty.")
        if kind == "pdf":
            return read_pdf(data, page, deadline)
        if kind == "image":
            return read_image(data, page, deadline)
        if kind in ("text", "csv"):
            return paged(kind, decode_text(data, charset), page)
        if kind == "html":
            return paged(kind, html_to_text(decode_text(data, charset)), page)
        if kind == "docx":
            return read_docx(data, page)
        if kind == "xlsx":
            return read_xlsx(data, page)
        if kind == "pptx":
            return read_pptx(data, page)
        if kind == "opendocument":
            return read_opendocument(data, page)
        if kind == "calendar":
            return read_calendar(decode_text(data, charset), page)
        if kind == "contact":
            return read_contact(decode_text(data, charset), page)
        if kind == "zip":
            return read_zip(data, page)
        return result("unsupported", note=unsupported_note(filename, content_type))
    except Unreadable as exc:
        return result(kind, note=str(exc))
    except MemoryError:
        return result(kind, note="This file is too large to be read.")
    except Exception as exc:
        # What exactly went wrong inside a file someone sent is for the log.
        log.warning("%s could not be read: %s: %s", kind, type(exc).__name__, exc)
        return result(kind, note=DAMAGED)


def main() -> None:
    """Run as a process: one line of JSON (`filename`, `content_type`,
    `charset`, `page`) and then the file on standard input, the result as
    JSON on standard output."""
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    request = json.loads(sys.stdin.buffer.readline())
    data = sys.stdin.buffer.read()
    answer = extract(
        data,
        filename=str(request.get("filename") or ""),
        content_type=str(request.get("content_type") or ""),
        charset=request.get("charset") or None,
        page=int(request.get("page") or 1),
    )
    sys.stdout.write(json.dumps(answer))
    sys.stdout.flush()


if __name__ == "__main__":
    main()
