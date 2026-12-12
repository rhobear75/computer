import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """Every test gets its own empty data folder; nothing touches the real one."""
    monkeypatch.setenv("RHOBEAR_COMPUTER_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("RHOBEAR_COMPUTER_RELAY", raising=False)
    return tmp_path / "home"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class FakeLog:
    def __init__(self, fail=False):
        self.entries, self.fail = [], fail

    def write(self, event, agent=None, **fields):
        self.entries.append((event, dict(agent or {}), fields))
        return not self.fail

    def describe(self, params):
        return {k: v for k, v in params.items() if k in ("x", "y", "key")}

    def events(self, name):
        return [e for e in self.entries if e[0] == name]


class FakeBackend:
    def __init__(self):
        self.ran, self.esc, self.block = [], False, None
        self.state, self.released, self.typing = None, 0, None

    def use_view(self, state):
        self.state = state

    def view(self):
        return self.state

    def release(self):
        self.released += 1

    def to_screen(self, x, y):
        left = (self.state or {}).get("left", 0)
        return int(x) + left, int(y)

    def cursor_pos(self):
        return (5, 5)

    def owner_pressed_stop(self):
        return self.esc

    def window_list(self):
        return [{"title": "Notepad", "width": 800, "height": 600, "minimized": False}]

    def window_shot(self, title, fmt=None, stop=lambda: False):
        return {"ok": True, "title": title, "w": 10, "h": 10, "image": b"WIN", "mime": "image/png"}

    def run(self, params, stop, check_press, check_key, check_text=lambda: None):
        self.ran.append(dict(params))
        if self.block:
            self.block(stop)
        action = params["action"]
        if action == "screenshot":
            self.state = {"left": (int(params.get("monitor", 1) or 1) - 1) * 1000}   # each monitor has its own origin
            return {"ok": True, "image": b"PNG", "mime": "image/png", "imgw": 100, "imgh": 50, "width": 200,
                    "height": 100, "left": self.state["left"], "top": 0}
        if action == "type" and self.typing:
            return self.typing(params, check_text)   # a test's stand-in for typing one character at a time
        if action in ("click", "down"):
            check_press(*self.to_screen(params.get("x", 5), params.get("y", 5)))
        if action in ("type", "key", "hotkey"):
            if stop():
                return {"ok": False, "error": "Stopped by the owner.", "code": "stopped"}
            check_key()
            if action != "type":
                check_text()        # the real backend runs it right before the key goes out
        return {"ok": True}


class FakeGuard:
    def __init__(self):
        self.own_points, self.own_foreground, self.password, self.menu_open = set(), False, False, False

    def owner_ui_active(self):
        return self.menu_open

    def own_window_at(self, x, y):
        return (x, y) in self.own_points

    def own_window_foreground(self):
        return self.own_foreground

    def focused_is_password(self):
        return self.password


class FakeUI:
    def __init__(self, answer=True):
        self.answer, self.asked, self.indicator_calls = answer, [], []

    def ask_consent(self, agent):
        self.asked.append(dict(agent))
        return self.answer(agent) if callable(self.answer) else self.answer

    def indicator(self, on, label=""):
        self.indicator_calls.append((on, label))
        return self.shows

    shows = True

    def indicator_idle(self):
        self.indicator_calls.append(("idle", ""))


LOCAL = {"door": "local", "client": "Claude Code", "session": "s1", "program": "C:\\Program Files\\Claude\\claude.exe"}
REMOTE = {"door": "remote", "client": "ChatGPT", "session": "grant-1", "agent": "a1" * 16}


@pytest.fixture
def rig():
    """A Computer wired to fakes: rig.computer, .gate, .backend, .guard, .ui, .log, .clock, .settings."""
    from rhobear_computer.core import Computer
    from rhobear_computer.safety import Gate, Remembered

    class Rig:
        pass

    r = Rig()
    r.clock, r.log, r.backend, r.guard, r.ui = Clock(), FakeLog(), FakeBackend(), FakeGuard(), FakeUI()
    r.settings = {"trust_local": False, "session_idle_minutes": 15}
    r.stops = []
    # The agents the owner said yes to, as the program keeps them on disk: here a dict the test can look into.
    r.saved, r.device = {}, {"id": "device-1"}
    r.save_fails = False

    def save(data):
        if r.save_fails:
            raise OSError("disk full")
        r.saved.clear()
        r.saved.update(data)

    r.remembered = Remembered(lambda: dict(r.saved), save, device=lambda: r.device["id"], clock=lambda: 1765400000.0)
    r.gate = Gate(lambda agent: r.computer.ask_owner(agent), r.settings, r.log, clock=r.clock,
                  on_stop=lambda: (r.stops.append(1), r.computer.forget_views()), remembered=r.remembered,
                  on_forget=lambda keys: r.forgets.append(list(keys)))
    r.forgets = []
    r.computer = Computer(r.backend, r.guard, r.ui, r.gate, r.log)
    # Coordinates are pixels of an agent's own last screenshot. These two agents start as if they had taken one;
    # a Stop forgets it, as it does in the program.
    from rhobear_computer.safety import agent_key
    for agent in (LOCAL, REMOTE):
        r.computer._keep_view(agent_key(agent), {"left": 0})
    return r
