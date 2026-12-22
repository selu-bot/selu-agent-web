"""What stands in the way of reading a page, said plainly.

A page that keeps automatic visitors out, a firewall's block page, a
sign-in wall, a page that does not exist, a page that shows nothing: each
is recognised from what came back and named, with the next best route.
Nothing here gets around a protection; a CAPTCHA is reported, not solved.
"""

import re
from typing import Optional
from urllib.parse import urlparse

BLOCKED = re.compile(
    r"access denied|zugriff verweigert|zugriff (wurde )?(gesperrt|blockiert)|web ?page blocked|web ?seite (wurde )?blockiert|"
    r"fortiguard|sophos|web filter|webfilter|url filter|blocked by (your|the) (administrator|network|firewall)|"
    r"this (site|website|page) (has been|is|was) blocked|diese (seite|webseite|website) (wurde|ist) (gesperrt|blockiert)|"
    r"you have been blocked|sie wurden blockiert|request blocked|error 1020|error 1015|"
    r"attention required|unusual traffic|ungew(ö|oe)hnlichen datenverkehr|automated (queries|requests|access)|"
    r"are you a (robot|human)|verify (that )?you are (a )?human|sind sie ein mensch|kein roboter|"
    r"just a moment|checking your browser|einen moment|enable javascript and cookies to continue|"
    r"pardon our interruption|bot (detection|protection)|ddos protection|incapsula|perimeterx|datadome|"
    r"security check|sicherheits(ü|ue)berpr(ü|ue)fung|too many requests|zu viele anfragen",
    re.IGNORECASE,
)
FIREWALL = re.compile(
    r"fortiguard|sophos|web ?filter|url filter|blocked by (your|the) (administrator|network|firewall)|"
    r"web ?page blocked|web ?seite (wurde )?blockiert|category:|kategorie:|pi-?hole|adguard|opendns|cisco umbrella",
    re.IGNORECASE,
)
NOT_FOUND = re.compile(
    r"\b404\b|page not found|not found|seite (wurde )?nicht gefunden|nicht gefunden|existiert nicht|"
    r"gibt es nicht|no longer available|nicht mehr verf(ü|ue)gbar|page (does not|doesn't) exist",
    re.IGNORECASE,
)
SIGN_IN_WORDS = re.compile(
    r"(log ?in|sign ?in|anmelden|einloggen|melde dich an|registrier\w*),? (to|um|oder|or)\b|"
    r"(to|um) (continue|see|view|fortzufahren|weiterzulesen)|create an account|konto erstellen|"
    r"you must be (logged|signed) in|nur f(ü|ue)r (mitglieder|angemeldete)|members only",
    re.IGNORECASE,
)
SIGN_IN_ADDRESS = re.compile(r"/(log-?in|sign-?in|signin|anmelden|anmeldung|accounts?/login|auth|sso)\b", re.IGNORECASE)
NEEDS_SCRIPT = re.compile(
    r"enable javascript|javascript (is|ist) (required|disabled|deaktiviert|erforderlich)|"
    r"aktivieren sie javascript|you need to enable javascript|requires javascript",
    re.IGNORECASE,
)

ELSEWHERE = (
    "Do not try the same address again and do not guess others. Look for the same information elsewhere: "
    "search for it, or read a page that links to it."
)


def of(
    status: Optional[int],
    asked: str,
    url: str,
    title: str,
    text: str,
    stats: dict,
) -> Optional[dict]:
    """What is in the way, or None: `kind`, `says`, `next`."""
    shown = len(text.strip())
    head = (title + "\n" + text[:3000]).strip()
    host = urlparse(url).hostname or url
    asked_host = urlparse(asked).hostname or ""
    if stats.get("captcha") and shown < 2500:
        return {
            "kind": "captcha",
            "says": f"{host} asks to prove that a person is visiting (a CAPTCHA). This skill does not solve those.",
            "next": ELSEWHERE
            + " If only this site has it, tell the person, with the address, so they can open it themselves.",
        }
    if shown < 2500 and BLOCKED.search(head):
        if FIREWALL.search(head):
            return {
                "kind": "blocked_by_network",
                "says": f"The network this Selu runs in blocks {asked_host or host}: what came back is a filter's "
                "block page, not the site.",
                "next": ELSEWHERE + " If the person needs this very site, tell them their network's filter blocks it.",
            }
        return {
            "kind": "blocked",
            "says": f"{host} keeps automatic visitors out: it shows a block or check page instead of its content.",
            "next": ELSEWHERE
            + " The site's own pages are not reachable for this skill right now; say so if nothing else has the answer.",
        }
    if status in (401, 403, 407, 429, 451, 503) and shown < 1500:
        return {
            "kind": "blocked",
            "says": f"{host} refused the visit (HTTP {status}).",
            "next": ELSEWHERE,
        }
    if status in (404, 410) or (shown < 1200 and NOT_FOUND.search(title + "\n" + text[:400])):
        return {
            "kind": "not_found",
            "says": "There is no page at this address" + (f" (HTTP {status})." if status else "."),
            "next": "Do not guess addresses. Open the site's start page and follow its links, or search for the page.",
        }
    if status is not None and status >= 500 and shown < 1500:
        return {
            "kind": "site_error",
            "says": f"{host} answered with an error of its own (HTTP {status}).",
            "next": "Try once more later in this task; meanwhile look for the information elsewhere.",
        }
    moved_to_sign_in = bool(SIGN_IN_ADDRESS.search(urlparse(url).path)) and not SIGN_IN_ADDRESS.search(
        urlparse(asked).path or ""
    )
    asked_for_sign_in = bool(SIGN_IN_ADDRESS.search(urlparse(asked).path or ""))
    if stats.get("passwordFields") and (moved_to_sign_in or (shown < 1500 and not asked_for_sign_in)):
        return {
            "kind": "sign_in",
            "says": f"{host} shows a sign-in form instead of what was asked for.",
            "next": "If the person has saved a sign-in for this site, sign_in uses it. Otherwise look for a public "
            "source of the same information, or tell the person this needs their sign-in "
            "(they save it in this skill's fields; never ask for a password in the conversation).",
        }
    if shown < 2500 and (moved_to_sign_in or SIGN_IN_WORDS.search(head)) and shown < 1200:
        return {
            "kind": "sign_in",
            "says": f"{host} shows its content only to people who are signed in.",
            "next": "Look for a public source of the same information (search), or tell the person this needs their sign-in.",
        }
    # A short page with a form or links of its own is a page, not an empty one.
    bare = (
        not stats.get("pictures")
        and not stats.get("fields")
        and stats.get("links", 0) <= 2
        and stats.get("hiddenChars", 0) < 200
        and stats.get("clickables", 0) <= 2
    )
    # A short page is a page. Empty is one that shows next to nothing and
    # was to build itself by script, or shows nothing at all.
    if bare and shown < 40 and (NEEDS_SCRIPT.search(head) or stats.get("scripts", 0) >= 1):
        return {
            "kind": "empty",
            "says": f"{host} sent a page that shows nothing here: it builds itself by script and did not, "
            "or it only shows itself to signed-in people or known browsers.",
            "next": "browser action=wait_for with a text you expect may help once. Otherwise: " + ELSEWHERE,
        }
    if bare and shown < 5:
        return {
            "kind": "empty",
            "says": "The page shows nothing.",
            "next": ELSEWHERE,
        }
    return None
