"""Sign-ins without a password in the conversation, and sessions that
are still there after the container stopped."""

import json
import os
import tempfile
import unittest

import sessions
from tests import harness
from tests.harness import call, new_thread, refs, store_context
from tests.site import PASSWORD, USER

KEY_ANNA = b"a" * 32
KEY_BEN = b"b" * 32


def tearDownModule():
    harness.shutdown()


def saved(site: str = "127.0.0.1", user: str = USER, password: str = PASSWORD) -> dict:
    return {"SIGN_IN_1_SITE": site, "SIGN_IN_1_USER": user, "SIGN_IN_1_PASSWORD": password}


class SignIn(unittest.TestCase):
    def setUp(self):
        self.t = new_thread()
        self.url = harness.site().url
        harness.site().posted.clear()

    def tearDown(self):
        call("forget_sessions", self.t, all=True)

    def test_the_saved_sign_in_is_typed_and_never_told(self):
        call("navigate", self.t, config=saved(), url=self.url + "/login")
        result = call("sign_in", self.t, config=saved())
        self.assertEqual(result["status"], "ok", result)
        self.assertIn(f"Willkommen {USER}", result["page"])
        self.assertIn("Signed in to 127.0.0.1 as anna", result["happened"])
        self.assertNotIn(PASSWORD, json.dumps(result))
        # It did reach the site.
        self.assertEqual(harness.site().posted[-1], {"user": USER, "password": PASSWORD})

    def test_no_sign_in_saved_for_this_site(self):
        call("navigate", self.t, url=self.url + "/login")
        result = call("sign_in", self.t)
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("No sign-in is saved", result["problem"])
        self.assertIn("Do not ask for a password in the conversation", result["try"])
        self.assertEqual(harness.site().posted, [])

    def test_a_sign_in_is_only_typed_into_its_own_site(self):
        config = saved(site="bank.example")
        call("navigate", self.t, config=config, url=self.url + "/login")
        result = call("sign_in", self.t, config=config)
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("only ever typed into its own site", result["problem"])
        self.assertEqual(harness.site().posted, [])
        self.assertNotIn(PASSWORD, json.dumps(result))

    def test_a_page_without_a_sign_in_form(self):
        call("navigate", self.t, config=saved(), url=self.url + "/page2")
        result = call("sign_in", self.t, config=saved())
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("no sign-in form", result["problem"])

    def test_a_refused_sign_in_is_not_ok(self):
        config = saved(password="falsch-und-lang")
        call("navigate", self.t, config=config, url=self.url + "/login")
        result = call("sign_in", self.t, config=config)
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("still shows its sign-in form", result["problem"])
        self.assertIn("falsch", result["page"])
        self.assertNotIn("falsch-und-lang", json.dumps(result))

    def test_a_form_that_asks_for_the_name_first(self):
        config = saved(user=USER + "@example.org")
        call("navigate", self.t, config=config, url=self.url + "/login-steps")
        result = call("sign_in", self.t, config=config)
        self.assertEqual(result["status"], "ok", result)
        self.assertIn(f"Willkommen {USER}", result["page"])

    def test_switched_off(self):
        config = dict(saved(), SAVED_SIGN_INS="off")
        call("navigate", self.t, config=config, url=self.url + "/login")
        result = call("sign_in", self.t, config=config)
        self.assertEqual(result["status"], "failed")
        self.assertIn("switched off", result["problem"])

    def test_what_is_typed_into_a_password_field_is_not_repeated(self):
        page = call("navigate", self.t, url=self.url + "/login")["page"]
        result = call("fill", self.t, ref=refs(page, "Passwort")[0], value="mein-geheimnis")
        self.assertEqual(result["status"], "ok", result)
        self.assertNotIn("mein-geheimnis", json.dumps(result))
        snapshot = call("get_page_snapshot", self.t)["page"]
        self.assertNotIn("mein-geheimnis", snapshot)
        self.assertIn('value="(hidden)"', snapshot)

    def test_a_saved_password_never_leaves_in_any_result(self):
        # Even when a page shows it.
        config = saved()
        call("navigate", self.t, config=config, url=self.url + "/page2")
        result = call("execute_javascript", self.t, config=config, script=f"return 'the password is {PASSWORD}'")
        self.assertNotIn(PASSWORD, json.dumps(result))


class Remembered(unittest.TestCase):
    def setUp(self):
        self.url = harness.site().url
        self.store = tempfile.mkdtemp(prefix="store-")
        self.anna = store_context(self.store, KEY_ANNA)

    def sign_in(self, on, context: bytes, config: dict | None = None) -> str:
        t = new_thread()
        config = dict(saved(), **(config or {}))
        call("navigate", t, on=on, context=context, config=config, url=self.url + "/login")
        result = call("sign_in", t, on=on, context=context, config=config)
        self.assertEqual(result["status"], "ok", result)
        token = call("find_on_page", t, on=on, context=context, query="/Token tok-\\d+/")["passages"][0]
        return token.split("Token ")[1].split()[0]

    def member(self, on, context: bytes = b"", config: dict | None = None) -> str:
        return call("navigate", new_thread(), on=on, context=context, config=config, url=self.url + "/member")["page"]

    def test_a_sign_in_is_still_there_after_the_container_stopped(self):
        first = harness.fresh_servicer()
        token = self.sign_in(first, self.anna)
        first.shutdown()

        blob = open(os.path.join(self.store, sessions.STATE_FILE), "rb").read()
        self.assertNotIn(b"session", blob)
        self.assertNotIn(b"ok-anna", blob)

        second = harness.fresh_servicer()
        try:
            page = self.member(second, self.anna)
            self.assertIn(f"Willkommen {USER}", page)
            # What the site kept in the browser is back as well.
            self.assertIn(f"Token {token}", page)
        finally:
            second.shutdown()

    def test_it_is_kept_while_the_container_runs_too(self):
        first = harness.fresh_servicer()
        try:
            self.sign_in(first, self.anna)
            first.loop.run(wait_for_save(first))
            self.assertTrue(os.path.exists(os.path.join(self.store, sessions.STATE_FILE)))
        finally:
            first.shutdown()

    def test_nobody_else_gets_it(self):
        first = harness.fresh_servicer()
        self.sign_in(first, self.anna)
        # A call with another person's key is refused by this container.
        refused = call("get_page_snapshot", new_thread(), on=first, context=store_context(self.store, KEY_BEN))
        self.assertIn("somebody else", refused["grpc_error"])
        first.shutdown()

        # Another person's container, even on the same files, opens nothing.
        bens = harness.fresh_servicer()
        try:
            page = self.member(bens, store_context(self.store, KEY_BEN))
            self.assertNotIn("Willkommen", page)
            self.assertIn("Anmelden", page)
        finally:
            bens.shutdown()

    def test_without_a_store_nothing_is_kept(self):
        first = harness.fresh_servicer()
        self.sign_in(first, b"")
        first.shutdown()
        self.assertEqual(os.listdir(self.store), [])
        second = harness.fresh_servicer()
        try:
            self.assertNotIn("Willkommen", self.member(second))
        finally:
            second.shutdown()

    def test_remembering_can_be_switched_off(self):
        first = harness.fresh_servicer()
        self.sign_in(first, self.anna)
        first.shutdown()
        self.assertTrue(os.path.exists(os.path.join(self.store, sessions.STATE_FILE)))
        off = {"REMEMBER_SESSIONS": "off"}
        second = harness.fresh_servicer()
        try:
            self.assertNotIn("Willkommen", self.member(second, self.anna, off))
            self.assertFalse(os.path.exists(os.path.join(self.store, sessions.STATE_FILE)))
        finally:
            second.shutdown()

    def test_forgetting_one_site(self):
        first = harness.fresh_servicer()
        self.sign_in(first, self.anna)
        t = new_thread()
        other = call("forget_sessions", t, on=first, context=self.anna, site="example.org")
        self.assertEqual(other["status"], "ok", other)
        self.assertIn(f"Willkommen {USER}", self.member(first, self.anna))
        result = call("forget_sessions", t, on=first, context=self.anna, site=self.url + "/irgendwo")
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("127.0.0.1", result["happened"])
        self.assertNotIn("Willkommen", self.member(first, self.anna))
        first.shutdown()
        second = harness.fresh_servicer()
        try:
            self.assertNotIn("Willkommen", self.member(second, self.anna))
        finally:
            second.shutdown()

    def test_forgetting_everything(self):
        first = harness.fresh_servicer()
        self.sign_in(first, self.anna)
        t = new_thread()
        self.assertEqual(call("forget_sessions", t, on=first, context=self.anna)["status"], "failed")
        self.assertEqual(call("forget_sessions", t, on=first, context=self.anna, all=True)["status"], "ok")
        self.assertFalse(os.path.exists(os.path.join(self.store, sessions.STATE_FILE)))
        self.assertNotIn("Willkommen", self.member(first, self.anna))
        first.shutdown()


async def wait_for_save(servicer) -> None:
    import asyncio

    for _ in range(40):
        if not servicer.browser._dirty:
            return
        await asyncio.sleep(0.25)


class Rules(unittest.TestCase):
    def test_sites(self):
        self.assertEqual(sessions.site_of("https://www.Example.com/login?x=1"), "example.com")
        self.assertEqual(sessions.site_of("example.com"), "example.com")
        self.assertEqual(sessions.site_of(""), "")
        self.assertTrue(sessions.host_matches("mein.example.com", "example.com"))
        self.assertTrue(sessions.host_matches("www.example.com", "https://example.com/"))
        self.assertFalse(sessions.host_matches("evil-example.com", "example.com"))
        self.assertFalse(sessions.host_matches("example.com.evil.net", "example.com"))
        self.assertFalse(sessions.host_matches("example.com", "mein.example.com"))

    def test_cookies_of_a_site(self):
        self.assertTrue(sessions.cookie_matches({"domain": ".example.com"}, "example.com"))
        self.assertTrue(sessions.cookie_matches({"domain": "shop.example.com"}, "example.com"))
        self.assertTrue(sessions.cookie_matches({"domain": ".example.com"}, "shop.example.com"))
        self.assertFalse(sessions.cookie_matches({"domain": "example.org"}, "example.com"))
        self.assertFalse(sessions.cookie_matches({"domain": "com"}, "example.com"))

    def test_saved_sign_ins(self):
        config = {
            "SIGN_IN_1_SITE": "https://www.verein.example/login",
            "SIGN_IN_1_USER": " anna ",
            "SIGN_IN_1_PASSWORD": "eins",
            "SIGN_IN_2_SITE": "mein.verein.example",
            "SIGN_IN_2_PASSWORD": "zwei",
            "SIGN_IN_3_SITE": "ohne-passwort.example",
        }
        found = sessions.logins(config)
        self.assertEqual(
            [(entry.site, entry.user) for entry in found], [("verein.example", "anna"), ("mein.verein.example", "")]
        )
        # The closest site wins.
        self.assertEqual(sessions.login_for(config, "mein.verein.example").password, "zwei")
        self.assertEqual(sessions.login_for(config, "www.verein.example").password, "eins")
        self.assertIsNone(sessions.login_for(config, "anderswo.example"))

    def test_the_file_opens_only_with_its_key(self):
        directory = tempfile.mkdtemp(prefix="store-")
        anna = sessions.store_access(store_context(directory, KEY_ANNA))
        ben = sessions.store_access(store_context(directory, KEY_BEN))
        self.assertNotEqual(anna.owner, ben.owner)
        state = {
            "cookies": [{"name": "s", "value": "geheim", "domain": "x.example", "path": "/"}],
            "origins": {"https://x.example": [["k", "v"]]},
        }
        self.assertTrue(sessions.SessionFile(anna).save(state))
        self.assertEqual(sessions.SessionFile(anna).load(), state)
        self.assertEqual(sessions.SessionFile(ben).load(), {"cookies": [], "origins": {}})
        self.assertNotIn(b"geheim", open(os.path.join(directory, sessions.STATE_FILE), "rb").read())
        sessions.SessionFile(anna).clear()
        self.assertEqual(sessions.SessionFile(anna).load(), {"cookies": [], "origins": {}})

    def test_a_call_without_a_usable_key_has_no_store(self):
        self.assertIsNone(sessions.store_access(b""))
        self.assertIsNone(sessions.store_access(b"{}"))
        self.assertIsNone(sessions.store_access(b'{"store": {"key": "kurz"}}'))
        self.assertIsNone(sessions.store_access(b"not json"))


if __name__ == "__main__":
    unittest.main()
