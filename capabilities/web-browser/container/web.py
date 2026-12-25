"""The tools a Selu is given.

A small set with clear jobs: `read` (a page or a file, whole, in one
call), `look` (a picture or the page itself, for a model that can see),
`find`, `show_pictures` (pictures from the web handed to the person as
files), `search`, `click`, `fill`, `press_key`, `browser` (back, scroll,
hover, wait, tabs), `sign_in`, `forget_sessions`, `execute_javascript`.
The detailed tools of before live on in tools.py and do the work.
"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import re
import time
from typing import Any, Optional
from urllib.parse import parse_qs, quote_plus, urljoin, urlparse

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Locator
from playwright.async_api import TimeoutError as PlaywrightTimeout

import attachments
import obstacles
import plain
import reader
import render
import search as search_services
import sessions
import tools
import browser as browser_module
from browser import PAGE_TYPES, Stale, View
from tools import Call, as_int, failed

PART_CHARS = 14_000
OPEN_AT_MOST = 8
FIELDS_AT_MOST = 20
PICTURES_PER_RESULT = 8
PICTURES_AFTER_CLICK = 2
READ_TOP_AT_MOST = 3
READ_TOP_CHARS = 3_000
FILE_ENDINGS = re.compile(
    r"\.(pdf|png|jpe?g|gif|webp|bmp|tiff?|docx?|xlsx?|pptx?|csv|txt|ics|odt|ods|rtf|eml)$", re.IGNORECASE
)

SEEN_NOTE = (
    "Each picture is attached for you to look at, if your model can see pictures. The recognised text beside it "
    "was read by machine and may be wrong, above all in numbers: where the two differ, what you see counts."
)


def pictures_wanted(config: dict) -> bool:
    """The setting PICTURES: empty hands pictures to the model, `off` only
    their recognised text."""
    chosen = str(config.get("PICTURES") or "").strip().lower()
    return chosen not in ("off", "no", "never", "aus", "nein", "0", "false", "text")


def plain_wanted(config: dict) -> bool:
    """The setting PAGE_READING: empty lets the skill read simple pages
    without the browser where nothing is acted on; `browser` never does."""
    return str(config.get("PAGE_READING") or "").strip().lower() not in ("browser", "always_browser")


# ── Reading a page ───────────────────────────────────────────────────────────


def parts_of(text: str, size: int = PART_CHARS) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    length = 0
    for line in text.split("\n"):
        if length + len(line) > size and current:
            parts.append("\n".join(current))
            current, length = [], 0
        while len(line) > size:
            parts.append(line[:size])
            line = line[size:]
        current.append(line)
        length += len(line) + 1
    if current:
        parts.append("\n".join(current))
    return parts or [""]


async def reading(call: Call, view: View, part: int = 1) -> tuple[str, dict]:
    """The open page as text, one part of it, and what was learned about it."""
    doc = await call.browser.readable(call.thread, call.page, view)
    out = render.header(view, *call.tab())
    if doc.get("description") and part == 1:
        out.append(f"About: {doc['description']}")
    if part == 1:
        for block in render.layer_blocks(view, call.thread.known):
            out.extend(["", block])
    parts = parts_of(doc["text"])
    out.append("")
    if part > len(parts):
        out.append(f"=== Page ===\n(no more: the page has {len(parts)} part{'s' if len(parts) != 1 else ''})")
    else:
        out.append("=== Page ===" if len(parts) == 1 else f"=== Page, part {part} of {len(parts)} ===")
        out.append(parts[part - 1] or "(the page shows no text)")
        if part < len(parts):
            out.append(f"… more: read with part={part + 1}; find searches all parts at once")
    if doc.get("stats", {}).get("truncated"):
        out.append("(the page is longer than this skill reads; find may still reach what is asked for)")
    return "\n".join(out), doc


def address_of(raw: str) -> str:
    url = raw.strip()
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", url):
        url = "https://" + url
    return url


def as_meant(raw: str) -> str:
    """An address without what a mail put around it: blanks, the angle
    brackets or quotes it stood in, and `&amp;` between its parameters,
    which is how the source of a mail writes `&`."""
    url = raw.strip()
    if url.startswith("<"):
        url = url[1:]
    url = url.rstrip(">").strip()
    if len(url) > 1 and url[0] == url[-1] and url[0] in "\"'":
        url = url[1:-1].strip()
    head, mark, query = url.partition("?")
    if "&amp;" in query:
        url = head + mark + query.replace("&amp;", "&")
    return url


def without_sentence_end(url: str) -> str:
    """The address without the full stop, comma or closing bracket of the
    sentence it stood in, or "" when it ends in none.  A closing bracket
    that has its opening one in the address belongs to it."""
    end = len(url)
    while end:
        last = url[end - 1]
        if last in ".,;:!?'\"":
            end -= 1
        elif last in ")]" and url[:end].count(last) > url[:end].count("(" if last == ")" else "["):
            end -= 1
        else:
            break
    return url[:end] if end < len(url) else ""


NOT_A_PAGE = {
    "mailto": (
        "This is a mail address, not a web page: there is nothing to open.",
        "Name the address to the person; writing to it is the work of a skill that sends mail.",
    ),
    "tel": (
        "This is a telephone number, not a web page: there is nothing to open.",
        "Name the number to the person.",
    ),
    "sms": (
        "This is a telephone number, not a web page: there is nothing to open.",
        "Name the number to the person.",
    ),
}


async def read(call: Call, args: dict) -> dict:
    opens = args.get("open")
    if opens:
        if isinstance(opens, str):
            opens = [item for item in re.split(r"[,\s]+", opens) if item]
        return await open_each(call, [str(item).strip().strip("[]") for item in opens])
    url = as_meant(str(args.get("url") or ""))
    ref = str(args.get("ref") or "").strip().strip("[]")
    part = max(1, as_int(args.get("part"), 1))
    if url.split(":")[0].lower() in NOT_A_PAGE:
        return failed(*NOT_A_PAGE[url.split(":")[0].lower()])
    if args.get("download") or args.get("as_file"):
        # A download a click started, or a file handed over as it is.
        got = await tools.prepare_document(call, args)
        return {"_document": got} if "data" in got else got
    await call.open()
    if ref and not url:
        try:
            locator = await call.browser.locate(call.thread, call.page, ref)
            source = await locator.evaluate(tools._SOURCE)
        except Stale:
            return failed(
                f"The reference {ref} is stale: its element is no longer on this page.",
                "Take one from the newest reading of the page (read without arguments).",
            )
        except PlaywrightError as exc:
            return failed(f"The element could not be looked at: {tools.first_line(exc)}")
        if source["what"] == "picture":
            return await look(call, {"ref": ref})
        if source["what"] == "link" and source["url"].lower().startswith(("http://", "https://")):
            url = source["url"]
        else:
            return await click(call, {"ref": ref})
    if not url:
        view = await call.look()
        view, consent_note = await call.tidy_up(view)
        text, _ = await reading(call, view, part)
        answer: dict[str, Any] = {"status": "ok", "page": text}
        said = ([consent_note] if consent_note else []) + call.messages()
        if said:
            answer["happened"] = " ".join(said)
        return answer
    url = (
        urljoin(call.page.url, url)
        if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", url) and url.startswith(("/", "#", "?", "."))
        else address_of(url)
    )
    if not url.lower().startswith(("http://", "https://")):
        return failed("Only http and https addresses can be opened.")
    answer = await open_address(call, url, part, args)
    shorter = without_sentence_end(url)
    if shorter and answer.get("obstacle") == "not_found":
        # Copied out of a sentence, an address takes the sentence's end along.
        again = await open_address(call, shorter, part, args)
        if "_file" in again or (again.get("status") == "ok" and not again.get("obstacle")):
            again["happened"] = (
                f"There is no page at the address as it was given; its end ({url[len(shorter) :]}) was not part "
                f"of the address, and this is {shorter}. " + again.get("happened", "")
            ).strip()
            return again
    return answer


async def open_address(call: Call, url: str, part: int, args: dict) -> dict:
    if FILE_ENDINGS.search(urlparse(url).path):
        return await document(call, url, as_int(args.get("page"), part))
    return await open_page(call, url, part, as_int(args.get("page"), 1))


async def open_page(call: Call, url: str, part: int, file_page: int) -> dict:
    happened: list[str] = []
    status: Optional[int] = None
    how = ""
    try:
        response, how = await call.go(url)
        if response is not None:
            status = response.status
            kind = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
            if kind and kind not in PAGE_TYPES and not kind.startswith("text/plain"):
                return await document(call, url, file_page)
        if how == "again":
            happened.append(tools.OPENED_AGAIN)
    except PlaywrightTimeout:
        # Nothing has come: what the tab shows is the page from before.
        return failed(
            f"{url} did not answer within {browser_module.NAVIGATION_MS // 1000} seconds: the site is down or very slow.",
            "Try once more later in this task; meanwhile look for the information elsewhere, or tell the person "
            "the address so they can open it themselves.",
        )
    except PlaywrightError as exc:
        text = str(exc)
        if "download" in text.lower():
            await asyncio.sleep(0.3)
            await call.browser.take_download(call.thread, reader.max_bytes(call.config))
            return await document(call, url, file_page)
        if "NS_BINDING_ABORTED" in text:
            return failed(
                f"Opening {url} was cut short because the tab went somewhere else at the same moment.",
                "Open one address at a time and read the result before the next.",
            )
        return await without_browser(call, url, tools.reason_of(text))
    await call.browser.settle(call.page, 4000, loaded=True)
    if await call.browser.forwarded(call.page):
        # What is read is the page it was passed on to, not the one that answered first.
        status = None
        happened.append("The address passed the visitor on to another one after a moment; that page is read here.")
    await call.browser.claim_new_tabs(call.thread)
    view = await call.look()
    view, consent_note = await call.tidy_up(view)
    call.browser.dirty()
    text, doc = await reading(call, view, part)
    answer: dict[str, Any] = {"status": "ok"}
    shown = view.text + "\n" + "\n".join(layer.get("text") or "" for layer in view.layers if not layer.get("consent"))
    stats = dict(doc.get("stats") or {}, clickables=len(view.elements))
    obstacle = obstacles.of(status, url, view.url, view.title, shown, stats)
    if obstacle:
        answer["obstacle"] = obstacle["kind"]
        answer["problem"] = obstacle["says"]
        answer["try"] = obstacle["next"]
        if obstacle["kind"] != "sign_in":
            answer["status"] = "failed"
        else:
            call.thread.wanted = url
    if how == "hung" and answer.get("obstacle") in (None, "empty"):
        answer.update({"status": "failed", "obstacle": "hung", "problem": tools.HUNG, "try": tools.HUNG_NEXT})
    if consent_note:
        happened.append(consent_note)
    happened.extend(call.messages())
    if happened:
        answer["happened"] = " ".join(happened)
    answer["page"] = text
    return answer


async def without_browser(call: Call, url: str, why: str) -> dict:
    """A page the browser could not open, read as it comes over the wire."""
    if not plain_wanted(call.config):
        return failed(f"{url} could not be opened: {why}", "Check the address, or search for the page.")
    data, content_type, problem = await tools.fetch(call, url, reader.max_bytes(call.config))
    if data is None:
        return failed(f"{url} could not be opened: {why}", "Check the address, or search for the page.")
    if attachments.kind_of(tools.filename_of(url, content_type), content_type, data) != "html":
        return {
            "_file": {
                "data": data,
                "filename": tools.filename_of(url, content_type),
                "content_type": content_type,
                "source": url,
                "page": 1,
            }
        }
    doc = plain.read(plain.decode(data, content_type), url)
    obstacle = obstacles.of(
        None, url, url, doc["title"], re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", doc["text"]), doc["stats"]
    )
    answer: dict[str, Any] = {
        "status": "failed" if obstacle and obstacle["kind"] != "sign_in" else "ok",
        "happened": f"The browser could not open this page ({why}); it was read without the browser, "
        "so nothing on it can be clicked or filled.",
        "page": f"URL: {url}\nTitle: {doc['title']}\n\n=== Page ===\n" + parts_of(doc["text"])[0],
    }
    if obstacle:
        answer.update({"obstacle": obstacle["kind"], "problem": obstacle["says"], "try": obstacle["next"]})
    return answer


async def document(call: Call, url: str, page: int) -> dict:
    """A file behind an address: fetched here, read after the browser is free."""
    data, content_type, why = await tools.fetch(call, url, reader.max_bytes(call.config))
    if data is None:
        return failed(f"{url[:200]} could not be read. {why}")
    filename = tools.filename_of(url, content_type)
    if attachments.kind_of(filename, content_type, data) == "html":
        # It only looked like a file.
        return await open_page_plainly(call, url)
    return {"_file": {"data": data, "filename": filename, "content_type": content_type, "source": url, "page": page}}


async def open_page_plainly(call: Call, url: str) -> dict:
    try:
        await call.page.goto(url, wait_until="domcontentloaded")
    except PlaywrightError as exc:
        return await without_browser(call, url, tools.reason_of(str(exc)))
    await call.browser.settle(call.page, 4000, loaded=True)
    view = await call.look()
    view, consent_note = await call.tidy_up(view)
    text, _ = await reading(call, view, 1)
    answer: dict[str, Any] = {"status": "ok", "page": text}
    if consent_note:
        answer["happened"] = consent_note
    return answer


# ── Opening several things in turn ───────────────────────────────────────────

_NOT_TO_OPEN = """el => {
  const type = (el.getAttribute('type') || '').toLowerCase();
  if (el.localName === 'input' || el.localName === 'select' || el.localName === 'textarea') return 'It is a field, not something to open.';
  if (type === 'submit' || type === 'reset' || type === 'image') return 'It sends or empties a form.';
  if (el.localName === 'button' && el.closest('form') && type !== 'button') return 'It is a button of a form and may send it.';
  return '';
}"""

_CLOSE = re.compile(r"schlie(ß|ss)en|close|zur(ü|ue)ck|back|^[×x✕✖]$|fenster", re.IGNORECASE)


async def close_what_opened(call: Call, before: View, after: View) -> View:
    """Put the page back as it was before something was opened on it."""
    if after.url.split("#")[0] != before.url.split("#")[0]:
        try:
            await call.page.go_back(wait_until="domcontentloaded", timeout=15_000)
        except PlaywrightError:
            pass
        await call.browser.settle(call.page, 4000, loaded=True)
        return await call.look()
    old = {layer.get("ref") for layer in before.layers}
    fresh = [
        index for index, layer in enumerate(after.layers) if layer.get("ref") not in old and not layer.get("consent")
    ]
    if not fresh:
        return after
    try:
        await call.page.keyboard.press("Escape")
    except PlaywrightError:
        pass
    await call.browser.settle(call.page, 1500)
    now = await call.look()
    still = [layer for layer in now.layers if layer.get("ref") not in old and not layer.get("consent")]
    if not still:
        return now
    for index in fresh:
        buttons = [e for e in after.elements if e.get("layer") == index and _CLOSE.search(e.get("label") or "")]
        for button in buttons[:2]:
            try:
                locator = await call.browser.locate(call.thread, call.page, button["ref"])
                await locator.click(timeout=3000)
            except (Stale, PlaywrightError):
                continue
            await call.browser.settle(call.page, 1500)
            now = await call.look()
            if not [layer for layer in now.layers if layer.get("ref") not in old and not layer.get("consent")]:
                return now
    return now


async def open_each(call: Call, refs: list[str]) -> dict:
    """Open each of the named things in turn, tell what each showed, and
    put the page back in between: a list of articles that open in a
    window, the sections of an accordion, the tabs of a box."""
    refs = [ref for ref in dict.fromkeys(refs) if ref]
    if not refs:
        return failed("Nothing to open was named.", "Pass open: a list of references from the reading of the page.")
    left_out = refs[OPEN_AT_MOST:]
    refs = refs[:OPEN_AT_MOST]
    await call.open()
    limit = reader.max_bytes(call.config)
    opened: list[dict] = []
    pictures: list[dict] = []
    attached: dict[str, str] = {}
    for ref in refs:
        before = await call.look()
        entry: dict[str, Any] = {"ref": ref}
        opened.append(entry)
        try:
            locator = await call.browser.locate(call.thread, call.page, ref)
            refused = await locator.evaluate(_NOT_TO_OPEN)
        except Stale:
            entry["problem"] = "This reference is stale: its element is no longer on the page."
            continue
        except PlaywrightError as exc:
            entry["problem"] = tools.first_line(exc)
            continue
        known = next((e for e in before.elements if e["ref"] == ref), None)
        if known:
            entry["what"] = render.element_line(known)
        if refused:
            entry["problem"] = refused + " Use click for it."
            continue
        try:
            await press(locator)
        except PlaywrightTimeout as exc:
            entry["problem"] = " ".join(tools.why_not(exc, before))
            continue
        except PlaywrightError as exc:
            entry["problem"] = tools.first_line(exc)
            continue
        moved = call.page.url.split("#")[0] != before.url.split("#")[0]
        await call.browser.settle(call.page, 4000 if moved else 3000, loaded=moved)
        fresh_tabs = await call.browser.claim_new_tabs(call.thread)
        page_before = call.page
        if fresh_tabs:
            call.page = call.thread.page() or call.page
            await call.browser.settle(call.page, 4000, loaded=True)
        after = await call.look()
        after, _ = await call.tidy_up(after)
        if fresh_tabs or moved:
            text, _ = await reading(call, after, 1)
            entry["showed"] = text[:6000] + ("\n… (read its address for the rest)" if len(text) > 6000 else "")
            new_pictures = [p for p in after.pictures if p.get("src")][:2]
        elif after.signature() == before.signature():
            entry["problem"] = "Nothing on the page was different after it."
            continue
        else:
            text = render.changes(before, after, *call.tab(), call.thread.known)
            text = "\n".join(line for line in text.split("\n")[2:] if not line.startswith("! "))
            # Pictures are told below; the layer's own buttons are not what was asked for.
            text = re.sub(r"\n(In this layer|Pictures in this layer)[^\n]*(\n\[[^\n]*)*", "", text)
            text = text.replace("The refs from before are still valid.", "").strip()
            entry["showed"] = text[:5000]
            # A window that is reused for every article keeps its picture
            # frames and changes what they show: new is what shows another
            # picture than before, or sits in what just opened.
            old_pictures = {(p["ref"], p.get("src")) for p in before.pictures}
            old_layers = {layer.get("ref") for layer in before.layers}
            fresh_layers = {
                index
                for index, layer in enumerate(after.layers)
                if layer.get("ref") not in old_layers and not layer.get("consent")
            }
            new_pictures, seen_sources = [], set()
            for p in after.pictures:
                if not p.get("src") or p["src"] in seen_sources:
                    continue
                if (p["ref"], p["src"]) not in old_pictures or p.get("layer") in fresh_layers:
                    seen_sources.add(p["src"])
                    new_pictures.append(p)
        for picture in new_pictures[:3]:
            if not picture.get("src"):
                continue
            if picture["src"] in attached:
                # Two references that open the same thing: its picture is told once.
                entry["note"] = f"It shows the same picture as {attached[picture['src']]}."
                continue
            attached[picture["src"]] = ref
            data, content_type, _ = await tools.fetch(call, picture["src"], limit)
            if data is None:
                continue
            pictures.append(
                {
                    "data": data,
                    "filename": tools.filename_of(picture["src"], content_type),
                    "content_type": content_type,
                    "source": picture["src"],
                    "label": f"picture from {ref}" + (f" ({picture['alt']})" if picture.get("alt") else ""),
                    "of": ref,
                    "only_with_text": True,
                }
            )
        if fresh_tabs:
            try:
                await call.page.close()
            except PlaywrightError:
                pass
            call.thread.page()
            call.page = page_before if not page_before.is_closed() else (call.thread.page() or call.page)
            if page_before in call.thread.tabs:
                call.thread.active = call.thread.tabs.index(page_before)
        else:
            await close_what_opened(call, before, after)
    call.browser.dirty()
    worked = [entry for entry in opened if "showed" in entry]
    answer: dict[str, Any] = {
        "status": "ok" if worked else "failed",
        "opened": opened,
        "happened": f"Opened {len(worked)} of {len(refs)} in turn; the page is back as it was after each.",
    }
    if not worked:
        answer["problem"] = "None of them opened anything."
        answer["try"] = "click one of them to see what it does, or read the page again for fresh references."
    if left_out:
        answer["note"] = f"At most {OPEN_AT_MOST} are opened in one call. Not opened yet: {', '.join(left_out)}."
    if pictures:
        answer["_pictures"] = pictures
    return answer


async def press(locator: Locator) -> bool:
    """Click; a thing that is in the page but folded away (in a closed
    menu) is activated directly.  True when that was so."""
    folded = await locator.evaluate(
        """el => {
            const r = el.getBoundingClientRect();
            const cs = getComputedStyle(el);
            if (r.width < 1 || r.height < 1 || cs.visibility === 'hidden' || cs.display === 'none') return true;
            const far = r.right < -50 || r.bottom + window.scrollY < -50 || r.left > document.documentElement.scrollWidth + 50;
            return far;
        }"""
    )
    if folded:
        await locator.evaluate("el => el.click()")
        return True
    await locator.click(timeout=tools.ACTION_TIMEOUT_MS)
    return False


# ── Clicking, with what opened shown ─────────────────────────────────────────


async def click(call: Call, args: dict) -> dict:
    await call.open()
    direct = False

    async def do(locator: Locator) -> None:
        nonlocal direct
        direct = await press(locator)

    answer = await tools.act(call, args, do, "Clicked")
    if direct and answer.get("happened"):
        answer["happened"] += (
            " (It was folded away on the page, in a closed menu or section, and was activated directly.)"
        )
    if answer.get("status") != "ok":
        return answer
    view = await call.look()
    shown = call.thread.shown_pictures
    fresh = []
    for p in view.pictures:
        if "layer" in p and p.get("src") and p["src"] not in shown and p["src"] not in [f["src"] for f in fresh]:
            fresh.append(p)
    pictures = []
    for picture in fresh[:PICTURES_AFTER_CLICK]:
        shown.add(picture["src"])
        data, content_type, _ = await tools.fetch(call, picture["src"], reader.max_bytes(call.config))
        if data is None:
            continue
        pictures.append(
            {
                "data": data,
                "filename": tools.filename_of(picture["src"], content_type),
                "content_type": content_type,
                "source": picture["src"],
                "label": f"picture [{picture['ref']}] in what just opened",
            }
        )
    if pictures:
        answer["_pictures"] = pictures
    return answer


# ── Looking ──────────────────────────────────────────────────────────────────


async def look(call: Call, args: dict) -> dict:
    """A picture, or the page as a picture."""
    await call.open()
    ref = str(args.get("ref") or "").strip().strip("[]")
    url = str(args.get("url") or "").strip()
    limit = reader.max_bytes(call.config)
    if ref:
        try:
            locator = await call.browser.locate(call.thread, call.page, ref)
            source = await locator.evaluate(tools._SOURCE)
        except Stale:
            return failed(
                f"The reference {ref} is stale: its element is no longer on this page.",
                "find with kind=picture lists the pictures there are now; a picture's address works too (url).",
            )
        except PlaywrightError as exc:
            return failed(f"The element could not be looked at: {tools.first_line(exc)}")
        if source["what"] == "picture" and source["url"]:
            data, content_type, why = await tools.fetch(call, source["url"], limit)
            if (
                data is not None
                and attachments.kind_of(tools.filename_of(source["url"], content_type), content_type, data) == "image"
            ):
                return {
                    "status": "ok",
                    "_pictures": [
                        {
                            "data": data,
                            "filename": tools.filename_of(source["url"], content_type),
                            "content_type": content_type,
                            "source": source["url"]
                            if not source["url"].startswith("data:")
                            else "a picture written into the page",
                            "label": f"picture [{ref}]",
                        }
                    ],
                }
        try:
            data = await locator.screenshot(type="png", timeout=8000)
        except PlaywrightError as exc:
            return failed(
                f"[{ref}] could not be turned into a picture: {tools.first_line(exc)}",
                "It may be folded away: open what it sits in first, or look without arguments at the window.",
            )
        return {
            "status": "ok",
            "_pictures": [
                {
                    "data": data,
                    "filename": "element.png",
                    "content_type": "image/png",
                    "source": f"[{ref}] as the page shows it",
                    "label": f"[{ref}] as the page shows it",
                    "shot": True,
                }
            ],
        }
    if url:
        url = urljoin(call.page.url, url)
        data, content_type, why = await tools.fetch(call, url, limit)
        if data is None:
            return failed(f"{url[:200]} could not be fetched. {why}")
        if attachments.kind_of(tools.filename_of(url, content_type), content_type, data) != "image":
            return failed("This address is not a picture.", "read opens pages and reads files.")
        return {
            "status": "ok",
            "_pictures": [
                {
                    "data": data,
                    "filename": tools.filename_of(url, content_type),
                    "content_type": content_type,
                    "source": url,
                    "label": "the picture at this address",
                }
            ],
        }
    shots = []
    try:
        if args.get("whole_page"):
            size = await call.page.evaluate(
                "() => ({ w: window.innerWidth, h: window.innerHeight, total: document.documentElement.scrollHeight })"
            )
            count = max(1, min(3, -(-size["total"] // size["h"])))
            for index in range(count):
                top = index * size["h"]
                height = min(size["h"], size["total"] - top)
                if height < 40:
                    break
                shots.append(
                    (
                        await call.page.screenshot(
                            type="png", full_page=True, clip={"x": 0, "y": top, "width": size["w"], "height": height}
                        ),
                        f"the page, screen {index + 1} of {count} from the top",
                    )
                )
        else:
            shots.append((await call.page.screenshot(type="png"), "what the window shows now"))
    except PlaywrightError as exc:
        return failed(f"The page could not be turned into a picture: {tools.first_line(exc)}")
    return {
        "status": "ok",
        "showing": call.page.url,
        "_pictures": [
            {
                "data": data,
                "filename": f"page-{index + 1}.png",
                "content_type": "image/png",
                "source": label,
                "label": label,
                "shot": True,
            }
            for index, (data, label) in enumerate(shots)
        ],
    }


# ── Pictures for the person ──────────────────────────────────────────────────

SHOW_AT_MOST = 8
SHOW_SECONDS = 70
_ALT = """el => {
  const own = (e) => (e.getAttribute('alt') || e.getAttribute('aria-label') || e.getAttribute('title') || '').trim();
  const img = el.localName === 'img' ? el : el.querySelector('img');
  let text = own(el) || (img ? own(img) : '');
  const figure = el.closest('figure');
  if (!text && figure && figure.querySelector('figcaption')) text = figure.querySelector('figcaption').innerText.trim();
  return text.replace(/\\s+/g, ' ').slice(0, 200);
}"""


def _listed(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [item for item in re.split(r"[,\s]+", value) if item]
    if not isinstance(value, list):
        return []
    return [str(item).strip().strip("[]") for item in value if str(item).strip()]


async def show_pictures(call: Call, args: dict) -> dict:
    """Fetch pictures (by reference on the open page, or by address) so
    that they can be handed to the person as files.  The browser fetches
    them, with its cookies and through its proxy; what is done with the
    bytes happens in finish, once the browser is free."""
    wanted = [("ref", ref) for ref in _listed(args.get("refs"))] + [("url", url) for url in _listed(args.get("urls"))]
    if not wanted:
        return failed(
            "No picture was named.",
            "Pass refs (references of pictures on the open page; find with kind=picture lists them) or urls "
            "(addresses of pictures).",
        )
    await call.open()
    limit = reader.max_bytes(call.config)
    started = time.monotonic()
    fetched: list[dict] = []
    problems: list[dict] = []
    seen: set[str] = set()
    for kind, value in wanted[:SHOW_AT_MOST]:
        name = f"[{value}]" if kind == "ref" else value[:200]
        if time.monotonic() - started > SHOW_SECONDS:
            problems.append({"picture": name, "problem": "Not fetched: the pictures before it took too long."})
            continue
        shows = ""
        locator: Optional[Locator] = None
        if kind == "ref":
            try:
                locator = await call.browser.locate(call.thread, call.page, value)
                source = await locator.evaluate(tools._SOURCE)
                shows = await locator.evaluate(_ALT)
            except Stale:
                problems.append(
                    {"picture": name, "problem": "The reference is stale: its element is no longer on this page."}
                )
                continue
            except PlaywrightError as exc:
                problems.append({"picture": name, "problem": f"It could not be looked at: {tools.first_line(exc)}"})
                continue
            url = source["url"] or ""
            if not url.lower().startswith(("http://", "https://", "data:")):
                problems.append({"picture": name, "problem": "This element has no picture to fetch."})
                continue
        else:
            url = urljoin(call.page.url, value)
            if not url.lower().startswith(("http://", "https://")):
                problems.append({"picture": name, "problem": "Only http and https addresses can be fetched."})
                continue
        if url in seen:
            continue
        seen.add(url)
        data, content_type, why = await tools.fetch(call, url, limit)
        if data is None:
            problems.append({"picture": name, "problem": why})
            continue
        fetched.append(
            {
                "data": data,
                "name": name,
                "filename": tools.filename_of(url, content_type),
                "address": url if not url.startswith("data:") else "",
                "shows": shows,
            }
        )
    page_address = call.page.url if call.page.url.lower().startswith(("http://", "https://")) else ""
    return {
        "_show": {
            "fetched": fetched,
            "problems": problems,
            "left_out": len(wanted) - min(len(wanted), SHOW_AT_MOST),
            "page": page_address,
        }
    }


_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def _file_name(raw: str, media_type: str, taken: set[str]) -> str:
    stem = _UNSAFE_NAME.sub("-", raw.rsplit(".", 1)[0] if "." in raw else raw).strip("-.")[:60] or "picture"
    ending = ".png" if media_type == "image/png" else ".jpg"
    name, number = stem + ending, 1
    while name.lower() in taken:
        number += 1
        name = f"{stem}-{number}{ending}"
    taken.add(name.lower())
    return name


def hand_over(call: Call, show: dict) -> dict:
    """Every fetched picture is checked by its content and written anew
    (pictures.for_the_person), then put on the shelf for the server."""
    fetched, problems = show["fetched"], list(show["problems"])
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        made = list(pool.map(lambda item: reader.for_the_person(item["data"]), fetched))
    artifacts: list[dict] = []
    listed: list[dict] = []
    taken: set[str] = set()
    for item, picture in zip(fetched, made, strict=True):
        if not picture.get("ok"):
            problems.append({"picture": item["name"], "problem": picture.get("problem") or "It could not be opened."})
            continue
        data = base64.b64decode(picture["data"])
        filename = _file_name(item["filename"], picture["media_type"], taken)
        artifacts.append(
            {
                "capability_artifact_id": call.shelf.put(data, filename, picture["media_type"]),
                "filename": filename,
                "mime_type": picture["media_type"],
            }
        )
        entry: dict[str, Any] = {"file": filename, "width": picture["width"], "height": picture["height"]}
        entry["size_kb"] = max(1, len(data) // 1024)
        if item["shows"]:
            entry["shows"] = item["shows"]
        if item["address"]:
            entry["address"] = item["address"]
        listed.append(entry)
    if not artifacts:
        answer = failed(
            "No picture could be handed over.",
            "Take other pictures of the page (find with kind=picture lists them with their sizes), or tell the "
            "person that these could not be fetched and give their addresses.",
        )
        answer["not_handed_over"] = problems
        return answer
    count = len(artifacts)
    answer: dict[str, Any] = {
        "status": "ok",
        "happened": (
            f"{count} picture{'s are' if count != 1 else ' is'} handed over and "
            f"{'are' if count != 1 else 'is'} shown to the person together with your reply, as "
            f"{'pictures' if count != 1 else 'a picture'}. Say in your reply what they show and where they are "
            "from; do not list their addresses instead, and do not describe them as if the person could not see them."
        ),
        "artifacts": artifacts,
        "handed_over": listed,
        "to_pass_on": (
            "Each file in artifacts has an artifact_id (match by filename). To send or mail a picture, pass "
            'attachments: [{"artifact_id": "..."}] to the tool of the skill that sends.'
        ),
    }
    if show.get("page"):
        answer["from_page"] = show["page"]
    if problems:
        answer["not_handed_over"] = problems
    if show.get("left_out"):
        answer["more"] = (
            f"{show['left_out']} more were named than one call hands over ({SHOW_AT_MOST}); "
            "call again for them if the person wants more."
        )
    return answer


# ── After the browser is free: reading files and pictures ────────────────────


def _recognised(content: dict) -> tuple[str, str]:
    text = content.get("text") or ""
    note = (content.get("note") or "").replace("This is a picture, and a picture cannot be shown to you.", "").strip()
    note = note.replace(
        "The text below was recognised in it and may contain mistakes, above all in numbers; what else the picture shows is not known.",
        "",
    ).strip()
    return text, note


def finish(call: Call, answer: dict) -> dict:
    """What takes time and no browser: reading a file, recognising the
    text in pictures and preparing them for a model that can see.  Each
    reading is a process of its own without cookies or keys."""
    whole = answer.pop("_document", None)
    if whole is not None:
        return tools.finish_document(call, call.args, whole)
    show = answer.pop("_show", None)
    if show is not None:
        return hand_over(call, show)
    file = answer.pop("_file", None)
    pictures = answer.pop("_pictures", None) or []
    if file:
        kind = attachments.kind_of(file["filename"], file["content_type"], file["data"])
        if kind == "image":
            pictures = [dict(file, label="the picture at this address")] + pictures
            answer.setdefault("status", "ok")
        else:
            content = reader.read(file["data"], file["filename"], file["content_type"], file.get("page") or 1)
            answer.update(
                {
                    "status": "ok" if content.get("text") else "failed",
                    "source": file["source"],
                    "kind": content.get("kind") or kind,
                    "size_kb": max(1, len(file["data"]) // 1024),
                }
            )
            if content.get("text"):
                answer["text"] = content["text"]
                if content.get("note"):
                    answer["note"] = content["note"]
            else:
                answer["problem"] = content.get("note") or "Nothing could be read in it."
            for key in ("page", "page_count", "next_page"):
                if content.get(key) is not None:
                    answer[key] = content[key]
            if content.get("next_page"):
                answer["more"] = f"read with url and page={content['next_page']} reads on."
    if not pictures:
        return answer
    see = pictures_wanted(call.config)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        contents = list(
            pool.map(lambda p: reader.read(p["data"], p["filename"], p["content_type"], 1, see=see), pictures)
        )
    listed = []
    images: list[dict] = []
    with_text: dict[Any, bool] = {}
    for picture, content in zip(pictures, contents, strict=True):
        if _recognised(content)[0]:
            with_text[picture.get("of")] = True
    for picture, content in zip(pictures, contents, strict=True):
        text, note = _recognised(content)
        entry: dict[str, Any] = {"picture": picture["label"]}
        if not picture.get("shot"):
            entry["address"] = picture["source"]
        if picture.get("of"):
            entry["of"] = picture["of"]
        entry["recognised_text"] = text if text else "(none" + (f": {note}" if note else "") + ")"
        prepared = content.get("picture")
        attach = bool(prepared) and len(images) < PICTURES_PER_RESULT
        if attach and picture.get("only_with_text") and not text:
            # A photo beside a table: named, not shown, to keep the result
            # small; shown only when nothing of its group has text.
            group = picture.get("of")
            attach = not with_text.get(group) and not any(image.get("of") == group for image in images)
        if attach:
            artifact = call.shelf.put(base64.b64decode(prepared["data"]), picture["filename"], prepared["media_type"])
            images.append(
                {
                    "capability_artifact_id": artifact,
                    "mime_type": prepared["media_type"],
                    "label": picture["label"],
                    "width": prepared["width"],
                    "height": prepared["height"],
                    "of": picture.get("of"),
                }
            )
            entry["attached"] = True
        elif see and prepared:
            entry["attached"] = False
            entry["to_see_it"] = "look with its address (url)"
        listed.append(entry)
    answer["pictures"] = listed
    if images:
        for image in images:
            if image.get("of") is None:
                image.pop("of", None)
        answer["images"] = images
        answer["note"] = (answer.get("note", "") + " " + SEEN_NOTE).strip()
    else:
        answer["note"] = (
            answer.get("note", "")
            + " The text was recognised in the picture by machine and may be wrong, above all in numbers."
        ).strip()
    if (
        answer.get("status") == "ok"
        and not file
        and not images
        and not any(e["recognised_text"] and not e["recognised_text"].startswith("(none") for e in listed)
        and "opened" not in answer
        and "page" not in answer
    ):
        answer["status"] = "failed"
        answer["problem"] = "No text was recognised in the picture, and it could not be attached for you to look at."
        answer["try"] = "Tell the person what the page says around it, with the picture's address."
    return answer


# ── Finding ──────────────────────────────────────────────────────────────────


async def find(call: Call, args: dict) -> dict:
    query = str(args.get("query") or "").strip()
    kind = str(args.get("kind") or "any").lower()
    if not query and kind in ("any", "text"):
        return failed("Nothing to look for was given.", "Pass query: a word, some words, or /a pattern/.")
    await call.open()
    view = await call.look()
    answer: dict[str, Any] = {"status": "ok"}
    found_any = False
    if query and kind in ("any", "text"):
        doc = await call.browser.readable(call.thread, call.page, view)
        whole = "\n".join([layer.get("text") or "" for layer in view.layers] + [doc["text"]])
        pattern = render.matcher(query)
        lines = whole.split("\n")
        passages: list[str] = []
        count = 0
        position = 0
        last = -2
        for index, line in enumerate(lines):
            hits = len(pattern.findall(line))
            if hits:
                count += hits
                if len(passages) < 12 and index > last:
                    around = lines[max(0, index - 1) : index + 2]
                    passage = " / ".join(piece[:400] for piece in around if piece)
                    passages.append(f"{passage}  (part {position // PART_CHARS + 1})")
                    last = index + 1
            position += len(line) + 1
        answer["times_in_text"] = count
        if passages:
            answer["passages"] = passages
            found_any = True
    if kind != "text":
        listing = await tools.find_elements(
            call, {"query": query, "kind": "any" if kind == "any" else kind, "limit": args.get("limit") or 60}
        )
        if listing.get("elements"):
            answer["elements"] = listing["elements"]
            found_any = True
            if listing.get("note"):
                answer["more"] = listing["note"]
    if not found_any:
        pictures = len(view.pictures)
        answer["note"] = "Nothing on the page matches, in what it shows or in what is folded away." + (
            f" The page has {pictures} picture{'s' if pictures != 1 else ''}: what stands in a picture is not text "
            "(look shows one)."
            if pictures
            else ""
        )
    notes = render.notices(view)
    if notes:
        answer["notice"] = " ".join(notes)
    return answer


# ── Searching ────────────────────────────────────────────────────────────────


def _duck_results(html: str, limit: int) -> list[dict]:
    results = []
    for match in re.finditer(
        r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="[^"]*result__a|\Z)',
        html,
        re.DOTALL,
    ):
        href, title, rest = match.groups()
        href = href.replace("&amp;", "&")
        if "uddg=" in href:
            target = parse_qs(urlparse(href if "://" in href else "https:" + href).query).get("uddg", [""])[0]
            href = target or href
        if not href.startswith(("http://", "https://")) or "duckduckgo.com/y.js" in href:
            continue
        snippet = re.search(r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>', rest, re.DOTALL)
        strip = lambda s: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s or "")).strip()  # noqa: E731
        results.append(
            {
                "position": len(results) + 1,
                "title": _unescape(strip(title)),
                "url": href,
                "snippet": _unescape(strip(snippet.group(1) if snippet else "")),
            }
        )
        if len(results) >= limit:
            break
    return results


def _unescape(text: str) -> str:
    import html as html_module

    return html_module.unescape(text)


async def search_without_key(call: Call, query: str, count: int) -> dict:
    """Without a search key: a search page made for simple clients first,
    then the browser on a search engine's own page."""
    await call.open()
    assert call.browser.context is not None
    try:
        response = await call.browser.context.request.get(
            f"https://html.duckduckgo.com/html/?q={quote_plus(query)}", timeout=15_000, fail_on_status_code=False
        )
        try:
            body = (await response.body()).decode("utf-8", "replace") if response.status == 200 else ""
        finally:
            await response.dispose()
    except PlaywrightError:
        body = ""
    results = _duck_results(body, count) if body else []
    if results:
        return {"status": "ok", "source": "search page", "query": query, "results": results}
    return await tools.search_in_browser(call, query, count)


async def read_top(call: Call, answer: dict, count: int) -> dict:
    """Read the first results as well, so that one call often answers."""
    results = [
        r for r in answer.get("results") or [] if isinstance(r, dict) and str(r.get("url") or "").startswith("http")
    ]
    if not results or count <= 0:
        return answer
    await call.open()
    limit = min(reader.max_bytes(call.config), 3 * 1024 * 1024)

    async def one(result: dict) -> None:
        url = result["url"]
        if FILE_ENDINGS.search(urlparse(url).path):
            result["read"] = "(a file: read with its address reads it)"
            return
        try:
            data, content_type, why = await asyncio.wait_for(tools.fetch(call, url, limit), 12)
        except asyncio.TimeoutError:
            data, content_type, why = None, "", "It took too long."
        if data is None:
            result["read"] = f"(could not be read here: {why} read with its address tries the browser)"
            return
        if attachments.kind_of(tools.filename_of(url, content_type), content_type, data) != "html":
            result["read"] = "(a file: read with its address reads it)"
            return
        doc = plain.read(plain.decode(data, content_type), url)
        shown = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", doc["text"])
        obstacle = obstacles.of(None, url, url, doc["title"], shown, doc["stats"])
        if obstacle:
            result["read"] = f"({obstacle['says']})"
        elif doc["thin"]:
            result["read"] = "(the page builds itself by script: read with its address opens it in the browser)"
        else:
            text = doc["text"]
            result["read"] = text[:READ_TOP_CHARS] + (
                "\n… (read with its address for the whole page)" if len(text) > READ_TOP_CHARS else ""
            )

    await asyncio.gather(*(one(result) for result in results[:count]))
    return answer


async def search(call: Call, args: dict, found: Optional[dict]) -> dict:
    query = str(args.get("query") or "").strip()
    count = min(max(as_int(args.get("num_results"), 8), 1), 20)
    answer = found if found is not None else await search_without_key(call, query, count)
    if answer.get("status", "ok") != "ok":
        return answer
    try:
        top = min(max(int(args.get("read_top", 2)), 0), READ_TOP_AT_MOST)
    except (TypeError, ValueError):
        top = 2
    if top and plain_wanted(call.config):
        answer = await read_top(call, answer, top)
    elif top:
        answer["note"] = "Reading results along with the search is switched off here; read each with its address."
    return answer


def search_by_key(args: dict, config: dict) -> Optional[dict]:
    text, _ = search_services.by_api(
        str(args.get("query")),
        min(max(as_int(args.get("num_results"), 8), 1), 20),
        str(args.get("search_engine") or "google"),
        config,
    )
    if not text:
        return None
    import json

    try:
        found = json.loads(text)
    except ValueError:
        return None
    if not isinstance(found, dict):
        return None
    found.setdefault("status", "ok")
    return found


# ── Filling ──────────────────────────────────────────────────────────────────


async def fill(call: Call, args: dict) -> dict:
    fields = args.get("fields")
    if isinstance(fields, list) and fields:
        return await fill_each(call, fields)
    return await fill_one(call, args)


async def fill_each(call: Call, fields: list) -> dict:
    """Several fields of a form in one call.  Nothing is sent."""
    done: list[dict] = []
    for item in fields[:FIELDS_AT_MOST]:
        if not isinstance(item, dict):
            done.append({"status": "failed", "problem": "Each field is an object with ref and value."})
            continue
        one = {k: v for k, v in item.items() if k in ("ref", "selector", "value", "clear_first")}
        answer = await fill_one(call, one)
        entry = {"field": str(item.get("ref") or item.get("selector") or "?"), "status": answer.get("status")}
        for key in ("happened", "problem", "try"):
            if answer.get(key):
                entry[key] = answer[key].replace(" Nothing is sent until a click or a key press.", "")
        done.append(entry)
    good = sum(1 for entry in done if entry["status"] in ("ok", "no_change"))
    answer: dict[str, Any] = {
        "status": "ok" if good == len(done) else "failed",
        "filled": done,
        "happened": f"Filled {good} of {len(done)} fields. Nothing is sent until a click or a key press.",
    }
    if good != len(done):
        answer["problem"] = "Not every field took its value; see filled."
        answer["try"] = "Fill the ones that failed again, one at a time."
    if len(fields) > FIELDS_AT_MOST:
        answer["note"] = f"At most {FIELDS_AT_MOST} fields are filled in one call; the rest was left."
    return answer


async def fill_one(call: Call, args: dict) -> dict:
    value = args.get("value")
    if value is None:
        return failed("No text to type was given.", "Pass value.")
    await call.open()
    view = await call.look()
    try:
        locator, _ = await tools.target(call, args, view)
        what = await locator.evaluate("el => el.localName + ':' + (el.getAttribute('type') || '').toLowerCase()")
    except tools.Problem as problem:
        answer = failed(problem.problem, problem.hint)
        if problem.listing:
            answer["matches"] = problem.listing
        return answer
    except PlaywrightError:
        what = ""
    if what.startswith("select"):
        answer = await tools.select_option(call, dict(args, label=str(value), value=None))
        if answer.get("status") == "failed":
            other = await tools.select_option(call, dict(args, label=None, value=str(value)))
            if other.get("status") == "ok":
                answer = other
        return answer
    if what in ("input:checkbox", "input:radio"):
        on = str(value).strip().lower() not in ("false", "no", "off", "0", "nein", "aus", "unchecked", "")

        async def do(target: Locator) -> None:
            if on:
                await target.check(timeout=tools.ACTION_TIMEOUT_MS)
            else:
                await target.uncheck(timeout=tools.ACTION_TIMEOUT_MS)

        answer = await tools.act(call, args, do, "Ticked" if on else "Unticked")
        if answer.get("status") == "no_change":
            answer = {"status": "ok", "happened": f"It was already {'ticked' if on else 'unticked'}."}
        return answer
    answer = await tools.fill(call, args)
    if answer.get("status") == "ok" and args.get("submit"):
        sent = await tools.press_key(
            call, dict({k: v for k, v in args.items() if k in ("ref", "selector")}, key="Enter")
        )
        sent["happened"] = (
            answer.get("happened", "").replace(" Nothing is sent until a click or a key press.", "")
            + " Then Enter: "
            + sent.get("happened", sent.get("problem", ""))
        ).strip()
        return sent
    return answer


# ── Signing in, and on to what was asked for ─────────────────────────────────


async def sign_in(call: Call, args: dict) -> dict:
    answer = await tools.sign_in(call, args)
    thread = call.thread
    wanted = thread.wanted if thread is not None else None
    if thread is not None:
        thread.wanted = None
    if answer.get("status") == "ok" and wanted and call.page.url.split("#")[0] != wanted.split("#")[0]:
        then = await open_page(call, wanted, 1, 1)
        if then.get("status") == "ok" and not then.get("obstacle"):
            answer["happened"] += f" Then opened {wanted}, the page that was asked for before the sign-in."
            answer["page"] = sessions.scrub(then["page"], call.config)
    return answer


# ── The browser itself ───────────────────────────────────────────────────────

ACTIONS = (
    "back",
    "scroll_down",
    "scroll_up",
    "scroll_to",
    "hover",
    "wait_for",
    "tabs",
    "switch_tab",
    "close_tab",
    "reload",
)


async def browser(call: Call, args: dict) -> dict:
    action = str(args.get("action") or "").strip().lower().replace("-", "_").replace(" ", "_")
    if action in ("back", "go_back"):
        return await tools.go_back(call, args)
    if action in ("scroll_down", "scroll_up"):
        screens = min(max(as_int(args.get("amount"), 1), 1), 10)
        return await tools.scroll(
            call, {"direction": action.split("_")[1], "amount": screens * 900 if screens > 1 else None}
        )
    if action in ("scroll_to", "scroll"):
        if not args.get("ref"):
            return await tools.scroll(call, {"direction": "down", "amount": args.get("amount")})
        return await tools.scroll(call, {"ref": args.get("ref")})
    if action == "hover":
        return await tools.hover(call, args)
    if action in ("wait_for", "wait"):
        return await tools.wait(
            call,
            {
                "text": args.get("text"),
                "selector": args.get("selector"),
                "timeout_seconds": args.get("seconds") or args.get("timeout_seconds"),
            },
        )
    if action in ("tabs", "list_tabs"):
        return await tools.list_tabs(call, args)
    if action == "switch_tab":
        return await tools.switch_tab(call, args)
    if action == "close_tab":
        return await tools.close_tab(call, args)
    if action == "reload":
        await call.open()
        return await open_page(call, call.page.url, 1, 1)
    return failed(f"The browser has no action {action or '(none)'}.", "Pass action: one of " + ", ".join(ACTIONS) + ".")


# What the manifest offers, and what serves each.
HANDLERS = {
    "read": read,
    "look": look,
    "find": find,
    "show_pictures": show_pictures,
    "click": click,
    "fill": fill,
    "browser": browser,
    "sign_in": sign_in,
}

TOOLS = (
    "read",
    "look",
    "find",
    "show_pictures",
    "search",
    "click",
    "fill",
    "press_key",
    "browser",
    "sign_in",
    "forget_sessions",
    "execute_javascript",
)
