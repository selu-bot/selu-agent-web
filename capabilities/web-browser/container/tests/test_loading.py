"""A page that hangs while loading: its document has come, one of its
files never comes to an end, and its scripts never run.  Firefox keeps
such a load for as long as it runs, so the browser is started afresh and
the page opened again, as a person would do."""

import logging
import re
import tempfile
import unittest

import browser
from tests import harness
from tests.harness import call, new_thread, refs, store_context
from tests.site import PASSWORD, USER

KEY = b"l" * 32
SAVED = {"SIGN_IN_1_SITE": "127.0.0.1", "SIGN_IN_1_USER": USER, "SIGN_IN_1_PASSWORD": PASSWORD}


def tearDownModule():
    harness.shutdown()


class Hanging(unittest.TestCase):
    def setUp(self):
        self.site = harness.site()
        self.url = self.site.url
        # Its own browser: a fresh start takes every conversation's tabs.
        self.own = harness.fresh_servicer()
        self.t = new_thread()
        self.limits = (browser.STALL_MS, browser.LAST_TRY_MS)
        browser.STALL_MS, browser.LAST_TRY_MS = 2500, 2500

    def tearDown(self):
        browser.STALL_MS, browser.LAST_TRY_MS = self.limits
        self.site.hang(0)
        self.own.shutdown()

    def read(self, path: str, thread: str = "", **more) -> dict:
        return call("read", thread or self.t, on=self.own, url=self.url + path, **more)

    def test_a_page_that_loads_is_not_touched(self):
        with self.assertNoLogs("web-browser.browser", level=logging.WARNING):
            result = self.read("/hang")
        self.assertEqual(result["status"], "ok", result)
        self.assertNotIn("afresh", result.get("happened", ""))

    def test_a_page_that_hangs_is_opened_again_in_a_fresh_browser(self):
        self.site.hang(1)
        with self.assertLogs("web-browser.browser", level=logging.WARNING) as logs:
            result = self.read("/hang")
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("started afresh", result["happened"])
        self.assertIn("Zähe Seite", result["page"])
        self.assertEqual(sum("Starting the browser afresh" in line for line in logs.output), 1)
        # Its scripts run now: the button does what it is there for.
        button = re.search(r'\{(e\d+) button "Aufmachen"\}', result["page"]).group(1)
        opened = call("click", self.t, on=self.own, ref=button)
        self.assertEqual(opened["status"], "ok", opened)
        self.assertIn("jetzt offen", opened["page"])

    def test_a_page_that_keeps_hanging_is_told_as_that_and_its_text_is_still_given(self):
        self.site.hang(5)
        result = self.read("/hang")
        self.assertEqual((result["status"], result["obstacle"]), ("failed", "hung"), result)
        self.assertIn("links and buttons will do nothing", result["problem"])
        self.assertIn("again in a minute", result["try"])
        self.assertIn("Zähe Seite", result["page"])
        # Three tries and no more.
        self.assertEqual(self.site.server.hangs, 2)

    def test_the_older_tool_does_the_same(self):
        self.site.hang(1)
        result = call("navigate", self.t, on=self.own, url=self.url + "/hang")
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("started afresh", result["happened"])

    def test_another_conversation_goes_on_after_the_fresh_start(self):
        other = new_thread()
        first = self.read("/", thread=other)
        self.site.hang(1)
        self.assertEqual(self.read("/hang")["status"], "ok")
        # Its tab is gone with the old browser; it is told so and reads again.
        stale = call("click", other, on=self.own, ref=refs(first["page"], "Zweite Seite")[0])
        self.assertNotIn("grpc_error", stale)
        self.assertNotEqual(stale["status"], "ok", stale)
        again = self.read("/", thread=other)
        self.assertEqual(again["status"], "ok", again)
        self.assertIn("Willkommen", again["page"])

    def test_a_sign_in_is_still_there_after_the_fresh_start(self):
        context = store_context(tempfile.mkdtemp(prefix="store-"), KEY)
        call("read", self.t, on=self.own, context=context, config=SAVED, url=self.url + "/login")
        signed_in = call("sign_in", self.t, on=self.own, context=context, config=SAVED)
        self.assertEqual(signed_in["status"], "ok", signed_in)
        self.site.hang(1)
        hung = call("read", self.t, on=self.own, context=context, config=SAVED, url=self.url + "/hang")
        self.assertIn("started afresh", hung["happened"])
        member = call("read", self.t, on=self.own, context=context, config=SAVED, url=self.url + "/member")
        self.assertIn(f"Willkommen {USER}", member["page"])


class RememberedOnce(unittest.TestCase):
    def test_what_is_remembered_is_put_into_the_browser_once(self):
        url = harness.site().url
        own = harness.fresh_servicer()
        context = store_context(tempfile.mkdtemp(prefix="store-"), KEY)
        try:
            with self.assertLogs("web-browser.browser", level=logging.INFO) as logs:
                for path in ("/", "/page2", "/"):
                    call("read", new_thread(), on=own, context=context, url=url + path)
            self.assertEqual(sum("Remembered sessions:" in line for line in logs.output), 1, logs.output)
        finally:
            own.shutdown()
