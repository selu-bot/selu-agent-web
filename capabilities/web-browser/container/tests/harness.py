"""The capability as the Selu server calls it, inside the test process:
the real servicer, the real Firefox, stand-in pages."""

import base64
import json
import os
import tempfile
from typing import Any, Optional

import capability_pb2
import server
from tests.site import Site

_site: Optional[Site] = None
_servicer: Optional[server.Servicer] = None
_counter = 0


def site() -> Site:
    global _site
    if _site is None:
        _site = Site()
    return _site


def servicer() -> server.Servicer:
    """One browser for all tests that do not need their own."""
    global _servicer
    if _servicer is None:
        _servicer = fresh_servicer()
    return _servicer


def fresh_servicer() -> server.Servicer:
    """A container that has just started: a new browser with an empty
    profile."""
    os.environ["BROWSER_STATE_DIR"] = tempfile.mkdtemp(prefix="browser-state-")
    return server.Servicer()


def new_thread() -> str:
    global _counter
    _counter += 1
    return f"thread-{_counter}"


def store_context(directory: str, key: bytes) -> bytes:
    return json.dumps({"store": {"path": directory, "key": base64.b64encode(key).decode()}}).encode()


def call(
    tool: str,
    thread: str,
    config: Optional[dict] = None,
    context: bytes = b"",
    on: Optional[server.Servicer] = None,
    raw_args: Optional[bytes] = None,
    **args: Any,
) -> dict:
    """One tool call; the result as the server would get it."""
    request = capability_pb2.InvokeRequest(
        tool_name=tool,
        args_json=raw_args if raw_args is not None else json.dumps(args).encode(),
        config_json=json.dumps(config or {}).encode(),
        thread_id=thread,
        context_json=context,
    )
    response = (on or servicer()).Invoke(request, None)
    if response.error:
        return {"grpc_error": response.error}
    result = json.loads(response.result_json)
    assert "error" not in result, "a result with a top-level error key is swallowed by the server"
    return result


def refs(text: str, needle: str) -> list[str]:
    """The refs of the listed lines that contain `needle`."""
    found = []
    for line in text.split("\n"):
        if line.startswith("[") and needle in line:
            found.append(line[1 : line.index("]")])
    return found


def shutdown() -> None:
    global _servicer, _site
    if _servicer is not None:
        _servicer.shutdown()
        _servicer = None
    if _site is not None:
        _site.stop()
        _site = None
