"""Stand-in web pages for the tests, served from this process.

Nothing here is a real site.  Each page shows one thing a real page does
that a browser skill has to cope with: a consent layer, links without an
address, a layer that opens on click, pictures with text in them, a frame,
a menu that opens under the pointer, a page built by script, a sign-in.
"""

import base64
import io
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from urllib.request import ProxyHandler as NoProxy
from urllib.request import Request, build_opener

from tests import tasks

USER = "anna"
PASSWORD = "geheim-4711-xy"
PROXY_USER = "selu"
PROXY_PASSWORD = "proxy-token"

FILLER = "\n".join(f"<p>Absatz {n}: Der Club berichtet aus dem Vereinsleben, Zeile {n}.</p>" for n in range(1, 140))


def page(title: str, body: str, head: str = "") -> bytes:
    return f"<!doctype html><html lang='de'><head><meta charset='utf-8'><title>{title}</title>{head}</head><body>{body}</body></html>".encode()


CONSENT_LAYER = """
<style>
#overlay { position: fixed; inset: 0; background: rgba(0,0,0,.5); z-index: 900; }
#cookie-consent { position: fixed; left: 10%; right: 10%; top: 30%; background: #fff; padding: 20px; z-index: 901; }
</style>
<div id="overlay"></div>
<div id="cookie-consent">
  <p>Wir verwenden Cookies, um die Seite zu betreiben.</p>
  @BUTTONS@
</div>
<script>
function consent(kind) {
  document.cookie = 'consent=' + kind + '; path=/';
  document.getElementById('overlay').remove();
  document.getElementById('cookie-consent').remove();
  document.getElementById('said').textContent = 'Einwilligung: ' + kind;
}
</script>
"""

NEWS = (
    """
<style>
.fenster-grund { position: fixed; inset: 0; background: rgba(0,0,0,.45); z-index: 1004; display: none; }
.fenster { position: absolute; left: 20%; width: 60%; top: 120px; background: #fff; z-index: 1005; display: none; padding: 16px; }
.fenster.open, .fenster-grund.open { display: block; }
.slide { width: 384px; height: 240px; background-size: contain; background-repeat: no-repeat; display: inline-block; }
a { cursor: pointer; }
</style>
<h1>Club Musterstadt</h1>
<h2>Berichte aus dem Club</h2>
<article id="bericht-ziehung-22" data-day="22"><h3>Tombola</h3><p>Die Ziehung des Tages</p><div class="weiter"><a>WEITERLESEN</a></div></article>
<article id="bericht-ziehung-21" data-day="21"><h3>Tombola</h3><p>Die Ziehung des Tages</p><div class="weiter"><a>WEITERLESEN</a></div></article>
<article id="bericht-weg" data-day="weg"><h3>Wanderweg</h3><p>Ein Rundgang</p><div class="weiter"><a>WEITERLESEN</a></div></article>
"""
    + FILLER
    + """
<div id="magazine"></div>
<div class="fenster-grund"></div>
<div id="detail" class="fenster">
  <h2 id="detail-title"></h2>
  <div id="slides"></div>
  <p id="detail-text"></p>
  <a class="fenster-zu">ZURÜCK ZUR LISTE</a>
</div>
<script>
const texts = { '22': 'Preise liegen bis Ende Juni im Vereinsheim bereit.', '21': 'Die Ziehung vom 21. Mai.', 'weg': 'Der Pfad wurde gepflegt.' };
for (const a of document.querySelectorAll('article .weiter a')) {
  a.addEventListener('click', () => {
    const day = a.closest('article').dataset.day;
    document.getElementById('detail-title').textContent = 'Bericht ' + day;
    document.getElementById('detail-text').textContent = texts[day];
    const slides = document.getElementById('slides');
    slides.innerHTML = '';
    if (day !== 'weg') {
      for (const n of [1, 2, 1, 2]) {
        const d = document.createElement('div');
        d.className = 'slide';
        d.style.backgroundImage = 'url("/img/lose' + day + '-' + n + '.png")';
        slides.appendChild(d);
      }
    }
    document.querySelector('.fenster-grund').classList.add('open');
    document.getElementById('detail').classList.add('open');
    location.hash = 'bericht-' + day;
  });
}
document.querySelector('.fenster-zu').addEventListener('click', () => {
  document.querySelector('.fenster-grund').classList.remove('open');
  document.getElementById('detail').classList.remove('open');
});
setTimeout(() => {
  document.getElementById('magazine').innerHTML = '<h2>Magazin</h2>' +
    '<div><h3>Wohlstand ohne Wachstum</h3><a href="/page2" target="_blank">WEITERLESEN</a></div>';
}, 500);
</script>
"""
)

# Forty boxes that open on a click anywhere in them, each with a link that
# does the same; odd and even ones show different pictures.
CARDS = """
<style>
.grund { position: fixed; inset: 0; background: rgba(0,0,0,.45); z-index: 1004; display: none; }
.blatt { position: fixed; left: 20%; width: 60%; top: 80px; background: #fff; z-index: 1005; display: none; padding: 16px; }
.blatt.open, .grund.open { display: block; }
.karte { cursor: pointer; border: 1px solid #999; margin: 4px; padding: 4px; }
</style>
<h1>Viele Karten</h1>
<div id="karten"></div>
<div class="grund"></div>
<div id="blatt" class="blatt"><h2 id="blatt-titel"></h2><img id="blatt-bild" width="384" height="240" alt=""><a id="blatt-zu">ZURÜCK ZUR LISTE</a></div>
<script>
function auf(n) {
  document.getElementById('blatt-titel').textContent = 'Karte ' + n + ' von innen';
  document.getElementById('blatt-bild').src = '/img/lose22-' + (n % 2 ? 1 : 2) + '.png';
  document.querySelector('.grund').classList.add('open');
  document.getElementById('blatt').classList.add('open');
}
for (let n = 1; n <= 40; n++) {
  const karte = document.createElement('div');
  karte.className = 'karte';
  karte.innerHTML = '<h3>Karte ' + n + '</h3><p>Ein Satz zur Karte.</p><a>AUFSCHLAGEN</a>';
  karte.addEventListener('click', () => auf(n));
  karte.setAttribute('onclick', '');
  document.getElementById('karten').appendChild(karte);
}
document.getElementById('blatt-zu').addEventListener('click', () => {
  document.querySelector('.grund').classList.remove('open');
  document.getElementById('blatt').classList.remove('open');
});
</script>
"""

PAGES = {
    "/cards": page("Viele Karten", CARDS),
    "/": page("Start", "<h1>Start</h1><p>Willkommen.</p><a href='/page2'>Zweite Seite</a>"),
    "/page2": page("Zweite Seite", "<h1>Zweite Seite</h1><p>Hier steht der zweite Text.</p><a href='/'>Start</a>"),
    "/consent": page(
        "Mit Banner",
        CONSENT_LAYER.replace(
            "@BUTTONS@",
            "<button onclick=\"consent('alle')\">ALLE AKZEPTIEREN</button> <button onclick=\"consent('notwendig')\">NUR TECHNISCH NOTWENDIGE</button>",
        )
        + "<h1>Inhalt</h1><p id='said'>Noch keine Einwilligung</p><a id='weiter'>WEITER</a>"
        "<script>document.getElementById('weiter').addEventListener('click', () => { document.getElementById('said').textContent = 'Weiter geklickt'; });</script>",
    ),
    "/consent-accept": page(
        "Nur annehmen",
        CONSENT_LAYER.replace(
            "@BUTTONS@", "<button onclick=\"consent('alle')\">Akzeptieren</button> <a href='/page2'>Mehr erfahren</a>"
        )
        + "<h1>Inhalt</h1><p id='said'>Noch keine Einwilligung</p>",
    ),
    "/consent-rule": page(
        "Bekanntes Werkzeug",
        """<div id="onetrust-banner-sdk" style="position:fixed;bottom:0;left:0;right:0;background:#eee;padding:12px;z-index:99">
        <p>Diese Website nutzt Cookies.</p>
        <button id="onetrust-accept-btn-handler" onclick="done('alle')">Los geht's</button>
        <button id="onetrust-reject-all-handler" onclick="done('keine')">Lieber nicht</button></div>
        <h1>Inhalt</h1><p id="said">Noch keine Einwilligung</p>
        <script>function done(k) { document.getElementById('onetrust-banner-sdk').remove(); document.getElementById('said').textContent = 'Einwilligung: ' + k; }</script>""",
    ),
    "/consent-frame": page(
        "Banner im Rahmen",
        """<iframe id="sp_message_iframe_1" src="/consent-frame-inner" style="position:fixed;left:15%;top:20%;width:70%;height:300px;z-index:500;background:#fff"></iframe>
        <h1>Inhalt</h1><p id="said">Noch keine Einwilligung</p>
        <script>window.addEventListener('message', (e) => { document.getElementById('sp_message_iframe_1').remove(); document.getElementById('said').textContent = 'Einwilligung: ' + e.data; });</script>""",
    ),
    "/consent-frame-inner": page(
        "Einwilligung",
        "<p>Wir und unsere Partner verwenden Cookies.</p><button onclick=\"parent.postMessage('abgelehnt', '*')\">Ablehnen</button> "
        "<button onclick=\"parent.postMessage('alle', '*')\">Zustimmen</button>",
    ),
    "/news": page("Club Musterstadt", NEWS),
    "/newtab": page(
        "Neue Tabs",
        "<h1>Neue Tabs</h1><a href='/page2' target='_blank'>Im neuen Tab</a> "
        "<button onclick=\"window.open('/page2')\">Fenster</button>",
    ),
    "/hover": page(
        "Menü",
        """<style>.sub { display: none; } li.top:hover .sub { display: block; }</style>
        <ul><li class="top"><span id="verein">Verein</span><ul class="sub"><li><a href="/page2">Satzung</a></li><li><a href="/">Vorstand</a></li></ul></li></ul>
        <h1>Seite mit Menü</h1>""",
    ),
    "/frame": page(
        "Mit Rahmen",
        "<h1>Außen</h1><p>Text außen.</p><iframe src='/frame-inner' width='600' height='300' title='Buchung'></iframe>",
    ),
    "/frame-inner": page(
        "Innen",
        "<h2>Innen</h2><p id='t'>Noch nichts gewählt</p><button onclick=\"document.getElementById('t').textContent='Im Rahmen gewählt'\">Wählen</button>"
        "<input name='ort' placeholder='Ort'>",
    ),
    "/built": page(
        "Wird gebaut",
        """<div id="app"></div><script>
        setTimeout(() => { document.getElementById('app').innerHTML = '<h1>Fertig geladen</h1><button id="b">Mehr</button>'; }, 700);
        setTimeout(() => { const p = document.createElement('p'); p.textContent = 'Spät geliefert'; document.body.appendChild(p); }, 2600);
        </script>""",
    ),
    "/things": page(
        "Dinge",
        """<h1>Dinge</h1>
        <button id="nothing">Tut nichts</button>
        <button id="off" disabled>Ausgeschaltet</button>
        <label><input type="checkbox" name="news"> Newsletter</label>
        <select name="size"><option>Klein</option><option>Mittel</option><option>Groß</option></select>
        <input name="q" placeholder="Suche">
        <input name="date" type="date">
        <button onclick="alert('Hallo von der Seite')">Meldung</button>
        <button onclick="document.getElementById('gone').remove()">Entfernen</button>
        <a id="gone" href="/page2">Bald weg</a>
        <p style="display:none"><a href="/">Versteckt</a></p>
        <my-box></my-box>
        <script>
        customElements.define('my-box', class extends HTMLElement { connectedCallback() {
          const root = this.attachShadow({ mode: 'open' });
          root.innerHTML = '<button>Im Schatten</button><span></span>';
          root.querySelector('button').addEventListener('click', () => { root.querySelector('span').textContent = 'Schatten geklickt'; });
        } });
        </script>""",
    ),
    "/many": page(
        "Viele",
        "<h1>Viele Links</h1>"
        + "".join(
            f"<section><h3>Angebot {n}</h3><p>Beschreibung {n} mit dem Wort Zielwort{n}.</p><a href='/item/{n}'>Details</a></section>"
            for n in range(1, 131)
        )
        + FILLER,
    ),
    "/login": page(
        "Anmelden",
        "<h1>Anmelden</h1><form method='post' action='/login'><input name='user' autocomplete='username' placeholder='Benutzername'>"
        "<input name='password' type='password' placeholder='Passwort'><button>Anmelden</button></form>",
    ),
    "/login-steps": page(
        "Anmelden in Schritten",
        """<h1>Anmelden</h1><form id="f" onsubmit="return next()"><input id="u" name="email" type="email" placeholder="E-Mail"></form>
        <script>function next() {
          const f = document.getElementById('f');
          f.outerHTML = '<form method="post" action="/login"><input type="hidden" name="user" value="' + document.getElementById('u').value + '"><input name="password" type="password" placeholder="Passwort"><button>Weiter</button></form>';
          return false;
        }</script>""",
    ),
    "/gallery": page(
        "Torten",
        "<h1>Torten der Saison</h1>"
        "<figure><img src='/img/torte.jpg' alt='Erdbeertorte mit Sahne' width='600' height='400'></figure>"
        "<img src='/img/gross.png' alt='Schwarzwälder Kirschtorte' width='600' height='400'>"
        "<img src='/img/glas.png' alt='Logo mit durchsichtigem Grund' width='300' height='200'>"
        "<img src='/img/quer.webp' alt='Käsekuchen' width='320' height='240'>"
        "<img src='/img/punkt.png' alt='Zählpixel' width='16' height='16'>"
        "<img src='/img/zeichnung.jpg' alt='Zeichnung' width='90' height='90'>"
        "<img src='/img/seite.png' alt='Keine Torte' width='90' height='90'>"
        "<img src='/img/fehlt.jpg' alt='Fehlt' width='90' height='90'>"
        "<p><a href='/page2'>Zur zweiten Seite</a></p>",
    ),
    "/files": page(
        "Dateien",
        "<h1>Dateien</h1><a href='/doc/liste.pdf'>Liste als PDF</a> <a href='/doc/zahlen.csv'>Zahlen</a> "
        "<a href='/download/liste.pdf'>Herunterladen</a> <img src='/img/lose22-1.png' alt='Losliste' width='384' height='240'>"
        "<a href='/page2'>Eine Seite</a><canvas id='c' width='300' height='120'></canvas>"
        "<script>const x = document.getElementById('c').getContext('2d'); x.fillStyle = '#fff'; x.fillRect(0, 0, 300, 120); x.fillStyle = '#000'; x.font = '28px sans-serif'; x.fillText('Leinwand 4711', 20, 70);</script>",
    ),
}


# What a link in a mail leads to: a counter that passes the visitor on, a
# page that forwards after a moment, an order behind two parameters, a file
# that is handed over as a download, an account behind a sign-in.
OFFER = page(
    "Sommerfest 2027",
    "<h1>Sommerfest 2027</h1><p>Das Sommerfest findet am 12. Juni 2027 auf dem Vereinsgelände statt.</p>"
    "<p>Anmeldung bis zum 1. Juni im Vereinsheim.</p><a href='/'>Start</a>",
)
FORWARDING = (
    "<h1>Sie werden weitergeleitet</h1><p>Sie verlassen den Rundbrief und werden gleich zur gewünschten Seite "
    "gebracht. Falls nichts geschieht, folgen Sie bitte diesem Link.</p><a href='/m/angebot'>Zur Seite</a>"
)
MAIL_HOPS = {
    "/m/klick": "/m/klick/2?id=r7&utm_source=rundbrief",
    "/m/klick/2": "/m/klick/3?id=r7",
    "/m/klick/3": "/m/angebot",
    "/m/klick-datei": "/m/rechnung?nr=4711",
    "/m/konto": "/login?next=/m/konto",
    "/m/kreis": "/m/kreis/2",
    "/m/kreis/2": "/m/kreis",
}


def mail_link(path: str, query: str) -> tuple[int, str, bytes, dict] | None:
    """What the stand-in site sends for an address as a mail carries it."""
    html = "text/html; charset=utf-8"
    asked = parse_qs(query)
    if path in MAIL_HOPS:
        return 302, "text/html", b"", {"Location": MAIL_HOPS[path]}
    if path == "/m/angebot":
        return 200, html, OFFER, {}
    if path == "/m/weiter-meta":
        seconds = asked.get("s", ["1"])[0]
        return (
            200,
            html,
            page("Weiterleitung", FORWARDING, f"<meta http-equiv='refresh' content='{seconds};url=/m/angebot'>"),
            {},
        )
    if path == "/m/weiter-skript":
        ms = asked.get("ms", ["1000"])[0]
        script = f"<script>setTimeout(() => {{ location.replace('/m/angebot'); }}, {ms});</script>"
        return 200, html, page("Weiterleitung", FORWARDING + script), {}
    if path == "/m/bestellung":
        # Found only when both parameters arrive as they were written.
        if asked.get("nr") == ["4711"] and asked.get("kunde") == ["88"]:
            return (
                200,
                html,
                page("Bestellung 4711", "<h1>Bestellung 4711</h1><p>Kundin 88: zwei Karten, bezahlt.</p>"),
                {},
            )
        return 404, html, page("Nicht gefunden", "<h1>404</h1><p>Diese Bestellung gibt es nicht.</p>"), {}
    if path == "/m/rechnung":
        body = pdf(["Rechnung 4711", "Zwei Karten Sommerfest", "Betrag: 24,00 Euro"])
        return 200, "application/pdf", body, {"Content-Disposition": 'attachment; filename="rechnung-4711.pdf"'}
    if path.startswith("/m/abgewiesen/"):
        status = int(path.rsplit("/", 1)[1])
        headers = {"Proxy-Authenticate": 'Basic realm="tor"'} if status == 407 else {}
        return status, html, page("Abgewiesen", "<h1>Kein Zutritt</h1>"), headers
    return None


def small_table() -> bytes:
    """A table of numbers as a club's slider shows it: 384x480, see-through
    corners, letters ten pixels high."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGBA", (384, 480), (214, 232, 246, 255))
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 13)
    except OSError:
        font = ImageFont.load_default(13)
    rows = [
        ("Los", "Preis", "Wert"),
        ("71", "Kinokarten", "zwei Karten"),
        ("360", "Teeservice", "sechs Tassen"),
        ("2917", "Blumentopf", "mit Erde"),
        ("5206", "Werkzeugkoffer", "42 Teile"),
        ("3382", "Thermoskanne", "ein Liter"),
    ]
    for row, cells in enumerate(rows):
        for x, cell in zip((22, 90, 230), cells, strict=True):
            draw.text((x, 110 + row * 62), cell, fill=(40, 40, 40, 255), font=font)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def picture(lines: list[str]) -> bytes:
    """A picture with a few lines of text in it."""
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


def photo(width: int, height: int, kind: str, see_through: bool = False) -> bytes:
    """A picture without text: stripes, so that it does not compress to nothing."""
    from PIL import Image, ImageDraw

    image = Image.new("RGBA" if see_through else "RGB", (width, height), (0, 0, 0, 0) if see_through else "navy")
    draw = ImageDraw.Draw(image)
    for row in range(0, height, 8):
        draw.line([(0, row), (width, row + height // 7)], fill=(200, row % 255, 90), width=3)
    out = io.BytesIO()
    image.save(out, kind)
    return out.getvalue()


def pdf(lines: list[str]) -> bytes:
    """A one-page PDF with real text."""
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
        _files["/img/lose22-1.png"] = (
            "image/jpeg",
            picture(["Losnummer  Preis", "4127  Kinokarten", "0360  Teeservice"]),
        )
        _files["/img/lose22-2.png"] = (
            "image/png",
            picture(["Losnummer  Preis", "2917  Blumentopf", "5206  Werkzeug"]),
        )
        # As one real site serves it: a PNG called a JPEG, filled up with zeros.
        _files["/img/table-small"] = ("image/jpeg", small_table().ljust(262144, b"\0"))
        _files["/img/lose21-1.png"] = ("image/png", picture(["Losnummer  Preis", "0071  Fahrradlampe"]))
        _files["/img/lose21-2.png"] = ("image/png", picture(["Losnummer  Preis", "3382  Picknickkorb"]))
        _files["/doc/liste.pdf"] = (
            "application/pdf",
            pdf(["Mitgliederliste 2026", "Vorsitz: Ida Beispiel", "Kasse: Otto Muster"]),
        )
        _files["/download/liste.pdf"] = _files["/doc/liste.pdf"]
        _files["/doc/zahlen.csv"] = ("text/csv", "Monat;Betrag\nJanuar;120\nFebruar;95\n".encode())
        # Pictures a person may want to see, and things passed off as pictures.
        _files["/img/torte.jpg"] = ("image/jpeg", photo(1200, 800, "JPEG"))
        _files["/img/gross.png"] = ("image/png", photo(4200, 2800, "PNG"))
        _files["/img/glas.png"] = ("image/png", photo(600, 400, "PNG", see_through=True))
        _files["/img/quer.webp"] = ("image/webp", photo(640, 480, "WEBP"))
        _files["/img/punkt.png"] = ("image/png", photo(16, 16, "PNG"))
        _files["/img/zeichnung.jpg"] = (
            "image/jpeg",
            b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'><rect width='9' height='9'/></svg>",
        )
        _files["/img/seite.png"] = ("image/png", b"<!doctype html><html><script>alert(1)</script></html>")
        _files["/doc/gross.bin"] = ("application/octet-stream", b"x" * (3 * 1024 * 1024))
    return _files


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def _send(self, status: int, content_type: str, body: bytes, headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                # The visitor gave up waiting.
                pass

    def _cookies(self) -> dict:
        found = {}
        for part in (self.headers.get("Cookie") or "").split(";"):
            if "=" in part:
                key, _, value = part.strip().partition("=")
                found[key] = value
        return found

    def do_GET(self):
        self.server.seen.append(self.path)  # type: ignore[attr-defined]
        parsed = urlparse(self.path)
        path = parsed.path
        task_page = tasks.answer(path, parsed.query, self._cookies())
        mail_page = mail_link(path, parsed.query)
        if task_page is not None:
            status, content_type, body, headers = task_page
            self._send(status, content_type, body, headers)
        elif mail_page is not None:
            status, content_type, body, headers = mail_page
            self._send(status, content_type, body, headers)
        elif path == "/m/stumm":
            # The connection is taken and closed without a word.
            self.close_connection = True
        elif path == "/member":
            if self._cookies().get("session") != "ok-" + USER:
                self._send(302, "text/html", b"", {"Location": "/login"})
                return
            body = page(
                "Mitgliederbereich",
                f"<h1>Willkommen {USER}</h1><p>Nur für Mitglieder.</p><p id='t'></p>"
                "<script>if (!localStorage.getItem('token')) localStorage.setItem('token', 'tok-' + Date.now()); document.getElementById('t').textContent = 'Token ' + localStorage.getItem('token');</script>",
            )
            self._send(200, "text/html; charset=utf-8", body)
        elif path == "/slow":
            import time

            time.sleep(int(parse_qs(parsed.query).get("ms", ["500"])[0]) / 1000)
            name = parse_qs(parsed.query).get("name", ["x"])[0]
            self._send(200, "text/html; charset=utf-8", page(f"Langsam {name}", f"<h1>Langsame Seite {name}</h1>"))
        elif path == "/hang":
            # A page whose scripts wait for its style sheet.
            body = page(
                "Zähe Seite",
                "<link rel='stylesheet' href='/hang.css'><h1>Zähe Seite</h1>"
                "<p>Diese Seite zeigt ihren Inhalt sofort, ihre Knöpfe aber erst, wenn alles geladen ist.</p>"
                "<p id='out'>noch zu</p>"
                "<button id='b'>Aufmachen</button>"
                "<script>document.getElementById('b').onclick = () => "
                "{ document.getElementById('out').textContent = 'jetzt offen'; };</script>",
            )
            self._send(200, "text/html; charset=utf-8", body)
        elif path == "/hang.css":
            server = self.server
            if server.hangs > 0:  # type: ignore[attr-defined]
                # The file begins and never comes to an end.
                server.hangs -= 1  # type: ignore[attr-defined]
                self.send_response(200)
                self.send_header("Content-Type", "text/css")
                self.send_header("Content-Length", "50000")
                self.end_headers()
                self.wfile.write(b"h1 { color: #333; }\n")
                self.wfile.flush()
                server.let_go.wait(120)  # type: ignore[attr-defined]
            else:
                self._send(200, "text/css", b"h1 { color: #333; }\n")
        elif path == "/missing":
            self._send(
                404, "text/html; charset=utf-8", page("Nicht gefunden", "<h1>404</h1><p>Diese Seite gibt es nicht.</p>")
            )
        elif path.startswith("/item/"):
            self._send(200, "text/html; charset=utf-8", page("Angebot", f"<h1>Angebot {path[6:]}</h1>"))
        elif path in files():
            content_type, body = files()[path]
            headers = (
                {"Content-Disposition": 'attachment; filename="liste.pdf"'} if path.startswith("/download/") else {}
            )
            self._send(200, content_type, body, headers)
        elif path in PAGES:
            self._send(200, "text/html; charset=utf-8", PAGES[path])
        else:
            self._send(404, "text/html; charset=utf-8", page("Nicht gefunden", "<h1>404</h1>"))

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        form = parse_qs(self.rfile.read(length).decode("utf-8"))
        self.server.posted.append({k: v[0] for k, v in form.items()})  # type: ignore[attr-defined]
        task_page = tasks.posted(urlparse(self.path).path)
        if task_page is not None:
            status, content_type, body, headers = task_page
            self._send(status, content_type, body, headers)
        elif (
            self.path == "/login"
            and form.get("user", [""])[0] in (USER, USER + "@example.org")
            and form.get("password", [""])[0] == PASSWORD
        ):
            self._send(
                302,
                "text/html",
                b"",
                {"Location": "/member", "Set-Cookie": f"session=ok-{USER}; Path=/; Max-Age=86400"},
            )
        else:
            self._send(
                200,
                "text/html; charset=utf-8",
                PAGES["/login"].replace(
                    b"<h1>Anmelden</h1>", b"<h1>Anmelden</h1><p class='err'>Benutzername oder Passwort falsch.</p>"
                ),
            )


class Site:
    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self.server = ThreadingHTTPServer((host, port), Handler)
        self.server.seen = []  # type: ignore[attr-defined]
        self.server.posted = []  # type: ignore[attr-defined]
        # How many of the next requests for /hang.css never come to an end.
        self.server.hangs = 0  # type: ignore[attr-defined]
        self.server.let_go = threading.Event()  # type: ignore[attr-defined]
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def seen(self) -> list:
        return self.server.seen  # type: ignore[attr-defined]

    @property
    def posted(self) -> list:
        return self.server.posted  # type: ignore[attr-defined]

    def hang(self, times: int) -> None:
        self.server.hangs = times  # type: ignore[attr-defined]

    def stop(self) -> None:
        self.server.let_go.set()  # type: ignore[attr-defined]
        self.server.shutdown()


class ProxyHandler(BaseHTTPRequestHandler):
    """Selu's proxy, as far as a browser sees it: plain HTTP requests with
    the whole address, let through only with the token."""

    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def _allowed(self) -> bool:
        expected = "Basic " + base64.b64encode(f"{PROXY_USER}:{PROXY_PASSWORD}".encode()).decode()
        self.server.methods.append(self.command)  # type: ignore[attr-defined]
        if self.headers.get("Proxy-Authorization") == expected:
            host = (
                urlparse("//" + self.path).hostname if self.command == "CONNECT" else urlparse(self.path).hostname
            ) or ""
            if host not in self.server.refused:  # type: ignore[attr-defined]
                return True
            # A site this Selu does not let its skills reach.
            body = b"<html><body><h1>403 Forbidden</h1></body></html>"
            self.send_response(403)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return False
        self.send_response(407)
        self.send_header("Proxy-Authenticate", 'Basic realm="selu"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def do_CONNECT(self):
        """A tunnel, as for https: whatever host is asked for, the bytes go
        to the stand-in site."""
        if not self._allowed():
            return
        import select
        import socket

        self.server.through.append("CONNECT " + self.path)  # type: ignore[attr-defined]
        upstream = socket.create_connection(("127.0.0.1", self.server.site_port), timeout=10)  # type: ignore[attr-defined]
        self.send_response(200, "Connection established")
        self.end_headers()
        pair = [self.connection, upstream]
        try:
            while True:
                ready, _, _ = select.select(pair, [], [], 15)
                if not ready:
                    break
                done = False
                for sock in ready:
                    data = sock.recv(65536)
                    if not data:
                        done = True
                        break
                    (upstream if sock is self.connection else self.connection).sendall(data)
                if done:
                    break
        except OSError:
            pass
        finally:
            upstream.close()

    def do_GET(self):
        if not self._allowed():
            return
        parsed = urlparse(self.path)
        self.server.through.append(parsed.hostname + parsed.path)  # type: ignore[attr-defined]
        target = f"http://127.0.0.1:{self.server.site_port}{parsed.path}"  # type: ignore[attr-defined]
        try:
            direct = build_opener(NoProxy({}))
            with direct.open(
                Request(target, headers={"Cookie": self.headers.get("Cookie") or ""}), timeout=10
            ) as answer:
                body = answer.read()
                status, content_type = answer.status, answer.headers.get("Content-Type") or "text/html"
        except Exception:
            body, status, content_type = b"gone", 502, "text/plain"
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Proxy:
    def __init__(self, site_port: int) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), ProxyHandler)
        self.server.site_port = site_port  # type: ignore[attr-defined]
        self.server.through = []  # type: ignore[attr-defined]
        self.server.methods = []  # type: ignore[attr-defined]
        self.server.refused = set()  # type: ignore[attr-defined]
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def through(self) -> list:
        return self.server.through  # type: ignore[attr-defined]

    def refuse(self, host: str) -> None:
        self.server.refused.add(host)  # type: ignore[attr-defined]

    def stop(self) -> None:
        self.server.shutdown()
