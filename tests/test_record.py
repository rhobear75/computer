"""Tests for compiling a redacted computer recording into a reviewable skill."""

import json
import re
import unittest

from rhobear_computer.record import record_to_skill, redact, redact_text, redact_url


# A YAML reader resolves some unquoted scalars as non-strings (ints, floats, bools,
# timestamps); frontmatter values must be emitted so they always read back as strings.
_YAML_NON_STRING_SCALAR = re.compile(
    r"([-+]?\d[\d_]*)"
    r"|([-+]?0[xbo][0-9a-fA-F_]+)"
    r"|([-+]?(?:\d[\d_]*\.\d[\d_]*|\.\d[\d_]*|\d[\d_]*\.)(?:[eE][-+]?\d+)?)"
    r"|([-+]?\d+(?::[0-5]?\d)+(?:\.\d*)?)"
    r"|(\.(?:inf|nan))"
    r"|(\d{4}-\d{1,2}-\d{1,2}(?:[Tt ].*)?)",
    re.IGNORECASE,
)
_RESERVED_WORDS = {"null", "~", "true", "false", "yes", "no", "on", "off", "y", "n"}


def _navigate_events():
    return [{"t": 1, "kind": "navigate", "url": "https://example.com/"}]


def _assert_frontmatter_string(test, skill_md, key, expected):
    """Parse one frontmatter value the way a YAML reader would and require a string."""
    lines = skill_md.split("\n")
    test.assertEqual(lines[0], "---")
    raw = None
    for line in lines[1 : lines.index("---", 1)]:
        name, marker, value = line.partition(": ")
        if marker and name == key:
            raw = value
    test.assertIsNotNone(raw, f"frontmatter has no {key} line")
    parsed = json.loads(raw) if raw.startswith('"') else raw
    test.assertEqual(parsed, expected)
    if not raw.startswith('"'):
        test.assertIsNone(
            _YAML_NON_STRING_SCALAR.fullmatch(raw),
            f"{raw!r} would be parsed as a non-string YAML scalar",
        )
        test.assertNotIn(raw.lower(), _RESERVED_WORDS)
    return parsed


class RecordTests(unittest.TestCase):
    def test_typed_password_and_query_values_are_redacted(self):
        events = [
            {"t": 1, "kind": "focus", "app": "Chrome", "window": "Sign in"},
            {"t": 2, "kind": "navigate", "url": "https://app.example.com/login?token=abc123&next=/home"},
            {"t": 3, "kind": "type", "target": {"role": "textbox", "name": "Password", "selector": "#pw"},
             "text": "hunter2-hunter2"},
            {"t": 4, "kind": "click", "target": {"role": "button", "name": "Sign in",
                                                       "selector": "button[type=submit]"}},
        ]

        result = record_to_skill(events, title="Sign in to Example", app="Chrome")

        self.assertNotIn("hunter2", result["skill_md"])
        self.assertIn("{{REDACTED:credential}}", result["skill_md"])
        self.assertNotIn("abc123", result["skill_md"])
        self.assertIn("credential", [item["kind"] for item in result["redactions"]])
        self.assertIn("query", [item["kind"] for item in result["redactions"]])

    def test_keys_emails_phones_and_card_numbers_are_redacted_by_shape(self):
        sk_key = "sk-" + "live-" + "abcdefghijklmnopqrstuvwxyz"
        ghp_key = "ghp_" + "abcdefghijklmnopqrstuvwxyz" + "01"
        cases = [
            (sk_key, "{{REDACTED:key}}", "key"),
            (ghp_key, "{{REDACTED:key}}", "key"),
            ("write to robert@rhobear.ai", "{{REDACTED:email}}", "email"),
            ("call 214-813-9420", "{{REDACTED:phone}}", "phone"),
            ("card 4242 4242 4242 4242", "{{REDACTED:number}}", "card"),
        ]
        secrets = {
            "key": sk_key,
            "email": "robert@rhobear.ai",
            "phone": "214-813-9420",
            "card": "4242 4242 4242 4242",
        }

        for text, token, kind in cases:
            with self.subTest(kind=kind):
                result = redact_text(text)
                self.assertIn(kind, [item["kind"] for item in result["redactions"]])
                self.assertNotIn(secrets[kind], result["text"])
                self.assertIn(token, result["text"])
                stored = json.dumps(result)
                self.assertNotIn(secrets[kind], stored)
                self.assertIn(token, stored)

    def test_split_typing_is_redacted_across_the_whole_run_in_json_and_skill(self):
        sk_key = "sk-" + "live-" + "abcdefghijklmnopqrstuvwxyz"
        ghp_key = "ghp_" + "abcdefghijklmnopqrstuvwxyz" + "01"
        cases = [
            (["alice@", "example.com"], "alice@example.com", "{{REDACTED:email}}", "email"),
            (["sk-", "live-abcdefghijklmnopqrstuvwxyz"], sk_key, "{{REDACTED:key}}", "key"),
            (["ghp_", "abcdefghijklmnopqrstuvwxyz01"], ghp_key, "{{REDACTED:key}}", "key"),
            (["4242 4242", " 4242 4242"], "4242 4242 4242 4242", "{{REDACTED:number}}", "card"),
        ]

        for fragments, secret, token, kind in cases:
            with self.subTest(kind=kind):
                events = [
                    {"t": 1, "kind": "click", "target": {"role": "textbox", "selector": "#q"}},
                    {"t": 2, "kind": "type", "target": {"role": "textbox", "selector": "#q"},
                     "text": fragments[0]},
                    {"t": 3, "kind": "type", "target": {"role": "textbox", "selector": "#q"},
                     "text": fragments[1]},
                ]

                result = record_to_skill(events, title="Split typing")

                stored = json.dumps(events)
                self.assertNotIn(secret, stored)
                for fragment in fragments:
                    self.assertNotIn(fragment, stored)
                self.assertNotIn(secret, result["skill_md"])
                self.assertIn(token, result["skill_md"])
                self.assertIn(kind, [item["kind"] for item in result["redactions"]])

    def test_split_typing_stays_one_run_across_frames_and_repeated_focus(self):
        events = [
            {"t": 1, "kind": "focus", "app": "Chrome", "window": "Sign in"},
            {"t": 2, "kind": "click", "target": {"role": "textbox", "selector": "#q"}},
            {"t": 3, "kind": "type", "target": {"role": "textbox", "selector": "#q"}, "text": "alice@"},
            {"t": 4, "kind": "frame", "path": "frames/0004.png"},
            {"t": 5, "kind": "focus", "app": "Chrome", "window": "Sign in"},
            {"t": 6, "kind": "type", "target": {"role": "textbox", "selector": "#q"}, "text": "example.com"},
        ]

        result = record_to_skill(events, title="Split across frames")

        stored = json.dumps(events)
        self.assertNotIn("alice@", stored)
        self.assertNotIn("example.com", stored)
        self.assertNotIn("alice@example.com", result["skill_md"])
        self.assertIn("{{REDACTED:email}}", result["skill_md"])
        self.assertEqual(len(result["steps"]), 3)  # focus, click, one coalesced type step

    def test_frontmatter_scalars_are_emitted_as_yaml_strings(self):
        ordinary = record_to_skill(_navigate_events(), title="Open Example",
                                   description="Opens example.com.")
        numeric = record_to_skill(_navigate_events(), title="123", description="123")
        dated = record_to_skill(_navigate_events(), title="Open Example", description="2024-01-02")

        _assert_frontmatter_string(self, ordinary["skill_md"], "name", "open-example")
        _assert_frontmatter_string(self, ordinary["skill_md"], "description", "Opens example.com.")
        _assert_frontmatter_string(self, numeric["skill_md"], "name", "123")
        _assert_frontmatter_string(self, numeric["skill_md"], "description", "123")
        _assert_frontmatter_string(self, dated["skill_md"], "description", "2024-01-02")

    def test_consecutive_typing_and_scrolling_collapse_into_one_step_each(self):
        events = [
            {"t": 1, "kind": "click", "target": {"role": "textbox", "name": "Search", "selector": "#q"}},
            {"t": 2, "kind": "type", "target": {"selector": "#q"}, "text": "quarter"},
            {"t": 3, "kind": "type", "target": {"selector": "#q"}, "text": "ly report"},
            {"t": 4, "kind": "scroll", "dy": 300},
            {"t": 5, "kind": "scroll", "dy": 200},
            {"t": 6, "kind": "key", "combo": "Cmd+S"},
        ]

        result = record_to_skill(events, title="Search a report")

        self.assertEqual(len(result["steps"]), 4)
        self.assertIn("quarterly report", result["steps"][1])
        self.assertIn("Scroll down 500px", result["steps"][2])

    def test_emitted_skill_has_frontmatter_numbered_steps_and_prose_notes(self):
        events = [
            {"t": 1, "kind": "focus", "app": "Chrome"},
            {"t": 2, "kind": "focus", "app": "Chrome"},
            {"t": 3, "kind": "navigate", "url": "https://example.com/"},
            {"t": 4, "kind": "note", "text": "This is the step that always breaks."},
            {"t": 5, "kind": "frame", "path": "frames/0005.png"},
        ]

        result = record_to_skill(events, title="Open Example", app="Chrome", description="Opens example.com.")
        lines = result["skill_md"].split("\n")

        self.assertEqual(lines[0], "---")
        self.assertRegex(lines[1], r"^name: open-example$")
        self.assertRegex(lines[2], r"^description: Opens example\.com\.$")
        self.assertEqual(lines[3], "---")
        self.assertIn("\n1. Switch to Chrome.", result["skill_md"])
        self.assertIn("\n2. Open https://example.com/.", result["skill_md"])
        self.assertIn("\n## Notes\n\n- This is the step that always breaks.", result["skill_md"])
        self.assertNotIn("Do frame", result["skill_md"])
        self.assertEqual(len(result["steps"]), 2)

    def test_redact_url_keeps_origin_and_path_scrubs_values_and_userinfo(self):
        result = redact_url("https://user:pw@example.com/a/b?x=1&y=2#frag")

        self.assertNotIn("pw", result["text"])
        self.assertNotIn("x=1", result["text"])
        self.assertRegex(result["text"], r"^https://REDACTED@example\.com/a/b\?")
        self.assertIn("userinfo", [item["kind"] for item in result["redactions"]])
        self.assertIn("query", [item["kind"] for item in result["redactions"]])

    def test_redact_sanitizes_the_raw_event_dict(self):
        raw_events = [
            {"t": 1, "kind": "type", "target": {"name": "Password"}, "text": "hunter2-secret"},
            {"t": 2, "kind": "navigate", "url": "https://user:pw@example.com/?token=abc123"},
            {"t": 3, "kind": "note", "text": "Contact robert@rhobear.ai or call 214-813-9420."},
        ]

        redactions = redact(raw_events)
        stored_event_json = json.dumps(raw_events)

        for secret in ("hunter2-secret", "pw", "abc123", "robert@rhobear.ai", "214-813-9420"):
            self.assertNotIn(secret, stored_event_json)
        self.assertGreaterEqual(len(redactions), 5)


if __name__ == "__main__":
    unittest.main()
