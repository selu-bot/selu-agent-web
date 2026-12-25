"""Small pictures are enlarged before their text is recognised.

Text recognition wants letters some thirty pixels high; a picture made for
a phone-sized slider (a table of winning numbers at 384x480, say) has them
at ten, and whole rows are lost.  Enlarged three times, the same picture
reads completely.

This is the process reader.py starts for every file: it gets the file and
nothing else, enlarges it if it is a small picture, and hands it to
attachments.py, which is the same file as in the mail skills and is not
changed for this.
"""

import base64
import io
import json
import logging
import os
import re
import subprocess
import sys

import attachments

log = logging.getLogger("web-browser.pictures")

# Pictures whose longer side is shorter than this are enlarged to about it.
WANTED_SIDE = 1920
MOST_TIMES = 4
# Nothing with more points than this is opened here.
MOST_POINTS = 4_000_000
SECOND_READING_SECONDS = 25
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
WORD = re.compile(r"^(?:[A-Za-zÄÖÜäöüßéèàç]{3,}[-.,:;!?]?|\d{2,}[.,:]?\d*[-.,:;]*)$")


def enlarged(data: bytes) -> bytes:
    """The picture on white, in grey, enlarged when it is small; the data
    as it came when it is large enough or cannot be opened."""
    try:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(data)) as opened:
            width, height = opened.size
            if width * height > MOST_POINTS or min(width, height) < 8:
                return data
            times = min(MOST_TIMES, -(-WANTED_SIDE // max(width, height)))
            see_through = opened.mode in ("RGBA", "LA", "PA") or "transparency" in opened.info
            if times <= 1 and not see_through:
                return data
            opened.seek(0)
            picture = opened.convert("RGBA")
        flat = Image.new("RGB", picture.size, "white")
        flat.paste(picture, mask=picture.split()[-1])
        grey = flat.convert("L")
        if times > 1:
            grey = grey.resize((width * times, height * times), Image.LANCZOS)
        grey = ImageOps.autocontrast(grey)
        out = io.BytesIO()
        grey.save(out, "PNG", compress_level=1)
        return out.getvalue()
    except Exception as exc:  # a picture Pillow cannot open is read as it is
        log.warning("a picture could not be enlarged: %s", type(exc).__name__)
        return data


# What a picture may weigh when it is handed to the model: the longer side
# in points (more is scaled down by the model's service anyway), and bytes.
SEE_SIDE = 1568
SEE_BYTES = 700_000


def for_the_model(data: bytes) -> dict | None:
    """The picture as it is handed to a model that can see: on white, no
    larger than a model takes in, PNG when small and JPEG otherwise.
    `media_type`, `data` (base64), `width`, `height`; None when it cannot
    be opened."""
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as opened:
            width, height = opened.size
            if width * height > 40_000_000 or min(width, height) < 4:
                return None
            opened.seek(0)
            see_through = opened.mode in ("RGBA", "LA", "PA") or "transparency" in opened.info
            picture = opened.convert("RGBA") if see_through else opened.convert("RGB")
        if see_through:
            flat = Image.new("RGB", picture.size, "white")
            flat.paste(picture, mask=picture.split()[-1])
            picture = flat
        longer = max(width, height)
        if longer > SEE_SIDE:
            scale = SEE_SIDE / longer
            picture = picture.resize((max(1, round(width * scale)), max(1, round(height * scale))), Image.LANCZOS)
        out = io.BytesIO()
        picture.save(out, "PNG", optimize=True)
        media_type = "image/png"
        if out.tell() > SEE_BYTES:
            for quality in (85, 70, 55):
                out = io.BytesIO()
                picture.save(out, "JPEG", quality=quality)
                media_type = "image/jpeg"
                if out.tell() <= SEE_BYTES:
                    break
        return {
            "media_type": media_type,
            "data": base64.b64encode(out.getvalue()).decode("ascii"),
            "width": picture.width,
            "height": picture.height,
        }
    except Exception as exc:
        log.warning("a picture could not be prepared for the model: %s", type(exc).__name__)
        return None


# What a picture may weigh when it is handed to the person (shown in the
# conversation, passed on to another skill).  Nothing from the web reaches a
# person's device as it came: every picture is opened here, by its content
# and never by its name or announced type, and written anew, which leaves
# behind whatever else the file carried.
SHOW_SIDE = 2048
SHOW_BYTES = 3_000_000
SHOW_POINTS = 40_000_000
SHOW_SMALLEST = 48
SHOWN_KINDS = {"JPEG", "MPO", "PNG", "GIF", "WEBP", "BMP", "TIFF"}
NOT_A_PICTURE = "This is not a picture (its content is something else, whatever its name or type says)."


def for_the_person(data: bytes) -> dict:
    """The picture as it is handed to the person: a JPEG, or a PNG when it
    is see-through, upright, no larger than SHOW_SIDE and SHOW_BYTES.
    `ok`, `media_type`, `data` (base64), `width`, `height`; or `ok` false
    and `problem`."""
    try:
        from PIL import Image, ImageOps

        Image.MAX_IMAGE_PIXELS = SHOW_POINTS
        with Image.open(io.BytesIO(data)) as opened:
            if opened.format not in SHOWN_KINDS:
                return {"ok": False, "problem": NOT_A_PICTURE}
            width, height = opened.size
            if width * height > SHOW_POINTS:
                return {"ok": False, "problem": f"The picture is too large to hand over ({width}x{height} points)."}
            if min(width, height) < SHOW_SMALLEST:
                return {
                    "ok": False,
                    "problem": f"This is an icon or a spacer, not a picture worth showing ({width}x{height} points).",
                }
            opened.seek(0)
            upright = ImageOps.exif_transpose(opened)
            see_through = upright.mode in ("RGBA", "LA", "PA") or "transparency" in upright.info
            picture = upright.convert("RGBA") if see_through else upright.convert("RGB")
        if max(picture.size) > SHOW_SIDE:
            picture.thumbnail((SHOW_SIDE, SHOW_SIDE), Image.LANCZOS)
        out = io.BytesIO()
        media_type = "image/png"
        if see_through:
            picture.save(out, "PNG", optimize=True)
            if out.tell() > SHOW_BYTES:
                flat = Image.new("RGB", picture.size, "white")
                flat.paste(picture, mask=picture.split()[-1])
                picture, see_through = flat, False
        if not see_through:
            media_type = "image/jpeg"
            for side, quality in ((SHOW_SIDE, 85), (SHOW_SIDE, 72), (1600, 72), (1280, 60)):
                if max(picture.size) > side:
                    picture.thumbnail((side, side), Image.LANCZOS)
                out = io.BytesIO()
                picture.save(out, "JPEG", quality=quality, optimize=True)
                if out.tell() <= SHOW_BYTES:
                    break
            else:
                return {"ok": False, "problem": "The picture is too heavy to hand over, even made smaller."}
        return {
            "ok": True,
            "media_type": media_type,
            "data": base64.b64encode(out.getvalue()).decode("ascii"),
            "width": picture.width,
            "height": picture.height,
        }
    except Exception as exc:  # whatever Pillow cannot open is not handed over
        log.warning("a picture could not be prepared for the person: %s", type(exc).__name__)
        if type(exc).__name__ == "DecompressionBombError":
            return {"ok": False, "problem": "The picture is too large to hand over."}
        return {"ok": False, "problem": NOT_A_PICTURE}


def word_by_word(image: bytes) -> str:
    """The picture read as scattered words (tesseract --psm 11) instead of
    as lines: finds what stands alone, a number in a wide table or a word
    on a drawing, and loses the order."""
    if not attachments.ocr_available():
        return ""
    try:
        done = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", attachments.ocr_languages(), "--psm", "11"],
            input=image,
            capture_output=True,
            timeout=SECOND_READING_SECONDS,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OMP_THREAD_LIMIT": "1"},
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if done.returncode != 0:
        return ""
    return "\n".join(line.strip() for line in done.stdout.decode("utf-8", "replace").splitlines() if line.strip())


def looks_like_text(text: str) -> bool:
    """Whether a reading holds words or numbers, and not the scraps that a
    drawing or a photo is read as once it is enlarged."""
    tokens = text.split()
    good = [token for token in tokens if WORD.match(token)]
    return len(good) >= 2 and len(good) * 10 >= len(tokens) * 3


NO_TEXT = "No text was recognised in this picture."


def with_second_reading(answer: dict, image: bytes) -> dict:
    """Add what the line-by-line reading lost.  No text at all: the words
    found alone are the text.  Otherwise the numbers it did not have are
    named after it, since a lost number is what matters in a list."""
    text = answer.get("text") or ""
    if text.strip() and not looks_like_text(text):
        text = ""
    scattered = word_by_word(image)
    if not looks_like_text(scattered):
        scattered = ""
    if not text.strip() and not scattered:
        answer["text"] = ""
        answer["readable"] = False
        answer["note"] = NO_TEXT
        return answer
    if not scattered:
        return answer
    if not text.strip():
        answer["text"] = scattered
        answer["readable"] = True
        answer["note"] = (
            "Only single words were recognised in this picture, in no sure order, and they may contain mistakes."
        )
        return answer
    had = set(NUMBER.findall(text))
    lost = [number for number in dict.fromkeys(NUMBER.findall(scattered)) if number not in had]
    if lost:
        answer["text"] = (
            text.rstrip()
            + "\n\nAlso recognised in the picture, read word by word (where they stand is not known): "
            + ", ".join(lost[:40])
        )
    return answer


def main() -> None:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    request = json.loads(sys.stdin.buffer.readline())
    data = sys.stdin.buffer.read()
    if request.get("hand_over"):
        sys.stdout.write(json.dumps(for_the_person(data)))
        return
    filename = str(request.get("filename") or "")
    content_type = str(request.get("content_type") or "")
    is_picture = attachments.kind_of(filename, content_type, data) == "image"
    seen = for_the_model(data) if is_picture and request.get("see") else None
    if is_picture:
        data = enlarged(data)
    answer = attachments.extract(
        data,
        filename=filename,
        content_type=content_type,
        charset=request.get("charset") or None,
        page=int(request.get("page") or 1),
    )
    if is_picture and int(request.get("page") or 1) == 1:
        answer = with_second_reading(answer, data)
    if seen:
        answer["picture"] = seen
    sys.stdout.write(json.dumps(answer))


if __name__ == "__main__":
    main()
