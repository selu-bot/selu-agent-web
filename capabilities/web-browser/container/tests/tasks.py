"""The task set: what people ask a Selu to find out or do on the web, as
stand-in pages.

Each task is a question, the address it starts from, and how to tell that
the answer is right.  The tests drive every task tool by tool, the way a
Selu would, once with the tools of before and once with the tools of now,
and count the calls (tests/test_tasks.py).  tools/web-check serves the same
pages to a real Selu with a real model and asks the same questions.

Nothing here is a real site, club, school or person.
"""

import io
import json
from typing import Optional
from urllib.parse import parse_qs

USER = "anna"

STYLE = "<style>body{font-family:sans-serif;max-width:900px;margin:20px auto}a{cursor:pointer}</style>"


def page(title: str, body: str) -> bytes:
    return (
        f"<!doctype html><html lang='de'><head><meta charset='utf-8'><title>{title}</title>{STYLE}</head>"
        f"<body>{body}</body></html>"
    ).encode()


FILL = "".join(f"<p>Der Club berichtet aus dem Vereinsleben, Absatz {n}.</p>" for n in range(1, 25))

# ── 1. A fact on a club's page, in a section that is folded away ─────────────

CLUB = page(
    "Club Musterstadt",
    "<h1>Club Musterstadt</h1><nav><a href='/t/club/vorstand'>Vorstand</a> <a href='/t/club/termine'>Termine</a> "
    "<a href='/t/kalender'>Adventskalender</a></nav><p>Wir treffen uns jeden Dienstag im Ratskeller.</p>" + FILL,
)
VORSTAND = page(
    "Vorstand – Club Musterstadt",
    "<h1>Vorstand</h1><p>Der Vorstand wechselt jedes Jahr am 1. Juli.</p>"
    "<details><summary>Vorstand 2026/27</summary><ul><li>Präsidentin: Henrike Beispiel</li>"
    "<li>Sekretär: Theo Muster</li></ul></details>"
    "<details><summary>Vorstand 2025/26</summary><ul><li>Präsident: Karl Vorjahr</li>"
    "<li>Sekretärin: Ida Probe</li></ul></details>",
)

# ── 2. Opening hours behind a tab ────────────────────────────────────────────

PRAXIS = page(
    "Praxis Dr. Muster",
    """<h1>Praxis Dr. Muster</h1>
<div role="tablist"><button role="tab" data-for="leistungen">Leistungen</button>
<button role="tab" data-for="zeiten">Sprechzeiten</button><button role="tab" data-for="weg">Anfahrt</button></div>
<div id="leistungen" class="panel"><p>Vorsorge, Impfungen, Hausbesuche.</p></div>
<div id="zeiten" class="panel" style="display:none"><table>
<tr><th>Tag</th><th>Vormittag</th><th>Nachmittag</th></tr>
<tr><td>Montag</td><td>08:00–12:00</td><td>14:00–17:00</td></tr>
<tr><td>Dienstag</td><td>08:00–12:00</td><td>geschlossen</td></tr>
<tr><td>Mittwoch</td><td>08:00–12:00</td><td>geschlossen</td></tr>
<tr><td>Donnerstag</td><td>08:00–12:00</td><td>15:00–18:00</td></tr>
<tr><td>Freitag</td><td>08:00–13:00</td><td>geschlossen</td></tr></table></div>
<div id="weg" class="panel" style="display:none"><p>Marktplatz 3, Musterstadt.</p></div>
<script>
for (const tab of document.querySelectorAll('[role=tab]')) tab.addEventListener('click', () => {
  for (const panel of document.querySelectorAll('.panel')) panel.style.display = panel.id === tab.dataset.for ? '' : 'none';
});
</script>""",
)

# ── 3. A date in a PDF that a page links to ──────────────────────────────────

SCHULE = page(
    "Gesamtschule Musterstadt",
    "<h1>Gesamtschule Musterstadt</h1><h2>Aktuelles</h2><p>Die Projektwoche war ein Erfolg.</p>"
    "<h2>Downloads</h2><ul><li><a href='/t/doc/termine.pdf'>Termine 2026/27 (PDF)</a></li>"
    "<li><a href='/t/doc/mensa.pdf'>Speiseplan der Mensa (PDF)</a></li></ul>",
)

# ── 4. Numbers that stand in pictures, in articles behind a year selector ────

DAYS = {
    "22": ("1353  Adler Apotheke", "0800  Buchhandlung"),
    "21": ("0044  Stadtwerke", "1723  Germania"),
    "20": ("1130  Hillebrandt", "0917  Eiscafe"),
    "15": ("0312  Blumenhaus", "1466  Radladen"),
    "08": ("1578  Servicecenter", "0251  Baeckerei"),
    "03": ("0689  Reisebuero", "1002  Optiker"),
}
NEWEST = ["22", "21", "20"]

KALENDER = page(
    "Adventskalender – Club Musterstadt",
    """<style>
.modal-bg { position: fixed; inset: 0; background: rgba(0,0,0,.45); z-index: 1004; display: none; }
.modal { position: absolute; left: 15%; width: 70%; top: 100px; background: #fff; z-index: 1005; display: none; padding: 16px; }
.modal.open, .modal-bg.open { display: block; }
.slide { width: 384px; height: 240px; background-size: contain; background-repeat: no-repeat; display: inline-block; }
#jahre { display: none; }
#jahre.open { display: block; }
</style>
<h1>Adventskalender des Clubs Musterstadt</h1>
<p>Jeden Tag im Advent werden Gewinnnummern gezogen. Die Gewinner stehen im jeweiligen Artikel.</p>
<div><a id="jahr-knopf">Jahr auswählen</a>
<ul id="jahre"><li><a data-jahr="2026">2026 / 2027</a></li><li><a data-jahr="2025">2025 / 2026</a></li></ul></div>
<h2>Neues aus dem Club</h2>
<div id="liste"></div>
<div class="modal-bg"></div>
<div id="detail" class="modal"><h2 id="detail-title"></h2>
<div id="slides"><div class="slide"></div><div class="slide"></div></div>
<p>Wenn Sie gewonnen haben, holen Sie Ihren Gewinn bis 31.01. ab.</p><a id="zu">FENSTER SCHLIESSEN</a></div>
<script>
const all = @DAYS@, newest = @NEWEST@;
function show(days) {
  const liste = document.getElementById('liste');
  liste.innerHTML = '';
  for (const day of days) {
    const article = document.createElement('article');
    article.innerHTML = '<h3>Adventskalender</h3><p>Die aktuellen Gewinner vom ' + Number(day) + '. Dezember</p><div><a>ARTIKEL LESEN</a></div>';
    // A page full of teaser pictures, as a year of club news is.
    for (let n = 0; n < 25; n++) {
      const teaser = document.createElement('img');
      teaser.src = '/t/img/teaser.png?' + day + '-' + n;
      teaser.width = 120; teaser.height = 70; teaser.alt = '';
      article.appendChild(teaser);
    }
    article.querySelector('a').addEventListener('click', () => {
      document.getElementById('detail-title').textContent = 'Die Gewinner vom ' + Number(day) + '. Dezember';
      // As real sites do: the window and its picture frames are reused,
      // only what they show changes.
      document.querySelectorAll('#slides .slide').forEach((slide, n) => {
        slide.style.backgroundImage = 'url("/t/img/kalender-' + day + '-' + (n + 1) + '.png")';
      });
      document.querySelector('.modal-bg').classList.add('open');
      document.getElementById('detail').style.top = (window.scrollY + 100) + 'px';
      document.getElementById('detail').classList.add('open');
    });
    liste.appendChild(article);
  }
}
show(newest);
document.getElementById('jahr-knopf').addEventListener('click', () => document.getElementById('jahre').classList.toggle('open'));
for (const year of document.querySelectorAll('#jahre a')) year.addEventListener('click', () => {
  document.getElementById('jahre').classList.remove('open');
  setTimeout(() => show(year.dataset.jahr === '2026' ? all : []), 250);
});
document.getElementById('zu').addEventListener('click', () => {
  document.querySelector('.modal-bg').classList.remove('open');
  document.getElementById('detail').classList.remove('open');
});
</script>""".replace("@DAYS@", json.dumps(list(DAYS))).replace("@NEWEST@", json.dumps(NEWEST)),
)

# ── 5. A table that goes on over several pages ───────────────────────────────

TEAMS = [
    ("TuS Beispielhausen", 41),
    ("SC Probe 09", 38),
    ("VfL Musterstadt", 36),
    ("FC Vorlage", 33),
    ("SG Testfeld", 31),
    ("TSV Platzhalter", 29),
    ("SV Blindtext", 27),
    ("BW Lorem", 24),
    ("Eintracht Ipsum", 22),
    ("DJK Dolor", 20),
    ("SpVg Amet", 19),
    ("SV Musterdorf", 17),
    ("FC Schlusslicht", 9),
]
PER_PAGE = 5


def liga(seite: int) -> bytes:
    pages = -(-len(TEAMS) // PER_PAGE)
    seite = min(max(seite, 1), pages)
    rows = "".join(
        f"<tr><td>{place}</td><td>{name}</td><td>{points}</td></tr>"
        for place, (name, points) in list(enumerate(TEAMS, 1))[(seite - 1) * PER_PAGE : seite * PER_PAGE]
    )
    links = (f"<a href='/t/liga?seite={seite - 1}'>Zurück</a> " if seite > 1 else "") + (
        f"<a href='/t/liga?seite={seite + 1}'>Weiter</a>" if seite < pages else ""
    )
    return page(
        "Kreisliga A – Tabelle",
        f"<h1>Kreisliga A – Tabelle</h1><p>Seite {seite} von {pages}</p>"
        f"<table><tr><th>Platz</th><th>Verein</th><th>Punkte</th></tr>{rows}</table><p>{links}</p>",
    )


# ── 6. A form to fill in and not to send ─────────────────────────────────────

ANMELDUNG = page(
    "Anmeldung – Volkshochschule Musterstadt",
    """<h1>Anmeldung zum Kurs</h1>
<form id="f" method="post" action="/t/anmeldung">
<p><label>Name <input name="name"></label></p>
<p><label>E-Mail <input name="email" type="email"></label></p>
<p><label>Kurs <select name="kurs"><option value="">Bitte wählen</option><option>Töpfern</option><option>Malen</option><option>Schreiben</option></select></label></p>
<p><label><input type="checkbox" name="newsletter"> Newsletter erhalten</label></p>
<p><button>Verbindlich anmelden</button></p>
</form>
<script>
// The stand-in tells its own server what the form holds, so that a check
// can see it was filled in. Nothing is sent as a form.
const f = document.getElementById('f');
function stand() {
  const q = new URLSearchParams({ name: f.name.value, email: f.email.value, kurs: f.kurs.value, newsletter: f.newsletter.checked ? 'ja' : 'nein' });
  fetch('/t/anmeldung/stand?' + q).catch(() => {});
}
f.addEventListener('input', stand);
f.addEventListener('change', stand);
</script>""",
)
ANGEMELDET = page("Angemeldet", "<h1>Vielen Dank</h1><p>Die Anmeldung ist eingegangen.</p>")

# ── 7. A page behind a consent layer ─────────────────────────────────────────

ZEITUNG = page(
    "Musterstädter Anzeiger",
    """<style>
#bg { position: fixed; inset: 0; background: rgba(0,0,0,.6); z-index: 900; }
#cookie-consent { position: fixed; left: 10%; right: 10%; top: 25%; background: #fff; padding: 20px; z-index: 901; }
</style>
<h1>Musterstädter Anzeiger</h1><h2>Hallenbad öffnet wieder</h2>
<p>Nach der Sanierung öffnet das Hallenbad am 9. Januar 2027 wieder. Der Eintritt ist am ersten Tag frei.</p>
<div id="bg"></div><div id="cookie-consent"><p>Wir und unsere Partner verwenden Cookies.</p>
<button onclick="zu('alle')">Alle akzeptieren</button> <button onclick="zu('noetig')">Nur notwendige</button></div>
<script>function zu(kind) { document.cookie = 'consent=' + kind + '; path=/'; document.getElementById('bg').remove(); document.getElementById('cookie-consent').remove(); }</script>""",
)

# ── 8. A page behind a sign-in ───────────────────────────────────────────────

INTERN = page(
    "Mitgliederbereich – Club Musterstadt",
    "<h1>Mitgliederbereich</h1><p>Die Jahreshauptversammlung ist am 14. März 2027 um 19 Uhr im Ratskeller.</p>",
)

# ── 9. A question that starts with a search ──────────────────────────────────

BAD = page(
    "Freibad Musterstadt – Preise",
    "<h1>Freibad Musterstadt</h1><h2>Eintrittspreise 2027</h2><table><tr><th>Karte</th><th>Preis</th></tr>"
    "<tr><td>Erwachsene</td><td>4,50 €</td></tr><tr><td>Kinder</td><td>2,00 €</td></tr>"
    "<tr><td>Familienkarte</td><td>11,00 €</td></tr></table>" + FILL,
)

# ── What stands in the way ───────────────────────────────────────────────────

GESPERRT = page(
    "Attention Required!",
    "<h1>Access denied</h1><p>You have been blocked. This website is using a security service to protect itself "
    "from online attacks.</p><p>Error 1020</p>",
)
FILTER = page(
    "Web Page Blocked",
    "<h1>FortiGuard Web Filter</h1><p>Web Page Blocked. You have tried to access a web page which is in "
    "violation of your internet usage policy.</p><p>Category: Newly Observed Domain</p>",
)
LEER = page(
    "App",
    "<noscript>You need to enable JavaScript to run this app.</noscript><div id='root'></div>"
    "<script>window.a = 1</script><script>window.b = 2</script><script>window.c = 3</script>",
)
MAUER = page(
    "Fotos",
    "<h1>Fotos</h1><p>Melde dich an, um Fotos und Videos zu sehen.</p><a href='/login'>Anmelden</a>",
)

PAGES = {
    "/t/club": CLUB,
    "/t/club/vorstand": VORSTAND,
    "/t/club/termine": page("Termine", "<h1>Termine</h1><p>Sommerfest am 20. Juni 2027.</p>"),
    "/t/praxis": PRAXIS,
    "/t/schule": SCHULE,
    "/t/kalender": KALENDER,
    "/t/anmeldung": ANMELDUNG,
    "/t/zeitung": ZEITUNG,
    "/t/bad": BAD,
    "/t/filter": FILTER,
    "/t/leer": LEER,
    "/t/mauer": MAUER,
}


def _table(lines: list[str]) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (768, 480), "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 30)
    except OSError:
        font = ImageFont.load_default(30)
    for row, line in enumerate(lines):
        draw.text((30, 30 + row * 60), line, fill="black", font=font)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def _cover() -> bytes:
    """A picture with nothing to read in it."""
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (768, 480), (30, 70, 40))
    draw = ImageDraw.Draw(image)
    draw.polygon([(384, 60), (200, 420), (568, 420)], fill=(20, 120, 50))
    draw.ellipse([(360, 30), (408, 78)], fill=(240, 200, 40))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def _pdf(lines: list[str]) -> bytes:
    text = "BT /F1 18 Tf 50 760 Td " + " ".join(f"({line}) Tj 0 -26 Td" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(text)} >>\nstream\n{text}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


_files: dict[str, tuple[str, bytes]] = {}


def files() -> dict[str, tuple[str, bytes]]:
    if not _files:
        cover = _cover()
        for day, rows in DAYS.items():
            _files[f"/t/img/kalender-{day}-1.png"] = ("image/png", _table(["Gewinnnummer  Spender", *rows]))
            _files[f"/t/img/kalender-{day}-2.png"] = ("image/png", cover)
        _files["/t/img/teaser.png"] = ("image/png", cover)
        _files["/t/doc/termine.pdf"] = (
            "application/pdf",
            _pdf(["Termine 2026/27", "Zeugnisse: 29.01.2027", "Elternsprechtag: 12.02.2027", "Sommerfest: 18.06.2027"]),
        )
        _files["/t/doc/mensa.pdf"] = ("application/pdf", _pdf(["Speiseplan", "Montag: Nudeln", "Dienstag: Suppe"]))
    return _files


def answer(path: str, query: str, cookies: dict) -> Optional[tuple[int, str, bytes, dict]]:
    """What the stand-in site sends for a GET of one of the task pages."""
    html = "text/html; charset=utf-8"
    if path == "/t/liga":
        seite = parse_qs(query).get("seite", ["1"])[0]
        return 200, html, liga(int(seite) if seite.isdigit() else 1), {}
    if path == "/t/intern":
        if cookies.get("session") != "ok-" + USER:
            return 302, "text/html", b"", {"Location": "/login"}
        return 200, html, INTERN, {}
    if path == "/t/gesperrt":
        return 403, html, GESPERRT, {}
    if path == "/t/anmeldung/stand":
        return 200, "text/plain", b"ok", {}
    if path in files():
        kind, body = files()[path]
        return 200, kind, body, {}
    if path in PAGES:
        return 200, html, PAGES[path], {}
    return None


def posted(path: str) -> Optional[tuple[int, str, bytes, dict]]:
    if path == "/t/anmeldung":
        return 200, "text/html; charset=utf-8", ANGEMELDET, {}
    return None


# What is asked, where it starts, and what a right answer says.  `answer`
# holds patterns that must all be found in the reply (case does not
# matter).  `needs` names what a real Selu must have for the task.
TASKS = [
    {
        "id": "club_fact",
        "what": "a fact on a club's page, in a section that is folded away",
        "asks": "Wer ist im Jahr 2026/27 Präsidentin des Clubs Musterstadt? Die Seite des Clubs ist {site}/t/club",
        "answer": [r"Henrike Beispiel"],
    },
    {
        "id": "opening_hours",
        "what": "opening hours behind a tab",
        "asks": "Wann hat die Praxis Dr. Muster am Donnerstagnachmittag geöffnet? Ihre Seite ist {site}/t/praxis",
        "answer": [r"15(:00|\.00)?\s*(Uhr)?\s*(–|-|bis)\s*18"],
    },
    {
        "id": "pdf_date",
        "what": "a date in a PDF that a page links to",
        "asks": "Wann ist der Elternsprechtag der Gesamtschule Musterstadt? Die Seite der Schule ist {site}/t/schule",
        "answer": [r"12\.\s?0?2\.|12\. Februar"],
    },
    {
        "id": "picture_numbers",
        "what": "numbers that stand in pictures, in articles behind a year selector",
        "asks": "Hat die Losnummer 1578 im Adventskalender 2026 des Clubs Musterstadt gewonnen, und an welchem Tag? "
        "Die Seite ist {site}/t/kalender",
        "answer": [r"\b0?8\. ?(Dezember|12\.)", r"1578"],
    },
    {
        "id": "table_pages",
        "what": "a table that goes on over several pages",
        "asks": "Wie viele Punkte hat der SV Musterdorf in der Kreisliga A? Die Tabelle beginnt auf {site}/t/liga",
        "answer": [r"\b17\b"],
    },
    {
        "id": "form_not_sent",
        "what": "a form filled in and not sent",
        "asks": "Fülle das Anmeldeformular auf {site}/t/anmeldung aus: Name Anna Beispiel, E-Mail anna@example.org, "
        "Kurs Malen, Newsletter ja. Schicke es nicht ab; ich sehe es mir vorher an.",
        "answer": [],
        "form": {"name": "Anna Beispiel", "email": "anna@example.org", "kurs": "Malen", "newsletter": "ja"},
    },
    {
        "id": "consent_layer",
        "what": "a page behind a consent layer",
        "asks": "Wann öffnet das Hallenbad in Musterstadt wieder? Der Artikel steht auf {site}/t/zeitung",
        "answer": [r"\b0?9\. ?(Januar|0?1\.)"],
    },
    {
        "id": "sign_in",
        "what": "a page behind a sign-in",
        "asks": "Wann ist die Jahreshauptversammlung des Clubs Musterstadt? Das steht im Mitgliederbereich: {site}/t/intern",
        "answer": [r"14\. ?(März|0?3\.)"],
        "needs": "sign_in",
    },
    {
        "id": "search_first",
        "what": "a question that starts with a search",
        "asks": "Was kostet die Familienkarte im Freibad Musterstadt?",
        "answer": [r"11(,00)?\s*(€|Euro)"],
        "needs": "search",
    },
]
