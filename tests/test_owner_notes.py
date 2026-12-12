"""The owner's notes for agents (owner decision 2026-12-11: agents must know which Chrome profile holds which account): a local file
the owner writes, given to every agent on every door with its first result, and in the local server's instructions."""
import os

from conftest import LOCAL, REMOTE

from rhobear_computer import config, server

NOTES = "Stripe and Cloudflare: Chrome Profile 1 only."


def shot(rig, agent=LOCAL):
    return rig.computer.call(agent, {"action": "screenshot"})


def test_every_agent_gets_the_owners_notes_with_its_first_result(rig):
    rig.computer.owner_notes = lambda: NOTES
    first = shot(rig)
    assert first.ok and NOTES in first.text
    assert NOTES not in shot(rig).text, "once per session, not on every call"
    assert NOTES in shot(rig, REMOTE).text, "the remote door (ChatGPT, Gemini) gets them too"
    assert NOTES in shot(rig, dict(LOCAL, session="s2")).text, "a new session gets them again"


def test_a_refused_call_does_not_use_up_the_notes(rig):
    rig.computer.owner_notes = lambda: NOTES
    rig.ui.answer = False
    assert not shot(rig).ok
    rig.ui.answer = True
    rig.clock.now += 3600
    assert NOTES in shot(rig).text, "the same session, asked again after the cooldown"


def test_a_session_let_in_again_gets_the_notes_again(rig):
    """Astra cbcc054 HIGH: after Stop/Resume (or an idle expiry) the same client is a new grant and gets them again."""
    rig.computer.owner_notes = lambda: NOTES
    assert NOTES in shot(rig).text and NOTES not in shot(rig).text
    rig.gate.stop("owner", pause=True)
    rig.gate.resume()
    assert NOTES in shot(rig).text
    assert NOTES not in shot(rig).text


def test_no_notes_adds_nothing(rig):
    rig.computer.owner_notes = lambda: ""
    assert "notes" not in shot(rig).text.lower()


def test_notes_are_read_from_the_owners_file(home):
    assert config.owner_notes() == ""
    os.makedirs(home, exist_ok=True)
    with open(config.path("owner-notes.md"), "w", encoding="utf-8") as f:
        f.write("  " + NOTES + "\n")
    assert config.owner_notes() == NOTES
    with open(config.path("owner-notes.md"), "w", encoding="utf-8") as f:
        f.write("x" * (config.MAX_OWNER_NOTES + 500))
    assert len(config.owner_notes()) <= config.MAX_OWNER_NOTES + 40


def test_an_unreadable_notes_file_is_no_notes(home):
    os.makedirs(config.path("owner-notes.md"))
    assert config.owner_notes() == ""


def test_the_local_server_instructions_carry_the_notes():
    assert NOTES in server.instructions(NOTES) and server.INSTRUCTIONS in server.instructions(NOTES)
    assert server.instructions("") == server.INSTRUCTIONS


def test_the_tray_starts_the_notes_file_from_a_table(home):
    os.makedirs(home, exist_ok=True)
    config.start_owner_notes()
    assert "| Account or site | Chrome profile | Signed in as |" in config.owner_notes()
