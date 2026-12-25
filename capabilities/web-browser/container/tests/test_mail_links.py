"""Links as mails carry them: a counter that passes the visitor on, a page
that forwards after a moment, an address copied carelessly, a file handed
over as a download, and the ways such a link ends nowhere.  Each must end
in the page that was meant, or in a plain sentence that says why not."""

import os
import unittest

import browser
from tests import harness
from tests.harness import call, new_thread
from tests.site import PROXY_PASSWORD, PROXY_USER, Proxy


def tearDownModule():
    harness.shutdown()


class Base(unittest.TestCase):
    def setUp(self):
        self.t = new_thread()
        self.site = harness.site()
        self.url = self.site.url

    def read(self, address: str, **args) -> dict:
        return call("read", self.t, url=address, **args)

    def arrived(self, result: dict, where: str = "/m/angebot") -> None:
        """The page that was meant, and its address."""
        self.assertEqual(result["status"], "ok", result)
        self.assertNotIn("obstacle", result, result)
        self.assertIn(f"URL: {self.url}{where}\n", result["page"])
        self.assertIn("Sommerfest findet am 12. Juni 2027", result["page"])

    def told(self, result: dict, *reasons: str) -> None:
        """A failure that names its reason."""
        self.assertNotIn("grpc_error", result)
        self.assertEqual(result["status"], "failed", result)
        for reason in reasons:
            self.assertIn(reason, result["problem"], result)
        self.assertNotIn("inside the browser skill", result["problem"])
        self.assertTrue(result.get("try"), result)


class PassedOn(Base):
    def test_a_counter_that_passes_the_visitor_on(self):
        result = self.read(self.url + "/m/klick?id=r7&utm_source=rundbrief&utm_medium=mail")
        self.arrived(result)
        self.assertEqual(
            [path.split("?")[0] for path in self.site.seen if path.startswith("/m/")][-4:],
            ["/m/klick", "/m/klick/2", "/m/klick/3", "/m/angebot"],
        )

    def test_a_page_that_forwards_after_a_moment(self):
        for address in ("/m/weiter-meta", "/m/weiter-meta?s=3"):
            with self.subTest(address):
                result = self.read(self.url + address)
                self.arrived(result)
                self.assertNotIn("Sie werden weitergeleitet", result["page"])

    def test_a_page_that_forwards_by_script(self):
        for address in ("/m/weiter-skript", "/m/weiter-skript?ms=2500"):
            with self.subTest(address):
                result = self.read(self.url + address)
                self.arrived(result)
                self.assertNotIn("Sie werden weitergeleitet", result["page"])

    def test_a_page_with_scripts_that_stays_is_read_as_it_is(self):
        for address in ("/things", "/news"):
            with self.subTest(address):
                result = self.read(self.url + address)
                self.assertEqual(result["status"], "ok", result)
                self.assertNotIn("passed the visitor on", result.get("happened", ""))


class CopiedCarelessly(Base):
    ORDER = "/m/bestellung?nr=4711&kunde=88"

    def order(self, result: dict) -> None:
        self.assertEqual(result["status"], "ok", result)
        self.assertNotIn("obstacle", result, result)
        self.assertIn(f"URL: {self.url}{self.ORDER}\n", result["page"])
        self.assertIn("Kundin 88: zwei Karten", result["page"])

    def test_as_it_stands_in_the_source_of_a_mail(self):
        self.order(self.read(self.url + "/m/bestellung?nr=4711&amp;kunde=88"))

    def test_with_what_a_mail_puts_around_it(self):
        for around in ("  {}\n", "<{}>", " <{}> ", '"{}"', "{}>"):
            with self.subTest(around):
                self.order(self.read(around.format(self.url + self.ORDER)))

    def test_with_the_end_of_the_sentence_it_stood_in(self):
        for end in (".", ")", ").", ","):
            with self.subTest(end):
                result = self.read(self.url + "/m/angebot" + end)
                self.arrived(result)
                self.assertIn("was not part of the address", result["happened"])

    def test_an_end_that_belongs_to_the_address_stays(self):
        # The stand-in site has this page with and without the full stop.
        result = self.read(self.url + "/item/7.")
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("Angebot 7.", result["page"])
        self.assertNotIn("happened", result)

    def test_a_page_that_is_not_there_either_way(self):
        result = self.read(self.url + "/m/nirgends.")
        self.told(result, "no page at this address")
        self.assertEqual(result["obstacle"], "not_found")


class AFile(Base):
    def invoice(self, result: dict) -> None:
        self.assertEqual((result["status"], result.get("kind")), ("ok", "pdf"), result)
        self.assertIn("Rechnung 4711", result["text"])
        self.assertIn("Betrag: 24,00 Euro", result["text"])

    def test_a_link_that_hands_over_a_file(self):
        self.invoice(self.read(self.url + "/m/rechnung?nr=4711"))

    def test_a_counter_that_passes_on_to_a_file(self):
        self.invoice(self.read(self.url + "/m/klick-datei?id=r7"))


class NoWayThrough(Base):
    def test_a_link_that_ends_at_a_sign_in(self):
        result = self.read(self.url + "/m/konto")
        # A sign-in page can be acted on (sign_in), so it is not a failure;
        # it is named as what is in the way, and its form is there.
        self.assertEqual(result.get("obstacle"), "sign_in", result)
        self.assertIn("sign-in form instead of what was asked for", result["problem"])
        self.assertIn("sign_in uses it", result["try"])
        self.assertIn("/login?next=/m/konto", result["page"])
        self.assertIn("Passwort", result["page"])

    def test_a_host_that_does_not_exist(self):
        for address in ("http://post.musterverein.invalid/angebot?id=7", "https://post.musterverein.invalid/"):
            with self.subTest(address):
                result = self.read(address)
                self.told(result, "post.musterverein.invalid", "there is no site with this name")
                self.assertNotIn("page", result)

    def test_a_site_that_sends_the_browser_in_circles(self):
        result = self.read(self.url + "/m/kreis")
        self.told(result, "/m/kreis", "in circles")

    def test_a_site_that_hangs_up(self):
        result = self.read(self.url + "/m/stumm")
        self.told(result, "/m/stumm", "closed the connection without an answer")

    def test_a_visit_that_is_refused(self):
        for status in (403, 407):
            with self.subTest(status):
                result = self.read(f"{self.url}/m/abgewiesen/{status}")
                self.told(result, "refused the visit", f"HTTP {status}")
                self.assertEqual(result["obstacle"], "blocked")

    def test_a_mail_address_or_a_telephone_number(self):
        result = self.read("mailto:vorstand@musterverein.example?subject=Sommerfest")
        self.told(result, "mail address", "not a web page")
        result = self.read("tel:+49-30-0000000")
        self.told(result, "telephone number", "not a web page")


class NoAnswer(unittest.TestCase):
    def setUp(self):
        self.url = harness.site().url
        self.t = new_thread()
        self.limit = browser.NAVIGATION_MS
        browser.NAVIGATION_MS = 2500

    def tearDown(self):
        browser.NAVIGATION_MS = self.limit

    def test_a_site_that_never_answers(self):
        before = call("read", self.t, url=self.url + "/page2")
        self.assertEqual(before["status"], "ok", before)
        result = call("read", self.t, url=self.url + "/slow?ms=9000&name=nie")
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("did not answer", result["problem"])
        self.assertIn("/slow?ms=9000", result["problem"])
        self.assertTrue(result.get("try"), result)
        # The page from before is not handed out as if it were the answer.
        self.assertNotIn("Zweite Seite", result.get("page", ""))
        # The next address is opened as ever.
        after = call("read", self.t, url=self.url + "/m/angebot")
        self.assertEqual(after["status"], "ok", after)
        self.assertIn("Sommerfest 2027", after["page"])


class RefusedByTheProxy(unittest.TestCase):
    """On a real Selu the proxy decides which sites a skill may reach."""

    def test_a_site_the_proxy_does_not_let_through(self):
        proxy = Proxy(harness.site().port)
        proxy.refuse("gesperrt.test")
        os.environ["HTTP_PROXY"] = f"http://{PROXY_USER}:{PROXY_PASSWORD}@127.0.0.1:{proxy.port}"
        own = harness.fresh_servicer()
        try:
            t = new_thread()
            for address in ("https://gesperrt.test/angebot", "http://gesperrt.test/angebot"):
                with self.subTest(address):
                    result = call("read", t, on=own, url=address)
                    self.assertEqual(result["status"], "failed", result)
                    self.assertNotIn("inside the browser skill", result["problem"])
                    self.assertRegex(result["problem"], r"does not let the browser reach|refused the visit")
            # Another site still comes through.
            allowed = call("read", t, on=own, url="http://club.test/m/angebot")
            self.assertEqual(allowed["status"], "ok", allowed)
        finally:
            del os.environ["HTTP_PROXY"]
            own.shutdown()
            proxy.stop()


if __name__ == "__main__":
    unittest.main()
