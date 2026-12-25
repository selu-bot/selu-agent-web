"""The browser one person's conversations share.

One Firefox per container, one set of tabs per conversation.  Everything
here runs on the Playwright thread's event loop; `lock` makes the calls
that touch the browser take their turn, so that two calls of one round do
not act on one tab at once.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote, urlparse

from playwright.async_api import (
    BrowserContext,
    Frame,
    Locator,
    Page,
    Playwright,
    async_playwright,
)
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

import consent
import pagejs
import sessions

log = logging.getLogger("web-browser.browser")

MAX_FRAMES = 12
MAX_TABS = 6
THREAD_IDLE_SECONDS = 45 * 60
SAVE_EVERY_SECONDS = 3
FRAME_TIMEOUT = 8
# A site that has sent nothing after this time is not answering.
NAVIGATION_MS = 30_000
# A page that says it forwards within this time is waited for; one whose
# script may forward (it shows little and sets the address) for the second.
FORWARD_AT_MOST_S = 8
FORWARD_WAIT_MS = 4000
# Once a page's document has arrived, its scripts should be running within
# this time.  One that takes longer is hanging, not slow (see `Browser.go`).
STALL_MS = 12_000
LAST_TRY_MS = 20_000
FRESH_STARTS = 2
PAGE_TYPES = ("text/html", "application/xhtml+xml", "application/xml", "text/xml")
CONSENT_FRAME = re.compile(r"consent|cookie|cmp|privacy|sp_message|gdpr|usercentrics|onetrust|didomi", re.IGNORECASE)
REF = re.compile(r"^(?:(f\d+))?e\d+$")


class Stale(Exception):
    """A reference that no longer points to anything on the page."""


class View:
    """What a page shows at one moment."""

    def __init__(self) -> None:
        self.url = ""
        self.title = ""
        self.elements: list[dict] = []
        self.pictures: list[dict] = []
        self.layers: list[dict] = []
        self.frames: list[dict] = []
        self.covered = False
        self.text = ""
        self.state = ""
        self.scroll = ""
        self.focus = ""
        self.height = 0
        self.viewport = 0

    def signature(self) -> tuple:
        return (
            self.url,
            hash(self.text),
            tuple(layer.get("ref") for layer in self.layers),
            tuple(hash(layer.get("text")) for layer in self.layers),
            len(self.elements),
            self.state,
        )

    def consent_layers(self) -> list[dict]:
        return [layer for layer in self.layers if layer.get("consent")]


class Thread:
    """One conversation's tabs."""

    def __init__(self) -> None:
        self.tabs: list[Page] = []
        self.active = 0
        self.counter = 1
        self.frame_ids: dict[Frame, str] = {}
        self.frame_counter = 1
        self.known: set[str] = set()
        self.used = time.monotonic()
        self.notes: dict[str, Any] = {}
        self.downloads: list[Any] = []
        self.download: Optional[dict] = None
        self.messages: list[str] = []
        self.shown_pictures: set[str] = set()
        # The address that was asked for when a sign-in form came instead.
        self.wanted: Optional[str] = None

    def page(self) -> Optional[Page]:
        self.tabs = [tab for tab in self.tabs if not tab.is_closed()]
        if not self.tabs:
            return None
        self.active = min(self.active, len(self.tabs) - 1)
        return self.tabs[self.active]


class Browser:
    def __init__(self) -> None:
        self._pw: Optional[Playwright] = None
        self.context: Optional[BrowserContext] = None
        self._started_at: Optional[float] = None
        self.threads: dict[str, Thread] = {}
        self._lock: Optional[asyncio.Lock] = None
        self._making_page = False
        self._unclaimed: list[Page] = []
        self._wired: dict[Page, tuple] = {}
        # Whose store this process was first called with.
        self.owner: Optional[str] = None
        self._file: Optional[sessions.SessionFile] = None
        self._origins: dict[str, list] = {}
        self._dirty = False
        self._saver: Optional[asyncio.Task] = None
        self._restored = False
        home = Path(os.environ.get("HOME", "/tmp"))
        root = Path(os.environ.get("BROWSER_STATE_DIR", str(home / ".browser-runtime")))
        self._dirs = {
            "tmp": Path(os.environ.get("BROWSER_TMP_DIR", str(root / "tmp"))),
            "user-data": Path(os.environ.get("BROWSER_USER_DATA_DIR", str(root / "user-data"))),
            "xdg-runtime": Path(os.environ.get("BROWSER_RUNTIME_DIR", str(root / "xdg-runtime"))),
            "downloads": Path(os.environ.get("BROWSER_DOWNLOADS_DIR", str(root / "downloads"))),
        }

    @property
    def lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    # ── Starting ─────────────────────────────────────────────────────────

    def _prepare_dirs(self) -> None:
        fallback = Path("/tmp/browser-runtime")
        for name, preferred in list(self._dirs.items()):
            for path in (preferred, fallback / name):
                try:
                    path.mkdir(parents=True, exist_ok=True)
                    probe = path / ".write-test"
                    probe.write_text("ok")
                    probe.unlink(missing_ok=True)
                    self._dirs[name] = path
                    break
                except OSError as exc:
                    log.warning("Cannot use %s: %s", path, exc)
        (self._dirs["tmp"] / "cache").mkdir(parents=True, exist_ok=True)

    def _env(self, proxied: bool) -> dict[str, str]:
        env = dict(os.environ)
        env["TMPDIR"] = str(self._dirs["tmp"])
        env["XDG_RUNTIME_DIR"] = str(self._dirs["xdg-runtime"])
        env.pop("DBUS_SESSION_BUS_ADDRESS", None)
        env.pop("DBUS_SYSTEM_BUS_ADDRESS", None)
        if proxied:
            for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
                env.pop(key, None)
                env.pop(key.lower(), None)
        return env

    @staticmethod
    def proxy_from_env() -> Optional[dict[str, str]]:
        url = (
            os.environ.get("HTTPS_PROXY")
            or os.environ.get("https_proxy")
            or os.environ.get("HTTP_PROXY")
            or os.environ.get("http_proxy")
        )
        if not url:
            return None
        parsed = urlparse(url)
        if not (parsed.scheme and parsed.hostname):
            log.warning("Ignoring a proxy address that cannot be read")
            return None
        proxy = {"server": f"{parsed.scheme}://{parsed.hostname}" + (f":{parsed.port}" if parsed.port else "")}
        if parsed.username is not None:
            proxy["username"] = unquote(parsed.username)
        if parsed.password is not None:
            proxy["password"] = unquote(parsed.password)
        log.info("Proxy configured: server=%s, authenticated=%s", proxy["server"], bool(parsed.username))
        return proxy

    def _alive(self) -> bool:
        if self.context is None:
            return False
        browser = self.context.browser
        return browser is None or browser.is_connected()

    async def start(self) -> None:
        if self._alive():
            return
        if self.context is not None:
            log.warning(
                "The browser is gone (it ran %.0fs); starting it again.", time.monotonic() - (self._started_at or 0)
            )
            await self._teardown()
        self._prepare_dirs()
        try:
            free = shutil.disk_usage(self._dirs["tmp"]).free // (1024 * 1024)
            log.info("Starting Firefox: uid=%s tmp=%s free=%sMB", os.getuid(), self._dirs["tmp"], free)
        except OSError:
            pass
        self._pw = await async_playwright().start()
        proxy = self.proxy_from_env()
        options: dict[str, Any] = {
            "headless": True,
            "env": self._env(bool(proxy)),
            "viewport": {"width": 1280, "height": 960},
            "user_agent": "Mozilla/5.0 (X11; Linux x86_64; rv:134.0) Gecko/20100101 Firefox/134.0",
            "ignore_https_errors": True,
            "accept_downloads": True,
            "downloads_path": str(self._dirs["downloads"]),
        }
        executable = os.environ.get("PLAYWRIGHT_FIREFOX_EXECUTABLE", "").strip()
        if executable and os.path.exists(executable):
            options["executable_path"] = executable
            options["firefox_user_prefs"] = {"browser.shell.checkDefaultBrowser": False}
        if proxy:
            options["proxy"] = proxy
        try:
            # A persistent context keeps the profile in a directory that is
            # known to be writable (the root file system is read-only).
            self.context = await self._pw.firefox.launch_persistent_context(
                user_data_dir=str(self._dirs["user-data"]), **options
            )
        except Exception:
            await self._teardown()
            raise
        self._started_at = time.monotonic()
        self.context.set_default_timeout(30_000)
        self.context.set_default_navigation_timeout(30_000)
        self.context.on("page", self._on_page)
        self._unclaimed = []
        self._restored = False
        log.info("Browser ready.")

    async def _teardown(self) -> None:
        for step in (
            lambda: self.context.close() if self.context else None,
            lambda: self._pw.stop() if self._pw else None,
        ):
            try:
                pending = step()
                if pending is not None:
                    await pending
            except Exception:
                pass
        self.context = None
        self._pw = None
        self.threads.clear()
        self._unclaimed = []

    async def close(self) -> None:
        if self._saver is not None:
            self._saver.cancel()
            try:
                await self._saver
            except (asyncio.CancelledError, Exception):
                pass
            self._saver = None
        if self.context is not None and self._file is not None and self._dirty:
            try:
                await self.save_now()
            except Exception as exc:
                log.warning("Could not keep the sessions at shutdown: %s", type(exc).__name__)
        await self._teardown()

    # ── Tabs ─────────────────────────────────────────────────────────────

    def _on_page(self, page: Page) -> None:
        if self._making_page:
            return
        self._unclaimed.append(page)

    def _wire(self, thread: Thread, page: Page) -> None:
        for event, handler in self._wired.pop(page, ()):
            try:
                page.remove_listener(event, handler)
            except Exception:
                pass

        async def dismiss(dialog: Any) -> None:
            thread.messages.append(f"{dialog.type}: {dialog.message[:300]}")
            try:
                await dialog.dismiss()
            except Exception:
                pass

        def downloading(download: Any) -> None:
            thread.downloads.append(download)

        page.on("dialog", dismiss)
        page.on("download", downloading)
        self._wired[page] = (("dialog", dismiss), ("download", downloading))

    async def _new_page(self) -> Page:
        assert self.context is not None
        self._making_page = True
        try:
            # The first page a persistent context comes with is used first:
            # it has to stay open for the context to stay alive.
            owned = {tab for thread in self.threads.values() for tab in thread.tabs}
            for page in self.context.pages:
                if (
                    page not in owned
                    and page not in self._unclaimed
                    and not page.is_closed()
                    and page.url == "about:blank"
                ):
                    return page
            return await self.context.new_page()
        finally:
            self._making_page = False

    async def thread(self, thread_id: str) -> Thread:
        """The conversation's tabs, with the browser running."""
        await self.start()
        await self._reap()
        thread = self.threads.get(thread_id)
        if thread is None:
            thread = Thread()
            self.threads[thread_id] = thread
        thread.used = time.monotonic()
        if thread.page() is None:
            try:
                page = await self._new_page()
            except PlaywrightError as exc:
                if "closed" not in str(exc).lower():
                    raise
                log.warning("The browser was gone when a tab was opened; starting it again.")
                await self._teardown()
                await self.start()
                thread = Thread()
                self.threads[thread_id] = thread
                page = await self._new_page()
            self._wire(thread, page)
            thread.tabs = [page]
            thread.active = 0
            thread.frame_ids = {}
        return thread

    async def _reap(self) -> None:
        """Close the tabs of conversations that have been quiet for long."""
        now = time.monotonic()
        for key, thread in list(self.threads.items()):
            if now - thread.used > THREAD_IDLE_SECONDS:
                del self.threads[key]
                for tab in thread.tabs:
                    await self.release(tab)

    async def release(self, page: Page) -> None:
        """Close a tab.  The last one is emptied instead: the browser needs
        one open page to stay alive."""
        try:
            if page.is_closed() or self.context is None:
                return
            if len([p for p in self.context.pages if not p.is_closed()]) <= 1:
                await page.goto("about:blank")
            else:
                await page.close()
        except Exception:
            pass

    async def claim_new_tabs(self, thread: Thread) -> list[Page]:
        """Tabs that opened since the last call belong to the conversation
        that acted; the newest becomes the one in front."""
        await asyncio.sleep(0)
        fresh = [page for page in self._unclaimed if not page.is_closed()]
        self._unclaimed = []
        for page in fresh:
            self._wire(thread, page)
            thread.tabs.append(page)
        if fresh:
            thread.active = len(thread.tabs) - 1
            while len(thread.tabs) > MAX_TABS:
                oldest = thread.tabs.pop(0)
                thread.active -= 1
                await self.release(oldest)
        return fresh

    async def take_download(self, thread: Thread, limit: int) -> Optional[dict]:
        """A download the last action started, kept for read_document."""
        if not thread.downloads:
            return None
        download = thread.downloads[-1]
        thread.downloads = []
        entry: dict[str, Any] = {"filename": download.suggested_filename or "download", "url": download.url}
        try:
            path = await asyncio.wait_for(download.path(), 40)
            size = os.path.getsize(path)
            entry["size"] = size
            if size <= limit:
                with open(path, "rb") as handle:
                    entry["data"] = handle.read()
            try:
                os.remove(path)
            except OSError:
                pass
        except Exception as exc:
            entry["problem"] = f"The download did not finish ({type(exc).__name__})."
        thread.download = entry
        return entry

    # ── Looking ──────────────────────────────────────────────────────────

    async def settle(self, page: Page, most_ms: int = 3000, quiet_ms: int = 350, loaded: bool = False) -> None:
        """Wait until the page has stopped building itself.  `loaded`: the
        page is a new one, so its own loading is waited for as well, and a
        page that is still empty is given time to fill."""
        try:
            await page.wait_for_load_state(
                "load" if loaded else "domcontentloaded", timeout=5000 if loaded else most_ms
            )
        except Exception:
            pass
        if loaded:
            try:
                await page.wait_for_load_state("networkidle", timeout=1500)
            except Exception:
                pass
            quiet_ms = max(quiet_ms, 500)
        await self._quiet(page, quiet_ms, most_ms)
        if loaded:
            waited = False
            for _ in range(16):
                try:
                    length = await page.evaluate("() => (document.body ? document.body.innerText.trim().length : 0)")
                except Exception:
                    length = 0
                if length >= 40:
                    break
                waited = True
                await asyncio.sleep(0.25)
            if waited:
                await self._quiet(page, quiet_ms, most_ms)

    async def _quiet(self, page: Page, quiet_ms: int, most_ms: int) -> None:
        for _ in range(2):
            try:
                await asyncio.wait_for(page.evaluate(pagejs.SETTLE, [quiet_ms, most_ms]), most_ms / 1000 + 2)
                return
            except Exception:
                # The page went somewhere else while it was watched.
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=most_ms)
                except Exception:
                    return

    def _frame_id(self, thread: Thread, page: Page, frame: Frame) -> str:
        if frame == page.main_frame:
            return ""
        known = thread.frame_ids.get(frame)
        if known is None:
            known = f"f{thread.frame_counter}"
            thread.frame_counter += 1
            thread.frame_ids[frame] = known
        return known

    async def look(self, thread: Thread, page: Page, pictures: bool = True) -> View:
        """Everything the page shows, in every frame."""
        view = View()
        for attempt in range(3):
            try:
                main = await asyncio.wait_for(
                    page.main_frame.evaluate(
                        pagejs.COLLECT, {"start": thread.counter, "prefix": "", "pictures": pictures}
                    ),
                    FRAME_TIMEOUT,
                )
                break
            except Exception as exc:
                if attempt == 2:
                    log.warning("Could not read the page: %s", str(exc)[:200])
                    view.url = page.url
                    return view
                await self.settle(page, 2000)
        thread.counter = main["next"]
        view.url = main["url"]
        view.title = main["title"]
        view.elements = main["elements"]
        view.pictures = main["pictures"]
        view.layers = main["layers"]
        view.covered = main["covered"]
        view.text = main["text"]
        view.state = main["state"]
        view.scroll = main["scroll"]
        view.focus = main["focus"]
        view.height = main["height"]
        view.viewport = main["viewport"]
        for frame in [f for f in thread.frame_ids if f.is_detached()]:
            del thread.frame_ids[frame]
        layer_refs = [layer["ref"] for layer in view.layers]
        seen = 0
        for frame in page.frames:
            if frame == page.main_frame or frame.is_detached() or seen >= MAX_FRAMES:
                continue
            try:
                holder = await asyncio.wait_for(frame.frame_element(), 3)
                place = await holder.evaluate(
                    """(el, refs) => {
                        const r = el.getBoundingClientRect();
                        const cs = getComputedStyle(el);
                        let layer = null;
                        for (const ref of refs) {
                            const l = document.querySelector('[data-selu-ref="' + ref + '"]');
                            if (l && l.contains(el)) layer = ref;
                        }
                        return {
                            shown: r.width >= 40 && r.height >= 30 && cs.display !== 'none' && cs.visibility !== 'hidden',
                            area: (r.width * r.height) / (window.innerWidth * window.innerHeight || 1),
                            attrs: [el.id, el.className, el.title, el.name, el.src].join(' '),
                            layer,
                        };
                    }""",
                    layer_refs if frame.parent_frame == page.main_frame else [],
                )
            except Exception:
                continue
            if not place["shown"]:
                continue
            frame_id = self._frame_id(thread, page, frame)
            try:
                inner = await asyncio.wait_for(
                    frame.evaluate(pagejs.COLLECT, {"start": thread.counter, "prefix": frame_id, "pictures": pictures}),
                    FRAME_TIMEOUT,
                )
            except Exception:
                continue
            seen += 1
            thread.counter = inner["next"]
            if not inner["elements"] and not inner["text"].strip() and not inner["pictures"]:
                continue
            layer_index: Optional[int] = None
            if place["layer"] in layer_refs:
                layer_index = layer_refs.index(place["layer"])
            elif CONSENT_FRAME.search(place["attrs"] or "") and inner["elements"]:
                view.layers.append(
                    {"ref": "", "consent": True, "label": "", "text": inner["text"][:6000], "frame": frame_id}
                )
                layer_index = len(view.layers) - 1
                if place["area"] > 0.25:
                    view.covered = True
            offset = len(view.layers)
            for layer in inner["layers"]:
                layer["frame"] = frame_id
                view.layers.append(layer)
            for item in inner["elements"] + inner["pictures"]:
                item["frame"] = frame_id
                if "layer" in item:
                    item["layer"] += offset
                elif layer_index is not None:
                    item["layer"] = layer_index
            view.elements.extend(inner["elements"])
            view.pictures.extend(inner["pictures"])
            view.state += inner["state"]
            host = urlparse(inner["url"]).hostname or inner["url"][:60]
            view.frames.append({"id": frame_id, "url": inner["url"][:160]})
            if inner["text"].strip() and layer_index is None:
                view.text += f"\n\n--- Frame {frame_id} ({host}) ---\n" + inner["text"][:20000]
        return view

    async def readable(self, thread: Thread, page: Page, view: View) -> dict:
        """The whole page as text to read, frames included: `text`,
        `pictures`, `stats`, `description`.  `view` is what `look` just
        saw; its references are the ones used here."""
        kinds = {e["ref"]: e["kind"] for e in view.elements}
        # What lies on top is told first and by itself, not again in place.
        skip = [layer["ref"] for layer in view.layers if layer.get("ref")]
        empty = {"text": "", "pictures": [], "stats": {}, "description": "", "title": view.title, "url": view.url}
        try:
            main = await asyncio.wait_for(
                page.main_frame.evaluate(
                    pagejs.READ, {"start": thread.counter, "prefix": "", "kinds": kinds, "skip": skip}
                ),
                FRAME_TIMEOUT,
            )
        except Exception as exc:
            log.warning("Could not read the page as text: %s", str(exc)[:200])
            return empty
        thread.counter = main["next"]
        consent_frames = {layer.get("frame") for layer in view.layers if layer.get("consent")}
        for frame, frame_id in list(thread.frame_ids.items()):
            if frame.is_detached() or frame.page != page or frame_id in consent_frames:
                continue
            if not any(known["id"] == frame_id for known in view.frames):
                continue
            try:
                inner = await asyncio.wait_for(
                    frame.evaluate(
                        pagejs.READ, {"start": thread.counter, "prefix": frame_id, "kinds": kinds, "skip": []}
                    ),
                    FRAME_TIMEOUT,
                )
            except Exception:
                continue
            thread.counter = inner["next"]
            if not inner["text"].strip():
                continue
            host = urlparse(inner["url"]).hostname or inner["url"][:60]
            main["text"] += (
                f"\n\n--- Frame {frame_id} ({host}); its references begin with {frame_id} ---\n" + inner["text"]
            )
            for picture in inner["pictures"]:
                picture["frame"] = frame_id
            main["pictures"].extend(inner["pictures"])
            for key in ("passwordFields", "fields", "links", "pictures", "tables", "hiddenParts"):
                main["stats"][key] = main["stats"].get(key, 0) + inner["stats"].get(key, 0)
            main["stats"]["captcha"] = main["stats"].get("captcha") or inner["stats"].get("captcha")
        return main

    def frame_of(self, thread: Thread, page: Page, ref: str) -> Optional[Frame]:
        match = REF.match(ref or "")
        if not match:
            return None
        if not match.group(1):
            return page.main_frame
        for frame, frame_id in thread.frame_ids.items():
            if frame_id == match.group(1) and not frame.is_detached() and frame.page == page:
                return frame
        return None

    async def locate(self, thread: Thread, page: Page, ref: str) -> Locator:
        """The element a reference names.  Never another one: a reference
        whose element is gone is stale."""
        ref = (ref or "").strip().strip("[]")
        frame = self.frame_of(thread, page, ref)
        if frame is None:
            raise Stale(ref)
        locator = frame.locator(f'[{pagejs.REF_ATTRIBUTE}="{ref}"]')
        try:
            count = await locator.count()
        except PlaywrightError:
            count = 0
        if count == 0:
            raise Stale(ref)
        return locator.first

    # ── Consent layers ───────────────────────────────────────────────────

    async def close_consent(self, thread: Thread, page: Page, view: View, mode: str) -> tuple[View, str]:
        """Close a cookie or consent layer by its refusing button (or, when
        there is none and the setting allows it, its accepting one).
        Returns the page as it is afterwards and a sentence on what was
        done, empty when nothing was."""
        if mode == consent.OFF:
            return view, ""
        said = ""
        for _ in range(2):
            layers = view.consent_layers()
            button = None
            where: Optional[Frame] = None
            for allow_accept in (False, True) if mode == consent.REFUSE_ELSE_ACCEPT else (False,):
                for frame in page.frames:
                    if frame.is_detached():
                        continue
                    frame_id = "" if frame == page.main_frame else thread.frame_ids.get(frame, "?")
                    whole = any(layer.get("frame") == frame_id and not layer.get("ref") for layer in layers)
                    refs = [layer["ref"] for layer in layers if layer.get("ref") and layer.get("frame", "") == frame_id]
                    if frame != page.main_frame and not (whole or refs):
                        continue
                    try:
                        button = await asyncio.wait_for(
                            frame.evaluate(
                                pagejs.CONSENT_BUTTON,
                                {
                                    "rules": consent.RULES,
                                    "refuse": consent.REFUSE_TEXTS,
                                    "accept": consent.ACCEPT_TEXTS,
                                    "layers": refs,
                                    "whole": whole,
                                    "allowAccept": allow_accept,
                                },
                            ),
                            4,
                        )
                    except Exception:
                        button = None
                    if button and (allow_accept or button["choice"] == "refuse"):
                        where = frame
                        break
                    button = None
                if button:
                    break
            if not button or where is None:
                break
            target = where.locator(f'[{pagejs.REF_ATTRIBUTE}="{button["ref"]}"]').first
            try:
                await target.click(timeout=2500)
            except Exception:
                try:
                    await target.evaluate("el => el.click()")
                except Exception:
                    break
            await self.settle(page, 2000)
            await self.claim_and_close_strays(thread)
            before = len(view.consent_layers())
            view = await self.look(thread, page)
            choice = (
                "its refusing or necessary-only button"
                if button["choice"] == "refuse"
                else "its accepting button, as it offered no way to refuse"
            )
            label = button.get("label") or button.get("name") or ""
            if len(view.consent_layers()) < before or before == 0:
                said = f"A cookie or consent layer was closed with {choice} ({render_quote(label)})."
                self.dirty()
                if not view.consent_layers():
                    break
            else:
                said = ""
                break
        return view, said

    async def claim_and_close_strays(self, thread: Thread) -> None:
        """A consent button must not leave a tab behind."""
        for page in list(self._unclaimed):
            await self.release(page)
        self._unclaimed = []

    # ── Remembered sessions ──────────────────────────────────────────────

    def dirty(self) -> None:
        self._dirty = True

    async def open_store(self, access: Optional[sessions.StoreAccess], remember: bool) -> None:
        """Take what was kept for this person into the browser, once."""
        if access is None:
            return
        if self.owner is None:
            self.owner = access.owner
        file = sessions.SessionFile(access)
        if not remember:
            if self._file is not None or not self._restored:
                file.clear()
            self._file = None
            self._restored = True
            return
        self._file = file
        if self._restored:
            return
        # Starting the browser marks it as not yet filled, so it comes first.
        await self.start()
        self._restored = True
        await self._restore(file)
        if self._saver is None:
            self._saver = asyncio.ensure_future(self._save_loop())

    async def _restore(self, file: sessions.SessionFile) -> None:
        assert self.context is not None
        state = file.load()
        cookies = [c for c in state["cookies"] if isinstance(c, dict) and c.get("name") and c.get("domain")]
        if cookies:
            try:
                await self.context.add_cookies(cookies)
            except Exception:
                kept = 0
                for cookie in cookies:
                    try:
                        await self.context.add_cookies([cookie])
                        kept += 1
                    except Exception:
                        pass
                log.info("Remembered sessions: %d of %d cookies could be taken over", kept, len(cookies))
        self._origins = {o: items for o, items in state["origins"].items() if sessions.is_origin(o)}
        restored = 0
        for origin, items in list(self._origins.items()):
            if await self._restore_origin(origin, items):
                restored += 1
        log.info("Remembered sessions: %d cookies, %d sites' storage", len(cookies), restored)

    async def restart(self) -> None:
        """Close the browser and start it afresh, with what is remembered
        put back.  The tabs of every conversation are gone after it."""
        log.warning("Starting the browser afresh.")
        if self._file is not None and self.context is not None:
            try:
                await asyncio.wait_for(self.save_now(), 5)
            except Exception:
                pass
        await self._teardown()
        await self.start()
        if self._file is not None:
            self._restored = True
            await self._restore(self._file)

    async def go(self, thread_id: str, url: str) -> tuple[Thread, Page, Any, str]:
        """Open an address in the conversation's tab.  Returns the thread
        and tab it is in, the site's response and how the loading went:
        "" (as it should), "again" or "hung".

        A page whose document has arrived and which then never gets as far
        as running its scripts is hanging: one of its files never came to
        an end.  Firefox keeps such a load for as long as it runs and joins
        later loads of the same file to it, so neither waiting nor opening
        the address again helps.  What helps is what a person does: close
        the browser, start it afresh and open the page again.
        """
        for fresh_start in range(FRESH_STARTS + 1):
            thread = await self.thread(thread_id)
            page = thread.page()
            assert page is not None
            try:
                response = await page.goto(url, wait_until="commit", timeout=NAVIGATION_MS)
            except PlaywrightError as exc:
                if "interrupted by another navigation" not in str(exc):
                    raise
                # The error page of an address that failed just before was
                # still coming in; once it is there, this one is opened.
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=3000)
                except PlaywrightError:
                    pass
                await asyncio.sleep(0.3)
                response = await page.goto(url, wait_until="commit", timeout=NAVIGATION_MS)
            kind = ""
            if response is not None:
                kind = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
            if kind and kind not in PAGE_TYPES and not kind.startswith("text/plain"):
                # A file: there are no scripts to wait for.
                return thread, page, response, ""
            last = fresh_start == FRESH_STARTS
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=LAST_TRY_MS if last else STALL_MS)
            except PlaywrightTimeout:
                if last:
                    return thread, page, response, "hung"
                log.warning("A page hangs while loading (its document came, its scripts did not run).")
                await self.restart()
                await asyncio.sleep(1)
                continue
            except PlaywrightError:
                # The tab went elsewhere or closed meanwhile; what is there is looked at.
                pass
            return thread, page, response, "again" if fresh_start else ""
        raise AssertionError("unreachable")

    async def forwarded(self, page: Page) -> bool:
        """Wait for a page that only passes the visitor on, as the pages
        behind the links of a mail do: after a moment it sends the browser
        to the page that was meant.  True when the tab has gone on."""
        went = False
        for _ in range(3):
            before = page.url.split("#")[0]
            try:
                plan = await page.evaluate(pagejs.FORWARDS)
            except Exception:
                break
            if not plan:
                break
            seconds = plan.get("seconds")
            if seconds is not None and seconds > FORWARD_AT_MOST_S:
                # A page that renews itself now and then is a page to read.
                break
            try:
                await page.wait_for_url(
                    lambda address, before=before: address.split("#")[0] != before,
                    wait_until="commit",
                    timeout=FORWARD_WAIT_MS if seconds is None else int(seconds * 1000) + 3000,
                )
            except PlaywrightError:
                break
            await self.settle(page, 4000, loaded=True)
            went = True
        return went

    async def _restore_origin(self, origin: str, items: list) -> bool:
        """Put a site's local storage back without asking the site for
        anything: the page that sets it is answered here."""
        assert self.context is not None
        self._making_page = True
        page = None
        try:
            page = await self.context.new_page()
            await page.route(
                "**/*", lambda route: route.fulfill(status=200, content_type="text/html", body="<html></html>")
            )
            await page.goto(origin + "/", wait_until="commit", timeout=5000)
            await page.evaluate(
                "(items) => { for (const [k, v] of items) { try { localStorage.setItem(k, v); } catch (e) {} } }", items
            )
            return True
        except Exception:
            return False
        finally:
            self._making_page = False
            if page is not None:
                await self.release(page)

    async def _save_loop(self) -> None:
        while True:
            await asyncio.sleep(SAVE_EVERY_SECONDS)
            if not self._dirty or self._file is None or self.context is None:
                continue
            if self.lock.locked():
                continue
            async with self.lock:
                try:
                    await self.save_now()
                except Exception as exc:
                    log.warning("Could not keep the sessions: %s", type(exc).__name__)

    async def save_now(self) -> None:
        if self._file is None or self.context is None:
            return
        self._dirty = False
        cookies = await self.context.cookies()
        for thread in self.threads.values():
            for page in thread.tabs:
                if page.is_closed():
                    continue
                for frame in page.frames:
                    parsed = urlparse(frame.url)
                    if parsed.scheme not in ("http", "https") or not parsed.netloc:
                        continue
                    origin = f"{parsed.scheme}://{parsed.netloc}"
                    try:
                        items = await asyncio.wait_for(frame.evaluate(pagejs.LOCAL_STORAGE), 2)
                    except Exception:
                        continue
                    if items:
                        self._origins[origin] = items
                    else:
                        self._origins.pop(origin, None)
        self._file.save({"cookies": cookies, "origins": self._origins})

    async def forget(self, site: str) -> dict:
        """Forget what is remembered for one site, or for all of them."""
        assert self.context is not None
        cookies = await self.context.cookies()
        if site:
            gone = [c for c in cookies if sessions.cookie_matches(c, site)]
            for cookie in gone:
                try:
                    await self.context.clear_cookies(name=cookie["name"], domain=cookie["domain"], path=cookie["path"])
                except Exception:
                    pass
            origins = [o for o in self._origins if sessions.host_matches(urlparse(o).hostname or "", site)]
        else:
            gone = cookies
            await self.context.clear_cookies()
            origins = list(self._origins)
        for origin in origins:
            self._origins.pop(origin, None)
        cleared = set(origins)
        for thread in self.threads.values():
            for page in thread.tabs:
                if page.is_closed():
                    continue
                for frame in page.frames:
                    host = urlparse(frame.url).hostname or ""
                    if host and (not site or sessions.host_matches(host, site)):
                        try:
                            await frame.evaluate(
                                "() => { try { localStorage.clear(); sessionStorage.clear(); } catch (e) {} }"
                            )
                            cleared.add(host)
                        except Exception:
                            pass
        if self._file is not None:
            if site:
                remaining = await self.context.cookies()
                self._file.save({"cookies": remaining, "origins": self._origins})
            else:
                self._file.clear()
        self._dirty = False
        return {"cookies": len(gone), "sites": len(cleared)}


def render_quote(text: str) -> str:
    return '"' + (text or "").replace('"', "'") + '"'
