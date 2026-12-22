"""Cookie and consent layers: seen, said, and closed by the refusing
button where there is one."""

import unittest

import consent
from tests import harness
from tests.harness import call, new_thread, refs


def tearDownModule():
    harness.shutdown()


class Consent(unittest.TestCase):
    def setUp(self):
        self.t = new_thread()
        self.url = harness.site().url

    def test_the_necessary_only_button_is_taken(self):
        result = call("navigate", self.t, url=self.url + "/consent")
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("closed with its refusing or necessary-only button", result["happened"])
        self.assertIn("NUR TECHNISCH NOTWENDIGE", result["happened"])
        self.assertIn("Einwilligung: notwendig", result["page"])
        self.assertNotIn("consent layer", result["page"])
        # What was under the layer can be clicked now.
        self.assertEqual(call("click", self.t, text="WEITER")["status"], "ok")

    def test_a_layer_that_only_offers_to_accept(self):
        result = call("navigate", self.t, url=self.url + "/consent-accept")
        self.assertIn("as it offered no way to refuse", result["happened"])
        self.assertIn("Einwilligung: alle", result["page"])

    def test_refuse_only_leaves_such_a_layer_and_keeps_saying_so(self):
        config = {"COOKIE_BANNERS": "refuse"}
        result = call("navigate", self.t, config=config, url=self.url + "/consent-accept")
        self.assertNotIn("closed", result.get("happened", ""))
        self.assertIn("! A cookie or consent layer", result["page"])
        self.assertIn("covers the page", result["page"])
        self.assertTrue(refs(result["page"], "Akzeptieren"))
        self.assertIn("Noch keine Einwilligung", result["page"])
        # Said with every result while it is up.
        self.assertIn("! A cookie or consent layer", call("get_page_snapshot", self.t, config=config)["page"])
        self.assertIn("consent layer", call("find_elements", self.t, config=config, query="Mehr")["notice"])

    def test_switched_off(self):
        config = {"COOKIE_BANNERS": "off"}
        result = call("navigate", self.t, config=config, url=self.url + "/consent")
        self.assertNotIn("happened", result)
        self.assertIn("=== Open cookie or consent layer", result["page"])
        self.assertIn("Noch keine Einwilligung", result["page"])
        # The Selu can still close it itself.
        closed = call("click", self.t, config=config, ref=refs(result["page"], "NUR TECHNISCH NOTWENDIGE")[0])
        self.assertEqual(closed["status"], "ok", closed)
        self.assertIn("The cookie or consent layer is closed", closed["page"])

    def test_a_known_consent_tool_is_closed_by_rule(self):
        # Its buttons say nothing a word list would know.
        result = call("navigate", self.t, url=self.url + "/consent-rule")
        self.assertIn("closed with its refusing", result["happened"])
        self.assertIn("Einwilligung: keine", result["page"])

    def test_a_consent_layer_in_a_frame(self):
        result = call("navigate", self.t, url=self.url + "/consent-frame")
        self.assertIn("closed with its refusing", result["happened"])
        self.assertIn("Einwilligung: abgelehnt", result["page"])

    def test_a_page_without_a_layer_is_left_alone(self):
        result = call("navigate", self.t, url=self.url + "/page2")
        self.assertNotIn("happened", result)


class Setting(unittest.TestCase):
    def test_how_the_setting_is_read(self):
        self.assertEqual(consent.mode_of({}), consent.REFUSE_ELSE_ACCEPT)
        self.assertEqual(consent.mode_of({"COOKIE_BANNERS": " Off "}), consent.OFF)
        self.assertEqual(consent.mode_of({"COOKIE_BANNERS": "aus"}), consent.OFF)
        self.assertEqual(consent.mode_of({"COOKIE_BANNERS": "refuse"}), consent.REFUSE_ONLY)
        self.assertEqual(consent.mode_of({"COOKIE_BANNERS": "anything"}), consent.REFUSE_ELSE_ACCEPT)

    def test_the_words(self):
        import re

        def first(patterns, text):
            return any(re.search(p, text, re.IGNORECASE) for p in patterns)

        for text in (
            "nur technisch notwendige",
            "nur notwendige cookies",
            "alle ablehnen",
            "ablehnen",
            "reject all",
            "decline",
            "necessary only",
            "only necessary cookies",
            "notwendige cookies akzeptieren",
            "weiter ohne einwilligung",
        ):
            self.assertTrue(first(consent.REFUSE_TEXTS, text), text)
        for text in ("alle akzeptieren", "akzeptieren", "accept all", "einstellungen", "mehr erfahren", "ok"):
            self.assertFalse(first(consent.REFUSE_TEXTS, text), text)
        for text in ("alle akzeptieren", "akzeptieren", "accept all", "zustimmen", "ok"):
            self.assertTrue(first(consent.ACCEPT_TEXTS, text), text)
        for text in ("einstellungen", "mehr erfahren", "impressum"):
            self.assertFalse(first(consent.ACCEPT_TEXTS, text), text)


if __name__ == "__main__":
    unittest.main()
