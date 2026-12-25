"""What a picture or a file from a page says, as text.

The file is read by attachments.py (through pictures.py, which enlarges a
small picture first) in a process of its own: it gets the
file and nothing else (no cookie, no store key, no saved password), and it
is ended when it takes too long.  A file that brings it down costs one
answer.  Nothing in a file is run.
"""

import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from typing import Optional
from uuid import uuid4

import attachments

log = logging.getLogger("web-browser.reader")

DEFAULT_MAX_MB = 20
HIGHEST_MAX_MB = 35

# Files are read one or two at a time: each reading is a process of its own.
_READING = threading.BoundedSemaphore(2)

# Fetched files wait here for the server to collect them, which it does
# right after the call.
SHELF_MAX_BYTES = 72 * 1024 * 1024
SHELF_SECONDS = 10 * 60


def max_bytes(config: dict) -> int:
    try:
        megabytes = float(str(config.get("MAX_FILE_MB") or "").strip().replace(",", "."))
    except ValueError:
        megabytes = DEFAULT_MAX_MB
    if megabytes <= 0:
        megabytes = DEFAULT_MAX_MB
    return int(min(megabytes, HIGHEST_MAX_MB) * 1024 * 1024)


def read(data: bytes, filename: str, content_type: str, page: int, see: bool = False) -> dict:
    """The content of one file: `kind`, `text`, `note`, and `next_page` when
    there is more.  With `see`, a picture also comes back as it is handed
    to a model that can look at it (`picture`)."""
    request = (
        json.dumps(
            {"filename": filename, "content_type": content_type, "charset": None, "page": page, "see": see}
        ).encode("utf-8")
        + b"\n"
    )
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "OMP_THREAD_LIMIT": "1",
    }
    kind = attachments.kind_of(filename, content_type, data)
    with _READING:
        process = subprocess.Popen(
            [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "pictures.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=os.path.dirname(os.path.abspath(__file__)),
            start_new_session=True,
        )
        try:
            out, err = process.communicate(request + data, timeout=attachments.PROCESS_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            # The process and whatever it started (text recognition).
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                process.kill()
            process.communicate()
            log.warning("read_document: reading a %s took too long and was ended", kind)
            return attachments.result(
                kind, note="Reading this file took too long and was stopped; it could not be read."
            )
    if err.strip():
        log.warning("read_document: %s", err.decode("utf-8", "replace").strip()[-500:])
    try:
        if process.returncode != 0:
            raise ValueError(f"exit code {process.returncode}")
        answer = json.loads(out)
        if not isinstance(answer, dict) or not isinstance(answer.get("text"), str):
            raise ValueError("not a result")
    except ValueError as exc:
        log.warning("read_document: reading a %s failed (%s)", kind, exc)
        return attachments.result(kind, note=attachments.DAMAGED)
    return answer


def for_the_person(data: bytes) -> dict:
    """A picture from the web as it is handed to the person, made in a
    process of its own that gets the bytes and nothing else: `ok`,
    `media_type`, `data` (base64), `width`, `height`, or `ok` false and
    `problem`."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    here = os.path.dirname(os.path.abspath(__file__))
    with _READING:
        process = subprocess.Popen(
            [sys.executable, os.path.join(here, "pictures.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=here,
            start_new_session=True,
        )
        try:
            out, err = process.communicate(json.dumps({"hand_over": True}).encode("utf-8") + b"\n" + data, timeout=30)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                process.kill()
            process.communicate()
            return {"ok": False, "problem": "Preparing this picture took too long and was stopped."}
    if err.strip():
        log.warning("for_the_person: %s", err.decode("utf-8", "replace").strip()[-300:])
    try:
        if process.returncode != 0:
            raise ValueError(f"exit code {process.returncode}")
        answer = json.loads(out)
        if not isinstance(answer, dict) or "ok" not in answer:
            raise ValueError("not a result")
    except ValueError as exc:
        log.warning("for_the_person: preparing a picture failed (%s)", exc)
        return {"ok": False, "problem": "This picture is damaged and could not be opened."}
    return answer


class Shelf:
    """Files a tool fetched, until the server has collected them."""

    def __init__(self) -> None:
        self._files: dict[str, dict] = {}
        self._lock = threading.Lock()

    def put(self, data: bytes, filename: str, mime_type: str) -> str:
        artifact_id = "out-" + uuid4().hex
        now = time.monotonic()
        with self._lock:
            for known in [key for key, entry in self._files.items() if entry["until"] < now]:
                del self._files[known]
            while self._files and sum(len(e["data"]) for e in self._files.values()) + len(data) > SHELF_MAX_BYTES:
                del self._files[next(iter(self._files))]
            self._files[artifact_id] = {
                "data": data,
                "filename": filename,
                "mime_type": mime_type,
                "until": now + SHELF_SECONDS,
            }
        return artifact_id

    def get(self, artifact_id: str) -> Optional[dict]:
        with self._lock:
            return self._files.get(artifact_id)

    def drop(self, artifact_id: str) -> None:
        with self._lock:
            self._files.pop(artifact_id, None)
