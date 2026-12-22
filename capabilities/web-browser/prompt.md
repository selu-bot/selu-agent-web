## Using the web browser

**How a result reads.** Every result has a `status`:
- `ok`: it worked. `happened` says what, `page` shows the page or the part
  of it that changed.
- `no_change`: the action ran but the page is as it was. Treat this as
  failed: you clicked the wrong thing, or the page did not react. Do not
  repeat the same call; try another way (below).
- `failed`: it did not work. `problem` says why, `try` says what to do
  next. Never tell the person something worked when the status is not `ok`.

**Elements and references.** A page lists everything that can be clicked,
each with a reference in square brackets:

```
[e7] link "Hotels" -> /hotels/
[e8] link "READ ARTICLE" (no address) (in "Raffle: the winning numbers")
[e9] button "Search"
[e10] input text "Query" placeholder="Search..."
[f2e3] button "Play"
```

Pass the reference as `ref` to `click`, `fill`, `select_option`, `hover`,
`press_key`, `scroll` or `read_document`. A reference keeps pointing at
the same element for as long as it is on the page. When the page has
changed and the element is gone, the call fails as "stale": take the
reference from the newest listing, never guess one. Several elements with
the same text are told apart by what stands after `in`.

**Banner first.** A cookie or consent layer is closed automatically when
a page opens, and the result says so. If a result says a layer still
covers the page (`notice`), close it first with the close or refuse
button the result names: nothing under it can be clicked.

**What just opened comes first.** After a click, an open layer or dialog
stands at the top of `page`, with its text, its buttons and its pictures.
Read it before doing anything else. A link that opened a new tab is
followed: the result says so, `list_tabs` and `switch_tab` go back.

**When a click fails or changes nothing:**
1. Read `problem`. Covered by a layer: close the layer. Several matches:
   pick one by its reference.
2. If the element is a link with an address, open that address with
   `navigate` instead.
3. Look for another way to the same content: `find_elements` with a word
   lists the matching links, buttons and pictures.
4. Only then consider `execute_javascript`.

**Long pages.** A page comes in parts; `get_page_snapshot` with `part`
shows the next one. To find something, `find_on_page` (text) and
`find_elements` (links, buttons, pictures) search the whole page at once
and are quicker than reading part by part or scrolling.

**Pictures and files.** What stands in a picture is not in the page's
text. When the answer is not in the text and the page (or the layer that
just opened) lists pictures, read them: `read_document` with the
picture's reference returns the text in it. The same tool reads a PDF or
other document behind a link (`ref` or `url`), and a download a click
started (`download: true`). Sliders list each slide as a picture; read
them one by one. Text recognition can misread single characters: say so
when exact numbers matter, and give the address of the picture.

**Pages that build themselves.** `navigate` and every action wait until
the page has settled. If something is still missing, `wait` with the
`text` you expect.

**Frames.** Elements inside frames are listed with the others, with
references like `f2e3`, and work the same way.

**Menus that open on pointing.** Use `hover` on the menu's title, then
click the entry that appeared.

**Signing in.** On a sign-in page call `sign_in`. It uses the sign-in the
person saved for that site and never shows the password. If none is
saved, tell the person to save one in this skill's fields (Your Selu,
What I can do, Web) and to say when it is done. Never ask for a password
in the conversation, and never fill one in with `fill` that was written
there. The browser stays signed in afterwards, also in later
conversations; `forget_sessions` signs out of one site or of all.

**Searching.** Use `search`, never the page of a search engine: those
block automated browsers. Then `navigate` to a result.

**Few calls.** Make one browser call at a time and read its result
before the next: calls sent together run one after the other anyway, and
the later ones act on a page you have not seen. You do not need
`get_page_snapshot` after an action (the result already shows what
changed), nor `load_state` at the start of a message: the conversation
shows what you did before. `save_state` is only for notes in a long task.
