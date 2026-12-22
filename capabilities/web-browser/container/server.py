"""Selu web browser capability: the gRPC server.

A real browser (Firefox, driven by Playwright) that one person's
conversations share: each conversation has its own tabs.  The tools are in
tools.py; this file takes the calls, makes them take their turn, and hands
the answers back.

All Playwright work runs on one thread with its own event loop.  gRPC
workers hand their work to it and wait.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import os
import signal
import sys
import threading
from typing import Any, Optional

import grpc

import capability_pb2
import capability_pb2_grpc
import reader
import sessions
import tools
import web
from browser import Browser

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s", stream=sys.stdout)
log = logging.getLogger("web-browser")

# The server ends a call after 120 seconds.
CALL_SECONDS = 110
CHUNK_BYTES = 256 * 1024

# Used when the arguments arrive as a bare value instead of an object.
PRIMARY_PARAM = {
    "navigate": "url",
    "press_key": "key",
    "scroll": "direction",
    "wait": "selector",
    "execute_javascript": "script",
    "fill": "value",
    "search": "query",
    "find_on_page": "query",
    "find_elements": "query",
    "read_document": "url",
    "read": "url",
    "look": "url",
    "find": "query",
    "browser": "action",
}


class Loop:
    """The thread and event loop all browser work runs on."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self.thread = threading.Thread(target=self._main, daemon=True)
        self.thread.start()
        self._ready.wait()

    def _main(self) -> None:
        asyncio.set_event_loop(self.loop)
        self._ready.set()
        self.loop.run_forever()

    def run(self, coroutine: Any, timeout: float = CALL_SECONDS) -> Any:
        future = asyncio.run_coroutine_threadsafe(coroutine, self.loop)
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise TimeoutError(f"no answer within {timeout:.0f} seconds") from None

    def stop(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=5)


class WrongPerson(Exception):
    pass


class Servicer(capability_pb2_grpc.CapabilityServicer):
    def __init__(self) -> None:
        self.loop = Loop()
        self.browser = Browser()
        self.shelf = reader.Shelf()

    def Healthcheck(self, request, context):
        return capability_pb2.HealthResponse(ready=True, message="ok")

    # ── one call ─────────────────────────────────────────────────────────

    async def _browser_call(
        self,
        name: str,
        call: tools.Call,
        args: dict,
        access: Optional[sessions.StoreAccess],
        found: Optional[dict] = None,
    ) -> dict:
        """Calls that arrive together take their turn here, in the order
        they came."""
        async with self.browser.lock:
            if access is not None:
                if self.browser.owner is not None and self.browser.owner != access.owner:
                    raise WrongPerson()
                await self.browser.open_store(access, sessions.remembering(call.config))
            if name == "read_document":
                return await tools.prepare_document(call, args)
            if name == "search":
                return await web.search(call, args, found)
            handler = web.HANDLERS.get(name) or tools.BROWSER_TOOLS[name]
            return await handler(call, args)

    def _dispatch(
        self, name: str, args: dict, config: dict, thread_id: str, access: Optional[sessions.StoreAccess]
    ) -> dict:
        call = tools.Call(self.browser, thread_id, config, self.shelf)
        call.args = args
        found = None
        if name == "search":
            if not str(args.get("query") or "").strip():
                return tools.failed("Nothing to search for was given.", "Pass query.")
            # A search service is asked from here: it needs no browser.
            found = web.search_by_key(args, config)
        result = self.loop.run(self._browser_call(name, call, args, access, found))
        if name == "read_document":
            if "data" not in result:
                return result
            # The reading is a process of its own and does not hold the browser.
            return tools.finish_document(call, args, result)
        return web.finish(call, result)

    def Invoke(self, request, context):
        name = request.tool_name
        thread_id = request.thread_id or ""
        log.info("Invoke: %s (thread=%s)", name, thread_id[:12] or "default")
        if name not in tools.ALL_TOOLS:
            return capability_pb2.InvokeResponse(error=f"Unknown tool: {name}. Available: {', '.join(tools.ALL_TOOLS)}")
        try:
            config = json.loads(request.config_json) if request.config_json else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            config = {}
        if not isinstance(config, dict):
            config = {}
        try:
            args: Any = json.loads(request.args_json) if request.args_json else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            args = bytes(request.args_json).decode("utf-8", errors="replace")
        if not isinstance(args, dict):
            # The server's streaming parser can hand over a bare value.
            primary = PRIMARY_PARAM.get(name)
            # Broken JSON that began as an object is not a value to pass on.
            broken = isinstance(args, str) and args.lstrip().startswith(("{", "["))
            if not primary or broken:
                return capability_pb2.InvokeResponse(error="The tool arguments must be a JSON object.")
            args = {primary: args}
        access = sessions.store_access(request.context_json)
        try:
            result = self._dispatch(name, args, config, thread_id, access)
        except WrongPerson:
            log.error("A call came with another person's store key and was refused")
            return capability_pb2.InvokeResponse(error="This browser belongs to somebody else; the call was refused.")
        except TimeoutError:
            log.error("Tool %s took too long", name)
            result = tools.failed(
                f"{name} took longer than {CALL_SECONDS} seconds and was given up.",
                "The page may be very slow or stuck; get_page_snapshot shows where the browser is.",
            )
        except Exception as exc:
            log.exception("Tool %s failed unexpectedly", name)
            result = tools.failed(
                f"{name} failed inside the browser skill ({type(exc).__name__}).",
                "Try once more; if it fails again, tell the person.",
            )
        # Nothing a result says may be read as a failed call by the server,
        # and no saved password may ever be part of one.
        result.pop("error", None)
        text = sessions.scrub(json.dumps(result, ensure_ascii=False), config)
        log.info("Invoke: %s -> %s (%d chars)", name, result.get("status", "ok"), len(text))
        return capability_pb2.InvokeResponse(result_json=text.encode("utf-8"))

    def StreamInvoke(self, request, context):
        response = self.Invoke(request, context)
        yield capability_pb2.InvokeChunk(data=response.result_json, done=True, error=response.error)

    # ── files ────────────────────────────────────────────────────────────

    def UploadInputArtifact(self, request_iterator, context):
        for _ in request_iterator:
            pass
        return capability_pb2.UploadInputArtifactResponse(error="This skill does not take files.")

    def DownloadOutputArtifact(self, request, context):
        """A file read_document fetched, handed to the server."""
        entry = self.shelf.get(request.capability_artifact_id)
        if entry is None:
            yield capability_pb2.ArtifactChunk(error="This file is no longer available.", done=True)
            return
        data = entry["data"]
        for start in range(0, len(data), CHUNK_BYTES):
            if start == 0:
                yield capability_pb2.ArtifactChunk(
                    data=data[:CHUNK_BYTES], filename=entry["filename"], mime_type=entry["mime_type"]
                )
            else:
                yield capability_pb2.ArtifactChunk(data=data[start : start + CHUNK_BYTES])
        yield capability_pb2.ArtifactChunk(done=True)
        self.shelf.drop(request.capability_artifact_id)

    def shutdown(self) -> None:
        try:
            self.loop.run(self.browser.close(), timeout=10)
        except Exception:
            log.warning("The browser did not close in time.")
        self.loop.stop()


def serve() -> None:
    port = int(os.environ.get("PORT", "50051"))
    server = grpc.server(concurrent.futures.ThreadPoolExecutor(max_workers=8))
    servicer = Servicer()
    capability_pb2_grpc.add_CapabilityServicer_to_server(servicer, server)
    server.add_insecure_port(f"0.0.0.0:{port}")
    server.start()
    log.info("gRPC server listening on :%d", port)

    stop = threading.Event()

    def on_signal(signum, frame):
        log.info("Received signal %d, shutting down...", signum)
        stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    stop.wait()
    server.stop(grace=5)
    servicer.shutdown()
    log.info("Server stopped.")


if __name__ == "__main__":
    serve()
