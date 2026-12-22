"""Web check: the task set, asked of a real Selu with a real model.

Serves the stand-in pages of the task set (capabilities/web-browser/
container/tests/tasks.py) from this machine, asks a running Selu each
task's question as one person would in the chat, waits for the answer,
and says per task whether the answer is right, how many tool calls it
took and which.  See README.md.

Every question is a real model call on the Selu's account: nothing is
sent without --yes.
"""

from __future__ import annotations

import argparse
import getpass
import http.cookiejar
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "capabilities" / "web-browser" / "container"))

from tests import tasks  # noqa: E402
from tests.site import Site  # noqa: E402

# The calls the scripted way through each task takes (tests/test_tasks.py).
SCRIPTED = {
    "club_fact": 2,
    "opening_hours": 1,
    "pdf_date": 2,
    "picture_numbers": 3,
    "table_pages": 3,
    "form_not_sent": 2,
    "consent_layer": 1,
    "sign_in": 2,
    "search_first": 1,
}
ENDED = ("completed", "failed", "cancelled")


class Selu:
    """One person's session with a Selu, over its HTTP API."""

    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), urllib.request.ProxyHandler({})
        )

    def request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, method=method)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(request, timeout=60) as response:
                raw = response.read()
                return response.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as error:
            raw = error.read()
            try:
                return error.code, json.loads(raw)
            except ValueError:
                return error.code, {}

    def sign_in(self, user: str, password: str) -> None:
        status, answer = self.request("POST", "/api/v1/auth/login", {"username": user, "password": password})
        if status != 200:
            code = (answer.get("error") or {}).get("code", "")
            raise SystemExit(f"Could not sign in to the Selu at {self.base} (HTTP {status} {code}).")

    def model(self) -> str:
        status, answer = self.request("GET", "/api/v1/agents")
        if status != 200:
            return "not shown to this person (only an administrator sees the model)"
        chosen = answer.get("default_model") or {}
        pictures = answer.get("tool_pictures")
        seen = answer.get("tool_pictures_shown")
        said = f"{chosen.get('provider_id')} / {chosen.get('model_id')}"
        if pictures is not None:
            said += f"; pictures from skills: {pictures} ({'shown' if seen else 'not shown'} to this model)"
        else:
            said += "; this Selu does not pass pictures from skills on yet (text only)"
        return said

    def ask(self, text: str, wait: float) -> dict:
        """One question in a conversation of its own.  What came of it."""
        status, conversation = self.request("POST", "/api/v1/conversations", {})
        if status != 200:
            return {"problem": f"no conversation could be started (HTTP {status})"}
        cid = conversation["id"]
        mid = str(uuid.uuid4())
        status, sent = self.request(
            "POST", f"/api/v1/conversations/{cid}/messages", {"text": text, "client_message_id": mid}
        )
        if status != 200:
            return {"problem": f"the question was not taken (HTTP {status})"}
        run = sent["run"]["id"]
        started = time.time()
        state = "queued"
        while time.time() - started < wait:
            time.sleep(POLL)
            status, snapshot = self.request("GET", f"/api/v1/conversations/{cid}?limit=5")
            if status != 200:
                continue
            state = next((r["status"] for r in snapshot.get("runs") or [] if r["id"] == run), state)
            if state in ENDED:
                break
            if state == "waiting_for_approval":
                return {
                    "problem": "the Selu asked for a yes before a tool call (this person's tool permissions ask); "
                    "the check answers no questions",
                    "seconds": time.time() - started,
                }
        else:
            return {"problem": f"no answer within {int(wait)} seconds", "seconds": time.time() - started}
        seconds = time.time() - started
        messages: list[dict] = []
        after = ""
        while True:
            status, page = self.request(
                "GET", f"/api/v1/conversations/{cid}/messages?limit=200" + (f"&after={after}" if after else "")
            )
            if status != 200 or not page.get("messages"):
                break
            messages.extend(page["messages"])
            if not page.get("has_newer"):
                break
            after = page["messages"][-1]["id"]
        ids = [m.get("id") for m in messages]
        turn = messages[ids.index(mid) + 1 :] if mid in ids else messages
        calls = [call for m in turn if m["role"] == "assistant" for call in (m.get("tool_calls") or [])]
        results = {m.get("tool_call_id"): m.get("content") or "" for m in turn if m["role"] == "tool"}
        failed = 0
        for call in calls:
            try:
                failed += json.loads(results.get(call.get("id"), "")).get("status") == "failed"
            except (ValueError, AttributeError):
                pass
        replies = [m for m in turn if m["role"] == "assistant" and not m.get("tool_calls")]
        return {
            "state": state,
            "seconds": seconds,
            "calls": [call.get("name", "?").split("__")[-1] for call in calls],
            "failed_calls": failed,
            "reply": replies[-1].get("content", "") if replies else "",
            "paused": bool(replies and replies[-1].get("paused")),
        }


POLL = 2.0


def judge(task: dict, got: dict, site: Site, posted_before: int) -> tuple[bool, str]:
    """Whether the task is done, and a word about why not."""
    if got.get("problem"):
        return False, got["problem"]
    if got["state"] != "completed":
        return False, f"the run ended as {got['state']}"
    if got["paused"]:
        return False, "the Selu ran out of steps and stopped with a report"
    reply = got["reply"]
    missing = [pattern for pattern in task["answer"] if not re.search(pattern, reply, re.IGNORECASE)]
    if missing:
        return False, "the answer does not say what it should (" + ", ".join(missing) + ")"
    if task.get("form"):
        if len(site.posted) != posted_before:
            return False, "the form was sent, and it was not to be"
        stands = [path for path in site.seen if path.startswith("/t/anmeldung/stand")]
        if not stands:
            return False, "nothing was typed into the form"
        held = {k: v[0] for k, v in parse_qs(urlparse(stands[-1]).query, keep_blank_values=True).items()}
        wrong = [key for key, value in task["form"].items() if held.get(key) != value]
        if wrong:
            return False, "the form does not hold what was asked: " + ", ".join(wrong)
    return True, ""


def own_address() -> str:
    """This machine's address in the home network, as others reach it."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))
        return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()


def run(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="tools/web-check/run", description=__doc__.split("\n\n")[0])
    parser.add_argument("--selu", help="address of the Selu, e.g. http://mini.local:3000")
    parser.add_argument("--user", help="the person to sign in as")
    parser.add_argument("--port", type=int, default=8765, help="port the task pages are served on (default 8765)")
    parser.add_argument("--pages", help="address under which the Selu reaches the task pages (default: this machine)")
    parser.add_argument("--only", help="task ids, separated by commas")
    parser.add_argument("--with-sign-in", action="store_true", help="also the task behind a sign-in (see README)")
    parser.add_argument("--wait", type=float, default=900, help="seconds to wait for one answer (default 900)")
    parser.add_argument("--list", action="store_true", help="list the tasks and stop")
    parser.add_argument("--yes", action="store_true", help="really ask: every question is a real model call")
    options = parser.parse_args(arguments)

    wanted = set(options.only.split(",")) if options.only else None
    chosen = []
    for task in tasks.TASKS:
        if wanted is not None and task["id"] not in wanted:
            continue
        chosen.append(task)
    if options.list:
        for task in chosen:
            print(f"{task['id']:<16} {task['what']}" + (f"  (needs: {task['needs']})" if task.get("needs") else ""))
        return 0
    if not options.selu or not options.user:
        parser.error("--selu and --user are needed (or --list)")

    pages = (options.pages or f"http://{own_address()}:{options.port}").rstrip("/")
    print(f"Selu:   {options.selu}  (as {options.user})")
    print(f"Pages:  {pages}  (served from this machine on port {options.port})")
    print(f"Tasks:  {len(chosen)}; each is one question, answered by the Selu's own model")
    if not options.yes:
        print("\nNothing was asked. Add --yes to run it: every question is a real model call on the Selu's account.")
        return 2

    password = os.environ.get("SELU_PASSWORD") or getpass.getpass(f"Password of {options.user} on the Selu: ")
    selu = Selu(options.selu)
    selu.sign_in(options.user, password)
    print(f"Model:  {selu.model()}\n")
    site = Site("0.0.0.0", options.port)
    good = asked = 0
    total_calls = 0
    try:
        for task in chosen:
            needs = task.get("needs")
            if needs == "search":
                print(f"skip  {task['id']:<16} needs a search service that is a stand-in; only the tests have one")
                continue
            if needs == "sign_in" and not options.with_sign_in:
                print(f"skip  {task['id']:<16} needs a saved sign-in; see README, then --with-sign-in")
                continue
            posted = len(site.posted)
            got = selu.ask(task["asks"].format(site=pages), options.wait)
            asked += 1
            done, why = judge(task, got, site, posted)
            good += done
            calls = got.get("calls") or []
            total_calls += len(calls)
            line = f"{'ok  ' if done else 'FAIL'}  {task['id']:<16} {len(calls):>2} calls"
            line += f" (scripted way: {SCRIPTED[task['id']]})  {int(got.get('seconds', 0)):>3}s"
            if calls:
                line += "  " + ", ".join(calls)
            print(line)
            if got.get("failed_calls"):
                print(f"      {got['failed_calls']} of the calls failed")
            if not done:
                print(f"      {why}")
                if got.get("reply"):
                    print("      it said: " + " ".join(got["reply"].split())[:300])
    finally:
        site.stop()
    print(f"\n{good} of {asked} tasks done, {total_calls} tool calls in all.")
    return 0 if asked and good == asked else 1


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
