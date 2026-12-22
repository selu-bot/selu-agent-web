"""Honest results: an action that failed or changed nothing says so."""

import json
import threading
import unittest

from tests import harness
from tests.harness import call, new_thread, refs

OFF = {"COOKIE_BANNERS": "off"}


def tearDownModule():
    harness.shutdown()


class Base(unittest.TestCase):
    def setUp(self):
        self.t = new_thread()
        self.url = harness.site().url

    def open(self, path: str, config: dict | None = None) -> dict:
        result = call("navigate", self.t, config=config, url=self.url + path)
        self.assertEqual(result["status"], "ok", result)
        return result


class FailedActions(Base):
    def test_a_click_under_a_layer_fails_and_names_the_layer(self):
        self.open("/consent", OFF)
        result = call("click", self.t, config=OFF, text="WEITER")
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("lies on top", result["problem"])
        self.assertRegex(result["problem"], r"cookie-consent|overlay")
        self.assertIn("cookie or consent layer", result["problem"])
        # The layer and its buttons come with the failure.
        self.assertIn("NUR TECHNISCH NOTWENDIGE", result["page"])
        self.assertTrue(refs(result["page"], "NUR TECHNISCH NOTWENDIGE"))
        # Nothing was clicked.
        self.assertIn("Noch keine Einwilligung", call("get_page_snapshot", self.t, config=OFF)["page"])

    def test_the_failure_passes_through_a_server_that_swallows_error_keys(self):
        self.open("/consent", OFF)
        result = call("click", self.t, config=OFF, text="WEITER")
        self.assertNotIn("error", result)
        self.assertNotEqual(result["status"], "ok")

    def test_a_click_that_changes_nothing_is_not_ok(self):
        self.open("/things")
        result = call("click", self.t, text="Tut nichts")
        self.assertEqual(result["status"], "no_change", result)
        self.assertIn("nothing on the page is different", result["problem"])

    def test_a_disabled_button_says_so(self):
        self.open("/things")
        result = call("click", self.t, text="Ausgeschaltet")
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("switched off", result["problem"])

    def test_text_with_several_matches_takes_none_and_lists_them(self):
        self.open("/news")
        result = call("click", self.t, text="ARTIKEL LESEN")
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("None was chosen", result["problem"])
        self.assertGreaterEqual(len(refs(result["matches"], "ARTIKEL LESEN")), 3)
        self.assertIn("neues-gewinner_22", result["matches"])
        self.assertNotIn("Artikel 22", call("get_page_snapshot", self.t)["page"])

    def test_text_that_is_nowhere(self):
        self.open("/things")
        result = call("click", self.t, text="Gibt es nicht")
        self.assertEqual(result["status"], "failed")
        self.assertIn("Nothing on the page is named", result["problem"])

    def test_a_selector_without_match(self):
        self.open("/things")
        result = call("click", self.t, selector="#nirgends")
        self.assertEqual(result["status"], "failed")
        self.assertIn("No element matches", result["problem"])

    def test_numbers_are_no_longer_taken(self):
        self.open("/things")
        result = call("click", self.t, element_index=3)
        self.assertEqual(result["status"], "failed")
        self.assertIn("reference", result["problem"])

    def test_an_error_page_is_not_ok(self):
        result = call("navigate", self.t, url=self.url + "/missing")
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("404", result["problem"])
        self.assertIn("Diese Seite gibt es nicht", result["page"])

    def test_a_site_that_is_not_there(self):
        result = call("navigate", self.t, url="http://127.0.0.1:9/")
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("could not be opened", result["problem"])

    def test_a_message_box_is_told(self):
        self.open("/things")
        result = call("click", self.t, text="Meldung")
        self.assertIn("Hallo von der Seite", json.dumps(result))


class StaleReferences(Base):
    def test_a_reference_whose_element_is_gone_is_stale(self):
        page = self.open("/things")["page"]
        gone = refs(page, "Bald weg")[0]
        self.assertEqual(call("click", self.t, text="Entfernen")["status"], "ok")
        result = call("click", self.t, ref=gone)
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("stale", result["problem"])
        self.assertIn("Dinge", call("get_page_snapshot", self.t)["page"])

    def test_a_reference_from_another_page_never_hits_this_one(self):
        first = self.open("/")["page"]
        old = refs(first, "Zweite Seite")[0]
        second = self.open("/page2")["page"]
        self.assertNotIn(f"[{old}]", second)
        result = call("click", self.t, ref=old)
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("stale", result["problem"])
        self.assertIn("/page2", call("get_page_snapshot", self.t)["page"].split("\n")[0])

    def test_a_reference_stays_the_same_from_call_to_call(self):
        first = self.open("/things")["page"]
        again = call("get_page_snapshot", self.t)["page"]
        for name in ("Tut nichts", "Bald weg", "Im Schatten"):
            self.assertEqual(refs(first, name), refs(again, name), name)
        found = call("find_elements", self.t, query="Tut nichts")["elements"]
        self.assertEqual(refs(found, "Tut nichts"), refs(first, "Tut nichts"))


class WorkingActions(Base):
    def test_a_link_without_address_is_clicked_by_its_reference(self):
        page = self.open("/news")["page"]
        ref = refs(page, "neues-gewinner_22")[0]
        result = call("click", self.t, ref=ref)
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("Artikel 22", result["page"])

    def test_a_checkbox(self):
        page = self.open("/things")["page"]
        ref = refs(page, "Newsletter")[0]
        result = call("click", self.t, ref=ref)
        self.assertEqual(result["status"], "ok", result)
        self.assertIn(" checked", result["page"])
        # What changed is told, not the whole page again.
        self.assertNotIn("=== Elements", result["page"])
        self.assertLess(len(json.dumps(result)), 900)

    def test_a_button_inside_a_shadow_root(self):
        page = self.open("/things")["page"]
        result = call("click", self.t, ref=refs(page, "Im Schatten")[0])
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("Schatten geklickt", result["page"])

    def test_fill_says_what_was_typed_and_fails_on_what_is_no_field(self):
        page = self.open("/things")["page"]
        result = call("fill", self.t, ref=refs(page, "Suche")[0], value="Kalender")
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("Kalender", result["happened"])
        self.assertIn('value="Kalender"', call("get_page_snapshot", self.t, what="elements")["page"])
        result = call("fill", self.t, ref=refs(page, "Tut nichts")[0], value="x")
        self.assertEqual(result["status"], "failed", result)

    def test_select_option(self):
        page = self.open("/things")["page"]
        ref = refs(page, "select")[0]
        result = call("select_option", self.t, ref=ref, label="Groß")
        self.assertEqual(result["status"], "ok", result)
        self.assertIn('value="Groß"', call("get_page_snapshot", self.t, what="elements")["page"])
        result = call("select_option", self.t, ref=ref, label="Riesig")
        self.assertEqual(result["status"], "failed", result)

    def test_press_key_sends_a_form(self):
        page = self.open("/login")["page"]
        call("fill", self.t, ref=refs(page, "Benutzername")[0], value="niemand")
        result = call("press_key", self.t, key="Enter", ref=refs(page, "Benutzername")[0])
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("falsch", result["page"])

    def test_hover_opens_a_menu(self):
        page = self.open("/hover")["page"]
        self.assertNotIn("Satzung", page.split("=== Text")[0])
        result = call("hover", self.t, text="Verein")
        self.assertEqual(result["status"], "ok", result)
        self.assertTrue(refs(result["page"], "Satzung"), result["page"])
        opened = call("click", self.t, ref=refs(result["page"], "Satzung")[0])
        self.assertIn("Zweite Seite", opened["page"])

    def test_hover_over_nothing_special(self):
        self.open("/things")
        result = call("hover", self.t, text="Tut nichts")
        self.assertEqual(result["status"], "no_change", result)

    def test_scroll_tells_where_it_is(self):
        self.open("/many")
        result = call("scroll", self.t, direction="down")
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("pixels", result["happened"])
        self.assertNotIn("=== Elements 1-", json.dumps(result))
        call("scroll", self.t, direction="top")
        self.assertEqual(call("scroll", self.t, direction="up")["status"], "no_change")

    def test_go_back(self):
        self.open("/")
        self.open("/page2")
        result = call("go_back", self.t)
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("Willkommen", result["page"])


class Tabs(Base):
    def test_a_link_that_opens_a_new_tab_is_followed(self):
        page = self.open("/newtab")["page"]
        self.assertIn("opens a new tab", page)
        result = call("click", self.t, text="Im neuen Tab")
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("new tab", result["happened"])
        self.assertIn("Zweite Seite", result["page"])
        self.assertIn("Tab 2 of 2", result["page"])
        tabs = call("list_tabs", self.t)["tabs"]
        self.assertEqual(len(tabs), 2)
        self.assertIn("(shown)", tabs[1])

    def test_switching_and_closing_tabs(self):
        first = self.open("/newtab")["page"]
        button = refs(first, "Fenster")[0]
        opened = call("click", self.t, ref=button)
        self.assertIn("new tab", opened["happened"])
        # A reference of the first tab is not taken for something in the second.
        wrong = call("click", self.t, ref=button)
        self.assertEqual(wrong["status"], "failed")
        self.assertIn("tab 1", wrong["problem"])
        back = call("switch_tab", self.t, tab=1)
        self.assertIn("Neue Tabs", back["page"])
        self.assertEqual(call("switch_tab", self.t, tab=7)["status"], "failed")
        closed = call("close_tab", self.t, tab=2)
        self.assertEqual(closed["status"], "ok", closed)
        self.assertEqual(len(call("list_tabs", self.t)["tabs"]), 1)
        self.assertEqual(call("close_tab", self.t)["status"], "failed")

    def test_conversations_have_their_own_tabs(self):
        other = new_thread()
        self.open("/page2")
        call("navigate", other, url=self.url + "/things")
        self.assertIn("Zweite Seite", call("get_page_snapshot", self.t)["page"])
        self.assertIn("Dinge", call("get_page_snapshot", other)["page"])
        self.assertEqual(len(call("list_tabs", self.t)["tabs"]), 1)


class OneAtATime(Base):
    def test_two_calls_of_one_round_take_their_turn(self):
        self.open("/")
        results = {}

        def go(name: str) -> None:
            results[name] = call("navigate", self.t, url=f"{self.url}/slow?ms=600&name={name}")

        threads = [threading.Thread(target=go, args=(name,)) for name in ("eins", "zwei")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        for name in ("eins", "zwei"):
            self.assertEqual(results[name]["status"], "ok", results[name])
            self.assertIn(f"Langsame Seite {name}", results[name]["page"])


class Arguments(Base):
    def test_a_bare_value_is_taken_for_the_main_argument(self):
        result = call("navigate", self.t, raw_args=json.dumps(self.url + "/page2").encode())
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("Zweite Seite", result["page"])

    def test_broken_arguments_are_refused(self):
        refused = call("read_document", self.t, raw_args=b'{"ref":"e17')
        self.assertIn("must be a JSON object", refused["grpc_error"])

    def test_an_unknown_tool(self):
        self.assertIn("Unknown tool", call("teleport", self.t)["grpc_error"])


if __name__ == "__main__":
    unittest.main()
