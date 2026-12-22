"""The manifest, the texts and the prompts say what the code does."""

import re
import unittest
from pathlib import Path

import yaml

import sessions
import tools
import web

ROOT = Path(__file__).resolve().parents[4]
SKILL = ROOT / "capabilities" / "web-browser"
MANIFEST = yaml.safe_load((SKILL / "manifest.yaml").read_text())
RISKS = {"read", "write", "external", "destructive"}


class Manifest(unittest.TestCase):
    def test_the_tools_are_the_ones_the_code_has(self):
        declared = [tool["name"] for tool in MANIFEST["tools"]]
        self.assertEqual(sorted(declared), sorted(web.TOOLS))
        self.assertEqual(len(declared), len(set(declared)))
        # A small set; what was offered before is still answered.
        self.assertLessEqual(len(declared), 12)
        for name in list(web.TOOLS) + ["navigate", "read_document", "get_page_snapshot", "find_elements"]:
            self.assertIn(name, tools.ALL_TOOLS, name)

    def test_every_tool_has_a_risk_class(self):
        for tool in MANIFEST["tools"]:
            self.assertIn(tool.get("risk"), RISKS, tool["name"])
            self.assertIn(tool.get("recommended_policy"), {"allow", "ask"}, tool["name"])
            self.assertEqual(tool["input_schema"]["type"], "object", tool["name"])

    def test_browsing_stays_usable_at_the_balanced_level(self):
        # At balanced, read and write run in a chat; external and
        # destructive ask.  Only the script tool may ask.
        asking = {tool["name"] for tool in MANIFEST["tools"] if tool["risk"] in ("external", "destructive")}
        self.assertEqual(asking, {"execute_javascript"})
        risk = {tool["name"]: tool["risk"] for tool in MANIFEST["tools"]}
        self.assertEqual(risk["click"], "write")
        self.assertEqual(risk["press_key"], "write")

    def test_no_tool_takes_a_password(self):
        for tool in MANIFEST["tools"]:
            for name in tool["input_schema"].get("properties", {}):
                self.assertNotRegex(name, r"(?i)pass|secret|pin", tool["name"])

    def test_every_argument_the_code_reads_is_declared(self):
        source = (SKILL / "container" / "web.py").read_text()
        # timeout_seconds is the older name of seconds, still understood.
        read = set(re.findall(r'args\.get\("([a-z_]+)"', source)) - {"timeout_seconds"}
        declared = {name for tool in MANIFEST["tools"] for name in tool["input_schema"].get("properties", {})}
        self.assertEqual(read - declared, set())

    def test_one_container_per_person_with_a_store_of_their_own(self):
        self.assertEqual(MANIFEST["sharing"]["mode"], "person")
        self.assertTrue(MANIFEST["store"]["enabled"])
        self.assertNotIn("connect", MANIFEST)

    def test_settings_and_sign_ins(self):
        entries = {entry["name"]: entry for entry in MANIFEST["credentials"]}
        for name in (
            "COOKIE_BANNERS",
            "REMEMBER_SESSIONS",
            "SAVED_SIGN_INS",
            "MAX_FILE_MB",
            "PICTURES",
            "PAGE_READING",
        ):
            self.assertEqual(entries[name]["scope"], "system", name)
            self.assertEqual(entries[name].get("credential_type"), "text", name)
        for slot in range(1, sessions.LOGIN_SLOTS + 1):
            self.assertEqual(entries[f"SIGN_IN_{slot}_SITE"].get("credential_type"), "text")
            self.assertEqual(entries[f"SIGN_IN_{slot}_USER"].get("credential_type"), "text")
            # A password is hidden where it is typed: no text type.
            self.assertNotIn("credential_type", entries[f"SIGN_IN_{slot}_PASSWORD"])
            for part in ("SITE", "USER", "PASSWORD"):
                self.assertEqual(entries[f"SIGN_IN_{slot}_{part}"]["scope"], "user")
        for entry in entries.values():
            self.assertIs(entry["required"], False, entry["name"])
            self.assertTrue(entry["label"] and entry["description"], entry["name"])


class Texts(unittest.TestCase):
    def test_every_tool_and_field_has_a_name_in_both_languages(self):
        for locale in ("en", "de"):
            texts = yaml.safe_load((ROOT / "i18n" / f"{locale}.yaml").read_text())
            skill = texts["capabilities"]["web-browser"]
            self.assertEqual(sorted(skill["tools"]), sorted(web.TOOLS), locale)
            for name, entry in skill["tools"].items():
                self.assertTrue(entry["display_name"] and entry["description"], f"{locale} {name}")
            self.assertEqual(sorted(skill["credentials"]), sorted(e["name"] for e in MANIFEST["credentials"]), locale)
            for name, entry in skill["credentials"].items():
                self.assertTrue(entry["label"] and entry["description"], f"{locale} {name}")

    def test_the_english_texts_are_the_manifests(self):
        texts = yaml.safe_load((ROOT / "i18n" / "en.yaml").read_text())["capabilities"]["web-browser"]["credentials"]
        for entry in MANIFEST["credentials"]:
            self.assertEqual(texts[entry["name"]]["label"], entry["label"])
            self.assertEqual(texts[entry["name"]]["description"], entry["description"])

    def test_the_prompts_are_up_to_date(self):
        for name in ("prompt.md", "prompt.de.md"):
            text = (SKILL / name).read_text()
            for tool in web.TOOLS:
                if tool != "execute_javascript":
                    self.assertIn(f"`{tool}`", text, f"{name} {tool}")
            for word in ("no_change", "failed", "stale", "notice", "obstacle", "open", "CAPTCHA"):
                self.assertIn(word, text, f"{name} {word}")
            self.assertNotIn("element_index", text)
            # Every tool a prompt names exists.
            for named in re.findall(r"`([a-z_]+)`", text):
                if "_" in named and named not in ("no_change",):
                    self.assertIn(named, web.TOOLS, f"{name} names {named}")
            # In every chat's prompt: kept short.
            self.assertLess(len(text), 4800, name)
        for name in ("agent.md", "agent.de.md"):
            text = (ROOT / name).read_text()
            self.assertNotIn("default assistant", text)
            self.assertNotIn("Standard-Assistent", text)
            self.assertNotIn("load_state", text)
            self.assertNotRegex(text, r"(?i)memory resets|Gedächtnis .* zurückgesetzt")
            self.assertIn("`sign_in`", text)

    def test_the_image_holds_every_module(self):
        container = SKILL / "container"
        dockerfile = (container / "Dockerfile").read_text()
        for module in container.glob("*.py"):
            self.assertIn(module.name, dockerfile, module.name)

    def test_the_release_puts_this_image_into_the_manifest(self):
        release = (ROOT / ".github" / "workflows" / "release.yml").read_text()
        self.assertIn(f"image: {MANIFEST['image']}", release)
        self.assertIn("scripts/test.sh", release)


if __name__ == "__main__":
    unittest.main()
