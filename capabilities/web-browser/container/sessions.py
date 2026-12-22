"""What is kept for a person between conversations, and their sign-ins.

The private store
    With `store.enabled` the server mounts one volume per person at /store
    and hands the key for it over with every call, in context_json:

        { "store": { "path": "/store", "key": "<base64, 32 bytes>" } }

    The key is not used as it comes: the file key is derived from it.  One
    file is kept there, encrypted with AES-256-GCM: the browser's cookies
    and the sites' local storage, so that a sign-in is still there after
    the container was stopped and in a new conversation.  A call without a
    key (an older server) keeps nothing.

One container per person
    `sharing.mode: person`: every call for one person reaches the same
    container and no call for anybody else does.  What can be checked is
    checked: a call whose key differs from the first one is refused.

Sign-ins
    A person saves a site, a user name and a password in the skill's own
    fields (their settings, never the conversation).  They arrive with
    every call in config_json.  `sign_in` types them into the sign-in form
    of exactly that site; the model never sees the password and cannot
    have it typed anywhere else.
"""

import base64
import json
import os
import re
from typing import Any, Optional
from urllib.parse import urlparse

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

STORE_PATH_ENV = "SELU_STORE_PATH"
DEFAULT_STORE_PATH = "/store"
STATE_FILE = "browser-sessions.v1"

_MAGIC = b"SWB1"
_FILE_INFO = b"selu-agent-web browser sessions v1"
_OWNER_INFO = b"selu-agent-web store owner v1"

# What is kept at most.
MAX_COOKIES = 3000
MAX_ORIGINS = 60
MAX_ORIGIN_BYTES = 200 * 1024
MAX_STATE_BYTES = 6 * 1024 * 1024

LOGIN_SLOTS = 3


def _derive(raw: bytes, info: bytes, length: int = 32) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=None, info=info).derive(raw)


class StoreAccess:
    """Where a person's store is and what opens it."""

    def __init__(self, directory: str, raw_key: bytes) -> None:
        self.directory = directory
        self.file_key = _derive(raw_key, _FILE_INFO)
        # Tells one person's key from another's without being the key.
        self.owner = _derive(raw_key, _OWNER_INFO, 8).hex()


def store_access(context_json: bytes) -> Optional[StoreAccess]:
    """The store a call came with; None when it came with none."""
    if not context_json:
        return None
    try:
        context = json.loads(context_json)
        store = context.get("store") or {}
        raw = base64.b64decode(store.get("key") or "", validate=True)
    except (ValueError, TypeError, AttributeError):
        return None
    if len(raw) != 32:
        return None
    directory = store.get("path") or os.environ.get(STORE_PATH_ENV) or DEFAULT_STORE_PATH
    return StoreAccess(str(directory), raw)


class SessionFile:
    """The one file kept for a person: cookies and local storage."""

    def __init__(self, access: StoreAccess) -> None:
        self._access = access
        self._path = os.path.join(access.directory, STATE_FILE)

    def load(self) -> dict:
        """What was kept; empty when there is nothing, or nothing this key
        opens."""
        empty: dict[str, Any] = {"cookies": [], "origins": {}}
        try:
            with open(self._path, "rb") as handle:
                blob = handle.read()
        except OSError:
            return empty
        if len(blob) < len(_MAGIC) + 12 + 16 or not blob.startswith(_MAGIC):
            return empty
        nonce, sealed = blob[len(_MAGIC) : len(_MAGIC) + 12], blob[len(_MAGIC) + 12 :]
        try:
            state = json.loads(AESGCM(self._access.file_key).decrypt(nonce, sealed, _MAGIC))
        except (InvalidTag, ValueError):
            return empty
        if not isinstance(state, dict):
            return empty
        cookies = state.get("cookies")
        origins = state.get("origins")
        return {
            "cookies": cookies if isinstance(cookies, list) else [],
            "origins": origins if isinstance(origins, dict) else {},
        }

    def save(self, state: dict) -> bool:
        plain = json.dumps(trimmed(state), separators=(",", ":")).encode("utf-8")
        if len(plain) > MAX_STATE_BYTES:
            plain = json.dumps({"cookies": trimmed(state)["cookies"], "origins": {}}, separators=(",", ":")).encode()
        nonce = os.urandom(12)
        sealed = AESGCM(self._access.file_key).encrypt(nonce, plain, _MAGIC)
        temporary = self._path + ".new"
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(_MAGIC + nonce + sealed)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self._path)
        except OSError:
            return False
        return True

    def clear(self) -> None:
        for path in (self._path, self._path + ".new"):
            try:
                os.remove(path)
            except OSError:
                pass


def trimmed(state: dict) -> dict:
    """The state within what is kept at most."""
    cookies = [c for c in state.get("cookies") or [] if isinstance(c, dict)][-MAX_COOKIES:]
    origins: dict[str, list] = {}
    for origin, items in (state.get("origins") or {}).items():
        if len(origins) >= MAX_ORIGINS:
            break
        if not isinstance(items, list) or not items:
            continue
        if sum(len(str(k)) + len(str(v)) for k, v in items) > MAX_ORIGIN_BYTES:
            continue
        origins[origin] = items
    return {"cookies": cookies, "origins": origins}


# ── Sites ────────────────────────────────────────────────────────────────────


def site_of(value: str) -> str:
    """The host a person or an address means, in lower case and without
    `www.`: "https://www.Example.com/login" and "example.com" are one."""
    text = (value or "").strip().lower()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    try:
        host = urlparse(text).hostname or ""
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def host_matches(host: str, site: str) -> bool:
    """Whether a page's host belongs to a site: the site itself or one of
    its subdomains, never a host that merely ends with the same letters."""
    host = site_of(host)
    site = site_of(site)
    return bool(host and site) and (host == site or host.endswith("." + site))


def cookie_matches(cookie: dict, site: str) -> bool:
    domain = str(cookie.get("domain") or "").lstrip(".").lower()
    site = site_of(site)
    if not domain or not site:
        return False
    return domain == site or domain.endswith("." + site) or site.endswith("." + domain) and domain.count(".") >= 1


def remembering(config: dict) -> bool:
    chosen = str(config.get("REMEMBER_SESSIONS") or "").strip().lower()
    return chosen not in ("off", "no", "never", "aus", "nein", "0", "false")


def sign_ins_allowed(config: dict) -> bool:
    chosen = str(config.get("SAVED_SIGN_INS") or "").strip().lower()
    return chosen not in ("off", "no", "never", "aus", "nein", "0", "false")


class Login:
    def __init__(self, site: str, user: str, password: str) -> None:
        self.site = site
        self.user = user
        self.password = password


def logins(config: dict) -> list[Login]:
    """The sign-ins a person saved in the skill's fields."""
    found = []
    for slot in range(1, LOGIN_SLOTS + 1):
        site = site_of(str(config.get(f"SIGN_IN_{slot}_SITE") or ""))
        password = str(config.get(f"SIGN_IN_{slot}_PASSWORD") or "")
        if site and password:
            found.append(Login(site, str(config.get(f"SIGN_IN_{slot}_USER") or "").strip(), password))
    return found


def login_for(config: dict, host: str) -> Optional[Login]:
    best: Optional[Login] = None
    for login in logins(config):
        if host_matches(host, login.site) and (best is None or len(login.site) > len(best.site)):
            best = login
    return best


def scrub(text: str, config: dict) -> str:
    """A text without any saved password in it."""
    for login in logins(config):
        if len(login.password) >= 4 and login.password in text:
            text = text.replace(login.password, "(hidden)")
    return text


_ORIGIN = re.compile(r"^https?://[^/]+$")


def is_origin(value: str) -> bool:
    return bool(_ORIGIN.match(value or ""))
