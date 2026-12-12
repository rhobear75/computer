"""The blocking safety rules: consent per session, Stop, password fields, the program's own windows, the log."""
import threading

from conftest import LOCAL, REMOTE, FakeLog

from rhobear_computer.core import produces_text
from rhobear_computer.safety import DENY_COOLDOWN_S, STOP_COOLDOWN_S, Refused, agent_key, remember_id


def shot(rig, agent=LOCAL):
    return rig.computer.call(agent, {"action": "screenshot"})


def test_nothing_runs_until_the_owner_allows_the_session(rig):
    rig.ui.answer = False
    r = shot(rig)
    assert not r.ok and r.text.startswith("consent_denied") and r.image is None
    assert rig.backend.ran == [] and len(rig.ui.asked) == 1
    assert rig.log.events("consent")[0][2]["allowed"] is False


def test_one_yes_covers_the_session_and_only_that_agent(rig):
    assert shot(rig).ok and shot(rig).ok
    assert len(rig.ui.asked) == 1                      # asked once for this agent
    assert shot(rig, dict(LOCAL, client="Cursor")).ok
    assert len(rig.ui.asked) == 2                      # a different agent is a new question
    assert shot(rig, REMOTE).ok and len(rig.ui.asked) == 3


# ---- the owner's yes is asked once per agent (owner decision 2026-12-11) ----------------------------------------------------------
def test_a_second_session_of_the_same_agent_is_not_asked_again(rig):
    assert shot(rig).ok and len(rig.ui.asked) == 1
    assert shot(rig, dict(LOCAL, session="s2")).ok
    assert len(rig.ui.asked) == 1
    how = [e[2]["how"] for e in rig.log.events("consent")]
    assert how == ["asked", "remembered"]


def test_the_yes_survives_a_restart_of_the_program(rig):
    from rhobear_computer.safety import Gate, Remembered
    assert shot(rig).ok and len(rig.ui.asked) == 1
    again = Remembered(lambda: dict(rig.saved), lambda data: None, device=lambda: "device-1")
    gate = Gate(lambda agent: rig.ui.asked.append(agent) or True, rig.settings, rig.log, clock=rig.clock,
                remembered=again)
    gate.admit(dict(LOCAL, session="after-restart"))
    assert len(rig.ui.asked) == 1


def test_a_remote_agent_is_remembered_across_new_credentials(rig):
    assert shot(rig, REMOTE).ok and len(rig.ui.asked) == 1
    assert shot(rig, dict(REMOTE, session="grant-2")).ok        # the relay refreshed its credential
    assert len(rig.ui.asked) == 1
    assert shot(rig, dict(REMOTE, session="grant-3", agent="b2" * 16)).ok   # another app on that account
    assert len(rig.ui.asked) == 2


def test_a_remote_agent_without_a_stable_id_is_asked_each_session(rig):
    old = {"door": "remote", "client": "ChatGPT", "session": "grant-1"}    # a relay that sends no agent id
    rig.computer._keep_view(agent_key({"door": "remote", "client": "ChatGPT", "session": "grant-2"}), {"left": 0})
    assert shot(rig, old).ok and shot(rig, dict(old, session="grant-2")).ok
    assert len(rig.ui.asked) == 2


def test_a_new_pairing_forgets_the_remote_agents(rig):
    assert shot(rig, REMOTE).ok and shot(rig).ok and len(rig.ui.asked) == 2
    rig.gate.stop("unpaired")
    rig.clock.now += STOP_COOLDOWN_S + 1
    rig.device["id"] = "device-2"                                  # paired again
    assert shot(rig, dict(REMOTE, session="grant-9")).ok and len(rig.ui.asked) == 3
    assert shot(rig, dict(LOCAL, session="s9")).ok and len(rig.ui.asked) == 3     # local agents are unaffected
    assert [a["device"] for a in rig.remembered.agents() if a["door"] == "remote"] == ["device-2"]   # old one dropped


def test_forgetting_an_agent_asks_it_again(rig):
    assert shot(rig).ok and shot(rig, REMOTE).ok and len(rig.ui.asked) == 2
    listed = rig.remembered.agents()
    assert sorted(a["label"] for a in listed) == ["ChatGPT (remote)", "Claude Code (on this computer)"]
    rig.remembered.forget(next(a["id"] for a in listed if a["door"] == "local"))
    rig.gate.stop("forget")
    rig.clock.now += STOP_COOLDOWN_S + 1
    assert shot(rig, dict(LOCAL, session="s2")).ok and len(rig.ui.asked) == 3
    assert shot(rig, dict(REMOTE, session="grant-2")).ok and len(rig.ui.asked) == 3


def test_forgetting_from_the_tray_also_ends_that_agents_session_now(rig):
    assert shot(rig).ok and shot(rig, REMOTE).ok and len(rig.ui.asked) == 2
    grant = rig.gate.admit(LOCAL)
    rig.gate.forget(remember_id(LOCAL))
    assert not rig.gate.still_admitted(LOCAL, grant)                # the call under way stops
    assert [a["client"] for a in rig.gate.active_sessions()] == ["ChatGPT"]   # the other agent carries on
    assert shot(rig, dict(LOCAL, session="s2")).ok and len(rig.ui.asked) == 3
    rig.gate.forget(None)                                           # Forget all
    assert rig.gate.active_sessions() == [] and rig.remembered.agents() == []


def test_forget_all_asks_every_agent_again(rig):
    assert shot(rig).ok and shot(rig, REMOTE).ok and len(rig.ui.asked) == 2
    assert rig.gate.forget(None)
    rig.gate.stop("forget")
    rig.clock.now += STOP_COOLDOWN_S + 1
    assert shot(rig, dict(LOCAL, session="s2")).ok and shot(rig, dict(REMOTE, session="grant-2")).ok
    assert len(rig.ui.asked) == 4 and rig.saved.get("agents") == [
        {"id": a["id"], "door": a["door"], "label": a["label"], "device": a["device"], "since": a["since"]}
        for a in rig.remembered.agents()]


def test_a_local_agent_is_the_program_calling_not_only_the_name_it_gives(rig):
    assert shot(rig).ok and len(rig.ui.asked) == 1
    impostor = dict(LOCAL, session="s2", program="C:\\Users\\me\\Downloads\\tool.exe")   # same name
    rig.computer._keep_view(agent_key(impostor), {"left": 0})
    assert shot(rig, impostor).ok and len(rig.ui.asked) == 2
    unknown = {"door": "local", "client": "Claude Code", "session": "s3"}    # Windows could not say who is calling
    rig.computer._keep_view(agent_key(unknown), {"left": 0})
    assert shot(rig, unknown).ok and len(rig.ui.asked) == 3
    rig.computer._keep_view(agent_key(dict(unknown, session="s4")), {"left": 0})
    assert shot(rig, dict(unknown, session="s4")).ok and len(rig.ui.asked) == 4   # asked each session, never kept
    assert len(rig.remembered.agents()) == 2


def test_a_remote_id_that_is_not_the_relays_digest_is_never_kept(rig):
    odd = dict(REMOTE, agent="ChatGPT")
    assert shot(rig, odd).ok and shot(rig, dict(odd, session="grant-2")).ok
    assert len(rig.ui.asked) == 2 and rig.remembered.agents() == []


def test_a_forget_while_the_question_is_on_screen_lets_nobody_in(rig):
    def answer(agent):
        assert rig.gate.forget(remember_id(agent))        # the owner forgets it from the tray, then clicks Yes
        return True

    rig.ui.answer = answer
    r = shot(rig)
    assert not r.ok and r.text.startswith("forgotten")
    assert rig.gate.active_sessions() == [] and rig.remembered.agents() == [] and rig.backend.ran == []


def test_a_new_pairing_while_the_question_is_on_screen_keeps_nothing(rig):
    def answer(agent):
        rig.device["id"] = "device-2"                      # paired again meanwhile
        return True

    rig.ui.answer = answer
    r = shot(rig, REMOTE)
    assert not r.ok and r.text.startswith("forgotten") and rig.remembered.agents() == []


def test_a_live_session_belongs_to_the_program_that_opened_it(rig):
    assert shot(rig).ok and len(rig.ui.asked) == 1
    other = dict(LOCAL, program="C:\\Users\\me\\Downloads\\tool.exe")     # same name, same session id
    rig.computer._keep_view(agent_key(other), {"left": 0})
    assert shot(rig, other).ok and len(rig.ui.asked) == 2   # not let in under the other program's session
    assert len(rig.gate.active_sessions()) == 2


def test_a_forget_while_an_agent_waits_its_turn_lets_it_nobody_in(rig):
    """The second agent is queued behind the first one's question; the owner forgets it meanwhile."""
    second = dict(LOCAL, client="Cursor", session="c1")
    rig.computer._keep_view(agent_key(second), {"left": 0})
    assert shot(rig, second).ok                                # Cursor is remembered
    first_asked, release = threading.Event(), threading.Event()

    def answer(agent):
        if agent["client"] == "Claude Code":
            first_asked.set()
            release.wait(5)
        return True

    rig.ui.answer = answer
    results = {}
    t1 = threading.Thread(target=lambda: results.update(first=shot(rig)))
    t1.start()
    assert first_asked.wait(5)
    t2 = threading.Thread(target=lambda: results.update(second=shot(rig, dict(second, session="c2"))))
    t2.start()
    t2.join(0.2)
    assert t2.is_alive()                                        # waiting behind the question on screen
    rig.gate.forget(remember_id(second))                        # the owner forgets Cursor from the tray
    release.set()
    t1.join(5)
    t2.join(5)
    assert results["first"].ok
    assert not results["second"].ok and results["second"].text.startswith("forgotten")


def test_a_yes_again_that_cannot_be_written_does_not_bring_the_old_record_back(rig):
    assert shot(rig).ok and len(rig.ui.asked) == 1
    rig.save_fails = True
    assert rig.gate.forget(remember_id(LOCAL)) is False         # still on disk, refused in memory
    assert shot(rig, dict(LOCAL, session="s2")).ok and len(rig.ui.asked) == 2   # the owner says yes again
    rig.clock.now += 15 * 60 + 1                                # that session ends
    assert shot(rig, dict(LOCAL, session="s3")).ok and len(rig.ui.asked) == 3   # the stale record still does not count


def test_a_forget_that_cannot_be_written_still_holds_and_says_so(rig):
    assert shot(rig).ok and len(rig.ui.asked) == 1
    rig.save_fails = True
    assert rig.gate.forget(remember_id(LOCAL)) is False   # the owner is warned
    assert shot(rig, dict(LOCAL, session="s2")).ok and len(rig.ui.asked) == 2   # but it is asked again right away
    assert rig.saved["agents"]                             # still on disk: hence the warning


def test_a_forget_that_cannot_rewrite_the_file_deletes_it(rig):
    from rhobear_computer.safety import Remembered
    wiped = []
    rig.remembered._wipe = lambda: (wiped.append(1), rig.saved.clear())
    assert shot(rig).ok and shot(rig, REMOTE).ok
    rig.save_fails = True
    assert rig.gate.forget(remember_id(LOCAL)) is True and wiped == [1]
    fresh = Remembered(lambda: dict(rig.saved), lambda d: None, device=lambda: "device-1")
    assert fresh.agents() == []                            # after a restart every agent is asked: closed, not open


def test_a_yes_that_cannot_be_written_admits_only_this_session(rig):
    rig.save_fails = True
    assert shot(rig).ok and len(rig.ui.asked) == 1
    assert rig.saved == {}


def test_forget_lets_go_of_what_that_agent_held(rig):
    assert shot(rig).ok and shot(rig, REMOTE).ok
    rig.gate.forget(remember_id(LOCAL))
    assert rig.forgets == [[agent_key(LOCAL)]]


def test_forget_all_holds_even_when_the_clock_does_not_move_and_saving_fails(rig):
    """ASTRA-REVIEW 80d4e96 MEDIUM-NEW-02: the fail-closed state is in-process, not a wall-clock comparison."""
    assert shot(rig).ok and shot(rig, REMOTE).ok and len(rig.ui.asked) == 2   # the rig's wall clock never moves
    rig.save_fails = True
    assert rig.gate.forget(None) is False
    assert shot(rig, dict(LOCAL, session="s2")).ok and shot(rig, dict(REMOTE, session="g2")).ok
    assert len(rig.ui.asked) == 4                          # both asked again although the file still has them
    rig.save_fails = False
    assert shot(rig, dict(LOCAL, client="Cursor", session="c1")).ok          # a new yes, same frozen second
    rig.computer._keep_view(agent_key(dict(LOCAL, client="Cursor", session="c2")), {"left": 0})
    assert shot(rig, dict(LOCAL, client="Cursor", session="c2")).ok and len(rig.ui.asked) == 5   # remembered


def test_a_name_that_is_nothing_once_cleaned_is_not_kept(rig):
    blank = dict(LOCAL, client="\x07\x1b", session="b1")
    rig.computer._keep_view(agent_key(blank), {"left": 0})
    assert shot(rig, blank).ok
    assert rig.remembered.agents() == [] and remember_id(blank) is None


def test_saved_entries_are_read_strictly(rig):
    good = {"id": remember_id(LOCAL), "door": "local", "label": "Claude Code (on this computer)", "device": None,
            "since": 5, "token": "x"}
    rig.saved["agents"] = [
        dict(good, label="bad\x07 label"),
        {"id": "local:Claude Code", "door": "local"},                    # an old or hand-written id
        {"id": "remote:" + "c3" * 16, "door": "remote", "device": None},  # a remote agent with no pairing
        "junk", {"id": 7},
    ]
    listed = rig.remembered.agents()
    assert listed == [{"id": good["id"], "door": "local", "label": "bad label", "device": None, "since": 5}]
    assert shot(rig).ok and rig.ui.asked == []             # the one good entry still counts


def test_only_a_yes_on_the_computer_is_remembered(rig):
    rig.ui.answer = False
    assert not shot(rig).ok
    assert rig.remembered.agents() == []                           # a no is not remembered
    rig.ui.answer = True
    rig.settings["trust_local"] = True
    assert shot(rig, dict(LOCAL, client="Cursor")).ok              # let in by the standing setting, never asked
    assert rig.remembered.agents() == []


def test_esc_still_stops_a_remembered_agent(rig):
    assert shot(rig).ok and len(rig.ui.asked) == 1
    rig.gate.stop("esc")
    assert shot(rig, dict(LOCAL, session="s2")).text.startswith("stopped")
    assert rig.gate.active_sessions() == []
    rig.clock.now += STOP_COOLDOWN_S + 1
    assert shot(rig, dict(LOCAL, session="s3")).ok and len(rig.ui.asked) == 1     # not asked again (owner decision 2026-12-11)


def test_what_is_kept_on_disk_is_names_only(rig):
    assert shot(rig).ok and shot(rig, REMOTE).ok
    kept = rig.saved["agents"]
    assert {k for a in kept for k in a} == {"id", "door", "label", "device", "since"}
    assert "grant-1" not in repr(kept) and "s1" not in repr(kept)  # no session or credential ever


def test_a_no_is_not_asked_again_right_away(rig):
    rig.ui.answer = False
    shot(rig)
    shot(rig)
    assert len(rig.ui.asked) == 1                      # the agent cannot nag
    rig.clock.now += DENY_COOLDOWN_S + 1
    rig.ui.answer = True
    assert shot(rig).ok and len(rig.ui.asked) == 2


def test_an_idle_session_ends(rig):
    assert shot(rig).ok
    rig.clock.now += 15 * 60 + 1
    assert rig.gate.active_sessions() == []
    assert shot(rig).ok and len(rig.ui.asked) == 1     # it starts again without a question: the agent is known


def test_remote_agents_are_never_trusted_by_the_local_setting(rig):
    rig.settings["trust_local"] = True
    assert shot(rig).ok and rig.ui.asked == []         # local: the owner's standing choice
    assert shot(rig, REMOTE).ok and len(rig.ui.asked) == 1


def test_allow_without_asking_is_timed_and_remote_only(rig):
    rig.gate.allow_unattended(3600)
    assert shot(rig, REMOTE).ok and rig.ui.asked == []
    assert rig.log.events("consent")[0][2]["how"] == "standing permission"
    rig.clock.now += 3601
    assert not rig.gate.unattended()
    assert shot(rig, dict(REMOTE, session="grant-2")).ok and len(rig.ui.asked) == 1


def test_stop_ends_every_session_and_every_standing_permission(rig):
    rig.settings["trust_local"] = True
    rig.gate.allow_unattended(3600)
    assert shot(rig).ok and shot(rig, REMOTE).ok
    rig.gate.stop("esc")
    assert rig.gate.active_sessions() == [] and not rig.gate.unattended()
    # Right after Stop nothing is asked and nothing runs, for either door.
    ran = len(rig.backend.ran)
    assert shot(rig).text.startswith("stopped") and shot(rig, REMOTE).text.startswith("stopped")
    assert len(rig.backend.ran) == ran and rig.ui.asked == []
    # Later, even the "trusted" local agent has to be approved by hand again: Stop is not undone by calling back.
    rig.clock.now += STOP_COOLDOWN_S + 1
    assert shot(rig).ok and len(rig.ui.asked) == 1
    assert shot(rig, dict(LOCAL, session="s9")).ok and len(rig.ui.asked) == 1   # trust is back after the owner's yes


def test_stop_interrupts_the_action_in_flight(rig):
    assert shot(rig).ok
    seen = []

    def block(stop):
        rig.gate.stop("esc")            # the owner presses Stop while the action runs
        seen.append(stop())

    rig.backend.block = block
    r = rig.computer.call(LOCAL, {"action": "type", "text": "hello"})
    assert seen == [True] and not r.ok and r.text.startswith("stopped")


def test_a_cancelled_call_stops_but_the_owners_session_stands(rig):
    assert shot(rig).ok
    asked = len(rig.ui.asked)
    seen, gave_up = [], []

    def block(stop):
        gave_up.append(True)            # the relay stops waiting while the action runs
        seen.append(stop())

    rig.backend.block = block
    r = rig.computer.call(LOCAL, {"action": "type", "text": "hello"}, cancelled=lambda: bool(gave_up))
    assert seen == [True] and not r.ok and r.text.startswith("stopped")
    assert rig.log.events("cancelled")
    assert shot(rig).ok and len(rig.ui.asked) == asked, "a relay timeout is not the owner's Stop: no new question"


def test_esc_seen_by_the_backend_stops_everything(rig):
    assert shot(rig).ok
    rig.backend.esc = True
    r = rig.computer.call(LOCAL, {"action": "type", "text": "hello"})
    assert not r.ok and r.text.startswith("stopped")
    assert rig.gate.active_sessions() == [] and rig.log.events("stop")
    rig.backend.esc = False
    rig.clock.now += 3600                     # Esc seen mid-action pauses like the tray's Stop (Astra 9eb2f09 HIGH)
    assert rig.gate.paused() and shot(rig, dict(LOCAL, session="s2")).text.startswith("paused")
    rig.gate.resume()
    assert shot(rig, dict(LOCAL, session="s3")).ok


def test_batch_stops_at_the_step_where_the_owner_pressed_stop(rig):
    assert shot(rig).ok
    rig.backend.ran.clear()
    rig.backend.block = lambda stop: rig.gate.stop("esc") if len(rig.backend.ran) == 2 else None
    r = rig.computer.call(LOCAL, {"action": "batch", "steps": [
        {"action": "key", "key": "a"}, {"action": "key", "key": "b"}, {"action": "key", "key": "c"}]})
    assert not r.ok and "STOPPED: 1 of 3" in r.text
    assert [p["key"] for p in rig.backend.ran] == ["a", "b"]


def test_no_typing_into_a_password_field_unless_the_owner_allows(rig):
    rig.guard.password = True
    for params in ({"action": "type", "text": "hunter2"}, {"action": "key", "key": "h"},
                   {"action": "key", "key": "space"}, {"action": "hotkey", "keys": ["ctrl", "v"]},
                   {"action": "hotkey", "keys": ["Shift", "Insert"]},
                   # every way a key press can become a character, not only the obvious ones:
                   {"action": "hotkey", "keys": ["shift", "p"]}, {"action": "key", "key": "num5"},
                   {"action": "key", "key": "decimal"}, {"action": "hotkey", "keys": ["ctrl", "alt", "e"]},
                   {"action": "hotkey", "keys": ["a", "b"]}, {"action": "hotkey", "keys": ["ctrl", "a"]}):
        r = rig.computer.call(LOCAL, params)
        assert not r.ok and r.text.startswith("password_field"), params
    assert [p["action"] for p in rig.backend.ran] == []
    # Keys that cannot put a character in the field still work (leaving it, submitting what the owner typed).
    for params in ({"action": "key", "key": "tab"}, {"action": "key", "key": "enter"},
                   {"action": "key", "key": "backspace"}, {"action": "hotkey", "keys": ["shift", "tab"]}):
        assert rig.computer.call(LOCAL, params).ok, params
    rig.settings["agent_sign_in"] = True
    assert rig.computer.call(LOCAL, {"action": "type", "text": "hunter2"}).ok
    rig.settings["agent_sign_in"] = False
    assert not rig.computer.call(LOCAL, {"action": "type", "text": "hunter2"}).ok


def test_sign_in_for_me_is_the_only_thing_that_lets_keys_into_a_password_field(rig):
    """One policy (ASTRA-REVIEW 80d4e96 HIGH-NEW-02): no older timed allowance or standing permission can override an
    off switch."""
    rig.guard.password = True
    rig.settings["trust_local"] = True
    rig.settings["agent_accept_prompts"] = True
    rig.settings["agent_pair_and_connect"] = True
    rig.gate.allow_unattended(3600)
    assert not hasattr(rig.gate, "allow_passwords") and not hasattr(rig.gate, "passwords_allowed")
    r = rig.computer.call(LOCAL, {"action": "type", "text": "hunter2"})
    assert not r.ok and "'Sign in for me'" in r.text


def test_typing_is_refused_when_the_field_cannot_be_checked(rig):
    rig.guard.password = None
    r = rig.computer.call(LOCAL, {"action": "type", "text": "hello"})
    assert not r.ok and r.text.startswith("password_check_failed") and rig.backend.ran == []


def test_a_password_step_inside_a_batch_is_refused_too(rig):
    rig.guard.password = True
    r = rig.computer.call(LOCAL, {"action": "batch", "steps": [{"action": "click", "x": 1, "y": 1},
                                                               {"action": "type", "text": "secret"}]})
    assert not r.ok and "password_field" not in r.text.split("\n")[0] and "FAILED" in r.text
    assert [p["action"] for p in rig.backend.ran] == ["click"]


def test_agents_cannot_touch_the_programs_own_windows(rig):
    rig.guard.own_points = {(40, 40)}
    r = rig.computer.call(LOCAL, {"action": "click", "x": 40, "y": 40})
    assert not r.ok and r.text.startswith("own_controls") and rig.backend.ran == []
    r = rig.computer.call(LOCAL, {"action": "drag", "x": 1, "y": 1, "x2": 40, "y2": 40})
    assert not r.ok and r.text.startswith("own_controls")
    rig.guard.own_points, rig.guard.own_foreground = set(), True
    for params in ({"action": "key", "key": "enter"}, {"action": "type", "text": "y"}, {"action": "hotkey", "keys": ["alt", "y"]}):
        r = rig.computer.call(LOCAL, params)
        assert not r.ok and r.text.startswith("own_controls"), params


# ---- the owner's settings decide, never a hard block (owner decision 2026-12-11) ---------------------------------------------------
def test_with_pair_and_connect_off_the_runtime_stops_and_names_the_setting(rig):
    rig.guard.own_points = {(40, 40)}
    r = rig.computer.call(LOCAL, {"action": "click", "x": 40, "y": 40})
    assert not r.ok and "'Pair and connect for me'" in r.text and "off" in r.text and rig.backend.ran == []
    rig.guard.own_points, rig.guard.menu_open = set(), True
    r = rig.computer.call(LOCAL, {"action": "click", "x": 5, "y": 5})
    assert not r.ok and "'Pair and connect for me'" in r.text


def test_with_pair_and_connect_on_the_agent_uses_the_tray_menu_and_boxes(rig):
    rig.settings["agent_pair_and_connect"] = True
    rig.guard.own_points = {(40, 40)}                      # the tray icon
    assert rig.computer.call(LOCAL, {"action": "right_click", "x": 40, "y": 40}).ok
    rig.guard.menu_open = True                             # its menu is open now
    assert rig.computer.call(LOCAL, {"action": "click", "x": 45, "y": 60}).ok   # "Pair this computer..."
    rig.guard.menu_open, rig.guard.own_foreground = False, True                 # the pairing box has the keyboard
    assert rig.computer.call(LOCAL, {"action": "key", "key": "enter"}).ok
    assert [a["action"] for a in rig.backend.ran][-3:] == ["right_click", "click", "key"]


def test_with_accept_prompts_on_the_consent_box_never_comes_up(rig):
    rig.settings["agent_accept_prompts"] = True
    assert shot(rig).ok and shot(rig, REMOTE).ok and rig.ui.asked == []
    assert {e[2]["how"] for e in rig.log.events("consent")} == {"owner setting"}
    rig.gate.stop("esc")                                   # Esc still stops every action
    assert shot(rig, dict(LOCAL, session="s2")).text.startswith("stopped")
    rig.clock.now += STOP_COOLDOWN_S + 1
    assert shot(rig, dict(LOCAL, session="s3")).ok and rig.ui.asked == []      # and the setting still holds


def test_with_accept_prompts_off_a_click_on_the_question_names_the_setting(rig):
    rig.guard.own_points = {(40, 40)}
    # While the question is on screen, an agent's click on the box is refused and told which setting decides.
    rig.gate._asking = 1
    r = rig.computer.call(LOCAL, {"action": "click", "x": 40, "y": 40})
    rig.gate._asking = 0
    assert not r.ok and "'Accept prompts and consent boxes as me'" in r.text


def test_with_sign_in_off_typing_a_password_names_the_setting_and_on_it_types(rig):
    rig.guard.password = True
    r = rig.computer.call(LOCAL, {"action": "type", "text": "hunter2"})
    assert not r.ok and r.text.startswith("password_field") and "'Sign in for me'" in r.text
    rig.settings["agent_sign_in"] = True
    assert rig.computer.call(LOCAL, {"action": "type", "text": "hunter2"}).ok


def test_settings_change_only_by_the_owners_own_hand(rig):
    assert rig.computer.owner_may_change_settings()
    rig.backend.block = lambda stop: (_ for _ in ()).throw(AssertionError) if rig.computer.owner_may_change_settings() else None
    assert shot(rig).ok                                    # while an agent acts, nothing may change a setting
    assert not rig.computer.owner_may_change_settings()    # nor right after (a menu click it made lands late)
    rig.computer._acting_until -= 10
    assert rig.computer.owner_may_change_settings()


def test_a_setting_changes_only_when_the_menu_was_worked_by_hand():
    """ASTRA-REVIEW 80d4e96 HIGH-NEW-01: the decision is where the input came from (Windows marks injected input),
    carried with the chosen command, never a timing guess."""
    from rhobear_computer.app import MenuInput, OwnerOnly
    changed, refused = [], []
    item = OwnerOnly(lambda: changed.append(1), may_change=lambda: True, refused=lambda why: refused.append(why))

    menu = MenuInput()
    menu.saw(button=True, injected=False)                 # the owner's own click
    item.run(menu.by_owner())
    assert changed == [1] and refused == []

    menu = MenuInput()
    menu.saw(button=True, injected=True)                  # an agent's click (SendInput) chose it
    item.run(menu.by_owner())
    assert changed == [1] and refused == ["agent_input"]

    menu = MenuInput()
    menu.saw(button=True, injected=True)                  # any agent input while the menu was open spoils it,
    menu.saw(button=True, injected=False)                 # whatever came last
    item.run(menu.by_owner())
    assert changed == [1] and refused == ["agent_input", "agent_input"]

    menu = MenuInput()
    menu.saw(button=False, injected=True)                 # a mere pointer move of the agent's glide does not count
    menu.saw(button=True, injected=False)
    item.run(menu.by_owner())
    assert changed == [1, 1]

    busy = OwnerOnly(lambda: changed.append(2), may_change=lambda: False, refused=lambda why: refused.append(why))
    busy.run(True)                                        # and never while an agent's action runs
    assert 2 not in changed and refused[-1] == "agent_acting"
    assert MenuInput().by_owner() is False                # no input seen at all (Windows said nothing): refused


def test_the_agents_tool_has_no_way_to_change_a_setting():
    from rhobear_computer.server import build
    props = None
    mcp = build(lambda ctx, params: ("", True, None, None))
    import anyio
    tools = anyio.run(mcp.list_tools)
    assert [t.name for t in tools] == ["computer"]
    props = tools[0].inputSchema["properties"]
    assert not {k for k in props if "setting" in k or k.startswith("agent_") or "allow" in k}
    actions = set(props["action"].get("enum") or [])
    assert not {a for a in actions if "setting" in a or "allow" in a or "trust" in a}


def test_a_window_of_ours_that_appears_mid_action_is_still_refused(rig):
    """The last look happens right before the press, not only before the glide starts."""
    assert shot(rig).ok
    rig.backend.block = lambda stop: rig.guard.own_points.add((7, 7))
    r = rig.computer.call(LOCAL, {"action": "click", "x": 7, "y": 7})
    assert not r.ok and r.text.startswith("own_controls")


def test_no_action_runs_while_the_owner_is_being_asked(rig):
    """A second agent's consent question holds the hand still: nothing can click the Yes button."""
    assert shot(rig).ok
    asked, release, order = threading.Event(), threading.Event(), []

    def answer(agent):
        if agent["session"] == "other":
            asked.set()
            release.wait(5)
            order.append("answered")
        return True

    rig.ui.answer = answer
    other = threading.Thread(target=lambda: rig.computer.call(dict(LOCAL, client="Cursor", session="other"),
                                                              {"action": "screenshot"}))
    other.start()
    assert asked.wait(5)
    click = threading.Thread(target=lambda: (rig.computer.call(LOCAL, {"action": "click", "x": 1, "y": 1}),
                                             order.append("clicked")))
    click.start()
    click.join(0.3)
    assert click.is_alive() and order == []            # the click waits for the question to be answered
    release.set()
    other.join(5)
    click.join(5)
    assert order == ["answered", "clicked"]


def test_every_action_and_refusal_is_logged_without_the_typed_text(rig, tmp_path):
    from rhobear_computer.actionlog import ActionLog
    rig.computer.log = rig.gate._log = log = ActionLog(str(tmp_path / "logs"))
    rig.computer.call(LOCAL, {"action": "click", "x": 3, "y": 4})
    rig.computer.call(LOCAL, {"action": "type", "text": "my secret words"})
    rig.guard.password = True
    rig.computer.call(LOCAL, {"action": "type", "text": "hunter2"})
    text = open(log.file(), encoding="utf-8").read()
    assert '"event": "consent"' in text and '"action": "click"' in text and '"x": 3' in text
    assert '"event": "result"' in text and '"code": "password_field"' in text
    assert '"client": "Claude Code"' in text and '"door": "local"' in text
    assert "my secret words" not in text and "hunter2" not in text and '"text_length": 15' in text


def test_typed_text_is_logged_only_when_the_owner_turns_it_on(tmp_path):
    from rhobear_computer.actionlog import ActionLog
    assert "text" not in ActionLog(str(tmp_path / "a")).describe({"text": "abc"})
    assert ActionLog(str(tmp_path / "b"), log_typed_text=True).describe({"text": "abc"})["text"] == "abc"


def test_an_action_that_cannot_be_logged_does_not_run(rig):
    assert shot(rig).ok
    rig.computer.log = FakeLog(fail=True)
    r = rig.computer.call(LOCAL, {"action": "click", "x": 1, "y": 1})
    assert not r.ok and r.text.startswith("log_failed")
    assert [p["action"] for p in rig.backend.ran] == ["screenshot"]


def test_the_owner_sees_the_indicator_for_every_action(rig):
    shot(rig)
    assert rig.ui.indicator_calls[0] == (True, "Claude Code (on this computer)")
    assert rig.ui.indicator_calls[-1][0] == "idle"


def test_only_known_actions_run_and_file_or_app_actions_do_not_exist(rig):
    for action in ("app_eval", "app_open", "read_file", "upload", "shell", "", None):
        r = rig.computer.call(LOCAL, {"action": action, "js": "1", "path": "C:/x"})
        assert not r.ok and r.text.startswith("unknown_action"), action
    assert rig.backend.ran == [] and rig.ui.asked == []   # not even a consent question for nonsense
    r = rig.computer.call(LOCAL, {"action": "batch", "steps": [{"action": "batch", "steps": []}]})
    assert not r.ok and rig.backend.ran == []


# ---- ASTRA-REVIEW 04b76ef: Stop and admission, the input boundary, passwords, own controls --------------------------
def test_a_yes_that_crosses_a_stop_admits_nobody(rig):
    """HIGH-01. Stop and the consent question are one boundary: whichever way they are ordered, Stop wins."""
    def stop_then_yes(_agent):
        rig.gate.stop("owner")          # Esc or the tray, while the question is still on screen
        return True                     # ...and the yes that was already on its way
    rig.ui.answer = stop_then_yes
    r = shot(rig)
    assert not r.ok and r.text.startswith("stopped") and rig.gate.active_sessions() == []
    assert rig.backend.ran == [] and rig.stops == [1]
    rig.ui.answer = True
    again = shot(rig)                   # right after a Stop nobody is even asked
    assert not again.ok and again.text.startswith("stopped") and len(rig.ui.asked) == 1
    rig.clock.now += STOP_COOLDOWN_S + 1
    assert shot(rig).ok and len(rig.ui.asked) == 2, "a fresh yes, asked after the Stop, is what lets an agent back in"


def test_stop_while_the_owner_is_being_asked_is_not_recorded_as_a_refusal_by_the_owner(rig):
    def stop_then_no(_agent):           # Stop takes the question off the screen, which answers it No
        rig.gate.stop("owner")
        return False
    rig.ui.answer = stop_then_no
    r = shot(rig)
    assert not r.ok and r.text.startswith("stopped")
    rig.ui.answer = True
    rig.clock.now += STOP_COOLDOWN_S + 1   # well inside the minute a real "no" would have cost
    assert shot(rig).ok


def test_stop_works_with_nobody_in_and_takes_standing_permission_back(rig):
    rig.settings["trust_local"] = True
    rig.gate.stop("owner")                 # no session, no question: Stop still counts
    assert rig.stops == [1]
    rig.clock.now += STOP_COOLDOWN_S + 1
    assert shot(rig).ok and len(rig.ui.asked) == 1, "the trusted local agent has to be allowed again"


def test_every_way_a_call_is_stopped_lets_go_of_what_was_held(rig):
    """HIGH-02. The owner's Stop, Esc seen mid-action, and a call the relay gave up on all release held input."""
    assert shot(rig).ok
    rig.backend.block = lambda stop: rig.gate.stop("owner")   # Stop lands while the button is going down
    rig.computer.call(LOCAL, {"action": "down"})
    assert rig.stops == [1] and rig.backend.released == 1
    rig.clock.now += STOP_COOLDOWN_S + 1
    rig.backend.block = None
    assert shot(rig).ok
    rig.backend.esc = True
    assert not rig.computer.call(LOCAL, {"action": "type", "text": "x"}).ok
    assert rig.stops == [1, 1] and rig.backend.released == 2
    rig.backend.esc = False
    rig.gate.resume()
    assert shot(rig).ok
    rig.backend.block = lambda stop: stop()
    assert not rig.computer.call(LOCAL, {"action": "type", "text": "x"}, cancelled=lambda: True).ok
    assert rig.backend.released == 3 and rig.stops == [1, 1], "a relay timeout releases too, without being a Stop"
    rig.backend.block = None
    assert shot(rig).ok and rig.backend.released == 3, "an ordinary call releases nothing"


def test_the_password_check_is_made_again_before_every_character(rig):
    """HIGH-03. A Tab inside the text (or a page that moves the focus) must not carry typing into a password box."""
    assert shot(rig).ok
    landed = []

    def typing(params, check_text):
        for ch in params["text"]:
            if ch == "\t":
                rig.guard.password = True      # the focus is now in the password field
                continue
            check_text()
            landed.append(ch)
        return {"ok": True}

    rig.backend.typing = typing
    r = rig.computer.call(LOCAL, {"action": "type", "text": "ana\thunter2"})
    assert not r.ok and r.text.startswith("password_field") and "".join(landed) == "ana"
    # Unknown is a refusal too, mid-text as much as before it.
    landed.clear()
    rig.guard.password = False
    rig.backend.typing = lambda p, check: [check(), landed.append(1), setattr(rig.guard, "password", None), check()]
    r = rig.computer.call(LOCAL, {"action": "type", "text": "ab"})
    assert not r.ok and r.text.startswith("password_check_failed") and landed == [1]


def test_taking_the_password_permission_back_stops_typing_that_is_under_way(rig):
    assert shot(rig).ok
    rig.guard.password = True
    rig.settings["agent_sign_in"] = True
    landed = []

    def typing(params, check_text):
        for ch in params["text"]:
            check_text()
            landed.append(ch)
            if len(landed) == 3:
                rig.settings["agent_sign_in"] = False    # the owner unticks it in the tray menu
        return {"ok": True}

    rig.backend.typing = typing
    r = rig.computer.call(LOCAL, {"action": "type", "text": "hunter2"})
    assert not r.ok and r.text.startswith("password_field") and "".join(landed) == "hun"


def test_nothing_is_driven_while_the_owner_has_the_menu_open(rig):
    """HIGH-04. The tray menu is the owner's: while it is open no agent presses or types anything, anywhere."""
    assert shot(rig).ok
    rig.guard.menu_open = True
    for params in ({"action": "click", "x": 500, "y": 500}, {"action": "key", "key": "down"},
                   {"action": "key", "key": "enter"}, {"action": "type", "text": "y"}, {"action": "scroll", "amount": 1},
                   {"action": "focus", "title": "Notepad"}):
        r = rig.computer.call(LOCAL, params)
        assert not r.ok and r.text.startswith("own_controls"), params
    assert [p["action"] for p in rig.backend.ran] == ["screenshot"]
    assert shot(rig).ok, "looking is still allowed"
    # ...and the last look before a press sees a menu the owner opened while the cursor was on its way.
    rig.guard.menu_open = False
    rig.backend.block = lambda stop: setattr(rig.guard, "menu_open", True)
    r = rig.computer.call(LOCAL, {"action": "click", "x": 9, "y": 9})
    assert not r.ok and r.text.startswith("own_controls")


def test_each_agents_coordinates_mean_its_own_last_screenshot(rig):
    """MEDIUM-01. Two agents looking at different monitors do not move each other's clicks."""
    other = dict(REMOTE)
    assert rig.computer.call(LOCAL, {"action": "screenshot", "monitor": 1}).ok
    assert rig.computer.call(other, {"action": "screenshot", "monitor": 2}).ok      # origin 1000 px to the right
    rig.guard.own_points = {(5, 5)}
    assert rig.computer.call(LOCAL, {"action": "click", "x": 5, "y": 5}).text.startswith("own_controls")
    assert rig.computer.call(other, {"action": "click", "x": 5, "y": 5}).ok, "the same numbers, another picture"
    rig.guard.own_points = {(1005, 5)}
    assert rig.computer.call(LOCAL, {"action": "click", "x": 5, "y": 5}).ok
    assert rig.computer.call(other, {"action": "click", "x": 5, "y": 5}).text.startswith("own_controls")
    rig.gate.stop("owner")
    rig.clock.now += STOP_COOLDOWN_S + 1
    rig.guard.own_points = {(5, 5)}
    r = rig.computer.call(other, {"action": "click", "x": 5, "y": 5})
    assert r.text.startswith("no_screenshot"), "after a Stop no old picture is the basis for a click"
    assert shot(rig, other).ok
    assert rig.computer.call(other, {"action": "click", "x": 5, "y": 5}).text.startswith("own_controls")


def test_wrong_arguments_are_refusals_the_agent_can_read_never_exceptions(rig):
    """MEDIUM-02. The same rules at every door and for every batch step."""
    assert shot(rig).ok
    bad = [{"action": "click", "x": "abc", "y": 1}, {"action": "click", "x": 1}, {"action": "click", "x": True, "y": 1},
           {"action": "click", "x": float("nan"), "y": 1}, {"action": "click", "x": 1e12, "y": 1},
           {"action": "move"}, {"action": "drag", "x": 1, "y": 1}, {"action": "drag", "points": "circle"},
           {"action": "drag", "points": [[1, 2]]}, {"action": "drag", "points": [[1, 2], [3, "4"]]},
           {"action": "type", "text": 5}, {"action": "key", "key": ["enter"]}, {"action": "hotkey", "keys": "ctrl"},
           {"action": "hotkey", "keys": ["ctrl", 5]}, {"action": "screenshot", "maxdim": "big"},
           {"action": "zoom", "box": [1, 2, 0, 5]}, {"action": "zoom", "box": [1, 2, 3]}, {"action": "zoom", "box": "all"},
           {"action": "down", "button": "side"}, {"action": "wait", "seconds": "soon"}, {"action": "click", "x": 1, "y": 1, "fast": "yes"},
           {"action": "scroll", "amount": [1]}, {"action": "window_shot", "title": 7},
           {"action": "click", "x": 10 ** 400, "y": 1}, {"action": "zoom", "box": [1, 2, 10 ** 400, 4]},
           {"action": "drag", "points": [[1, 2], [10 ** 400, 4]]}, {"action": "wait", "seconds": -(10 ** 400)}]
    for params in bad:
        r = rig.computer.call(LOCAL, params)
        assert not r.ok and r.text.startswith("bad_arguments"), params
        r = rig.computer.call(LOCAL, {"action": "batch", "steps": [params]})
        assert not r.ok and "FAILED" in r.text, params
    assert [p["action"] for p in rig.backend.ran] == ["screenshot"]
    # A backend that cannot place a point (the screens changed since the picture) is a refusal as well.
    rig.backend.to_screen = lambda x, y: (_ for _ in ()).throw(ValueError("the screens changed since your last screenshot"))
    r = rig.computer.call(LOCAL, {"action": "click", "x": 1, "y": 1})
    assert not r.ok and r.text.startswith("bad_arguments: the screens changed")


def test_nothing_happens_unless_the_sign_that_an_agent_is_working_is_really_up(rig):
    """MEDIUM-03."""
    assert shot(rig).ok
    rig.ui.shows = False
    for params in ({"action": "screenshot"}, {"action": "click", "x": 1, "y": 1}, {"action": "type", "text": "a"}):
        r = rig.computer.call(LOCAL, params)
        assert not r.ok and r.text.startswith("indicator_failed"), params
    assert [p["action"] for p in rig.backend.ran] == ["screenshot"]
    assert rig.log.events("refused")[-1][2]["code"] == "indicator_failed"


def test_refused_is_importable_for_backends():
    assert issubclass(Refused, Exception)


# ---- ASTRA-REVIEW 021584b ---------------------------------------------------------------------------------------
def test_a_call_admitted_before_a_stop_never_runs_under_the_yes_given_after_it(rig):
    """HIGH-01. The call carries its grant; letting the agent in again later is a new grant, not a pardon for the old
    call. Here the owner stops the agent just as its call is about to run, then lets remote agents in without asking,
    and the agent's next call gets in before the old one goes on."""
    rig.gate.allow_unattended(3600)
    late = []

    def stop_and_let_in_again(on, label=""):
        if on and not late:
            late.append(1)
            rig.gate.stop("owner")
            rig.clock.now += STOP_COOLDOWN_S + 1
            rig.gate.allow_unattended(3600)
            assert rig.gate.admit(REMOTE), "the agent is in again"
        return True

    rig.ui.indicator = stop_and_let_in_again
    r = rig.computer.call(REMOTE, {"action": "screenshot"})
    assert not r.ok and r.text.startswith("stopped") and r.image is None
    assert [p["action"] for p in rig.backend.ran] == [], "the old call did nothing"
    assert rig.gate.still_admitted(REMOTE), "while the new session stands"
    assert rig.computer.call(REMOTE, {"action": "screenshot"}).ok, "and the agent's new calls run"


def test_a_picture_taken_while_the_owner_pressed_stop_is_not_handed_over(rig):
    """HIGH-02. The last check comes before the observation is delivered, too."""
    assert shot(rig).ok
    rig.backend.block = lambda _stop: rig.gate.stop("owner") if rig.backend.ran[-1]["action"] == "screenshot" else None
    r = shot(rig)
    assert not r.ok and r.text.startswith("stopped") and r.image is None
    rig.clock.now += STOP_COOLDOWN_S + 1
    rig.backend.block = lambda _stop: rig.gate.stop("owner")
    r = rig.computer.call(LOCAL, {"action": "batch", "steps": [{"action": "screenshot"}]})
    assert not r.ok and r.image is None and "STOPPED" in r.text


def test_only_keys_known_not_to_type_get_past_a_password_field(rig):
    """HIGH-03. Fail closed: a key this program cannot classify counts as typing."""
    for params in ({"action": "key", "key": "a"}, {"action": "key", "key": "space"}, {"action": "key", "key": "num5"},
                   {"action": "key", "key": "apps"}, {"action": "key", "key": "hanja"}, {"action": "key", "key": "volumeup"},
                   {"action": "key", "key": "something-new"}, {"action": "hotkey", "keys": ["shift", "insert"]},
                   {"action": "hotkey", "keys": ["ctrl", "v"]}, {"action": "hotkey", "keys": ["win", "v"]},
                   {"action": "hotkey", "keys": ["alt", "num1"]}, {"action": "type", "text": "\n"}):
        assert produces_text(params), params
    for params in ({"action": "key", "key": "enter"}, {"action": "key", "key": "Tab"}, {"action": "key", "key": "f5"},
                   {"action": "key", "key": "backspace"}, {"action": "hotkey", "keys": ["ctrl", "shift", "tab"]},
                   {"action": "hotkey", "keys": ["alt", "tab"]}, {"action": "key", "key": "esc"}):
        assert not produces_text(params), params


def test_a_key_is_checked_against_the_field_right_before_it_goes_out(rig):
    """HIGH-03. Focus can land in a password field between the first check and the key."""
    rig.settings["trust_local"] = True

    def jump_to_password_box(on, label=""):
        rig.guard.password = True     # the page moves the focus while the frame is being shown
        return True

    rig.ui.indicator = jump_to_password_box
    for params in ({"action": "key", "key": "a"}, {"action": "hotkey", "keys": ["shift", "a"]}):
        rig.guard.password = False
        r = rig.computer.call(LOCAL, params)
        assert not r.ok and r.text.startswith("password_field"), params
    rig.guard.password = False
    assert rig.computer.call(LOCAL, {"action": "key", "key": "enter"}).ok, "enter is not held up by the field"
    rig.ui.indicator = lambda on, label="": True
    rig.guard.password = None                                # a field Windows cannot read
    assert rig.computer.call(LOCAL, {"action": "key", "key": "tab"}).ok
    assert rig.computer.call(LOCAL, {"action": "key", "key": "a"}).text.startswith("password_check_failed")


def test_a_spot_or_a_keyboard_owner_that_cannot_be_named_is_refused(rig):
    """HIGH-04. When it cannot be established that the target is not ours, nothing is sent."""
    rig.settings["trust_local"] = True
    rig.guard.own_window_at = lambda x, y: None
    for params in ({"action": "click", "x": 1, "y": 1}, {"action": "scroll", "amount": 2}, {"action": "down"}):
        r = rig.computer.call(LOCAL, params)
        assert not r.ok and r.text.startswith("no_window"), params
    rig.guard.own_window_foreground = lambda: None
    for params in ({"action": "key", "key": "enter"}, {"action": "type", "text": "hi"}):
        r = rig.computer.call(LOCAL, params)
        assert not r.ok and r.text.startswith("no_focus"), params
    assert rig.backend.ran == []


def test_coordinates_without_a_screenshot_of_ones_own_are_refused_not_guessed(rig):
    """MEDIUM-01. No picture yet, or one forgotten (a Stop, or too many agents since), means no clicking by numbers."""
    rig.settings["trust_local"] = True
    newcomer = dict(LOCAL, session="new")
    for params in ({"action": "click", "x": 5, "y": 5}, {"action": "move", "x": 5, "y": 5},
                   {"action": "drag", "points": [[1, 1], [2, 2]]}, {"action": "scroll", "x": 1, "y": 1, "amount": 1}):
        r = rig.computer.call(newcomer, params)
        assert not r.ok and r.text.startswith("no_screenshot"), params
    assert rig.computer.call(newcomer, {"action": "click"}).ok, "a click where the cursor is needs no picture"
    r = rig.computer.call(newcomer, {"action": "batch", "steps": [{"action": "screenshot"}, {"action": "click", "x": 5, "y": 5}]})
    assert r.ok, "a batch can look first"
    assert rig.computer.call(newcomer, {"action": "click", "x": 5, "y": 5}).ok
    for n in range(16):                                         # sixteen other agents take pictures since
        assert shot(rig, dict(LOCAL, session="other-%d" % n)).ok
    assert rig.computer.call(newcomer, {"action": "click", "x": 5, "y": 5}).text.startswith("no_screenshot")


def test_the_owner_controls_refuse_whenever_a_platform_lookup_fails():
    """ASTRA-REVIEW 3450d60 HIGH-04: only a definite "not ours" lets an agent press; an owner or tray position Windows
    cannot report is a refusal, never a pass."""
    from types import SimpleNamespace

    from rhobear_computer.app import OwnerControls

    def boom(*_a):
        raise OSError("lookup failed")

    def controls(own=False, rect=(100, 100, 120, 120), shell=False, fg=False):
        win = SimpleNamespace(focused_is_password=lambda: False, own_window_at=lambda x, y: own() if callable(own) else own,
                              own_window_foreground=lambda: fg() if callable(fg) else fg,
                              on_shell_tray=lambda x, y: shell() if callable(shell) else shell)
        ui = SimpleNamespace(menu_open=False, tray_icon_rect=lambda: rect() if callable(rect) else rect)
        return OwnerControls(win, ui)

    assert controls().own_window_at(10, 10) is False, "an ordinary window, the icon known to be elsewhere"
    assert controls().own_window_at(110, 110) is True, "the tray icon"
    assert controls(own=None).own_window_at(10, 10) is None, "whose window it is cannot be told"
    assert controls(own=boom).own_window_at(10, 10) is None, "the lookup raised"
    assert controls(rect=boom).own_window_at(10, 10) is None, "the icon lookup raised"
    assert controls(rect=None, shell=True).own_window_at(10, 10) is True, "icon unknown: the notification area is ours"
    assert controls(rect=None, shell=None).own_window_at(10, 10) is None, "icon and area unknown"
    assert controls(rect=None, shell=False).own_window_at(10, 10) is False, "icon unknown, but nowhere near the shell"
    assert controls(fg=None).own_window_foreground() is None
    assert controls(fg=boom).own_window_foreground() is None


# ---- Esc pauses agents until the owner resumes them (owner decision 2026-12-11) ---------------------------------------------------
def test_the_owners_stop_pauses_every_agent_until_the_owner_resumes(rig):
    rig.settings["agent_accept_prompts"] = True
    assert shot(rig).ok and shot(rig, REMOTE).ok
    rig.gate.stop("owner", pause=True)
    rig.clock.now += 3600                                          # long after the old ten seconds
    r = shot(rig, dict(LOCAL, session="s2"))
    assert not r.ok and r.text.startswith("paused") and rig.gate.paused()
    assert shot(rig, dict(REMOTE, session="grant-2")).text.startswith("paused")
    assert rig.ui.asked == [] and rig.backend.ran[-1]["action"] == "screenshot" and len(rig.backend.ran) == 2
    rig.gate.resume()
    assert not rig.gate.paused() and shot(rig, dict(LOCAL, session="s3")).ok and rig.ui.asked == []
    assert rig.log.events("resume")


def test_while_paused_no_question_is_shown(rig):
    assert shot(rig).ok and len(rig.ui.asked) == 1
    rig.gate.stop("owner", pause=True)
    rig.clock.now += 3600
    assert shot(rig, dict(LOCAL, client="Cursor")).text.startswith("paused")
    assert len(rig.ui.asked) == 1


def test_common_names_for_the_windows_key_work(rig):
    """Gemini sends ["super","r"] for Win+R (seen in the customer test, 12-11): other harnesses' names are accepted."""
    assert shot(rig).ok
    assert rig.computer.call(LOCAL, {"action": "hotkey", "keys": ["super", "r"]}).ok
    assert rig.backend.ran[-1]["keys"] == ["win", "r"]
    assert rig.computer.call(LOCAL, {"action": "key", "key": "Meta"}).ok and rig.backend.ran[-1]["key"] == "win"
    r = rig.computer.call(LOCAL, {"action": "batch", "steps": [{"action": "hotkey", "keys": ["control", "c"]}]})
    assert r.ok and rig.backend.ran[-1]["keys"] == ["ctrl", "c"]


def test_resume_lets_agents_back_at_once(rig):
    """Astra 9eb2f09 MEDIUM: the old ten-second cooldown must not outlive the owner's Resume."""
    assert shot(rig).ok
    rig.gate.stop("owner", pause=True)
    rig.gate.resume()
    assert shot(rig, dict(LOCAL, session="s2")).ok
