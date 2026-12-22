"""What a page is told as: everything clickable, the layer first, long
pages in parts, frames, pages built by script, and the script tool."""

import json
import unittest

from tests import harness
from tests.harness import call, new_thread, refs


def tearDownModule():
    harness.shutdown()


class Base(unittest.TestCase):
    def setUp(self):
        self.t = new_thread()
        self.url = harness.site().url

    def open(self, path: str) -> str:
        result = call("navigate", self.t, url=self.url + path)
        self.assertEqual(result["status"], "ok", result)
        return result["page"]


class Listing(Base):
    def test_links_without_an_address_are_listed(self):
        page = self.open("/news")
        lines = [line for line in page.split("\n") if "ARTIKEL LESEN" in line and line.startswith("[")]
        self.assertGreaterEqual(len([line for line in lines if "(no address)" in line]), 3)

    def test_what_is_named_alike_is_told_apart(self):
        page = self.open("/news")
        self.assertIn('in "Adventskalender"', page)
        self.assertIn("#neues-gewinner_21", page)
        self.assertIn('in "Naturlernpfad"', page)

    def test_what_is_hidden_is_not_listed(self):
        page = self.open("/things")
        self.assertNotIn("Versteckt", page)

    def test_every_kind_of_thing(self):
        page = self.open("/things")
        elements = page.split("=== Text")[0]
        for expected in (
            'button "Tut nichts"',
            'button "Ausgeschaltet" [disabled]',
            "input checkbox",
            "unchecked",
            "options=[Klein, Mittel, Groß]",
            'placeholder="Suche"',
            'link "Bald weg" -> /page2',
            'button "Im Schatten"',
        ):
            self.assertIn(expected, elements)

    def test_the_text_of_a_shadow_root_is_part_of_the_page(self):
        page = self.open("/things")
        call("click", self.t, ref=refs(page, "Im Schatten")[0])
        self.assertEqual(call("find_on_page", self.t, query="Schatten geklickt")["times_in_text"], 1)


class Layers(Base):
    def test_an_open_layer_comes_first(self):
        page = self.open("/news")
        result = call("click", self.t, ref=refs(page, "neues-gewinner_22")[0])
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("=== Open layer", result["page"])
        self.assertIn("Wenn Sie gewonnen haben", result["page"])
        # Its close button is listed although it is a link without address.
        self.assertTrue(refs(result["page"], "FENSTER SCHLIESSEN"))
        # The pictures of the slider: four slides, two different pictures.
        self.assertEqual(len(refs(result["page"], "picture")), 2)
        snapshot = call("get_page_snapshot", self.t)["page"]
        self.assertLess(snapshot.index("=== Open layer"), snapshot.index("=== Elements"))
        self.assertIn("! A layer", snapshot)
        # The layer is at the very end of a long page and still not cut off.
        self.assertLess(snapshot.index("Wenn Sie gewonnen haben"), 800)

    def test_closing_the_layer_is_told(self):
        page = self.open("/news")
        opened = call("click", self.t, ref=refs(page, "neues-gewinner_22")[0])
        closed = call("click", self.t, ref=refs(opened["page"], "FENSTER SCHLIESSEN")[0])
        self.assertEqual(closed["status"], "ok", closed)
        self.assertIn("The layer is closed", closed["page"])
        self.assertNotIn("! A layer", call("get_page_snapshot", self.t)["page"])

    def test_a_click_by_text_prefers_what_is_in_the_layer_on_top(self):
        page = self.open("/news")
        call("click", self.t, ref=refs(page, "neues-gewinner_22")[0])
        closed = call("click", self.t, text="FENSTER SCHLIESSEN")
        self.assertEqual(closed["status"], "ok", closed)


class LongPages(Base):
    def test_the_page_comes_in_parts(self):
        page = self.open("/many")
        self.assertIn("=== Elements 1-80 of 130", page)
        self.assertIn("get_page_snapshot part=2", page)
        self.assertRegex(page, r"=== Text, part 1 of \d+ ===")
        second = call("get_page_snapshot", self.t, part=2)["page"]
        self.assertIn("=== Elements 81-130 of 130", second)
        self.assertFalse(set(refs(page, "Details")) & set(refs(second, "Details")))
        self.assertRegex(second, r"=== Text, part 2 of \d+ ===")
        self.assertIn("no more", call("get_page_snapshot", self.t, part=40)["page"])

    def test_only_the_text(self):
        self.open("/many")
        text = call("get_page_snapshot", self.t, what="text", part=2)["page"]
        self.assertNotIn("=== Elements", text)

    def test_find_on_page_reaches_what_a_first_part_does_not_show(self):
        page = self.open("/many")
        self.assertNotIn("Zielwort120", page)
        found = call("find_on_page", self.t, query="Zielwort120")
        self.assertEqual(found["times_in_text"], 1)
        self.assertIn("Beschreibung 120", found["passages"][0])
        self.assertRegex(found["passages"][0], r"about part \d+")
        pattern = call("find_on_page", self.t, query="/Zielwort12\\d/")
        self.assertEqual(pattern["times_in_text"], 10)

    def test_find_on_page_says_when_it_may_be_in_a_picture(self):
        self.open("/files")
        found = call("find_on_page", self.t, query="1353")
        self.assertEqual(found["times_in_text"], 0)
        self.assertIn("picture", found["note"])

    def test_find_elements(self):
        self.open("/many")
        one = call("find_elements", self.t, query="/item/77$/")
        self.assertEqual(one["found"], 1, one)
        self.assertIn('in "Angebot 77"', one["elements"])
        opened = call("click", self.t, ref=refs(one["elements"], "Details")[0])
        self.assertIn("Angebot 77", opened["page"])

    def test_find_elements_lists_pictures(self):
        self.open("/files")
        pictures = call("find_elements", self.t, kind="picture")
        self.assertGreaterEqual(pictures["found"], 2)
        self.assertIn("Gewinnliste", pictures["elements"])
        self.assertIn("(canvas)", pictures["elements"])
        self.assertEqual(call("find_elements", self.t, query="Gibt es nicht")["found"], 0)


class Frames(Base):
    def test_what_is_in_a_frame_is_listed_and_can_be_used(self):
        page = self.open("/frame")
        self.assertIn("Text außen", page)
        self.assertIn("Noch nichts gewählt", page)
        button = refs(page, "Wählen")[0]
        self.assertRegex(button, r"^f\d+e\d+$")
        result = call("click", self.t, ref=button)
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("Im Rahmen gewählt", result["page"])
        field = refs(page, "Ort")[0]
        self.assertEqual(call("fill", self.t, ref=field, value="Greven")["status"], "ok")
        self.assertIn('value="Greven"', call("get_page_snapshot", self.t, what="elements")["page"])

    def test_a_click_by_text_reaches_into_a_frame(self):
        self.open("/frame")
        self.assertEqual(call("click", self.t, text="Wählen")["status"], "ok")


class BuiltByScript(Base):
    def test_navigate_waits_until_the_page_is_there(self):
        page = self.open("/built")
        self.assertIn("Fertig geladen", page)
        self.assertTrue(refs(page, "Mehr"))

    def test_the_first_look_includes_what_arrives_shortly_after(self):
        page = self.open("/news")
        self.assertIn("Wohlstand ohne Wachstum", page)

    def test_wait_for_text(self):
        self.open("/built")
        result = call("wait", self.t, text="Spät geliefert", timeout_seconds=8)
        self.assertEqual(result["status"], "ok", result)
        missing = call("wait", self.t, text="Kommt nie", timeout_seconds=1)
        self.assertEqual(missing["status"], "failed", missing)
        self.assertIn("did not appear", missing["problem"])


class Script(Base):
    def test_return_is_accepted(self):
        self.open("/page2")
        self.assertEqual(call("execute_javascript", self.t, script="return 1 + 1")["result"], 2)
        many = call(
            "execute_javascript",
            self.t,
            script="const links = document.querySelectorAll('a'); return Array.from(links).map(a => a.textContent);",
        )
        self.assertEqual(many["result"], ["Start"])

    def test_other_ways_to_write_it(self):
        self.open("/page2")
        self.assertEqual(call("execute_javascript", self.t, script="document.title")["result"], "Zweite Seite")
        self.assertEqual(call("execute_javascript", self.t, script="() => 3")["result"], 3)
        self.assertEqual(call("execute_javascript", self.t, script="async () => { return 4; }")["result"], 4)
        self.assertEqual(call("execute_javascript", self.t, script="const a = 2; a * 3")["status"], "ok")

    def test_a_failure_says_why(self):
        self.open("/page2")
        result = call("execute_javascript", self.t, script="return nirgendwo.x")
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("nirgendwo", result["problem"])

    def test_a_script_that_changes_the_page_tells_the_change(self):
        self.open("/page2")
        result = call(
            "execute_javascript",
            self.t,
            script="document.body.insertAdjacentHTML('beforeend', '<p>Neu hier</p>'); return true",
        )
        self.assertIn("Neu hier", json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
