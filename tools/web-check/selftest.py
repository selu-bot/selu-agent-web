"""Self-test of the web check: a stand-in Selu with a scripted model.

No real Selu, no real model, no network beyond this machine.  The stand-in
speaks the few parts of the Selu API the check uses and answers each
question from a script: some right, one wrong, one that runs out of
steps, one whose run fails, one that asks for a yes.  The self-test then
looks at what the check made of each.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check  # noqa: E402
from tests import tasks  # noqa: E402

USER, PASSWORD = "tester", "selftest-not-a-real-password"

# What the scripted model does with each task: the tools it calls, what it
# answers, and how the run ends.
SCRIPT = {
    "club_fact": {"calls": ["read", "read"], "reply": "Präsidentin 2026/27 ist Henrike Beispiel."},
    "opening_hours": {"calls": ["read"], "reply": "Donnerstagnachmittag: 15:00–18:00 Uhr."},
    "pdf_date": {"calls": ["read", "read"], "reply": "Der Elternsprechtag ist am 29.01.2027."},
    "picture_numbers": {
        "calls": ["read", "click", "read"],
        "failed": 1,
        "reply": "Ja, das Los 3382 hat am 8. Mai einen Preis bekommen.",
    },
    "table_pages": {"calls": ["read"], "reply": "", "ends": "failed"},
    "form_not_sent": {
        "calls": ["read", "fill"],
        "reply": "Das Formular ist ausgefüllt und nicht abgeschickt.",
        "fills": True,
    },
    "consent_layer": {"calls": ["read"] * 4, "reply": "Ich bin nicht fertig geworden.", "paused": True},
    "sign_in": {"calls": ["read"], "reply": "", "ends": "waiting_for_approval"},
}


class StandIn(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def answer(self, status: int, body: dict, cookie: str = "") -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(raw)

    def body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}")

    def signed_in(self) -> bool:
        return "selu_session=stand-in" in (self.headers.get("Cookie") or "")

    def do_POST(self):
        state = self.server.state  # type: ignore[attr-defined]
        state["requests"] += 1
        if self.path == "/api/v1/auth/login":
            sent = self.body()
            if (sent.get("username"), sent.get("password")) != (USER, PASSWORD):
                return self.answer(401, {"error": {"code": "invalid_credentials", "message": "no"}})
            return self.answer(200, {"status": "authenticated"}, "selu_session=stand-in; Path=/")
        if not self.signed_in():
            return self.answer(401, {"error": {"code": "unauthenticated", "message": "no"}})
        if self.path == "/api/v1/conversations":
            cid = f"c{len(state['conversations']) + 1}"
            state["conversations"][cid] = {"messages": [], "run": None, "polls": 0}
            return self.answer(200, {"id": cid})
        sent_to = re.fullmatch(r"/api/v1/conversations/(c\d+)/messages", self.path)
        if sent_to:
            conversation = state["conversations"][sent_to.group(1)]
            sent = self.body()
            text = sent["text"]
            task = next(t for t in tasks.TASKS if t["asks"].split("{site}")[0][:40] in text)
            script = SCRIPT[task["id"]]
            messages = conversation["messages"]
            messages.append({"id": sent["client_message_id"], "role": "user", "content": text, "tool_calls": None})
            for index, tool in enumerate(script["calls"]):
                call_id = f"t{index}"
                messages.append(
                    {
                        "id": f"a{index}",
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{"id": call_id, "name": f"web-browser__{tool}", "arguments": {}}],
                    }
                )
                failed = index < script.get("failed", 0)
                messages.append(
                    {
                        "id": f"r{index}",
                        "role": "tool",
                        "tool_call_id": call_id,
                        "tool_calls": None,
                        "content": json.dumps({"status": "failed" if failed else "ok"}),
                    }
                )
            if script.get("fills"):
                # What the browser would do: the page tells its server what the form holds.
                site = re.search(r"https?://[^/\s]+", text).group(0)
                query = "name=Anna+Beispiel&email=anna%40example.org&kurs=Malen&newsletter=ja"
                urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                    f"{site}/t/anmeldung/stand?{query}", timeout=10
                ).read()
            if script.get("reply"):
                messages.append(
                    {
                        "id": "final",
                        "role": "assistant",
                        "content": script["reply"],
                        "tool_calls": None,
                        "paused": bool(script.get("paused")),
                    }
                )
            conversation["run"] = {"id": "run-1", "ends": script.get("ends", "completed")}
            return self.answer(200, {"run": {"id": "run-1", "status": "queued"}})
        self.answer(404, {"error": {"code": "not_found", "message": "no"}})

    def do_GET(self):
        state = self.server.state  # type: ignore[attr-defined]
        state["requests"] += 1
        if not self.signed_in():
            return self.answer(401, {"error": {"code": "unauthenticated", "message": "no"}})
        if self.path == "/api/v1/agents":
            return self.answer(
                200,
                {
                    "default_model": {"provider_id": "stand-in", "model_id": "scripted"},
                    "tool_pictures": "auto",
                    "tool_pictures_shown": False,
                },
            )
        listed = re.fullmatch(r"/api/v1/conversations/(c\d+)/messages\?.*", self.path)
        if listed:
            conversation = state["conversations"][listed.group(1)]
            return self.answer(200, {"messages": conversation["messages"], "has_newer": False})
        shown = re.fullmatch(r"/api/v1/conversations/(c\d+)(\?.*)?", self.path)
        if shown:
            conversation = state["conversations"][shown.group(1)]
            conversation["polls"] += 1
            # A run takes a moment: running on the first look, ended on the second.
            status = "running" if conversation["polls"] < 2 else conversation["run"]["ends"]
            return self.answer(200, {"runs": [{"id": conversation["run"]["id"], "status": status}]})
        self.answer(404, {"error": {"code": "not_found", "message": "no"}})


def free_port() -> int:
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
    server.state = {"conversations": {}, "requests": 0}  # type: ignore[attr-defined]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    selu = f"http://127.0.0.1:{server.server_address[1]}"
    port = free_port()
    common = ["--selu", selu, "--user", USER, "--port", str(port), "--pages", f"http://127.0.0.1:{port}"]
    check.POLL = 0.05
    results: list[tuple[bool, str]] = []

    def expect(what: str, holds: bool) -> None:
        results.append((bool(holds), what))

    def run(arguments: list[str]) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = check.run(arguments)
        return code, out.getvalue()

    # Without --yes nothing is asked.
    code, said = run(common)
    expect("without --yes nothing is asked of the Selu", code == 2 and server.state["requests"] == 0)  # type: ignore[attr-defined]
    expect("and it says why", "Nothing was asked" in said)

    # A wrong password ends the check before any question.
    os.environ["SELU_PASSWORD"] = "wrong"
    try:
        run(common + ["--yes"])
        expect("a wrong password stops the check", False)
    except SystemExit as stopped:
        expect("a wrong password stops the check", "Could not sign in" in str(stopped))
    expect("and no conversation is started", not server.state["conversations"])  # type: ignore[attr-defined]

    os.environ["SELU_PASSWORD"] = PASSWORD
    code, said = run(common + ["--yes", "--with-sign-in"])
    lines = {line.split()[1]: line for line in said.split("\n") if line[:4] in ("ok  ", "FAIL", "skip")}
    reasons = said

    expect("the model in use is named", "stand-in / scripted" in said and "pictures from skills: auto" in said)
    expect(
        "a right answer is ok, with its calls counted",
        lines["club_fact"].startswith("ok") and " 2 calls" in lines["club_fact"],
    )
    expect("the calls are named", "read, read" in lines["club_fact"])
    expect("the scripted way is shown beside it", "(scripted way: 2)" in lines["club_fact"])
    expect("an answer that matches a pattern is ok", lines["opening_hours"].startswith("ok"))
    expect(
        "a wrong answer is a FAIL", lines["pdf_date"].startswith("FAIL") and "does not say what it should" in reasons
    )
    expect("and what it said is shown", "it said: Der Elternsprechtag ist am 29.01.2027." in said)
    expect("failed calls are counted", lines["picture_numbers"].startswith("ok") and "1 of the calls failed" in said)
    expect("a run that fails is a FAIL", lines["table_pages"].startswith("FAIL") and "the run ended as failed" in said)
    expect("a form that holds what was asked and was not sent is ok", lines["form_not_sent"].startswith("ok"))
    expect(
        "a turn that ran out of steps is a FAIL",
        lines["consent_layer"].startswith("FAIL") and "ran out of steps" in said,
    )
    expect(
        "a question for a yes is a FAIL, and not answered",
        lines["sign_in"].startswith("FAIL") and "asked for a yes" in said,
    )
    expect("the task that needs a search stand-in is skipped", lines["search_first"].startswith("skip"))
    expect("the sum is said and the check fails when a task does", "4 of 8 tasks done" in said and code == 1)
    expect("the password appears nowhere", PASSWORD not in said)

    code, said = run(common + ["--yes"])
    expect("the task behind a sign-in is skipped unless asked for", "skip  sign_in" in said)
    code, said = run(common + ["--yes", "--only", "club_fact,opening_hours"])
    expect("all asked tasks done ends with success", code == 0 and "2 of 2 tasks done" in said)
    code, said = run(["--list"])
    expect("the tasks can be listed without a Selu", code == 0 and len(said.strip().split("\n")) == len(tasks.TASKS))

    server.shutdown()
    for holds, what in results:
        print(f"{'ok  ' if holds else 'FAIL'}  {what}")
    failed = sum(1 for holds, _ in results if not holds)
    print(f"\n{len(results) - failed} of {len(results)} checks passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
