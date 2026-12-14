"""Tests for compiling a redacted computer recording into a reviewable skill."""

import json
import unittest

from rhobear_computer.record import record_to_skill, redact, redact_text, redact_url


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
        cases = [
            ("sk-live-abcdefghijklmnopqrstuvwx", "key"),
            ("ghp_abcdefghijklmnopqrstuvwxyz01", "key"),
            ("write to robert@rhobear.ai", "email"),
            ("call 214-813-9420", "phone"),
            ("card 4242 4242 4242 4242", "card"),
        ]

        for text, kind in cases:
            with self.subTest(kind=kind, text=text):
                result = redact_text(text)
                self.assertIn(kind, [item["kind"] for item in result["redactions"]])
                self.assertNotIn(text, result["text"])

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
