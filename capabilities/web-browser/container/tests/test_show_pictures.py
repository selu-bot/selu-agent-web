"""Pictures from a page, handed to the person as files."""

import io
import unittest

from PIL import Image

import capability_pb2
import pictures
import web
from tests import harness
from tests.harness import call, new_thread, refs
from tests.site import photo


def tearDownModule():
    harness.shutdown()


def collected(artifact: dict) -> tuple[bytes, list]:
    """What the server gets when it collects the file."""
    chunks = list(
        harness.servicer().DownloadOutputArtifact(
            capability_pb2.DownloadOutputArtifactRequest(capability_artifact_id=artifact["capability_artifact_id"]),
            None,
        )
    )
    return b"".join(chunk.data for chunk in chunks), chunks


class ShowPictures(unittest.TestCase):
    def setUp(self):
        self.t = new_thread()
        self.url = harness.site().url
        result = call("read", self.t, url=self.url + "/gallery")
        self.assertEqual(result["status"], "ok", result)
        self.listed = call("find", self.t, kind="picture")["elements"]

    def ref(self, alt: str) -> str:
        return refs(self.listed, alt)[0]

    def test_pictures_of_the_page_are_handed_over_as_files(self):
        result = call("show_pictures", self.t, refs=[self.ref("Erdbeertorte"), self.ref("Käsekuchen")])
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual([a["filename"] for a in result["artifacts"]], ["torte.jpg", "quer.jpg"])
        for artifact in result["artifacts"]:
            # Exactly what the server understands, nothing it would have to guess.
            self.assertEqual(set(artifact), {"capability_artifact_id", "filename", "mime_type"})
            self.assertEqual(artifact["mime_type"], "image/jpeg")
            data, chunks = collected(artifact)
            self.assertTrue(data.startswith(b"\xff\xd8\xff"))
            self.assertTrue(chunks[-1].done)
            self.assertEqual(chunks[0].mime_type, "image/jpeg")
        first = result["handed_over"][0]
        self.assertEqual(first["file"], "torte.jpg")
        self.assertEqual(first["shows"], "Erdbeertorte mit Sahne")
        self.assertEqual(first["address"], self.url + "/img/torte.jpg")
        self.assertEqual((first["width"], first["height"]), (1200, 800))
        self.assertEqual(result["from_page"], self.url + "/gallery")
        self.assertIn("shown to the person", result["happened"])
        self.assertIn("artifact_id", result["to_pass_on"])
        self.assertNotIn("not_handed_over", result)

    def test_a_large_picture_is_made_smaller(self):
        result = call("show_pictures", self.t, refs=[self.ref("Schwarzwälder")])
        self.assertEqual(result["status"], "ok", result)
        data, _ = collected(result["artifacts"][0])
        with Image.open(io.BytesIO(data)) as made:
            self.assertEqual(max(made.size), pictures.SHOW_SIDE)
            self.assertEqual(made.format, "JPEG")
        self.assertLessEqual(len(data), pictures.SHOW_BYTES)
        self.assertEqual(result["handed_over"][0]["width"], pictures.SHOW_SIDE)

    def test_a_see_through_picture_stays_a_png(self):
        result = call("show_pictures", self.t, urls=["/img/glas.png"])
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["artifacts"][0]["mime_type"], "image/png")
        data, _ = collected(result["artifacts"][0])
        self.assertTrue(data.startswith(b"\x89PNG"))

    def test_what_is_not_a_picture_is_never_handed_over(self):
        # An SVG and a web page under a picture's name and type, an icon,
        # a page, a file of the machine and a picture that is not there: named, with the reason; the
        # real picture beside them still arrives.
        result = call(
            "show_pictures",
            self.t,
            refs=[self.ref("Erdbeertorte")],
            urls=[
                "/img/zeichnung.jpg",
                "/img/seite.png",
                "/img/punkt.png",
                "/img/fehlt.jpg",
                self.url + "/page2",
                "file:///etc/passwd",
            ],
        )
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual([a["filename"] for a in result["artifacts"]], ["torte.jpg"])
        problems = " | ".join(entry["problem"] for entry in result["not_handed_over"])
        self.assertEqual(len(result["not_handed_over"]), 6, result["not_handed_over"])
        self.assertEqual(problems.count("This is not a picture ("), 3, problems)
        self.assertIn("icon", problems)
        self.assertIn("HTTP 404", problems)
        self.assertIn("Only http and https", problems)

    def test_nothing_that_could_be_handed_over(self):
        result = call("show_pictures", self.t, urls=["/img/zeichnung.jpg"])
        self.assertEqual(result["status"], "failed", result)
        self.assertNotIn("artifacts", result)
        self.assertIn("try", result)
        self.assertEqual(call("show_pictures", self.t)["status"], "failed")
        stale = call("show_pictures", self.t, refs=["e9999"])
        self.assertEqual(stale["status"], "failed", stale)

    def test_at_most_eight_and_each_only_once(self):
        many = [f"/img/torte.jpg?n={n}" for n in range(10)] + ["/img/torte.jpg?n=0"]
        result = call("show_pictures", self.t, urls=many)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(len(result["artifacts"]), web.SHOW_AT_MOST)
        names = [a["filename"] for a in result["artifacts"]]
        self.assertEqual(len(set(names)), len(names), names)
        self.assertIn("3 more", result["more"])

    def test_the_size_setting_holds_here_too(self):
        result = call("show_pictures", self.t, config={"MAX_FILE_MB": "0.01"}, urls=["/img/torte.jpg"])
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("more than this skill reads", result["not_handed_over"][0]["problem"])


class ForThePerson(unittest.TestCase):
    """The step every picture goes through, by itself."""

    def test_a_picture_is_written_anew(self):
        # Whatever else the file carried stays behind.
        source = photo(800, 600, "JPEG") + b"<script>alert(1)</script>"
        made = pictures.for_the_person(source)
        self.assertTrue(made["ok"], made)
        import base64

        data = base64.b64decode(made["data"])
        self.assertNotIn(b"<script>", data)
        self.assertEqual((made["width"], made["height"]), (800, 600))

    def test_a_turned_photo_stands_upright(self):
        image = Image.new("RGB", (400, 200), "green")
        exif = image.getexif()
        exif[0x0112] = 6  # turned a quarter
        out = io.BytesIO()
        image.save(out, "JPEG", exif=exif)
        made = pictures.for_the_person(out.getvalue())
        self.assertEqual((made["width"], made["height"]), (200, 400))

    def test_what_is_refused(self):
        for data in (b"", b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"<html></html>", b"%PDF-1.4 x", b"GIF89a"):
            made = pictures.for_the_person(data)
            self.assertFalse(made["ok"], data)
            self.assertIn("problem", made)
        self.assertIn("icon", pictures.for_the_person(photo(20, 20, "PNG"))["problem"])

    def test_a_picture_with_too_many_points(self):
        huge = Image.new("L", (9000, 9000))
        out = io.BytesIO()
        huge.save(out, "PNG")
        made = pictures.for_the_person(out.getvalue())
        self.assertFalse(made["ok"])
        self.assertIn("too large", made["problem"])
