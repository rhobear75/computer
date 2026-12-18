"""PRIVACY.md must say what the program really does. Each claim it makes is tied here to the code that makes it true,
so a change to the code that breaks a claim turns this red."""
import os
import re

from rhobear_computer import actionlog, config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return re.sub(r"\s+", " ", f.read())


def test_the_policy_exists_and_names_who_we_are():
    text = read("PRIVACY.md")
    assert "RHOBEAR is a brand of Sun Sponge, LLC" in text
    assert not re.search(r"doing\s+business|\bd[/.]b[/.]a\b", text, re.I)
    assert "support@rhobear.ai" in text
    assert "Last updated" in text


def test_screenshots_are_never_saved():
    assert "Screenshots are never saved" in read("PRIVACY.md")
    assert "Screenshots are never written to disk" in actionlog.__doc__


def test_typed_text_is_logged_as_a_length_unless_the_owner_turns_it_on(tmp_path):
    assert config.DEFAULTS["log_typed_text"] is False
    assert actionlog.ActionLog(str(tmp_path)).describe({"text": "secret"}) == {"text_length": 6}
    assert "only its length" in read("PRIVACY.md") and "`log_typed_text`" in read("PRIVACY.md")


def test_the_files_it_names_are_the_files_the_program_keeps():
    text = read("PRIVACY.md")
    for name in ("settings.json", "device.json", "agents.json", "owner-notes.md", "actions-YYYY-MM.jsonl"):
        assert name in text, name
    for name in ("settings.json", "device.json", "agents.json", "owner-notes.md"):
        assert name in config.__doc__, name


def test_the_program_talks_to_no_one_but_the_relay():
    assert "The program sends nothing to RHOBEAR or anyone else except through the relay" in read("PRIVACY.md")
    package = os.path.join(ROOT, "rhobear_computer")
    hosts = set()
    for name in os.listdir(package):
        if name.endswith(".py"):
            with open(os.path.join(package, name), encoding="utf-8") as f:
                hosts |= set(re.findall(r"https?://([a-z0-9.-]+\.[a-z]{2,})", f.read()))
    assert hosts <= {"computer.rhobear.ai", "github.com"}, hosts


def test_the_readme_links_the_policy():
    assert "[PRIVACY.md](PRIVACY.md)" in read("README.md")
