"""The owner's settings survive a settings file this program cannot read (owner decision 2026-12-11: never fall back to all-off-and-ask)."""
import json
import os

import pytest

from rhobear_computer import config

SWITCHES = ("agent_pair_and_connect", "agent_accept_prompts", "agent_sign_in")


@pytest.fixture(autouse=True)
def fresh_process(monkeypatch):
    """Each test starts as a program that has read nothing yet."""
    monkeypatch.setattr(config, "_last_saved", None)
    monkeypatch.setattr(config, "settings_problem", None)


def all_on():
    for key in SWITCHES:
        config.save_setting(key, True)


def unreadable(file):
    """A settings.json this program may not open: on Windows one written by an elevated process, here a folder."""
    os.unlink(file)
    os.mkdir(file)


def test_the_switches_hold_when_settings_json_cannot_be_read(home):
    all_on()
    unreadable(config.path("settings.json"))
    settings = config.load_settings()
    assert all(settings[key] is True for key in SWITCHES)
    assert config.settings_problem


def test_after_a_restart_the_last_settings_read_are_used(home, monkeypatch):
    all_on()
    monkeypatch.setattr(config, "_last_saved", None)              # the program started again
    unreadable(config.path("settings.json"))
    assert all(config.load_settings()[key] is True for key in SWITCHES)


def test_a_missing_or_half_written_settings_file_keeps_the_switches(home, monkeypatch):
    all_on()
    monkeypatch.setattr(config, "_last_saved", None)
    os.unlink(config.path("settings.json"))
    assert all(config.load_settings()[key] is True for key in SWITCHES)
    with open(config.path("settings.json"), "w", encoding="utf-8") as f:
        f.write('{"agent_accept_prompts": tr')
    monkeypatch.setattr(config, "_last_saved", None)
    assert all(config.load_settings()[key] is True for key in SWITCHES)


def test_a_change_made_while_the_file_is_unreadable_keeps_the_other_switches(home):
    all_on()
    unreadable(config.path("settings.json"))
    config.load_settings()
    os.rmdir(config.path("settings.json"))
    os.unlink(config.path("settings.last.json"))                   # only memory is left
    settings = config.save_setting("log_typed_text", True)
    assert settings["log_typed_text"] is True and all(settings[key] is True for key in SWITCHES)
    with open(config.path("settings.json"), encoding="utf-8") as f:
        on_disk = json.load(f)
    assert all(on_disk[key] is True for key in SWITCHES)


def test_a_new_install_starts_from_the_defaults(home):
    settings = config.load_settings()
    assert all(settings[key] is False for key in SWITCHES) and config.settings_problem is None


def test_settings_recovered_from_the_mirror_are_kept_in_memory(home, monkeypatch):
    """Astra 9eb2f09 HIGH: after a restart, a recovery from settings.last.json holds even if the mirror goes too."""
    all_on()
    monkeypatch.setattr(config, "_last_saved", None)
    unreadable(config.path("settings.json"))
    assert all(config.load_settings()[key] is True for key in SWITCHES)
    os.unlink(config.path("settings.last.json"))
    assert all(config.load_settings()[key] is True for key in SWITCHES) and config.settings_problem


def test_an_unreadable_file_is_reported_even_with_nothing_kept(home):
    """An empty valid object is not a failed read: a file that exists but cannot be opened is always reported."""
    config.load_settings()
    os.mkdir(config.path("settings.json"))
    config.load_settings()
    assert config.settings_problem
