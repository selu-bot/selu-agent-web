"""The tools a Selu is given: read, look, find, search, fill, browser."""

import json
import re
import unittest

import obstacles
import plain
import web
from tests import harness
from tests.harness import call, new_thread


def tearDownModule():
    harness.shutdown()


class Base(unittest.TestCase):
    def setUp(self):
        self.t = new_thread()
        self.site = harness.site()
        self.url = self.site.url

    def read(self, path: str, **args) -> dict:
        return call("read", self.t, url=self.url + path, **args)


class Reading(Base):
    def test_a_page_comes_whole_in_one_call(self):
        result = self.read("/t/bad")
        self.assertEqual(result["status"], "ok")
        page = result["page"]
        self.assertIn("Title: Freibad Musterstadt – Preise", page)
        self.assertIn("# Freibad Musterstadt\n## Eintrittspreise 2027", page)
        self.assertIn("| Karte | Preis |\n| Erwachsene | 4,50 € |", page)
        self.assertNotIn("=== Elements", page)

    def test_links_carry_their_addresses_and_things_to_act_on_a_reference(self):
        page = self.read("/t/club")["page"]
        self.assertIn("[Vorstand](/t/club/vorstand)", page)
        page = self.read("/t/anmeldung")["page"]
        self.assertRegex(page, r'\{e\d+ field text "Name"\}')
        self.assertRegex(
            page, r'\{e\d+ choice "Kurs" = "Bitte wählen" of \[Bitte wählen, Töpfern, Malen, Schreiben\]\}'
        )
        self.assertRegex(page, r'\{e\d+ checkbox "Newsletter erhalten"\}')
        self.assertRegex(page, r'\{e\d+ button "Verbindlich anmelden"\}')

    def test_what_is_folded_away_is_read_and_marked(self):
        page = self.read("/t/praxis")["page"]
        self.assertIn("(folded away on the page until it is opened:)", page)
        self.assertIn("| Donnerstag | 08:00–12:00 | 15:00–18:00 |", page)
        self.assertIn("Marktplatz 3", page)
        page = self.read("/t/club/vorstand")["page"]
        self.assertIn("Präsidentin: Henrike Beispiel", page)

    def test_the_entries_of_a_closed_menu_are_read_however_short(self):
        page = self.read("/t/tombola")["page"]
        self.assertRegex(page, r"- \[Saison 2026\]\{e\d+\}")
        self.assertRegex(page, r"- \[Saison 2025\]\{e\d+\}")

    def test_a_long_page_comes_in_parts(self):
        result = self.read("/many")
        first = result["page"]
        self.assertRegex(first, r"=== Page, part 1 of \d+ ===")
        self.assertIn("read with part=2", first)
        second = call("read", self.t, part=2)["page"]
        self.assertRegex(second, r"=== Page, part 2 of \d+ ===")
        self.assertNotEqual(first[-300:], second[-300:])
        self.assertIn("no more", call("read", self.t, part=99)["page"])

    def test_without_arguments_it_is_the_open_page_as_it_is_now(self):
        self.read("/t/anmeldung")
        page = call("read", self.t)["page"]
        name = re.search(r'\{(e\d+) field text "Name"\}', page).group(1)
        call("fill", self.t, ref=name, value="Anna")
        self.assertIn('"Name" = "Anna"', call("read", self.t)["page"])

    def test_a_reference_is_followed_or_looked_at(self):
        page = self.read("/files")["page"]
        picture = re.search(r"!\[Losliste\]\{(e\d+)", page).group(1)
        result = call("read", self.t, ref=picture)
        self.assertIn("4127", result["pictures"][0]["recognised_text"])
        self.assertEqual(len(result["images"]), 1)

    def test_a_file_at_an_address_is_read_as_a_file(self):
        result = self.read("/doc/liste.pdf")
        self.assertEqual((result["status"], result["kind"]), ("ok", "pdf"))
        self.assertIn("Vorsitz: Ida Beispiel", result["text"])
        result = self.read("/doc/zahlen.csv")
        self.assertIn("Januar", result["text"])

    def test_a_picture_at_an_address_is_read_and_attached(self):
        result = self.read("/img/lose21-1.png")
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("0071", result["pictures"][0]["recognised_text"])
        self.assertTrue(result["pictures"][0]["attached"])
        self.assertEqual(result["images"][0]["mime_type"], "image/png")
        self.assertIn("what you see counts", result["note"])

    def test_frames_are_part_of_the_page(self):
        page = self.read("/frame")["page"]
        self.assertRegex(page, r"--- Frame f\d+")

    def test_only_web_addresses_are_opened(self):
        result = call("read", self.t, url="file:///etc/passwd")
        self.assertEqual(result["status"], "failed")
        self.assertIn("Only http and https", result["problem"])

    def test_the_tools_of_before_are_still_answered(self):
        result = call("navigate", self.t, url=self.url + "/t/club")
        self.assertEqual(result["status"], "ok")
        self.assertIn("=== Elements", result["page"])
        self.assertEqual(call("get_page_snapshot", self.t)["status"], "ok")


class OpeningInTurn(Base):
    def test_several_things_are_opened_and_the_page_is_put_back(self):
        page = self.read("/news")["page"]
        articles = re.findall(r"\[WEITERLESEN\]\{(e\d+)\}", page)[:3]
        result = call("read", self.t, open=articles)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual([entry["ref"] for entry in result["opened"]], articles)
        self.assertIn("Bericht 22", result["opened"][0]["showed"])
        self.assertIn("Der Pfad wurde gepflegt", result["opened"][2]["showed"])
        self.assertIn("Opened 3 of 3", result["happened"])
        texts = " ".join(p["recognised_text"] for p in result["pictures"])
        for number in ("4127", "2917", "0071", "3382"):
            self.assertIn(number, texts)
        # No layer is left open.
        self.assertNotIn("Open layer", call("read", self.t)["page"])

    def test_two_references_that_open_the_same_thing_bring_its_picture_once(self):
        self.read("/cards")
        found = call("find", self.t, query="Karte 3")["elements"].split("\n")
        box = next(line for line in found if " clickable " in line and '"Karte 3 ' in line)
        link = next(line for line in found if " link " in line and '"Karte 3"' in line)
        refs_of_both = [re.match(r"\[(e\d+)\]", line).group(1) for line in (box, link)]
        result = call("read", self.t, open=refs_of_both)
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("Karte 3 von innen", result["opened"][0]["showed"])
        self.assertIn("Karte 3 von innen", result["opened"][1]["showed"])
        self.assertEqual(len(result["pictures"]), 1)
        self.assertIn(f"same picture as {refs_of_both[0]}", result["opened"][1]["note"])

    def test_a_link_with_an_address_is_opened_and_gone_back_from(self):
        page = self.read("/t/club")["page"]
        self.assertIn("(/t/club/termine)", page)
        refs = re.findall(r"\[(e\d+)\]", call("find", self.t, query="Termine")["elements"])[:1]
        result = call("read", self.t, open=refs)
        self.assertIn("Sommerfest am 20. Juni 2027", result["opened"][0]["showed"])
        self.assertIn("/t/club\n", call("read", self.t)["page"])

    def test_it_never_sends_a_form(self):
        sent = len(self.site.posted)
        page = self.read("/t/anmeldung")["page"]
        button = re.search(r'\{(e\d+) button "Verbindlich anmelden"\}', page).group(1)
        field = re.search(r'\{(e\d+) field text "Name"\}', page).group(1)
        result = call("read", self.t, open=[button, field])
        self.assertEqual(result["status"], "failed")
        self.assertIn("may send it", result["opened"][0]["problem"])
        self.assertIn("field", result["opened"][1]["problem"])
        self.assertEqual(len(self.site.posted), sent)

    def test_at_most_eight_and_stale_ones_are_said(self):
        self.read("/t/club")
        result = call("read", self.t, open=[f"e{n}" for n in range(900, 912)])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(len(result["opened"]), web.OPEN_AT_MOST)
        self.assertIn("Not opened yet: e908", result["note"])


class Looking(Base):
    def test_the_window_as_a_picture(self):
        self.read("/t/praxis")
        result = call("look", self.t)
        self.assertEqual(result["status"], "ok")
        image = result["images"][0]
        self.assertEqual(image["mime_type"], "image/png")
        self.assertTrue(image["capability_artifact_id"])
        self.assertLessEqual(max(image["width"], image["height"]), 1568)
        self.assertIn("Praxis", result["pictures"][0]["recognised_text"])

    def test_one_element_as_the_page_shows_it(self):
        page = self.read("/t/anmeldung")["page"]
        button = re.search(r"\{(e\d+) button", page).group(1)
        result = call("look", self.t, ref=button)
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("as the page shows it", result["images"][0]["label"])

    def test_the_whole_page_in_screens(self):
        self.read("/many")
        result = call("look", self.t, whole_page=True)
        self.assertEqual(len(result["images"]), 3)

    def test_the_picture_can_be_fetched_like_a_file(self):
        import capability_pb2

        self.read("/t/praxis")
        image = call("look", self.t)["images"][0]
        request = capability_pb2.DownloadOutputArtifactRequest(capability_artifact_id=image["capability_artifact_id"])
        data = b"".join(chunk.data for chunk in harness.servicer().DownloadOutputArtifact(request, None))
        self.assertTrue(data.startswith(b"\x89PNG"))

    def test_with_pictures_switched_off_there_is_text_only(self):
        self.read("/files")
        result = call("look", self.t, config={"PICTURES": "off"})
        self.assertEqual(result["status"], "ok")
        self.assertNotIn("images", result)
        self.assertIn("Dateien", result["pictures"][0]["recognised_text"])
        self.assertTrue(web.pictures_wanted({}))
        self.assertFalse(web.pictures_wanted({"PICTURES": " Off "}))

    def test_an_address_that_is_no_picture(self):
        self.read("/t/club")
        result = call("look", self.t, url=self.url + "/t/club")
        self.assertEqual(result["status"], "failed")


class Finding(Base):
    def test_text_is_found_in_what_is_folded_away_too(self):
        self.read("/t/praxis")
        result = call("find", self.t, query="Donnerstag")
        self.assertEqual(result["times_in_text"], 1)
        self.assertIn("15:00–18:00", result["passages"][0])

    def test_elements_are_listed_with_their_references(self):
        self.read("/t/club")
        result = call("find", self.t, query="Vorstand")
        self.assertIn("/t/club/vorstand", result["elements"])
        fields = call("find", self.t, kind="picture")
        self.assertEqual(fields["status"], "ok")

    def test_a_long_list_is_listed_whole(self):
        self.read("/cards")
        result = call("find", self.t, query="AUFSCHLAGEN")
        links = re.findall(r"^\[(e\d+)\] link ", result["elements"], re.M)
        self.assertEqual(len(links), 40, result["elements"][:600])

    def test_when_it_has_to_cut_the_links_stay_and_the_boxes_around_them_go(self):
        self.read("/cards")
        # Each box and the link in it match: eighty in all.
        result = call("find", self.t, query="Karte")
        lines = result["elements"].split("\n")
        self.assertEqual(len(lines), 60)
        self.assertEqual(sum(" link " in line for line in lines), 40)
        self.assertIn("80 match and 60 of them are listed here", result["more"])
        few = call("find", self.t, query="Karte", limit=10)
        self.assertEqual(sum(" link " in line for line in few["elements"].split("\n")), 10)

    def test_nothing_found_says_where_else_it_may_be(self):
        self.read("/files")
        result = call("find", self.t, query="Zebra")
        self.assertIn("Nothing on the page matches", result["note"])
        self.assertIn("picture", result["note"])


class InTheWay(Base):
    def test_a_site_that_keeps_automatic_visitors_out(self):
        result = self.read("/t/gesperrt")
        self.assertEqual((result["status"], result["obstacle"]), ("failed", "blocked"))
        self.assertIn("Do not try the same address again", result["try"])

    def test_a_block_page_of_the_persons_own_network(self):
        result = self.read("/t/filter")
        self.assertEqual((result["status"], result["obstacle"]), ("failed", "blocked_by_network"))
        self.assertIn("filter", result["problem"])

    def test_a_page_that_is_not_there(self):
        result = self.read("/missing")
        self.assertEqual((result["status"], result["obstacle"]), ("failed", "not_found"))
        self.assertIn("Do not guess addresses", result["try"])

    def test_an_empty_shell(self):
        result = self.read("/t/leer")
        self.assertEqual((result["status"], result["obstacle"]), ("failed", "empty"))

    def test_a_wall_that_wants_a_sign_in(self):
        result = self.read("/t/mauer")
        self.assertEqual((result["status"], result["obstacle"]), ("ok", "sign_in"))
        result = self.read("/t/intern")
        self.assertEqual(result["obstacle"], "sign_in")
        self.assertIn("never ask for a password", result["try"])

    def test_ordinary_pages_are_not_taken_for_obstacles(self):
        for path in ("/things", "/login", "/t/club/vorstand", "/t/club/termine", "/t/praxis", "/"):
            result = self.read(path)
            self.assertEqual(result["status"], "ok", path)
            self.assertNotIn("obstacle", result, path)

    def test_the_rules_by_themselves(self):
        of = obstacles.of
        self.assertEqual(
            of(200, "https://a.example/x", "https://a.example/x", "Just a moment...", "Checking your browser", {})[
                "kind"
            ],
            "blocked",
        )
        self.assertEqual(
            of(200, "https://a.example/", "https://a.example/", "x", "text " * 50, {"captcha": True})["kind"], "captcha"
        )
        self.assertIn(
            "does not solve", of(200, "https://a.example/", "https://a.example/", "x", "", {"captcha": True})["says"]
        )
        self.assertEqual(
            of(503, "https://a.example/", "https://a.example/", "", "Service Unavailable", {})["kind"], "blocked"
        )
        self.assertEqual(of(500, "https://a.example/", "https://a.example/", "", "Oops", {})["kind"], "site_error")
        self.assertIsNone(
            of(200, "https://a.example/", "https://a.example/", "News", "A long article. " * 300 + "access denied", {})
        )
        # Nothing in the advice gets around a protection.
        for kind in ("blocked", "captcha"):
            text = json.dumps(
                of(403, "https://a.example/", "https://a.example/", "", "", {"captcha": kind == "captcha"})
            )
            self.assertNotRegex(text, r"(?i)user.agent|proxy|solve it|bypass")


class WithoutTheBrowser(unittest.TestCase):
    def test_a_simple_page_as_text(self):
        html = (
            "<html><head><title>Bad</title><meta name='description' content='Preise'></head><body><nav><a href='/a'>A</a></nav>"
            "<h1>Freibad</h1><p>Text mit <a href='https://x.example/y'>Link</a>.</p><ul><li>Eins</li></ul>"
            "<table><tr><th>K</th><th>P</th></tr><tr><td>Kind</td><td>2</td></tr></table>"
            "<img src='/b.png' alt='Becken'><script>var x = '<p>nicht</p>'</script></body></html>"
        )
        doc = plain.read(html, "https://bad.example/preise")
        self.assertEqual((doc["title"], doc["description"]), ("Bad", "Preise"))
        for piece in (
            "# Freibad",
            "[Link](https://x.example/y)",
            "- Eins",
            "| Kind | 2 |",
            "![Becken](/b.png)",
            "[A](/a)",
        ):
            self.assertIn(piece, doc["text"])
        self.assertNotIn("nicht", doc["text"])

    def test_a_script_shell_is_called_thin(self):
        doc = plain.read(
            "<html><body><div id='root'></div><script src='a.js'></script></body></html>", "https://a.example/"
        )
        self.assertTrue(doc["thin"])

    def test_the_setting(self):
        self.assertTrue(web.plain_wanted({}))
        self.assertFalse(web.plain_wanted({"PAGE_READING": "browser"}))


class Searching(Base):
    def found(self, args, config):
        return {
            "status": "ok",
            "query": args.get("query"),
            "results": [
                {"position": 1, "title": "Preise", "url": self.url + "/t/bad", "snippet": "Preise"},
                {"position": 2, "title": "Leer", "url": self.url + "/t/leer", "snippet": ""},
                {"position": 3, "title": "Liste", "url": self.url + "/doc/liste.pdf", "snippet": ""},
                {"position": 4, "title": "Club", "url": self.url + "/t/club", "snippet": ""},
            ],
        }

    def setUp(self):
        super().setUp()
        self.real, web.search_by_key = web.search_by_key, self.found

    def tearDown(self):
        web.search_by_key = self.real

    def test_the_first_results_are_read_along(self):
        result = call("search", self.t, query="Freibad Preise", read_top=3)
        results = result["results"]
        self.assertIn("| Familienkarte | 11,00 € |", results[0]["read"])
        self.assertIn("shows nothing here", results[1]["read"])
        self.assertIn("a file", results[2]["read"])
        self.assertNotIn("read", results[3])

    def test_two_by_default_and_none_when_asked_or_switched_off(self):
        results = call("search", self.t, query="x")["results"]
        self.assertEqual([("read" in r) for r in results], [True, True, False, False])
        results = call("search", self.t, query="x", read_top=0)["results"]
        self.assertFalse(any("read" in r for r in results))
        result = call("search", self.t, query="x", config={"PAGE_READING": "browser"})
        self.assertFalse(any("read" in r for r in result["results"]))
        self.assertIn("switched off", result["note"])

    def test_results_of_a_search_page_are_understood(self):
        html = (
            '<div class="result"><a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fbad.example%2Fpreise&amp;rut=1">'
            'Freibad <b>Preise</b></a><a class="result__snippet" href="x">Die <b>Familienkarte</b> kostet 11 &euro;.</a></div>'
            '<div class="result"><a class="result__a" href="https://club.example/">Club</a></div>'
        )
        results = web._duck_results(html, 5)
        self.assertEqual(results[0]["url"], "https://bad.example/preise")
        self.assertEqual(results[0]["title"], "Freibad Preise")
        self.assertEqual(results[0]["snippet"], "Die Familienkarte kostet 11 €.")
        self.assertEqual(results[1]["url"], "https://club.example/")


class Acting(Base):
    def test_fill_knows_what_kind_of_field_it_is(self):
        page = self.read("/t/anmeldung")["page"]
        ref = lambda label: re.search(r"\{(e\d+) [a-z ]*\"" + label, page).group(1)  # noqa: E731
        self.assertEqual(call("fill", self.t, ref=ref("Kurs"), value="Schreiben")["status"], "ok")
        self.assertEqual(call("fill", self.t, ref=ref("Newsletter"), value="true")["status"], "ok")
        again = call("fill", self.t, ref=ref("Newsletter"), value="true")
        self.assertIn("already ticked", again["happened"])
        page = call("read", self.t)["page"]
        self.assertIn('"Kurs" = "Schreiben"', page)
        self.assertIn('"Newsletter erhalten" checked', page)

    def test_several_fields_and_one_that_fails(self):
        page = self.read("/t/anmeldung")["page"]
        name = re.search(r'\{(e\d+) field text "Name"\}', page).group(1)
        result = call("fill", self.t, fields=[{"ref": name, "value": "Anna"}, {"ref": "e999", "value": "x"}])
        self.assertEqual(result["status"], "failed")
        self.assertIn("Filled 1 of 2", result["happened"])
        self.assertEqual([entry["status"] for entry in result["filled"]], ["ok", "failed"])

    def test_the_browser_itself(self):
        self.read("/t/club")
        self.read("/t/praxis")
        result = call("browser", self.t, action="back")
        self.assertEqual(result["status"], "ok")
        self.assertIn("/t/club", result["page"])
        self.assertEqual(call("browser", self.t, action="tabs")["status"], "ok")
        self.assertEqual(call("browser", self.t, action="scroll_down", amount=2)["status"], "ok")
        self.assertIn("ok", call("browser", self.t, action="wait_for", text="Club Musterstadt", seconds=3)["status"])
        result = call("browser", self.t, action="dance")
        self.assertEqual(result["status"], "failed")
        self.assertIn("scroll_down", result["try"])

    def test_a_click_on_something_folded_away_activates_it(self):
        page = self.read("/t/tombola")["page"]
        year = re.search(r"\[Saison 2026\]\{(e\d+)\}", page).group(1)
        result = call("click", self.t, ref=year)
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("activated directly", result["happened"])
        self.assertIn("8. Mai", result["page"])


if __name__ == "__main__":
    unittest.main()
