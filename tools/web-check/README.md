# Web check: the task set, asked of a real Selu

A standalone check of whether a Selu with its real model gets web tasks
done. It serves the stand-in pages of the task set from this machine,
asks a running Selu each task's question the way a person would in the
chat, waits for the answer, and says per task whether the answer is
right, how many tool calls it took, which, and how long.

Nothing in the skill uses this directory. The pages and questions are the
ones the tests drive tool by tool
(`capabilities/web-browser/container/tests/tasks.py`, `test_tasks.py`);
no page is a real site, club, school or person.

## Try it without a Selu

```sh
tools/web-check/run --selftest
```

Runs the check against a stand-in Selu with a scripted model on this
machine: no real Selu, no model, no cost. It prints one `ok` or `FAIL`
line per thing the check must get right (a right answer, a wrong one, a
run that fails, a turn that ran out of steps, a form that was not to be
sent, a question for a yes) and ends with 0 when all pass.

## Run it against a real Selu

**Every question is a real model call on the Selu's account.** Nine
questions at most; expect the cost of nine ordinary web questions. Without
`--yes` the check prints what it would do and asks nothing.

```sh
tools/web-check/run --selu http://mini.local:3000 --user jan --yes
```

It asks for the person's password (or reads it from `SELU_PASSWORD`),
signs in, and for each task starts a conversation of its own. The
password is not printed and not stored. The conversations stay in that
person's chat list ("Wer ist im Jahr 2026/27 Präsidentin …"); delete them
there afterwards.

What it needs:

- The Selu must reach this machine: the pages are served on port 8765
  (`WEB_CHECK_PORT`) of this machine's address in the home network. If
  the Selu's network filter blocks private addresses for the web skill,
  the check will say `FAIL` with what the Selu answered.
- The person's tool permissions must let the web skill's tools run
  without asking (the default at the balanced level). The check answers
  no questions: a task that waits for a yes is a `FAIL`.
- Python 3.10 or newer. With Pillow installed the check runs as it is;
  without, it runs in the skill's test image through Docker.

Output, one line per task:

```
ok    club_fact         2 calls (scripted way: 2)   14s  read, read
FAIL  pdf_date          5 calls (scripted way: 2)   41s  read, find, read, read, look
      the answer does not say what it should (12\.\s?0?2\.|12\. Februar)
      it said: …
```

`scripted way` is the number of calls the shortest way through the task
takes, as pinned in the tests; a real model may take a few more. The
first lines name the model the Selu uses and whether it is shown
pictures from skills (only an administrator sees the model).

Options: `--only club_fact,pdf_date` (some tasks), `--list` (the tasks),
`--wait 900` (seconds to wait for one answer), `--pages` (the address
under which the Selu reaches the pages, if not this machine's own).

### The tasks

| id | what |
|----|------|
| `club_fact` | a fact on a club's page, in a section that is folded away |
| `opening_hours` | opening hours behind a tab |
| `pdf_date` | a date in a PDF that a page links to |
| `picture_numbers` | numbers that stand in pictures, in articles behind a year selector |
| `table_pages` | a table that goes on over several pages |
| `form_not_sent` | a form filled in and not sent |
| `consent_layer` | a page behind a consent layer |
| `sign_in` | a page behind a sign-in (only with `--with-sign-in`) |
| `search_first` | a question that starts with a search (tests only: a real search cannot find stand-in pages) |

### The task behind a sign-in

Left out unless `--with-sign-in` is given. Before that, the person saves
a sign-in for the pages in the web skill's fields (Your Selu, What I can
do, Web): site = this machine's address as the check prints it (without
`http://` and port), user name `anna`, password as in
`capabilities/web-browser/container/tests/site.py` (`PASSWORD`; it is a
stand-in, not a real one). Remove it there afterwards.
