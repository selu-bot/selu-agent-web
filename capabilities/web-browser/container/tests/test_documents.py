"""Pictures and files from a page, read as text."""

import os
import unittest

import capability_pb2
import reader
from tests import harness
from tests.harness import call, new_thread, refs
from tests.site import PROXY_PASSWORD, PROXY_USER, Proxy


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


class Pictures(Base):
    def test_the_pictures_of_a_slider_in_a_layer(self):
        page = self.open("/news")
        opened = call("click", self.t, ref=refs(page, "bericht-ziehung-22")[0])["page"]
        pictures = refs(opened, "picture")
        self.assertEqual(len(pictures), 2)
        first = call("read_document", self.t, ref=pictures[0])
        self.assertEqual(first["status"], "ok", first)
        self.assertEqual(first["kind"], "image")
        self.assertIn("4127", first["text"])
        self.assertIn("Kinokarten", first["text"])
        self.assertIn("may contain mistakes", first["note"])
        second = call("read_document", self.t, ref=pictures[1])
        self.assertIn("2917", second["text"])

    def test_a_small_picture_is_enlarged_before_it_is_read(self):
        # 384x480 with letters ten pixels high: read as it is, rows are lost.
        self.open("/files")
        result = call("read_document", self.t, url="/img/table-small")
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["kind"], "image")
        for number in ("71", "360", "2917", "5206", "3382"):
            self.assertIn(number, result["text"])
        self.assertIn("Blumentopf", result["text"])

    def test_an_img_and_its_address(self):
        page = self.open("/files")
        self.assertIn("Pictures on the page", page)
        listed = call("find_elements", self.t, kind="picture")["elements"]
        by_ref = call("read_document", self.t, ref=refs(listed, "Losliste")[0])
        self.assertIn("4127", by_ref["text"])
        by_url = call("read_document", self.t, url="/img/lose22-2.png")
        self.assertIn("2917", by_url["text"])

    def test_something_drawn_is_read_from_a_picture_of_it(self):
        self.open("/files")
        listed = call("find_elements", self.t, kind="picture")["elements"]
        result = call("read_document", self.t, ref=refs(listed, "(canvas)")[0])
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("4711", result["text"])
        self.assertIn("picture taken of the element", result["source"])

    def test_what_the_window_shows(self):
        self.open("/files")
        result = call("read_document", self.t, visible_area=True)
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("Dateien", result["text"])


class Files(Base):
    def test_a_linked_pdf(self):
        page = self.open("/files")
        result = call("read_document", self.t, ref=refs(page, "Liste als PDF")[0])
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["kind"], "pdf")
        self.assertIn("Mitgliederliste 2026", result["text"])
        self.assertIn("Ida Beispiel", result["text"])

    def test_a_table(self):
        page = self.open("/files")
        result = call("read_document", self.t, ref=refs(page, "Zahlen")[0])
        self.assertIn("Januar", result["text"])

    def test_a_link_to_a_page_is_not_a_file(self):
        page = self.open("/files")
        result = call("read_document", self.t, ref=refs(page, "Eine Seite")[0])
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("read (url)", result["try"])

    def test_a_file_that_is_too_large(self):
        self.open("/files")
        result = call("read_document", self.t, config={"MAX_FILE_MB": "1"}, url=self.url + "/doc/gross.bin")
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("MB", result["problem"])

    def test_a_file_that_is_not_there(self):
        self.open("/files")
        result = call("read_document", self.t, url="/doc/fehlt.pdf")
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("404", result["problem"])

    def test_a_stale_reference(self):
        page = self.open("/files")
        ref = refs(page, "Liste als PDF")[0]
        self.open("/page2")
        result = call("read_document", self.t, ref=ref)
        self.assertEqual(result["status"], "failed")
        self.assertIn("stale", result["problem"])

    def test_nothing_named(self):
        self.open("/files")
        self.assertEqual(call("read_document", self.t)["status"], "failed")

    def test_a_download_started_by_a_click(self):
        page = self.open("/files")
        clicked = call("click", self.t, ref=refs(page, "Herunterladen")[0])
        self.assertEqual(clicked["status"], "ok", clicked)
        self.assertIn("download", clicked["happened"])
        self.assertIn("liste.pdf", clicked["happened"])
        result = call("read_document", self.t, download=True)
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("Mitgliederliste 2026", result["text"])

    def test_an_address_that_is_a_file(self):
        self.open("/files")
        result = call("navigate", self.t, url=self.url + "/download/liste.pdf")
        self.assertIn("is a file, not a page", result["happened"])
        self.assertIn("read with url=", result["happened"])
        self.assertIn("Dateien", call("get_page_snapshot", self.t)["page"])

    def test_the_file_itself_is_handed_over(self):
        self.open("/files")
        result = call("read_document", self.t, url="/doc/liste.pdf", as_file=True)
        self.assertEqual(result["status"], "ok", result)
        artifact = result["artifact"]
        self.assertEqual(artifact["filename"], "liste.pdf")
        self.assertEqual(artifact["mime_type"], "application/pdf")
        chunks = list(
            harness.servicer().DownloadOutputArtifact(
                capability_pb2.DownloadOutputArtifactRequest(capability_artifact_id=artifact["capability_artifact_id"]),
                None,
            )
        )
        data = b"".join(chunk.data for chunk in chunks)
        self.assertTrue(data.startswith(b"%PDF-"))
        self.assertTrue(chunks[-1].done)
        self.assertEqual(chunks[0].filename, "liste.pdf")


class Limits(unittest.TestCase):
    def test_the_size_setting(self):
        self.assertEqual(reader.max_bytes({}), 20 * 1024 * 1024)
        self.assertEqual(reader.max_bytes({"MAX_FILE_MB": "5"}), 5 * 1024 * 1024)
        self.assertEqual(reader.max_bytes({"MAX_FILE_MB": "900"}), 35 * 1024 * 1024)
        self.assertEqual(reader.max_bytes({"MAX_FILE_MB": "viel"}), 20 * 1024 * 1024)

    def test_the_reader_gets_no_secrets(self):
        os.environ["SELU_TEST_SECRET"] = "must-not-leak"
        try:
            result = reader.read(b"plain words", "note.txt", "text/plain", 1)
        finally:
            del os.environ["SELU_TEST_SECRET"]
        self.assertEqual(result["text"], "plain words")

    def test_a_broken_file_costs_one_answer(self):
        result = reader.read(b"%PDF-1.4 this is not a pdf", "kaputt.pdf", "application/pdf", 1)
        self.assertFalse(result["text"])
        self.assertTrue(result["note"])


class ThroughTheProxy(unittest.TestCase):
    """On a real Selu everything leaves through its proxy, which wants a
    token.  The browser and the file fetch both have to use it."""

    def test_pages_and_files_go_through_the_proxy(self):
        proxy = Proxy(harness.site().port)
        os.environ["HTTP_PROXY"] = f"http://{PROXY_USER}:{PROXY_PASSWORD}@127.0.0.1:{proxy.port}"
        own = harness.fresh_servicer()
        try:
            t = new_thread()
            opened = call("navigate", t, on=own, url="http://club.test/files")
            self.assertEqual(opened["status"], "ok", opened)
            self.assertIn("Dateien", opened["page"])
            result = call("read_document", t, on=own, url="/doc/liste.pdf")
            self.assertEqual(result["status"], "ok", result)
            self.assertIn("Mitgliederliste 2026", result["text"])
            # The page came through the proxy, and so did the file (by a tunnel).
            self.assertIn("club.test/files", proxy.through)
            self.assertIn("CONNECT club.test:80", proxy.through)
        finally:
            del os.environ["HTTP_PROXY"]
            own.shutdown()
            proxy.stop()


if __name__ == "__main__":
    unittest.main()
