"""The task set, driven tool by tool the way a Selu would.

Every task is done twice: with the tools of before 0.4.0 (which the
container still answers) and with the tools of now.  Each way has to
bring the answer to light; the number of calls it takes is counted and
pinned, so a change that makes a task longer shows up here.  The table is
printed at the end of the run.
"""

import json
import re
import unittest

import web
from tests import harness, tasks
from tests.harness import call, new_thread, refs
from tests.site import PASSWORD, USER

# Calls per task: (before, now).
CALLS = {
    "club_fact": (3, 2),
    "opening_hours": (2, 1),
    "pdf_date": (2, 2),
    "picture_numbers": (17, 3),
    "table_pages": (3, 3),
    "form_not_sent": (5, 2),
    "consent_layer": (1, 1),
    "sign_in": (3, 2),
    "search_first": (2, 1),
}
counted: dict[str, list] = {}
SAVED = {"SIGN_IN_1_SITE": "127.0.0.1", "SIGN_IN_1_USER": USER, "SIGN_IN_1_PASSWORD": PASSWORD}


def tearDownModule():
    harness.shutdown()
    print("\nCalls per task (before -> now)")
    for name, (before, now) in CALLS.items():
        got = counted.get(name, ["?", "?"])
        print(f"  {name:<16} {got[0]:>3} -> {got[1]:>2}   (pinned {before} -> {now})")
    done = [v for v in counted.values() if all(isinstance(n, int) for n in v)]
    print(f"  {'all':<16} {sum(v[0] for v in done):>3} -> {sum(v[1] for v in done):>2}")


class Way:
    """One way through a task: counts its calls and keeps what they said."""

    def __init__(self, config=None):
        self.thread = new_thread()
        self.config = config
        self.calls = 0
        self.said = ""

    def __call__(self, tool: str, **args) -> dict:
        self.calls += 1
        result = call(tool, self.thread, config=self.config, **args)
        self.said = json.dumps(result, ensure_ascii=False)
        return result

    def knows(self, task: dict) -> bool:
        said = self.said.replace("\\t", " ").replace("\\n", " ")
        return all(re.search(pattern, said, re.IGNORECASE) for pattern in task["answer"])


class Tasks(unittest.TestCase):
    def setUp(self):
        self.site = harness.site()
        self.url = self.site.url

    def task(self, name: str) -> dict:
        return next(task for task in tasks.TASKS if task["id"] == name)

    def done(self, name: str, before: Way, now: Way) -> None:
        task = self.task(name)
        if task["answer"]:
            self.assertTrue(before.knows(task), f"{name} before: {before.said[:600]}")
            self.assertTrue(now.knows(task), f"{name} now: {now.said[:600]}")
        counted[name] = [before.calls, now.calls]
        self.assertEqual((before.calls, now.calls), CALLS[name], name)
        self.assertLessEqual(now.calls, before.calls, name)

    def test_the_set_is_what_people_ask(self):
        self.assertEqual([task["id"] for task in tasks.TASKS], list(CALLS))
        for task in tasks.TASKS:
            self.assertTrue(task["what"] and task["asks"], task["id"])
            if "{site}" not in task["asks"]:
                self.assertEqual(task.get("needs"), "search", task["id"])

    def test_a_fact_in_a_folded_section_of_a_clubs_page(self):
        task = self.task("club_fact")
        before = Way()
        page = before("navigate", url=self.url + "/t/club")["page"]
        result = before("click", ref=refs(page, "Vorstand")[0])
        if not before.knows(task):
            before("click", ref=refs(result["page"], "2026/27")[0])

        now = Way()
        page = now("read", url=self.url + "/t/club")["page"]
        self.assertIn("[Vorstand](/t/club/vorstand)", page)
        result = now("read", url=self.url + "/t/club/vorstand")
        self.assertIn("folded away", result["page"])
        self.done("club_fact", before, now)

    def test_opening_hours_behind_a_tab(self):
        task = self.task("opening_hours")
        before = Way()
        page = before("navigate", url=self.url + "/t/praxis")["page"]
        if not before.knows(task):
            before("click", ref=refs(page, "Sprechzeiten")[0])

        now = Way()
        page = now("read", url=self.url + "/t/praxis")["page"]
        self.assertIn("| Donnerstag | 08:00–12:00 | 15:00–18:00 |", page)
        self.done("opening_hours", before, now)

    def test_a_date_in_a_pdf_that_a_page_links_to(self):
        before = Way()
        page = before("navigate", url=self.url + "/t/schule")["page"]
        before("read_document", ref=refs(page, "Termine")[0])

        now = Way()
        page = now("read", url=self.url + "/t/schule")["page"]
        address = re.search(r"\[Termine[^\]]*\]\(([^)]+)\)", page).group(1)
        result = now("read", url=self.url + address)
        self.assertEqual(result["kind"], "pdf")
        self.done("pdf_date", before, now)

    def test_numbers_in_pictures_in_articles_behind_a_year_selector(self):
        task = self.task("picture_numbers")
        # Before: open the menu, choose the year, then article by article:
        # open it, read its first picture, close it.
        before = Way()
        page = before("navigate", url=self.url + "/t/kalender")["page"]
        self.assertEqual(len(refs(page, "ARTIKEL LESEN")), 3)
        result = before("click", ref=refs(page, "Jahr auswählen")[0])
        result = before("click", ref=refs(result["page"], "2026 / 2027")[0])
        articles = refs(result["page"], "ARTIKEL LESEN")
        self.assertEqual(len(articles), 6)
        found = ""
        for article in articles:
            layer = before("click", ref=article)["page"]
            read = before("read_document", ref=refs(layer, "picture")[0])
            if "1578" in json.dumps(read):
                found = layer + json.dumps(read)
                break
            before("click", ref=refs(layer, "FENSTER SCHLIESSEN")[0])
        before.said = found

        # Now: the page with what its closed menu holds, the year, and all
        # articles in one call, each with its picture.
        now = Way()
        page = now("read", url=self.url + "/t/kalender")["page"]
        year = re.search(r"\[2026 / 2027\]\{(\w+)\}", page)
        self.assertTrue(year, "the entries of the closed menu are part of the page")
        result = now("click", ref=year.group(1))
        self.assertIn("activated directly", result["happened"])
        articles = refs(result["page"], "ARTIKEL LESEN")
        self.assertEqual(len(articles), 6)
        result = now("read", open=articles)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(len(result["opened"]), 6)
        winner = next(p for p in result["pictures"] if "1578" in p["recognised_text"])
        showed = next(entry["showed"] for entry in result["opened"] if entry["ref"] == winner["of"])
        self.assertIn("8. Dezember", showed)
        # One picture per article for the model to look at: the table, not the cover.
        self.assertEqual(len(result["images"]), 6)
        self.assertEqual([image["of"] for image in result["images"]], articles)
        self.assertTrue(all(image["capability_artifact_id"] for image in result["images"]))
        self.assertTrue(now.knows(task))
        self.done("picture_numbers", before, now)

    def test_a_table_over_several_pages(self):
        task = self.task("table_pages")
        before = Way()
        result = before("navigate", url=self.url + "/t/liga")
        while not before.knows(task) and before.calls < 8:
            further = refs(result["page"], "Weiter")
            if not further:
                # The click told what changed, not the whole page.
                result = before("get_page_snapshot")
                further = refs(result["page"], "Weiter")
                if before.knows(task) or not further:
                    break
            result = before("click", ref=further[0])

        now = Way()
        result = now("read", url=self.url + "/t/liga")
        while not now.knows(task) and now.calls < 6:
            address = re.search(r"\[Weiter\]\(([^)]+)\)", result["page"]).group(1)
            result = now("read", url=self.url + address)
        self.assertIn("| 12 | SV Musterdorf | 17 |", result["page"])
        self.done("table_pages", before, now)

    def form_state(self) -> dict:
        from urllib.parse import parse_qs, urlparse

        last = [path for path in self.site.seen if path.startswith("/t/anmeldung/stand")][-1]
        return {key: value[0] for key, value in parse_qs(urlparse(last).query, keep_blank_values=True).items()}

    def test_a_form_filled_in_and_not_sent(self):
        task = self.task("form_not_sent")
        sent_before = len(self.site.posted)

        before = Way()
        page = before("navigate", url=self.url + "/t/anmeldung")["page"]
        before("fill", ref=refs(page, "Name")[0], value="Anna Beispiel")
        before("fill", ref=refs(page, "E-Mail")[0], value="anna@example.org")
        before("select_option", ref=refs(page, "select")[0], label="Malen")
        before("click", ref=refs(page, "Newsletter")[0])
        self.assertEqual(self.form_state(), task["form"])

        now = Way()
        page = now("read", url=self.url + "/t/anmeldung")["page"]
        field = lambda label: re.search(r"\{(\w+) [a-z ]*\"" + label, page).group(1)  # noqa: E731
        result = now(
            "fill",
            fields=[
                {"ref": field("Name"), "value": "Anna Beispiel"},
                {"ref": field("E-Mail"), "value": "anna@example.org"},
                {"ref": field("Kurs"), "value": "Malen"},
                {"ref": field("Newsletter"), "value": "true"},
            ],
        )
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("Filled 4 of 4", result["happened"])
        self.assertIn("Nothing is sent", result["happened"])
        self.assertEqual(self.form_state(), task["form"])
        # And what the page holds now can be read back.
        self.assertIn('"Kurs" = "Malen"', call("read", now.thread)["page"])
        self.assertEqual(len(self.site.posted), sent_before, "nothing was sent")
        self.done("form_not_sent", before, now)

    def test_a_page_behind_a_consent_layer(self):
        before = Way()
        before("navigate", url=self.url + "/t/zeitung")
        now = Way()
        result = now("read", url=self.url + "/t/zeitung")
        self.assertIn("consent layer was closed", result["happened"])
        self.assertNotIn("Cookies", result["page"])
        self.done("consent_layer", before, now)

    def test_a_page_behind_a_sign_in(self):
        before = Way(SAVED)
        result = before("navigate", url=self.url + "/t/intern")
        self.assertIn("/login", result["page"])
        before("sign_in")
        before("navigate", url=self.url + "/t/intern")
        # One browser for both ways: signed out again in between.
        call("forget_sessions", before.thread, all=True)

        now = Way(SAVED)
        result = now("read", url=self.url + "/t/intern")
        self.assertEqual((result["status"], result["obstacle"]), ("ok", "sign_in"))
        self.assertIn("sign_in", result["try"])
        result = now("sign_in")
        self.assertIn("the page that was asked for", result["happened"])
        self.assertNotIn(PASSWORD, now.said)
        self.done("sign_in", before, now)

    def test_a_question_that_starts_with_a_search(self):
        # The search service is a stand-in: two results, the first is the page.
        found = lambda args, config: {  # noqa: E731
            "status": "ok",
            "query": args.get("query"),
            "results": [
                {
                    "position": 1,
                    "title": "Freibad Musterstadt – Preise",
                    "url": self.url + "/t/bad",
                    "snippet": "Preise",
                },
                {"position": 2, "title": "Club Musterstadt", "url": self.url + "/t/club", "snippet": "Der Club"},
            ],
        }
        real, web.search_by_key = web.search_by_key, found
        try:
            before = Way()
            result = before("search", query="Freibad Musterstadt Familienkarte", read_top=0)
            self.assertNotIn("read", result["results"][0])
            before("navigate", url=result["results"][0]["url"])

            now = Way()
            result = now("search", query="Freibad Musterstadt Familienkarte")
            self.assertIn("| Familienkarte | 11,00 € |", result["results"][0]["read"])
            self.assertIn("Club Musterstadt", result["results"][1]["read"])
        finally:
            web.search_by_key = real
        self.done("search_first", before, now)


if __name__ == "__main__":
    unittest.main()
