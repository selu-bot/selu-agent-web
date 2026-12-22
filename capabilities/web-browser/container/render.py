"""How a page is told to the model: as little text as says what is there.

A snapshot starts with what lies on top (an open layer), then lists what
can be clicked or typed into, each with a reference that stays the same
from call to call, then the text.  Long pages come in parts.  After an
action only what changed is told.
"""

import re
from typing import Any, Optional

ELEMENTS_PER_PART = 80
TEXT_PER_PART = 5000
# After an action on the same page.
CHANGED_TEXT_CHARS = 2500
CHANGED_ELEMENTS = 40
# A page that was just opened by an action.
COMPACT_ELEMENTS = 60
COMPACT_TEXT = 3000
LAYER_TEXT_CHARS = 3000
LAYER_ELEMENTS = 40
LAYER_PICTURES = 12


def tidy(text: str) -> str:
    """Text without blank lines and without space at line ends: every
    character of a result is one the model has to read."""
    return "\n".join(line.strip() for line in (text or "").split("\n") if line.strip())


def quote(text: str) -> str:
    return '"' + text.replace('"', "'") + '"'


def element_line(e: dict) -> str:
    kind = e["kind"]
    label = e.get("label") or ""
    if kind == "link":
        line = f"link {quote(label)}" if label else "link"
        if e.get("noAddress"):
            line += " (no address)"
        elif e.get("href") and e["href"] != label:
            line += f" -> {e['href']}"
        if e.get("newTab"):
            line += " (opens a new tab)"
    elif kind in ("input", "textarea", "select"):
        what = kind if kind != "input" else f"input {e.get('type') or 'text'}"
        line = what + (f" {quote(label)}" if label else "")
        if e.get("name") and e["name"] != label:
            line += f" name={e['name']}"
        if "checked" in e:
            line += " checked" if e["checked"] else " unchecked"
        if e.get("value"):
            line += f" value={quote(e['value'])}"
        if e.get("placeholder") and not e.get("value"):
            line += f" placeholder={quote(e['placeholder'])}"
        if e.get("options"):
            shown = ", ".join(e["options"])
            more = f", +{e['moreOptions']} more" if e.get("moreOptions") else ""
            line += f" options=[{shown}{more}]"
    else:
        line = f"{kind} {quote(label)}" if label else f"{kind} (no name)"
    marks = [name for name in ("expanded", "selected", "pressed", "disabled") if e.get(name)]
    if e.get("checked") is True and kind not in ("input",):
        marks.append("checked")
    if marks:
        line += " [" + ", ".join(marks) + "]"
    where = []
    if e.get("context"):
        where.append(f"in {quote(e['context'])}")
    if e.get("near"):
        where.append(f"#{e['near']}")
    if where:
        line += " (" + ", ".join(where) + ")"
    return f"[{e['ref']}] {line}"


def picture_line(p: dict) -> str:
    line = f"[{p['ref']}] picture {p['width']}x{p['height']}"
    if p["how"] != "image":
        line += f" ({p['how']})"
    if p.get("alt"):
        line += f" {quote(p['alt'])}"
    if p.get("src"):
        src = p["src"]
        line += " " + (src if len(src) <= 160 else src[:159] + "…")
    return line


def text_parts(text: str, size: int = TEXT_PER_PART) -> list[str]:
    """The text in parts that end at a line where they can."""
    text = tidy(text)
    if not text:
        return [""]
    parts = []
    while len(text) > size:
        at = text.rfind("\n", int(size * 0.6), size)
        if at < 0:
            at = text.rfind(" ", int(size * 0.6), size)
        if at < 0:
            at = size
        parts.append(text[:at].rstrip())
        text = text[at:].lstrip()
    parts.append(text)
    return parts


def notices(view: Any) -> list[str]:
    """What has to be said with every result while it is so."""
    said = []
    for layer in view.layers:
        ref = f" [{layer['ref']}]" if layer.get("ref") else ""
        name = f" {quote(layer['label'])}" if layer.get("label") else ""
        if layer.get("consent"):
            said.append(
                f"A cookie or consent layer{ref}{name} is open"
                + (" and covers the page: nothing under it can be clicked" if view.covered else "")
                + ". Close it with one of its buttons first."
            )
        elif view.covered:
            said.append(
                f"A layer{ref}{name} is open on top of the page: nothing under it can be clicked "
                "until it is closed with one of its buttons (or the Escape key)."
            )
    if view.covered and not view.layers:
        said.append("Something covers the page (an empty sheet over it): clicks on the page may not arrive.")
    return said


def layer_blocks(view: Any, known: Optional[set] = None) -> list[str]:
    blocks = []
    for index, layer in enumerate(view.layers):
        kind = "cookie or consent layer" if layer.get("consent") else "layer"
        ref = f" [{layer['ref']}]" if layer.get("ref") else ""
        name = f" {quote(layer['label'])}" if layer.get("label") else ""
        lines = [f"=== Open {kind}{ref}{name} ==="]
        text = tidy(layer.get("text") or "")
        if text:
            lines.append(
                text
                if len(text) <= LAYER_TEXT_CHARS
                else text[:LAYER_TEXT_CHARS] + "\n… (find_on_page searches the rest)"
            )
        inside = [e for e in view.elements if e.get("layer") == index]
        if inside:
            lines.append("In this layer:")
            lines.extend(element_line(e) for e in inside[:LAYER_ELEMENTS])
            if len(inside) > LAYER_ELEMENTS:
                lines.append(f"… {len(inside) - LAYER_ELEMENTS} more (find_elements lists them)")
        pictures = [p for p in view.pictures if p.get("layer") == index]
        if pictures:
            lines.append("Pictures in this layer (read_document reads the text in one):")
            lines.extend(picture_line(p) for p in pictures[:LAYER_PICTURES])
        if known is not None:
            known.update(e["ref"] for e in inside[:LAYER_ELEMENTS])
            known.update(p["ref"] for p in pictures[:LAYER_PICTURES])
        blocks.append("\n".join(lines))
    return blocks


def header(view: Any, tab: int, tabs: int) -> list[str]:
    lines = [f"URL: {view.url}", f"Title: {view.title}"]
    if tabs > 1:
        lines.append(f"Tab {tab} of {tabs} (list_tabs shows them)")
    for notice in notices(view):
        lines.append("! " + notice)
    return lines


def snapshot(
    view: Any,
    tab: int,
    tabs: int,
    known: set,
    part: int = 1,
    what: str = "all",
    elements_per_part: int = ELEMENTS_PER_PART,
    text_per_part: int = TEXT_PER_PART,
) -> str:
    """One part of the page."""
    out = header(view, tab, tabs)
    part = max(1, part)
    if part == 1 and what != "text":
        for block in layer_blocks(view, known):
            out.extend(["", block])
    under = [e for e in view.elements if "layer" not in e]
    if what != "text":
        total = len(under)
        first = (part - 1) * elements_per_part
        chunk = under[first : first + elements_per_part]
        out.append("")
        if not total:
            out.append(
                "=== Elements ===\n(nothing to click or type into" + (" outside the layer)" if view.layers else ")")
            )
        elif not chunk:
            out.append(f"=== Elements ===\n(no more: the page has {total})")
        else:
            out.append(f"=== Elements {first + 1}-{first + len(chunk)} of {total}, in page order ===")
            out.extend(element_line(e) for e in chunk)
            known.update(e["ref"] for e in chunk)
            if first + len(chunk) < total:
                out.append(
                    f"… {total - first - len(chunk)} more: get_page_snapshot part={part + 1}, "
                    "or find_elements with a word"
                )
        loose = [p for p in view.pictures if "layer" not in p]
        if loose and part == 1:
            out.append(
                f"Pictures on the page: {len(loose)} (find_elements kind=picture lists them, read_document reads one)"
            )
        if view.frames and part == 1:
            for frame in view.frames:
                out.append(f"Frame {frame['id']}: {frame['url']} (its elements have refs starting with {frame['id']})")
    if what != "elements":
        parts = text_parts(view.text, text_per_part)
        out.append("")
        if part > len(parts):
            out.append(f"=== Text ===\n(no more: the text has {len(parts)} part{'s' if len(parts) != 1 else ''})")
        else:
            title = "=== Text ===" if len(parts) == 1 else f"=== Text, part {part} of {len(parts)} ==="
            out.append(title)
            out.append(parts[part - 1] or "(the page shows no text)")
            if part < len(parts):
                out.append(f"… more text: get_page_snapshot part={part + 1}; find_on_page searches all of it")
    return "\n".join(out)


def compact(view: Any, tab: int, tabs: int, known: set) -> str:
    """A page an action led to: enough to go on, the rest on request."""
    return snapshot(view, tab, tabs, known, 1, "all", COMPACT_ELEMENTS, COMPACT_TEXT)


def changes(before: Any, after: Any, tab: int, tabs: int, known: set) -> str:
    """What is different on the same page after an action."""
    out = header(after, tab, tabs)
    before_layers = {layer.get("ref") for layer in before.layers}
    new_layers = [i for i, layer in enumerate(after.layers) if layer.get("ref") not in before_layers]
    gone_layers = [layer for layer in before.layers if layer.get("ref") not in {x.get("ref") for x in after.layers}]
    for layer in gone_layers:
        out.append(("The cookie or consent layer" if layer.get("consent") else "The layer") + " is closed.")
    if new_layers:
        blocks = layer_blocks(after, known)
        for index in new_layers:
            out.extend(["", blocks[index]])
    old_lines = set(tidy(before.text).split("\n"))
    for layer in before.layers:
        old_lines.update(tidy(layer.get("text") or "").split("\n"))
    fresh = [line for line in tidy(after.text).split("\n") if line and line not in old_lines]
    if fresh:
        text = "\n".join(fresh)
        out.extend(["", "=== New text on the page ==="])
        if len(text) > CHANGED_TEXT_CHARS:
            out.append(text[:CHANGED_TEXT_CHARS] + "\n… more: get_page_snapshot or find_on_page")
        else:
            out.append(text)
    old_refs = {e["ref"] for e in before.elements}
    new_layer_set = set(new_layers)
    added = [e for e in after.elements if e["ref"] not in old_refs and e.get("layer") not in new_layer_set]
    if added:
        out.extend(["", f"=== New elements ({len(added)}) ==="])
        out.extend(element_line(e) for e in added[:CHANGED_ELEMENTS])
        known.update(e["ref"] for e in added[:CHANGED_ELEMENTS])
        if len(added) > CHANGED_ELEMENTS:
            out.append(f"… {len(added) - CHANGED_ELEMENTS} more: find_elements or get_page_snapshot")
    removed = len(old_refs - {e["ref"] for e in after.elements})
    if removed:
        out.append(
            f"{removed} element{'s' if removed != 1 else ''} from before {'are' if removed != 1 else 'is'} gone."
        )
    changed = []
    before_by_ref = {e["ref"]: e for e in before.elements}
    for e in after.elements:
        old = before_by_ref.get(e["ref"])
        if old is not None and any(
            old.get(k) != e.get(k) for k in ("value", "checked", "expanded", "selected", "pressed", "disabled", "label")
        ):
            changed.append(e)
    if changed:
        out.extend(["", "=== Changed elements ==="])
        out.extend(element_line(e) for e in changed[:20])
    if not (fresh or added or new_layers or gone_layers or changed or removed):
        out.append("(nothing else on the page is different)")
    out.append("The refs from before are still valid.")
    return "\n".join(out)


def find_passages(text: str, query: str, limit: int = 12, around: int = 160) -> tuple[int, list[str]]:
    """Where the text says what is asked for: how often, and the first
    passages with what stands around them."""
    text = tidy(text)
    pattern = matcher(query)
    passages = []
    count = 0
    last_end = -1
    for match in pattern.finditer(text):
        count += 1
        if len(passages) >= limit or match.start() < last_end:
            continue
        start = max(0, match.start() - around)
        end = min(len(text), match.end() + around)
        last_end = end
        part = match.start() // TEXT_PER_PART + 1
        passage = text[start:end].replace("\n", " / ")
        passages.append(("…" if start else "") + passage + ("…" if end < len(text) else "") + f"  (about part {part})")
    return count, passages


def matcher(query: str) -> "re.Pattern[str]":
    """A word or words, or /a pattern/ between slashes."""
    query = (query or "").strip()
    if len(query) > 2 and query.startswith("/") and query.endswith("/"):
        try:
            return re.compile(query[1:-1], re.IGNORECASE)
        except re.error:
            pass
    return re.compile(re.escape(query), re.IGNORECASE)
