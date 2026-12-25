"""The tools, one function each.

Every function answers with a plain object whose `status` says how it
went: `ok`, `failed` (it did not happen; `problem` says why), or
`no_change` (it was done and nothing on the page is different).  A failed
action is never told as `ok`.

No answer carries a top-level key `error`: the server takes such a result
for a failed call and replaces it with one generic line, which would take
the reason and the page away from the model.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import mimetypes
import os
import re
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import quote_plus, unquote, urljoin, urlparse

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Locator, Page
from playwright.async_api import TimeoutError as PlaywrightTimeout

import attachments
import consent
import pagejs
import reader
import render
import search
import sessions
from browser import Browser, Stale, Thread, View

log = logging.getLogger("web-browser.tools")

ACTION_TIMEOUT_MS = 6000
RESULT_TEXT_CHARS = 20000


class Problem(Exception):
    """An action that cannot be done; the answer is ready."""

    def __init__(self, problem: str, hint: str = "", listing: str = "") -> None:
        super().__init__(problem)
        self.problem = problem
        self.hint = hint
        self.listing = listing


def failed(problem: str, hint: str = "", page: str = "") -> dict:
    answer = {"status": "failed", "problem": problem}
    if hint:
        answer["try"] = hint
    if page:
        answer["page"] = page
    return answer


OPENED_AGAIN = "The page hung while loading, so the browser was started afresh and the page was opened again."
HUNG = (
    "The page did not finish loading, also not after the browser was started afresh twice: its scripts have not "
    "run, so its links and buttons will do nothing. This is what is there so far."
)
HUNG_NEXT = (
    "What the page says can be read below. To click on it, read its address again in a minute; if it hangs "
    "again, say so and name the address."
)


class Call:
    """One call: whose tabs, with which settings."""

    def __init__(self, browser: Browser, thread_id: str, config: dict, shelf: reader.Shelf) -> None:
        self.browser = browser
        self.thread_id = thread_id or "default"
        self.config = config
        self.shelf = shelf
        self.args: dict = {}
        self.thread: Thread = None  # type: ignore[assignment]
        self.page: Page = None  # type: ignore[assignment]

    async def open(self) -> None:
        self.thread = await self.browser.thread(self.thread_id)
        page = self.thread.page()
        assert page is not None
        self.page = page

    async def go(self, url: str) -> tuple[Any, str]:
        """Open an address in this conversation's tab: the site's response
        and how the loading went (see `Browser.go`)."""
        try:
            self.thread, self.page, response, how = await self.browser.go(self.thread_id, url)
        except BaseException:
            # After a fresh start the conversation has another tab.
            await self.open()
            raise
        return response, how

    def tab(self) -> tuple[int, int]:
        return self.thread.active + 1, len(self.thread.tabs)

    async def look(self) -> View:
        return await self.browser.look(self.thread, self.page)

    def snapshot(self, view: View, part: int = 1, what: str = "all") -> str:
        return render.snapshot(view, *self.tab(), self.thread.known, part, what)

    def compact(self, view: View) -> str:
        return render.compact(view, *self.tab(), self.thread.known)

    def changes(self, before: View, after: View) -> str:
        return render.changes(before, after, *self.tab(), self.thread.known)

    async def tidy_up(self, view: View) -> tuple[View, str]:
        """Close a consent layer when the setting says so."""
        return await self.browser.close_consent(self.thread, self.page, view, consent.mode_of(self.config))

    def messages(self) -> list[str]:
        said, self.thread.messages = self.thread.messages, []
        return [f"The page showed a message box ({m}); it was closed." for m in said[:3]]


# ── Finding the element an action is for ─────────────────────────────────────


def describe(e: dict) -> str:
    return render.element_line(e)


async def target(call: Call, args: dict, view: View) -> tuple[Locator, str]:
    """The one element the arguments name, and how to call it."""
    ref = args.get("ref")
    if ref is None and args.get("element_index") is not None:
        raise Problem(
            "Elements are no longer numbered. Each has a reference such as e12 that stays the same from call to call.",
            "Pass ref with a reference from the newest listing (read without arguments, or find).",
        )
    if ref:
        ref = str(ref).strip().strip("[]")
        try:
            locator = await call.browser.locate(call.thread, call.page, ref)
        except Stale:
            other = ""
            for index, tab in enumerate(call.thread.tabs):
                if tab is call.page or tab.is_closed():
                    continue
                try:
                    await call.browser.locate(call.thread, tab, ref)
                    other = f" It belongs to tab {index + 1}; browser action=switch_tab goes there."
                    break
                except Stale:
                    pass
            raise Problem(
                f"The reference {ref} is stale: its element is no longer on this page "
                f"(the page changed, was reloaded, or is another one).{other}",
                "Take a reference from the newest listing: read without arguments, or find with a word.",
            ) from None
        known = next((e for e in view.elements if e["ref"] == ref), None)
        return locator, describe(known) if known else f"[{ref}]"
    text = args.get("text")
    if text:
        want = " ".join(str(text).split()).casefold()
        named = [e for e in view.elements if e.get("label")]
        exact = [e for e in named if e["label"].casefold() == want]
        matches = exact or [e for e in named if want in e["label"].casefold()]
        on_top = [e for e in matches if "layer" in e]
        if view.covered and on_top:
            matches = on_top
        if len(matches) == 1:
            return await call.browser.locate(call.thread, call.page, matches[0]["ref"]), describe(matches[0])
        if len(matches) > 1:
            call.thread.known.update(e["ref"] for e in matches[:20])
            raise Problem(
                f"{len(matches)} elements are named {render.quote(str(text))}. None was chosen.",
                "Pass the ref of the one that is meant.",
                "\n".join(describe(e) for e in matches[:20])
                + (f"\n… {len(matches) - 20} more (find lists them)" if len(matches) > 20 else ""),
            )
        found: list[dict] = []
        for frame in call.page.frames:
            if frame.is_detached():
                continue
            prefix = "" if frame == call.page.main_frame else call.thread.frame_ids.get(frame)
            if prefix is None:
                continue
            try:
                marked = await frame.evaluate(
                    pagejs.MARK_BY_TEXT, {"text": str(text), "start": call.thread.counter, "prefix": prefix}
                )
            except PlaywrightError:
                continue
            call.thread.counter = marked["next"]
            found.extend(marked["matches"])
        if len(found) == 1:
            return await call.browser.locate(call.thread, call.page, found[0]["ref"]), describe(found[0])
        if len(found) > 1:
            raise Problem(
                f"{len(found)} pieces of text read {render.quote(str(text))}. None was chosen.",
                "Pass the ref of the one that is meant.",
                "\n".join(describe(e) for e in found),
            )
        raise Problem(
            f"Nothing on the page is named {render.quote(str(text))}.",
            "find with a shorter word lists what there is; the text may also be inside a picture.",
        )
    selector = args.get("selector")
    if selector:
        locator = call.page.locator(str(selector))
        try:
            count = await locator.count()
        except PlaywrightError as exc:
            raise Problem(f"The selector cannot be read: {first_line(exc)}") from None
        if count == 0:
            raise Problem(
                f"No element matches the selector {selector}.",
                "find lists what can be clicked, with references.",
            )
        return locator.first, f"the first of {count} elements matching {selector}" if count > 1 else str(selector)
    raise Problem("No element was named.", "Pass ref (from a listing), or text, or selector.")


def first_line(exc: Exception) -> str:
    return str(exc).strip().split("\n")[0][:300]


_COVERED = re.compile(
    r"(<[^\n]{1,300}?>(?:…|\.\.\.)?(?:</[a-z0-9-]+>)?) (?:from <[^\n]{1,300}?> subtree )?intercepts pointer events"
)


def why_not(exc: Exception, view: View) -> tuple[str, str]:
    """Why an action did not happen, from what the browser logged."""
    text = str(exc)
    covered = _COVERED.findall(text)
    if covered:
        cover = max(set(covered), key=covered.count)
        layers = [layer for layer in view.layers if layer.get("ref")]
        if layers:
            names = ", ".join(
                f"[{layer['ref']}]" + (" (cookie or consent layer)" if layer.get("consent") else "") for layer in layers
            )
            return (
                f"Something lies on top of it and takes the click: {cover}. Open on the page: layer {names}.",
                "Close the layer with one of its buttons (they are listed with it), then try again.",
            )
        return (
            f"Something lies on top of it and takes the click: {cover}.",
            "Close or move what covers it (a banner, a menu, a layer), or scroll; "
            "a link with an address can be opened with read (url) instead.",
        )
    if "not visible" in text or "element is hidden" in text:
        return (
            "It is on the page but not visible (hidden, folded away or without size).",
            "Open what it sits in first (a menu, a tab, a section), with click, or browser action=hover.",
        )
    if "not enabled" in text or "disabled" in text:
        return (
            "It is switched off (disabled): the page does not let it be used now.",
            "Something else on the page has to be filled in or chosen first.",
        )
    if "outside of the viewport" in text:
        return (
            "It lies outside what the window shows and could not be brought into view.",
            "scroll to it, then try again.",
        )
    if "not stable" in text:
        return "It keeps moving and could not be hit.", "wait a moment, then try again."
    if "not an <input>" in text or "not editable" in text or "Element is not a" in text:
        return "It cannot be typed into: it is not a field.", "Pass the ref of an input or textarea."
    return (
        f"It did not react within {ACTION_TIMEOUT_MS // 1000} seconds.",
        "Read the page again (read without arguments).",
    )


# ── Doing something and saying what came of it ───────────────────────────────


async def act(
    call: Call,
    args: dict,
    do: Callable[[Locator], Awaitable[None]],
    done: str,
    needs_target: bool = True,
    focus_counts: bool = False,
) -> dict:
    """Do one thing to the page and tell what is different afterwards."""
    before = await call.look()
    name = ""
    locator: Optional[Locator] = None
    if needs_target:
        try:
            locator, name = await target(call, args, before)
        except Problem as problem:
            answer = failed(problem.problem, problem.hint)
            if problem.listing:
                answer["matches"] = problem.listing
            return answer
    tabs_before = len(call.thread.tabs)
    try:
        await do(locator)  # type: ignore[arg-type]
    except PlaywrightTimeout as exc:
        problem_text, hint = why_not(exc, before)
        return failed(f"{done} {name} did not happen. {problem_text}".replace("  ", " "), hint, _standing(call, before))
    except PlaywrightError as exc:
        return failed(
            f"{done} {name} did not happen: {first_line(exc)}".replace("  ", " "), "", _standing(call, before)
        )
    return await outcome(call, before, tabs_before, f"{done} {name}".strip(), focus_counts)


def _standing(call: Call, view: View) -> str:
    """What stands in the way, said with a failure: the open layers."""
    blocks = render.layer_blocks(view, call.thread.known)
    return "\n\n".join(render.header(view, *call.tab()) + blocks) if blocks else ""


async def outcome(call: Call, before: View, tabs_before: int, did: str, focus_counts: bool = False) -> dict:
    old_page = call.page
    if not old_page.is_closed():
        moved = old_page.url.split("#")[0] != before.url.split("#")[0]
        await call.browser.settle(old_page, 4000 if moved else 3000, loaded=moved)
    fresh = await call.browser.claim_new_tabs(call.thread)
    page = call.thread.page()
    if page is None:
        await call.open()
        page = call.page
    call.page = page
    if fresh:
        await call.browser.settle(page, 4000, loaded=True)
    download = await call.browser.take_download(call.thread, reader.max_bytes(call.config))
    after = await call.look()
    after, consent_note = await call.tidy_up(after)
    call.browser.dirty()
    happened: list[str] = []
    answer: dict[str, Any] = {"status": "ok"}
    same_document = after.url.split("#")[0] == before.url.split("#")[0]
    if fresh:
        happened.append(
            f"{did}: it opened a new tab (tab {call.thread.active + 1} of {len(call.thread.tabs)}), which is shown now. "
            "browser action=switch_tab goes back to the other."
        )
        answer["page"] = call.compact(after)
    elif page is not old_page:
        happened.append(f"{did}: the tab closed; tab {call.thread.active + 1} is shown now.")
        answer["page"] = call.compact(after)
    elif not same_document:
        happened.append(f"{did}: the page went to {after.url}")
        answer["page"] = call.compact(after)
    elif after.signature() != before.signature():
        if after.url != before.url:
            happened.append(f"{did}: the address is now {after.url} (same page, another place on it).")
        else:
            happened.append(f"{did}: the page changed.")
        answer["page"] = call.changes(before, after)
    elif download:
        happened.append(f"{did}.")
    elif focus_counts and after.focus != before.focus:
        now = next((describe(e) for e in after.elements if e["ref"] == after.focus), after.focus or "nothing")
        happened.append(f"{did}: the keyboard focus is now on {now}. Nothing else changed.")
    else:
        answer["status"] = "no_change"
        answer["problem"] = (
            f"{did}, and nothing on the page is different: same address, same text, no layer, no new tab."
        )
        answer["try"] = (
            "The element may do nothing, or need something else first. A link with an address can be opened "
            "with read (url); find shows what else is there."
        )
        notes = render.notices(after)
        if notes:
            answer["notice"] = " ".join(notes)
    if download:
        size = f", {download['size'] // 1024} KB" if download.get("size") else ""
        if download.get("problem"):
            happened.append(f"It started a download ({download['filename']}). {download['problem']}")
        elif "data" not in download:
            happened.append(
                f"It started a download ({download['filename']}{size}), which is larger than this skill reads."
            )
        else:
            happened.append(
                f"It started a download ({download['filename']}{size}). read with download=true reads it, "
                "or hands it over as a file with as_file=true."
            )
    if consent_note:
        happened.append(consent_note)
    happened.extend(call.messages())
    if happened:
        answer["happened"] = " ".join(happened)
    return answer


# ── The tools ────────────────────────────────────────────────────────────────


async def navigate(call: Call, args: dict) -> dict:
    url = str(args.get("url") or "").strip()
    if not url:
        return failed("No address was given.", "Pass url.")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", url):
        url = "https://" + url
    if not url.lower().startswith(("http://", "https://")):
        return failed("Only http and https addresses can be opened.")
    await call.open()
    happened = []
    how = ""
    try:
        response, how = await call.go(url)
        if how == "again":
            happened.append(OPENED_AGAIN)
    except PlaywrightTimeout:
        happened.append("The site did not answer in 30 seconds; this is what is there so far.")
        response = None
    except PlaywrightError as exc:
        text = str(exc)
        if "Download is starting" in text or "download" in text.lower():
            await asyncio.sleep(0.3)
            download = await call.browser.take_download(call.thread, reader.max_bytes(call.config))
            name = download["filename"] if download else "a file"
            return {
                "status": "ok",
                "happened": f"This address is a file, not a page ({name}); the browser shows the page from before. "
                f"read with url={url} reads what is in it, and with as_file=true hands it over.",
            }
        if "NS_BINDING_ABORTED" in text:
            return failed(
                f"Opening {url} was cut short because the tab went somewhere else at the same moment.",
                "Open one address at a time and read the result before the next.",
            )
        return failed(f"{url} could not be opened: {reason_of(text)}", "Check the address, or search for the page.")
    await call.browser.settle(call.page, 4000, loaded=True)
    await call.browser.claim_new_tabs(call.thread)
    view = await call.look()
    view, consent_note = await call.tidy_up(view)
    call.browser.dirty()
    answer: dict[str, Any] = {"status": "ok"}
    if how == "hung":
        answer.update({"status": "failed", "obstacle": "hung", "problem": HUNG, "try": HUNG_NEXT})
    if response is not None and response.status >= 400:
        happened.append(f"The site answered with an error page (HTTP {response.status}).")
        answer["status"] = "failed"
        answer["problem"] = f"The site has no page at this address or refuses it (HTTP {response.status})."
        answer["try"] = "Do not guess addresses: follow a link from a page that has one, or search."
    if not view.text.strip() and not view.elements:
        happened.append(
            "The page shows no text and nothing to click: it may need a sign-in, or keeps automatic visitors out."
        )
    if consent_note:
        happened.append(consent_note)
    happened.extend(call.messages())
    if happened:
        answer["happened"] = " ".join(happened)
    answer["page"] = call.snapshot(view)
    return answer


def reason_of(text: str) -> str:
    known = {
        "NS_ERROR_UNKNOWN_HOST": "there is no site with this name",
        "NS_ERROR_CONNECTION_REFUSED": "the site refused the connection",
        "NS_ERROR_NET_TIMEOUT": "the site did not answer",
        "NS_ERROR_NET_EMPTY_RESPONSE": "the site closed the connection without an answer",
        "NS_ERROR_NET_RESET": "the site closed the connection without an answer",
        "NS_ERROR_PROXY_CONNECTION_REFUSED": "this Selu does not let the browser reach that site",
        "NS_ERROR_PROXY_FORBIDDEN": "this Selu does not let the browser reach that site",
        "SSL_ERROR": "the site's secure connection failed",
        "NS_ERROR_REDIRECT_LOOP": "the site sends the browser in circles",
    }
    for code, sentence in known.items():
        if code in text:
            return sentence
    return first_line(Exception(text))


async def get_page_snapshot(call: Call, args: dict) -> dict:
    await call.open()
    part = as_int(args.get("part"), 1)
    what = str(args.get("what") or "all").lower()
    if what not in ("all", "text", "elements"):
        what = "all"
    view = await call.look()
    answer: dict[str, Any] = {"status": "ok", "page": call.snapshot(view, part, what)}
    said = call.messages()
    if said:
        answer["happened"] = " ".join(said)
    return answer


def as_int(value: Any, default: int) -> int:
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return default


async def find_on_page(call: Call, args: dict) -> dict:
    query = str(args.get("query") or "").strip()
    if not query:
        return failed("Nothing to look for was given.", "Pass query: a word, some words, or /a pattern/.")
    await call.open()
    view = await call.look()
    whole = "\n".join([layer.get("text") or "" for layer in view.layers] + [view.text])
    count, passages = render.find_passages(whole, query)
    pattern = render.matcher(query)
    named = [e for e in view.elements if pattern.search(e.get("label") or "")][:8]
    answer: dict[str, Any] = {"status": "ok", "query": query, "times_in_text": count}
    if passages:
        answer["passages"] = passages
    if named:
        call.thread.known.update(e["ref"] for e in named)
        answer["elements_named_so"] = [describe(e) for e in named]
    if not count and not named:
        pictures = len(view.pictures)
        answer["note"] = "The page's text does not say this." + (
            f" The page has {pictures} picture{'s' if pictures != 1 else ''}: what stands in a picture is not text "
            "(find with kind=picture lists them, look shows one)."
            if pictures
            else ""
        )
    return answer


async def find_elements(call: Call, args: dict) -> dict:
    await call.open()
    query = str(args.get("query") or "").strip()
    kind = str(args.get("kind") or "any").lower()
    limit = min(as_int(args.get("limit"), 40), 100)
    view = await call.look()
    pattern = render.matcher(query) if query else None

    def fits(item: dict, fields: tuple) -> bool:
        return pattern is None or any(pattern.search(str(item.get(f) or "")) for f in fields)

    lines: list[str] = []
    total = 0
    if kind in ("any", "picture", "pictures", "image"):
        for p in view.pictures:
            if kind == "any" and pattern is None:
                break
            if fits(p, ("alt", "src", "ref")):
                total += 1
                if len(lines) < limit:
                    lines.append(render.picture_line(p))
                    call.thread.known.add(p["ref"])
    if kind not in ("picture", "pictures", "image"):
        kinds = {
            "link": ("link",),
            "links": ("link",),
            "button": ("button", "clickable", "menuitem", "tab"),
            "buttons": ("button", "clickable", "menuitem", "tab"),
            "input": ("input", "textarea", "select", "checkbox", "radio", "switch"),
            "field": ("input", "textarea", "select", "checkbox", "radio", "switch"),
            "fields": ("input", "textarea", "select", "checkbox", "radio", "switch"),
        }.get(kind)
        matches = [
            e
            for e in view.elements
            if (not kinds or e["kind"] in kinds)
            and fits(e, ("label", "href", "context", "near", "name", "placeholder", "ref"))
        ]
        total += len(matches)
        room = limit - len(lines)
        if len(matches) > room:
            # What gives way first is the general: a box that can be clicked,
            # when the links and buttons are listed themselves.
            exact = [e for e in matches if e["kind"] != "clickable"][:room]
            boxes = [e for e in matches if e["kind"] == "clickable"][: room - len(exact)]
            kept = {e["ref"] for e in exact + boxes}
            matches = [e for e in matches if e["ref"] in kept]
        for e in matches:
            lines.append(describe(e))
            call.thread.known.add(e["ref"])
    answer: dict[str, Any] = {"status": "ok", "found": total}
    if lines:
        answer["elements"] = "\n".join(lines)
        if total > len(lines):
            answer["note"] = (
                f"{total} match and {len(lines)} of them are listed here; "
                "a narrower query or a higher limit shows the rest."
            )
    else:
        answer["note"] = "Nothing on the page matches." + (
            " What is asked for may be text that cannot be clicked or stand in a picture." if query else ""
        )
    notes = render.notices(view)
    if notes:
        answer["notice"] = " ".join(notes)
    return answer


async def click(call: Call, args: dict) -> dict:
    await call.open()

    async def do(locator: Locator) -> None:
        await locator.click(timeout=ACTION_TIMEOUT_MS)

    return await act(call, args, do, "Clicked")


async def hover(call: Call, args: dict) -> dict:
    await call.open()

    async def do(locator: Locator) -> None:
        await locator.hover(timeout=ACTION_TIMEOUT_MS)
        await asyncio.sleep(0.4)

    answer = await act(call, args, do, "Moved the pointer onto")
    if answer["status"] == "no_change":
        answer["problem"] = answer["problem"].replace("no layer, no new tab", "no menu, no layer")
        answer["try"] = "It may open on a click instead of on the pointer; find shows what is there."
    return answer


async def fill(call: Call, args: dict) -> dict:
    value = args.get("value")
    if value is None:
        return failed("No text to type was given.", "Pass value.")
    value = str(value)
    await call.open()
    view = await call.look()
    try:
        locator, name = await target(call, args, view)
    except Problem as problem:
        answer = failed(problem.problem, problem.hint)
        if problem.listing:
            answer["matches"] = problem.listing
        return answer
    try:
        if args.get("clear_first", True):
            await locator.fill(value, timeout=ACTION_TIMEOUT_MS)
        else:
            await locator.press_sequentially(value, delay=30, timeout=ACTION_TIMEOUT_MS)
        secret = await locator.evaluate("el => (el.getAttribute('type') || '').toLowerCase() === 'password'")
        now = "" if secret else await locator.evaluate("el => el.value !== undefined ? String(el.value) : el.innerText")
    except PlaywrightTimeout as exc:
        problem_text, hint = why_not(exc, view)
        return failed(f"Nothing was typed into {name}. {problem_text}", hint, _standing(call, view))
    except PlaywrightError as exc:
        problem_text, hint = why_not(exc, view)
        if problem_text.startswith("It did not react"):
            problem_text = first_line(exc)
        return failed(f"Nothing was typed into {name}. {problem_text}", hint)
    call.browser.dirty()
    if secret:
        return {"status": "ok", "happened": f"Typed into {name}; what was typed is not repeated here."}
    if not args.get("clear_first", True) or now == value:
        shown = value if len(value) <= 60 else value[:59] + "…"
        return {
            "status": "ok",
            "happened": f"Typed {render.quote(shown)} into {name}. Nothing is sent until a click or a key press.",
        }
    return {
        "status": "failed",
        "problem": f"The field {name} now reads {render.quote(now[:80])}, not what was typed: the page changed or refused it.",
        "try": "The field may want another form (a date, a number), or offers choices to click.",
    }


async def select_option(call: Call, args: dict) -> dict:
    label = args.get("label")
    value = args.get("value")
    if not label and not value:
        return failed("No option was named.", "Pass label (what the option reads) or value.")
    await call.open()

    async def do(locator: Locator) -> None:
        if label:
            await locator.select_option(label=str(label), timeout=ACTION_TIMEOUT_MS)
        else:
            await locator.select_option(value=str(value), timeout=ACTION_TIMEOUT_MS)

    answer = await act(call, args, do, f"Chose {render.quote(str(label or value))} in")
    if answer["status"] == "failed" and "did not react" in answer.get("problem", ""):
        answer["problem"] = (
            f"The option {render.quote(str(label or value))} could not be chosen: the element is not a select "
            "with such an option."
        )
        answer["try"] = "read shows a choice's options; a menu that is not a select is opened with click."
    if answer["status"] == "no_change":
        answer["status"] = "ok"
        answer["happened"] = (
            f"{render.quote(str(label or value))} was already chosen; nothing else on the page changed."
        )
        answer.pop("problem", None)
        answer.pop("try", None)
    return answer


async def press_key(call: Call, args: dict) -> dict:
    key = str(args.get("key") or "").strip()
    if not key:
        return failed("No key was named.", "Pass key, for example Enter, Escape, Tab or ArrowDown.")
    await call.open()
    focus = args.get("ref") or args.get("selector")

    async def do(locator: Optional[Locator]) -> None:
        if locator is not None:
            await locator.focus(timeout=ACTION_TIMEOUT_MS)
        await call.page.keyboard.press(key)

    try:
        return await act(
            call, args, do, f"Pressed {key}" + (" in" if focus else ""), needs_target=bool(focus), focus_counts=True
        )
    except PlaywrightError as exc:
        return failed(
            f"The key {key} could not be pressed: {first_line(exc)}",
            "Keys are named like Enter, Escape, Tab, ArrowDown, a.",
        )


async def scroll(call: Call, args: dict) -> dict:
    await call.open()
    before = await call.look()
    ref = args.get("ref")
    direction = str(args.get("direction") or "down").lower()
    try:
        if ref:
            locator = await call.browser.locate(call.thread, call.page, str(ref))
            await locator.scroll_into_view_if_needed(timeout=ACTION_TIMEOUT_MS)
        else:
            amount = str(args.get("amount") or "page")
            pixels = before.viewport or 960
            if amount not in ("page", ""):
                try:
                    pixels = int(float(amount))
                except ValueError:
                    pass
            if direction == "up":
                pixels = -pixels
            if direction in ("top", "bottom"):
                await call.page.evaluate(
                    "(to) => window.scrollTo(0, to === 'top' ? 0 : document.documentElement.scrollHeight)", direction
                )
            else:
                await call.page.evaluate("(by) => window.scrollBy(0, by)", pixels)
    except Stale:
        return failed(
            f"The reference {ref} is stale: its element is no longer on this page.", "Take one from the newest listing."
        )
    except PlaywrightError as exc:
        return failed(f"Scrolling did not work: {first_line(exc)}")
    await asyncio.sleep(0.3)
    await call.browser.settle(call.page, 2500)
    after = await call.look()
    after, consent_note = await call.tidy_up(after)
    top = int((after.scroll or "0,0").split(",")[0])
    at_end = top + after.viewport >= after.height - 4
    where = (
        f"The window now shows the page from {top} to {min(top + after.viewport, after.height)} of {after.height} pixels"
        + (", which is its end." if at_end else ".")
    )
    answer: dict[str, Any] = {"status": "ok", "happened": where}
    if after.scroll == before.scroll and not ref:
        answer["status"] = "no_change"
        answer["problem"] = "The page did not move: it is already at its " + (
            "top." if direction in ("up", "top") else "end."
        )
        answer["try"] = (
            "The whole text is already readable with read and find; scrolling only helps on pages that load more as they are scrolled."
        )
    elif after.signature() != before.signature():
        answer["page"] = call.changes(before, after)
    else:
        answer["happened"] += " Nothing new was loaded: read and find already reach the whole page."
    if consent_note:
        answer["happened"] += " " + consent_note
    return answer


async def go_back(call: Call, args: dict) -> dict:
    await call.open()
    before = await call.look()
    try:
        response = await call.page.go_back(wait_until="domcontentloaded", timeout=15_000)
    except PlaywrightTimeout:
        response = True  # type: ignore[assignment]
    except PlaywrightError as exc:
        return failed(f"Going back did not work: {first_line(exc)}")
    await call.browser.settle(call.page, 4000, loaded=True)
    after = await call.look()
    if response is None and after.url == before.url:
        return {
            "status": "no_change",
            "problem": "There is no page to go back to in this tab.",
            "try": "A layer is closed with its button or Escape; another tab is reached with browser action=switch_tab.",
        }
    after, consent_note = await call.tidy_up(after)
    answer = {"status": "ok", "happened": f"Went back to {after.url}", "page": call.compact(after)}
    if consent_note:
        answer["happened"] += " " + consent_note
    return answer


async def wait(call: Call, args: dict) -> dict:
    await call.open()
    selector = args.get("selector")
    text = args.get("text")
    seconds = min(max(float(args.get("timeout_seconds") or 10), 0.5), 60)
    before = await call.look()
    try:
        if text:
            await call.page.get_by_text(str(text), exact=False).first.wait_for(state="visible", timeout=seconds * 1000)
            what = f"The text {render.quote(str(text))} is on the page."
        elif selector:
            await call.page.wait_for_selector(str(selector), timeout=seconds * 1000)
            what = f"An element matching {selector} is on the page."
        else:
            await call.browser.settle(call.page, int(seconds * 1000), 800)
            what = "Waited until the page stopped changing."
    except PlaywrightTimeout:
        after = await call.look()
        answer = failed(
            f"{'The text ' + render.quote(str(text)) if text else 'An element matching ' + str(selector)} "
            f"did not appear within {seconds:g} seconds.",
            "It may never come, be named differently, or stand in a picture.",
        )
        if after.signature() != before.signature():
            answer["page"] = call.changes(before, after)
        return answer
    except PlaywrightError as exc:
        return failed(f"Waiting did not work: {first_line(exc)}")
    await call.browser.settle(call.page, 1500)
    after = await call.look()
    answer = {"status": "ok", "happened": what}
    if after.signature() != before.signature():
        answer["page"] = call.changes(before, after)
    return answer


async def list_tabs(call: Call, args: dict) -> dict:
    await call.open()
    await call.browser.claim_new_tabs(call.thread)
    tabs = []
    for index, tab in enumerate(call.thread.tabs):
        try:
            title = await tab.title()
        except PlaywrightError:
            title = ""
        tabs.append(
            f"tab {index + 1}{' (shown)' if index == call.thread.active else ''}: {title or '(no title)'} — {tab.url}"
        )
    return {"status": "ok", "tabs": tabs}


def _tab_index(call: Call, args: dict) -> Optional[int]:
    try:
        index = int(args.get("tab")) - 1
    except (TypeError, ValueError):
        return None
    return index if 0 <= index < len(call.thread.tabs) else None


async def switch_tab(call: Call, args: dict) -> dict:
    await call.open()
    index = _tab_index(call, args)
    if index is None:
        return failed(
            f"There is no such tab; this conversation has {len(call.thread.tabs)}.",
            "browser action=tabs shows them; pass tab as a number.",
        )
    call.thread.active = index
    call.page = call.thread.tabs[index]
    try:
        await call.page.bring_to_front()
    except PlaywrightError:
        pass
    view = await call.look()
    return {"status": "ok", "happened": f"Tab {index + 1} is shown now.", "page": call.compact(view)}


async def close_tab(call: Call, args: dict) -> dict:
    await call.open()
    index = _tab_index(call, args) if args.get("tab") is not None else call.thread.active
    if index is None:
        return failed(
            f"There is no such tab; this conversation has {len(call.thread.tabs)}.", "browser action=tabs shows them."
        )
    if len(call.thread.tabs) == 1:
        return failed("This is the only tab; it stays open.", "read opens another address in it.")
    page = call.thread.tabs.pop(index)
    await call.browser.release(page)
    call.thread.active = min(
        max(0, call.thread.active - (1 if index <= call.thread.active else 0)), len(call.thread.tabs) - 1
    )
    call.page = call.thread.tabs[call.thread.active]
    view = await call.look()
    return {
        "status": "ok",
        "happened": f"Closed tab {index + 1}. Tab {call.thread.active + 1} of {len(call.thread.tabs)} is shown now.",
        "page": render.snapshot(view, *call.tab(), call.thread.known, 1, "all", 20, 800),
    }


_RETURN = re.compile(r"(^|[;{}\s])return\b")
_FUNCTION = re.compile(r"^\s*(async\s+)?(function\b|\([^)]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>)")


async def execute_javascript(call: Call, args: dict) -> dict:
    script = str(args.get("script") or "")
    if not script.strip():
        return failed("No script was given.", "Pass script.")
    await call.open()
    before = await call.look()

    async def run(source: str) -> Any:
        return await asyncio.wait_for(call.page.evaluate(source), 30)

    body = "(async () => {\n" + script + "\n})()"
    try:
        if _FUNCTION.match(script):
            value = await run(script)
        elif _RETURN.search(script):
            value = await run(body)
        else:
            try:
                value = await run(script)
            except PlaywrightError as exc:
                if "SyntaxError" not in str(exc) and "return not in function" not in str(exc):
                    raise
                value = await run(body)
    except asyncio.TimeoutError:
        return failed("The script did not finish within 30 seconds.")
    except PlaywrightError as exc:
        return failed(
            f"The script failed: {first_line(exc)}",
            "The script may be an expression, statements with return, or a function.",
        )
    try:
        text = json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        text = json.dumps(str(value))
    answer: dict[str, Any] = {"status": "ok"}
    if len(text) > RESULT_TEXT_CHARS:
        answer["result_cut"] = text[:RESULT_TEXT_CHARS]
        answer["note"] = (
            f"The result has {len(text)} characters; only the first {RESULT_TEXT_CHARS} are given. Return less."
        )
    else:
        answer["result"] = value
    await call.browser.settle(call.page, 1500)
    await call.browser.claim_new_tabs(call.thread)
    page = call.thread.page()
    if page is not None:
        call.page = page
    after = await call.look()
    if after.url.split("#")[0] != before.url.split("#")[0]:
        answer["happened"] = f"The page went to {after.url}"
        answer["page"] = call.compact(after)
    elif after.signature() != before.signature():
        answer["page"] = call.changes(before, after)
    call.browser.dirty()
    return answer


# ── Pictures and files ───────────────────────────────────────────────────────

_SOURCE = """el => {
  const cs = getComputedStyle(el);
  const tag = el.localName;
  const bg = /url\\((["']?)(.*?)\\1\\)/.exec(cs.backgroundImage || '');
  const abs = (u) => { try { return new URL(u, document.baseURI).href; } catch (e) { return ''; } };
  if (tag === 'img') return { url: el.currentSrc || el.src || '', what: 'picture' };
  if ((tag === 'a' || tag === 'area') && el.getAttribute('href')) return { url: abs(el.getAttribute('href')), what: 'link' };
  if (tag === 'embed' || tag === 'iframe') return { url: el.src || '', what: 'link' };
  if (tag === 'object' && el.data) return { url: el.data, what: 'link' };
  if (tag === 'video' && el.poster) return { url: el.poster, what: 'picture' };
  if (bg && bg[2]) return { url: abs(bg[2]), what: 'picture' };
  const img = el.querySelector('img');
  if (img && (img.currentSrc || img.src)) return { url: img.currentSrc || img.src, what: 'picture' };
  for (const inner of el.querySelectorAll('*')) {
    const m = /url\\((["']?)(.*?)\\1\\)/.exec(getComputedStyle(inner).backgroundImage || '');
    if (m && m[2]) return { url: abs(m[2]), what: 'picture' };
  }
  return { url: '', what: 'element' };
}"""


async def fetch(call: Call, url: str, limit: int) -> tuple[Optional[bytes], str, str]:
    """A file from the web, fetched as the browser would (its cookies, its
    proxy).  Returns the bytes, the content type and, when there are no
    bytes, why."""
    if url.startswith("data:"):
        try:
            head, _, payload = url.partition(",")
            data = base64.b64decode(payload) if ";base64" in head else unquote(payload).encode("utf-8")
            return data, head[5:].split(";")[0], ""
        except ValueError:
            return None, "", "The picture is written into the page in a way that cannot be read."
    assert call.browser.context is not None
    try:
        response = await call.browser.context.request.get(
            url, timeout=30_000, max_redirects=5, headers={"Referer": call.page.url}, fail_on_status_code=False
        )
    except PlaywrightError as exc:
        return None, "", f"It could not be fetched: {reason_of(str(exc))}"
    try:
        if response.status >= 400:
            return None, "", f"The site answered with an error (HTTP {response.status}); it may need a sign-in."
        announced = response.headers.get("content-length")
        if announced and announced.isdigit() and int(announced) > limit:
            return (
                None,
                "",
                f"The file has {int(announced) // (1024 * 1024)} MB, more than this skill reads ({limit // (1024 * 1024)} MB).",
            )
        data = await response.body()
        if len(data) > limit:
            return (
                None,
                "",
                f"The file has {len(data) // (1024 * 1024)} MB, more than this skill reads ({limit // (1024 * 1024)} MB).",
            )
        return data, (response.headers.get("content-type") or "").split(";")[0].strip(), ""
    finally:
        await response.dispose()


def filename_of(url: str, content_type: str) -> str:
    name = os.path.basename(urlparse(url).path) if not url.startswith("data:") else ""
    name = unquote(name)[:120] or "file"
    if "." not in name:
        ending = mimetypes.guess_extension(content_type or "") or ""
        name += ending
    return name


async def prepare_document(call: Call, args: dict) -> dict:
    """Get the bytes.  Returns either an answer (`status`) or what to read
    (`data`, `filename`, `content_type`, `source`)."""
    await call.open()
    limit = reader.max_bytes(call.config)
    ref = args.get("ref")
    url = str(args.get("url") or "").strip()
    note = ""
    if args.get("download"):
        entry = call.thread.download
        if not entry:
            return failed(
                "No download is waiting in this conversation.",
                "A download starts with a click on its link; or pass url or ref.",
            )
        if "data" not in entry:
            return failed(entry.get("problem") or "The download was larger than this skill reads.")
        return {
            "data": entry["data"],
            "filename": entry["filename"],
            "content_type": "",
            "source": f"download {entry['filename']}",
        }
    if args.get("visible_area"):
        data = await call.page.screenshot(type="png")
        return {
            "data": data,
            "filename": "visible-area.png",
            "content_type": "image/png",
            "source": "what the window shows",
            "shot": True,
        }
    locator: Optional[Locator] = None
    what = "link"
    if ref:
        try:
            locator = await call.browser.locate(call.thread, call.page, str(ref))
        except Stale:
            return failed(
                f"The reference {ref} is stale: its element is no longer on this page.",
                "find with kind=picture lists the pictures there are now.",
            )
        try:
            source = await locator.evaluate(_SOURCE)
        except PlaywrightError as exc:
            return failed(f"The element could not be looked at: {first_line(exc)}")
        url, what = source["url"], source["what"]
    elif url:
        url = urljoin(call.page.url, url)
    else:
        return failed(
            "Nothing to read was named.",
            "Pass ref (a picture or a link from a listing), or url, or download=true, or visible_area=true.",
        )
    if url and not url.lower().startswith(("http://", "https://", "data:")):
        url = ""
    if url:
        data, content_type, why = await fetch(call, url, limit)
        if data is not None:
            return {
                "data": data,
                "filename": filename_of(url, content_type),
                "content_type": content_type,
                "source": url if not url.startswith("data:") else "a picture written into the page",
            }
        note = why
        if locator is None or what == "link":
            return failed(f"{url[:200]} could not be read. {why}")
    if locator is None:
        return failed("This element has no address to fetch.")
    try:
        data = await locator.screenshot(type="png", timeout=8000)
    except PlaywrightError as exc:
        return failed(
            f"The element could not be turned into a picture: {first_line(exc)}" + (f" ({note})" if note else "")
        )
    return {
        "data": data,
        "filename": "element.png",
        "content_type": "image/png",
        "source": "a picture taken of the element as the page shows it" + (f" ({note})" if note else ""),
        "shot": True,
    }


def finish_document(call: Call, args: dict, got: dict) -> dict:
    """Read the bytes (in a process of its own) and answer."""
    data: bytes = got["data"]
    filename, content_type = got["filename"], got["content_type"]
    kind = attachments.kind_of(filename, content_type, data)
    as_file = args.get("as_file")
    if as_file is True:
        if got.get("shot"):
            return failed("There is no file here to hand over, only a picture taken of the page.")
        artifact = call.shelf.put(data, filename, content_type or "application/octet-stream")
        return {
            "status": "ok",
            "happened": f"The file {filename} ({len(data) // 1024} KB) is handed over; it was not read.",
            "artifact": {
                "capability_artifact_id": artifact,
                "filename": filename,
                "mime_type": content_type or "application/octet-stream",
            },
        }
    if kind == "html":
        return failed(
            "This address is a web page, not a file or a picture.",
            "Open it with read (url).",
        )
    page = as_int(args.get("page"), 1)
    content = reader.read(data, filename, content_type, page)
    answer: dict[str, Any] = {
        "status": "ok" if content.get("text") else "failed",
        "source": got["source"],
        "kind": content.get("kind") or kind,
        "size_kb": max(1, len(data) // 1024),
    }
    if content.get("text"):
        answer["text"] = content["text"]
    else:
        answer["problem"] = content.get("note") or "Nothing could be read in it."
        if kind == "image" and not got.get("shot"):
            answer["try"] = (
                "A larger version of the picture may be linked from the page; or tell the person what the page says around it."
            )
    if content.get("text") and content.get("note"):
        answer["note"] = content["note"]
    for key in ("page", "page_count", "next_page"):
        if content.get(key) is not None:
            answer[key] = content[key]
    return answer


# ── Sign-ins and remembered sessions ─────────────────────────────────────────

NO_PASSWORD_HERE = (
    "Do not ask for a password in the conversation and do not type one there: the person saves the site, "
    "user name and password in this skill's own fields (Your Selu, What I can do, Web), and sign_in uses them."
)


async def sign_in(call: Call, args: dict) -> dict:
    if not sessions.sign_ins_allowed(call.config):
        return failed(
            "Signing in with saved sign-ins is switched off for this Selu.",
            "The person who looks after the Selu can switch it on in the skill's settings.",
        )
    await call.open()
    host = urlparse(call.page.url).hostname or ""
    login = sessions.login_for(call.config, host)
    if login is None:
        saved = ", ".join(sorted({entry.site for entry in sessions.logins(call.config)}))
        return failed(
            f"No sign-in is saved for {sessions.site_of(host) or 'this page'}."
            + (f" Saved are: {saved}. A saved sign-in is only ever typed into its own site." if saved else ""),
            NO_PASSWORD_HERE,
        )
    before = await call.look()

    async def fields() -> tuple[Any, dict]:
        for frame in call.page.frames:
            if frame.is_detached():
                continue
            frame_host = urlparse(frame.url).hostname or ""
            if not sessions.host_matches(frame_host, login.site):
                continue
            try:
                found = await frame.evaluate(pagejs.SIGN_IN_FIELDS)
            except PlaywrightError:
                continue
            if found["password"] or found["user"]:
                return frame, found
        return None, {}

    frame, found = await fields()
    if frame is None:
        return failed(
            f"There is no sign-in form of {login.site} on this page.",
            "Open the site's sign-in page first (its link is usually named Login, Anmelden or Sign in), then call sign_in again.",
        )
    by = lambda ref: frame.locator(f'[{pagejs.REF_ATTRIBUTE}="{ref}"]').first  # noqa: E731
    try:
        if found["user"] and login.user:
            await by(found["user"]).fill(login.user, timeout=ACTION_TIMEOUT_MS)
        if not found["password"]:
            # A form that asks for the name first and the password after it.
            await by(found["user"]).press("Enter", timeout=ACTION_TIMEOUT_MS)
            await call.browser.settle(call.page, 4000)
            frame, found = await fields()
            if frame is None or not found.get("password"):
                return failed(
                    "The user name was entered, but the site then showed no field for the password.",
                    "read shows what the site asks for now (a code, another step).",
                )
        await by(found["password"]).fill(login.password, timeout=ACTION_TIMEOUT_MS)
        await by(found["password"]).press("Enter", timeout=ACTION_TIMEOUT_MS)
    except PlaywrightError as exc:
        problem_text, hint = why_not(exc, before)
        return failed(f"The sign-in form could not be filled in. {problem_text}", hint)
    await call.browser.settle(call.page, 6000)
    await call.browser.claim_new_tabs(call.thread)
    after = await call.look()
    _, still = await fields()
    call.browser.dirty()
    who = f" as {login.user}" if login.user else ""
    if still.get("password"):
        answer = failed(
            f"The saved sign-in for {login.site} was sent{who}, and the site still shows its sign-in form: "
            "it did not accept it, or asks for something more.",
            "Tell the person what the page says. A wrong password is corrected in the skill's own fields, never in the conversation.",
        )
        answer["page"] = sessions.scrub(call.changes(before, after), call.config)
        return answer
    return {
        "status": "ok",
        "happened": f"Signed in to {login.site}{who} with the saved sign-in. The site will stay signed in for this person"
        + (
            " in later conversations too."
            if sessions.remembering(call.config) and call.browser.owner
            else " until the browser stops."
        ),
        "page": sessions.scrub(
            call.compact(after) if after.url != before.url else call.changes(before, after), call.config
        ),
    }


async def forget_sessions(call: Call, args: dict) -> dict:
    await call.open()
    raw = str(args.get("site") or "").strip()
    everything = bool(args.get("all")) or raw.lower() in ("all", "alle", "*")
    site = "" if everything else sessions.site_of(raw)
    if not everything and not site:
        return failed("Neither a site nor all was named.", "Pass site (for example example.com) or all=true.")
    gone = await call.browser.forget(site)
    return {
        "status": "ok",
        "happened": (
            f"Forgot what the browser remembered for {site or 'all sites'}: {gone['cookies']} cookies"
            f"{' and the stored data of ' + str(gone['sites']) + ' site(s)' if gone['sites'] else ''}. "
            "The site will ask to sign in again. A sign-in the person saved in the skill's fields is not removed by this; "
            "they remove it there."
        ),
    }


async def save_state(call: Call, args: dict) -> dict:
    key = args.get("key")
    if key is None or args.get("value") is None:
        return failed("A key and a value are needed.", "Pass key and value.")
    await call.open()
    call.thread.notes[str(key)] = args.get("value")
    return {"status": "ok", "key": str(key), "total_keys": len(call.thread.notes)}


async def load_state(call: Call, args: dict) -> dict:
    await call.open()
    return {"status": "ok", "state": dict(call.thread.notes)}


async def search_in_browser(call: Call, query: str, num_results: int) -> dict:
    await call.open()
    try:
        await call.page.goto(
            f"https://www.google.com/search?q={quote_plus(query)}&num={num_results}", wait_until="domcontentloaded"
        )
    except PlaywrightTimeout:
        pass
    except PlaywrightError as exc:
        return failed(f"The search page could not be opened: {reason_of(str(exc))}")
    await call.browser.settle(call.page, 3000)
    view = await call.look()
    view, _ = await call.tidy_up(view)
    if "/sorry/" in view.url or any(
        mark in view.text.lower() for mark in ("unusual traffic", "ungewöhnlichen datenverkehr", "automated queries")
    ):
        return failed(
            "The search engine keeps automatic visitors out, and no search key is set for this skill.",
            "Open a site you know directly with read (url). The person who looks after the Selu can set a search key in the skill's settings.",
        )
    try:
        results = await call.page.evaluate(
            """() => Array.from(document.querySelectorAll('div.g, div[data-hveid] div.tF2Cxc')).map((item) => {
                const link = item.querySelector('a[href]');
                const title = item.querySelector('h3');
                const snippet = item.querySelector('[data-sncf], .VwiC3b, .IsZvec');
                return link && title ? { title: title.innerText || '', url: link.href || '', snippet: snippet ? snippet.innerText || '' : '' } : null;
            }).filter(Boolean)"""
        )
    except PlaywrightError:
        results = []
    if results:
        for position, item in enumerate(results[:num_results], 1):
            item["position"] = position
        return {
            "status": "ok",
            "source": "browser",
            "query": query,
            "results": results[:num_results],
            "total_results": len(results[:num_results]),
        }
    return {
        "status": "ok",
        "source": "browser",
        "query": query,
        "results": [],
        "note": "No results could be picked out; this is the page.",
        "page": call.compact(view),
    }


def search_by_api(args: dict, config: dict) -> Optional[dict]:
    """The results of a search service, or None when none is set up or
    none answered."""
    text, _ = search.by_api(
        str(args.get("query")), as_int(args.get("num_results"), 10), str(args.get("search_engine") or "google"), config
    )
    return json.loads(text) if text else None


BROWSER_TOOLS: dict[str, Callable[[Call, dict], Awaitable[dict]]] = {
    "navigate": navigate,
    "get_page_snapshot": get_page_snapshot,
    "find_on_page": find_on_page,
    "find_elements": find_elements,
    "click": click,
    "hover": hover,
    "fill": fill,
    "select_option": select_option,
    "press_key": press_key,
    "scroll": scroll,
    "go_back": go_back,
    "wait": wait,
    "list_tabs": list_tabs,
    "switch_tab": switch_tab,
    "close_tab": close_tab,
    "execute_javascript": execute_javascript,
    "sign_in": sign_in,
    "forget_sessions": forget_sessions,
    "save_state": save_state,
    "load_state": load_state,
}

# Every name the container answers to: the tools of today (web.TOOLS, what
# the manifest offers) and the detailed ones of before, which a
# conversation begun with them may still call.
ALL_TOOLS = tuple(BROWSER_TOOLS) + ("read_document", "search", "read", "look", "find", "browser", "show_pictures")
