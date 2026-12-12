"""The real thing on Windows: a real screen, real keys into a real edit box, the real password check, the real UI.

These need an interactive desktop (a signed-in session or a CI runner with one); they are skipped elsewhere.
"""
import ctypes
import os
import sys
import threading
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

if sys.platform == "win32":
    import ctypes.wintypes as wt

    from rhobear_computer import guard_win, screen_win, ui_win
    from rhobear_computer.safety import Refused

    u = ctypes.WinDLL("user32", use_last_error=True)
    u.CreateWindowExW.restype = wt.HWND
    u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, wt.HWND, wt.HANDLE, wt.HINSTANCE, ctypes.c_void_p]
    u.SetFocus.argtypes = [wt.HWND]
    u.SetFocus.restype = wt.HWND
    u.SetForegroundWindow.argtypes = [wt.HWND]
    u.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    u.DestroyWindow.argtypes = [wt.HWND]
    u.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
    u.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    u.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
    u.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
    u.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
    u.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, wt.DWORD, ctypes.c_size_t]
    u.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
    u.FindWindowW.restype = wt.HWND
    u.GetAsyncKeyState.argtypes = [ctypes.c_int]
    u.GetAsyncKeyState.restype = ctypes.c_short
    u.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    u.FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
    u.FindWindowExW.restype = wt.HWND

WS_OVERLAPPEDWINDOW, WS_VISIBLE, WS_CHILD, WS_EX_TOPMOST = 0x00CF0000, 0x10000000, 0x40000000, 0x8
ES_PASSWORD, ES_MULTILINE, ES_WANTRETURN = 0x20, 0x4, 0x1000


class EditWindow:
    """A top-level window holding one Win32 edit control, pumped on its own thread."""

    def __init__(self, password=False):
        self.password, self.top, self.edit = password, None, None
        self._ready, self._quit = threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        assert self._ready.wait(10)

    def _run(self):
        style = ES_PASSWORD if self.password else (ES_MULTILINE | ES_WANTRETURN)
        # A tap of Alt lets this process take the foreground. It comes before the window exists: Alt released over
        # our own window would open its menu mode, which swallows the next key typed.
        u.keybd_event(0x12, 0, 0, 0)
        u.keybd_event(0x12, 0, 2, 0)
        time.sleep(0.05)
        self.top = u.CreateWindowExW(WS_EX_TOPMOST, "STATIC", "rhobear-computer test window",
                                     WS_OVERLAPPEDWINDOW | WS_VISIBLE, 200, 200, 520, 220, None, None, None, None)
        self.edit = u.CreateWindowExW(0, "EDIT", "", WS_CHILD | WS_VISIBLE | style, 10, 10, 480, 150, self.top, None,
                                      None, None)
        u.SetForegroundWindow(self.top)
        u.SetFocus(self.edit)
        self._ready.set()
        msg = wt.MSG()
        while not self._quit.is_set():
            while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
            time.sleep(0.005)
        u.DestroyWindow(self.top)

    def text(self):
        buf = ctypes.create_unicode_buffer(4096)
        u.GetWindowTextW(self.edit, buf, 4096)
        return buf.value

    def settled_text(self, expected, seconds=8.0):
        """The text once the window has caught up with its key queue (the first CJK glyph can load a font)."""
        end = time.monotonic() + seconds
        while self.text() != expected and time.monotonic() < end:
            time.sleep(0.05)
        return self.text()

    def rect(self):
        r = wt.RECT()
        u.GetWindowRect(self.top, ctypes.byref(r))
        return r

    def close(self):
        self._quit.set()
        self._thread.join(5)


@pytest.fixture
def backend():
    b = screen_win.Backend()
    yield b
    b.release()


def never():
    return False


def ok_press(_x, _y):
    return None


def ok_key():
    return None


def test_screenshot_is_a_real_picture_and_maps_clicks_back_to_the_screen(backend):
    r = backend.run({"action": "screenshot", "maxdim": 800}, never, ok_press, ok_key)
    assert r["ok"] and r["mime"] == "image/png" and r["image"][:8] == b"\x89PNG\r\n\x1a\n"
    assert max(r["imgw"], r["imgh"]) <= 800 and r["width"] >= r["imgw"]
    assert backend.to_screen(r["imgw"], r["imgh"]) == pytest.approx((r["left"] + r["width"], r["top"] + r["height"]), abs=2)
    j = backend.run({"action": "screenshot", "format": "jpeg"}, never, ok_press, ok_key)
    assert j["mime"] == "image/jpeg" and j["image"][:2] == b"\xff\xd8" and len(j["image"]) > 1000


def test_typing_lands_exactly_as_given_whatever_the_keyboard_layout(backend):
    win = EditWindow()
    try:
        time.sleep(0.4)
        text = "Hello, RHOBEAR! é ñ 日本 #@{}[]~"
        r = backend.run({"action": "type", "text": text, "interval": 0.005}, never, ok_press, ok_key)
        assert r["ok"], r
        assert win.settled_text(text) == text
    finally:
        win.close()


def test_typing_stops_the_moment_the_owner_stops_it(backend):
    win = EditWindow()
    try:
        time.sleep(0.4)
        typed = []
        r = backend.run({"action": "type", "text": "abcdefghij", "interval": 0.01},
                        lambda: len(typed) >= 3 or typed.append(1), ok_press, ok_key)
        assert r["ok"] is False and r["code"] == "stopped"
        assert win.settled_text("abc") == "abc"
        time.sleep(0.3)
        assert win.text() == "abc"
    finally:
        win.close()


def test_mouse_glides_to_the_target_and_esc_polling_sees_no_ghost(backend):
    backend.run({"action": "screenshot"}, never, ok_press, ok_key)
    st = backend._state
    tx, ty = 300, 300
    r = backend.run({"action": "move", "x": tx * st["scale"], "y": ty * st["scale"], "fast": True}, never, ok_press, ok_key)
    assert r["ok"] and backend.cursor_pos() == pytest.approx((st["left"] + tx, st["top"] + ty), abs=2)
    assert backend.owner_pressed_stop() is False
    backend.run({"action": "key", "key": "esc"}, never, ok_press, ok_key)     # our own Esc is not the owner's Stop
    assert backend.owner_pressed_stop() is False


class SteppedClock:
    """perf_counter for a glide: each call moves on by `step` seconds, so the number of steps is known."""

    def __init__(self, step):
        self.now, self.step = 1000.0, step

    def __call__(self):
        self.now += self.step
        return self.now


def glide_events(backend, monkeypatch, step, duration=None, stop=lambda: False):
    events = []
    monkeypatch.setattr(backend, "emit", lambda ev: events.append(ev))
    monkeypatch.setattr(screen_win.time, "perf_counter", SteppedClock(step))
    monkeypatch.setattr(screen_win.time, "sleep", lambda s: None)
    u.SetCursorPos(100, 100)
    try:
        backend.glide(400, 300, stop, duration=duration)
    finally:
        monkeypatch.undo()
    return [e for e in events if e.get("t") == "pos"]


@pytest.mark.parametrize("step", [0.05, 0.061, 0.07, 0.083])   # last step lands on odd and on even iterations
def test_the_halo_always_hears_the_glides_target(backend, monkeypatch, step):
    events = glide_events(backend, monkeypatch, step)
    assert events and events[-1] == dict(backend.frac(400, 300), t="pos")
    assert backend.cursor_pos() == (400, 300)


def test_a_zero_duration_glide_jumps_to_the_target_and_ends(backend, monkeypatch):
    events = glide_events(backend, monkeypatch, 0.0, duration=0)    # the clock does not even move
    assert events[-1] == dict(backend.frac(400, 300), t="pos") and backend.cursor_pos() == (400, 300)


def test_a_stopped_glide_stops_short_of_the_target(backend, monkeypatch):
    calls = []

    def stop():
        calls.append(1)
        return len(calls) > 3

    with pytest.raises(screen_win.Stopped):
        glide_events(backend, monkeypatch, 0.05, stop=stop)
    assert backend.cursor_pos() != (400, 300)


def test_the_program_behind_a_local_connection_is_named_by_windows():
    import socket
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    cli = socket.create_connection(srv.getsockname())
    conn, _ = srv.accept()
    try:
        cport, sport = cli.getsockname()[1], srv.getsockname()[1]
        me = guard_win._exe_of(os.getpid())
        assert me
        assert guard_win.caller_program(cport, sport, own_exe="C:\\no\\such.exe") == os.path.normcase(me)
        assert guard_win.caller_program(1, sport) is None          # no such connection: nobody is named
    finally:
        conn.close()
        cli.close()
        srv.close()


def test_the_stdio_bridge_case_names_the_program_that_started_it():
    """A child we start connects; told the child's program is "ours" (the bridge), the lookup names us, its parent."""
    import socket
    import subprocess
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    sport = srv.getsockname()[1]
    ps = os.path.join(os.environ["SystemRoot"], "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    child = subprocess.Popen([ps, "-NoProfile", "-Command",
                              "$c = New-Object Net.Sockets.TcpClient('127.0.0.1', %d); "
                              "[Console]::Out.WriteLine($c.Client.LocalEndPoint.Port); Start-Sleep 20" % sport],
                             stdout=subprocess.PIPE, text=True)
    conn, _ = srv.accept()
    try:
        cport = int(child.stdout.readline())
        me = os.path.normcase(guard_win._exe_of(os.getpid()))
        child_exe = guard_win._exe_of(child.pid)
        assert guard_win.caller_program(cport, sport, own_exe="C:\\no\\such.exe") == os.path.normcase(child_exe)
        assert guard_win.caller_program(cport, sport, own_exe=child_exe) == me     # the parent: this test's python
        assert guard_win.caller_program(cport, sport, own_exe=me) == os.path.normcase(child_exe)
    finally:
        child.kill()
        conn.close()
        srv.close()


def test_the_password_check_knows_a_password_box_from_a_plain_one():
    plain = EditWindow(password=False)
    try:
        time.sleep(0.5)
        assert guard_win.focused_is_password() is False
    finally:
        plain.close()
    secret = EditWindow(password=True)
    try:
        time.sleep(0.5)
        assert guard_win.focused_is_password() is True
    finally:
        secret.close()


def test_the_accessibility_check_itself_reports_password_boxes():
    """The UI Automation path on its own, which is what covers browsers and modern apps."""
    secret = EditWindow(password=True)
    try:
        time.sleep(0.5)
        assert guard_win._uia_focused_is_password() is True
    finally:
        secret.close()
    plain = EditWindow(password=False)
    try:
        time.sleep(0.5)
        assert guard_win._uia_focused_is_password() is False
    finally:
        plain.close()


def test_our_own_windows_are_recognised_and_others_are_not():
    win = EditWindow()
    try:
        time.sleep(0.4)
        r = win.rect()
        assert guard_win.own_window_at((r.left + r.right) // 2, r.top + 10) is True
        assert guard_win.own_window_foreground() is True
    finally:
        win.close()
    time.sleep(0.3)
    assert guard_win.own_window_at(1, 1) is False


def test_the_pairing_token_is_kept_under_the_windows_users_key():
    blob = guard_win.protect("rho_cmp_dt_secret")
    assert "secret" not in blob and guard_win.unprotect(blob) == "rho_cmp_dt_secret"


def test_tray_frame_hook_and_the_unanswered_question(backend):
    stops = []
    ui = ui_win.WinUI(backend, lambda: [("Quit", None, False)], lambda: stops.append(1), consent_timeout_s=1)
    thread = threading.Thread(target=ui.run, daemon=True)
    thread.start()
    assert ui.wait_ready(10)
    ui.indicator(True, "Test agent (remote)")
    ui.watch_escape(True)
    time.sleep(0.5)
    assert ui._showing is True and ui._hook
    # The frame must not swallow clicks or count as "our own window" for the guard.
    assert guard_win.own_window_at(2, 2) is False
    # A physical-looking Esc (not sent through the backend) is the owner's Stop.
    u.keybd_event(0x1B, 0, 0, 0)
    u.keybd_event(0x1B, 0, 2, 0)
    time.sleep(0.5)
    assert stops == [1]
    # The agent's own Esc key press is not.
    backend.run({"action": "key", "key": "esc"}, never, ok_press, ok_key)
    time.sleep(0.5)
    assert stops == [1]
    started = time.monotonic()
    assert ui.ask_consent({"door": "remote", "client": "Test agent", "session": "s"}) is False   # nobody answered
    assert 0.5 < time.monotonic() - started < 10
    ui.indicator(False)
    ui.watch_escape(False)
    time.sleep(0.3)
    assert ui._showing is False and ui._hook is None
    ui.quit()
    thread.join(10)
    assert not thread.is_alive()


def test_the_teal_cursor_always_gives_the_owners_cursor_back(backend, home):
    backend.cursor.show()
    assert backend.cursor._on and os.path.exists(home / "cursor.cur")
    backend.cursor.press(True)
    backend.cursor.press(False)
    backend.release()
    assert backend.cursor._on is False


# ---- ASTRA-REVIEW 04b76ef, on the real desktop ----------------------------------------------------------------------
def wait_for(condition, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.02)
    return bool(condition())


@pytest.fixture
def ui(backend):
    stops = []
    w = ui_win.WinUI(backend, lambda: [("Stop all agents now (Esc)", lambda: None, False), ("Quit", None, False)],
                     lambda: stops.append(1), consent_timeout_s=30)
    w.stops = stops
    thread = threading.Thread(target=w.run, daemon=True)
    thread.start()
    assert w.wait_ready(10)
    yield w
    w.quit()
    thread.join(10)


def test_the_owners_esc_is_heard_however_often_the_agent_presses_esc_itself(backend, ui):
    """HIGH-02. Esc is told apart by where it came from, not by when: an agent cannot drown the owner's Esc out."""
    ui.watch_escape(True)
    assert wait_for(lambda: ui._hook)
    for i in range(8):
        backend.run({"action": "key", "key": "esc"}, never, ok_press, ok_key)        # the agent's own Esc, over and over
        if i == 4:
            u.keybd_event(0x1B, 0, 0, 0)                                                # the owner's, in the thick of it
            u.keybd_event(0x1B, 0, 2, 0)
    assert wait_for(lambda: ui.stops == [1]), ui.stops
    time.sleep(0.4)
    assert ui.stops == [1], "one Stop for the owner's Esc, none for the eight the agent sent"
    backend.run({"action": "hotkey", "keys": ["shift", "esc"]}, never, ok_press, ok_key)
    time.sleep(0.4)
    assert ui.stops == [1], "an Esc inside the agent's own shortcut is the agent's too"
    ui.watch_escape(False)


def test_stop_takes_the_consent_question_off_the_screen_and_esc_is_watched_while_it_is_up(backend, ui):
    """HIGH-01. With nobody in yet there is no session, but the question on screen is still the owner's to stop."""
    answers = []
    asker = threading.Thread(target=lambda: answers.append(ui.ask_consent({"door": "remote", "client": "Test agent", "session": "s"})),
                             daemon=True)
    started = time.monotonic()
    asker.start()
    assert wait_for(lambda: u.FindWindowW("#32770", ui_win.CONSENT_TITLE))
    assert wait_for(lambda: ui._hook), "Esc is listened for while the question is up, though no agent holds a session"
    u.keybd_event(0x1B, 0, 0, 0)
    u.keybd_event(0x1B, 0, 2, 0)
    assert wait_for(lambda: ui.stops == [1])
    assert ui.dismiss_consent() == 1                     # what the app does on every Stop
    asker.join(5)
    assert answers == [False] and time.monotonic() - started < 10, "answered No at once, not after the 30 s timeout"
    assert wait_for(lambda: ui._hook is None), "and the hook is gone again"
    assert ui.dismiss_consent() == 0


def test_the_open_tray_menu_and_the_tray_icon_are_the_owners(backend, ui):
    """HIGH-04. The menu window and the icon are not ordinary windows of this process's making; both are guarded."""
    assert ui.menu_open is False
    ui.post(ui._show_menu)
    assert wait_for(lambda: ui.menu_open), "the menu is open"
    menu = None

    def find_menu():
        nonlocal menu
        menu = u.FindWindowW("#32768", None)
        return bool(menu)

    assert wait_for(find_menu)
    r = wt.RECT()
    u.GetWindowRect(menu, ctypes.byref(r))
    assert guard_win.own_window_at((r.left + r.right) // 2, (r.top + r.bottom) // 2) is True, "a press on the menu is refused"
    ui.close_menu()
    assert wait_for(lambda: ui.menu_open is False), "and it closes without anything having been chosen"
    rect = ui.tray_icon_rect()
    assert ui.tray_icon_at(-5000, -5000) is False
    if rect:                                              # a desktop with a visible notification area
        assert ui.tray_icon_at((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2) is True
        assert ui.tray_icon_at(rect[2] + 50, rect[3] + 50) is False


def test_a_setting_chosen_in_the_real_tray_menu_by_injected_keys_is_refused(backend):
    """ASTRA-REVIEW 80d4e96 HIGH-NEW-01, on a real menu: keys sent with SendInput (as an agent's are) choose an
    owner-only item, and it is refused, because Windows marks them injected. (A runner has no physical keyboard, so
    the owner's own-hand path is covered by the MenuInput unit test.)"""
    from rhobear_computer.app import OwnerOnly
    changed, refused = [], []
    item = OwnerOnly(lambda: changed.append(1), may_change=lambda: True, refused=lambda why: refused.append(why))
    w = ui_win.WinUI(backend, lambda: [("Sign in for me", item, False)], lambda: None, consent_timeout_s=30)
    thread = threading.Thread(target=w.run, daemon=True)
    thread.start()
    assert w.wait_ready(10)
    try:
        w.post(w._show_menu)
        assert wait_for(lambda: w.menu_open and u.FindWindowW("#32768", None))
        for vk in (0x28, 0x0D):                            # Down, Enter: injected, like every key an agent sends
            u.keybd_event(vk, 0, 0, 0)
            u.keybd_event(vk, 0, 2, 0)
        assert wait_for(lambda: refused == ["agent_input"]), refused
        assert changed == []
    finally:
        w.quit()
        thread.join(10)


def test_the_frame_is_really_up_before_an_action_starts_and_a_late_hide_cannot_take_it_down(backend, ui):
    """MEDIUM-03."""
    assert ui.indicator(True, "Test agent (remote)") is True and ui._showing is True, "shown, and known to be"
    stale = ui._frame_gen
    assert ui.indicator(True, "Test agent (remote)") is True          # the next action starts
    ui._idle_out(stale)                                              # the first action's hide timer fires late
    time.sleep(0.3)
    assert ui._showing is True, "the newer action's frame stays"
    ui._idle_out(ui._frame_gen)
    assert wait_for(lambda: ui._showing is False)
    ui.indicator(False)


def test_typing_looks_at_the_field_again_before_every_character(backend):
    """HIGH-03. The check passed to the backend runs before each character; a refusal stops the text right there."""
    win = EditWindow()
    try:
        time.sleep(0.4)
        looks = []

        def check_text():
            looks.append(1)
            if len(looks) == 3:
                raise Refused("password_field", "the focus is in a password field now")

        with pytest.raises(Refused):
            backend.run({"action": "type", "text": "abcdef", "interval": 0.01}, never, ok_press, ok_key, check_text)
        assert win.settled_text("ab") == "ab"
        time.sleep(0.3)
        assert win.text() == "ab" and len(looks) == 3
        # Enter and Tab are not characters: they are sent without that check, the next character is checked again.
        looks.clear()
        backend.run({"action": "type", "text": "c\nd", "interval": 0.01}, never, ok_press, ok_key, lambda: looks.append(1))
        assert len(looks) == 2
    finally:
        win.close()


def test_nothing_is_pressed_after_stop_not_even_the_rest_of_a_triple_click(backend, monkeypatch):
    """HIGH-02. The last look is immediately before each press, key and scroll."""
    win = EditWindow()
    try:
        backend._ours = lambda _hwnd: False   # the test's window lives in this test process; the program's own do not
        time.sleep(0.4)
        assert backend.run({"action": "screenshot"}, never, ok_press, ok_key)["ok"]   # the drag below points by numbers
        r = win.rect()
        u.SetCursorPos((r.left + r.right) // 2, (r.top + r.bottom) // 2)
        g = backend.pag()
        clicks, keys, scrolls, downs = [], [], [], []
        monkeypatch.setattr(g, "click", lambda **k: clicks.append(k))
        monkeypatch.setattr(g, "press", lambda *a, **k: keys.append(a))
        monkeypatch.setattr(g, "hotkey", lambda *a, **k: keys.append(a))
        monkeypatch.setattr(g, "scroll", lambda *a, **k: scrolls.append(a))
        monkeypatch.setattr(g, "mouseDown", lambda **k: downs.append(k))
        # Stop arrives after the first of three clicks: the other two never happen.
        result = backend.run({"action": "triple_click"}, lambda: len(clicks) >= 1, ok_press, ok_key)
        assert len(clicks) == 1 and result["code"] == "stopped"
        for params in ({"action": "click"}, {"action": "double_click"}, {"action": "down"}, {"action": "scroll", "amount": 3},
                       {"action": "key", "key": "a"}, {"action": "hotkey", "keys": ["ctrl", "a"]},
                       {"action": "key", "key": "esc"}, {"action": "focus", "title": "rhobear-computer test window"},
                       {"action": "drag", "x": 1, "y": 1, "x2": 9, "y2": 9}):
            result = backend.run(params, lambda: True, ok_press, ok_key)
            assert result["ok"] is False and result["code"] == "stopped", params
        assert len(clicks) == 1 and keys == [] and scrolls == [] and downs == [] and backend._held == set()
        time.sleep(0.2)
        assert win.text() == ""
    finally:
        win.close()


def test_a_held_button_is_let_go_when_everything_is_released(backend):
    win = EditWindow()
    try:
        time.sleep(0.4)
        r = win.rect()
        u.SetCursorPos((r.left + r.right) // 2, (r.top + r.bottom) // 2)
        assert backend.run({"action": "down"}, never, ok_press, ok_key)["ok"]
        assert backend._held == {"left"} and u.GetAsyncKeyState(0x01) & 0x8000
        backend.release()                                             # every Stop path ends here
        time.sleep(0.1)
        assert backend._held == set() and not u.GetAsyncKeyState(0x01) & 0x8000
    finally:
        win.close()


def test_a_picture_from_before_the_screens_changed_is_no_basis_for_a_click_and_a_zoom_never_leaves_its_picture(backend):
    """MEDIUM-01 and MEDIUM-02."""
    first = backend.run({"action": "screenshot"}, never, ok_press, ok_key)
    zoom = backend.run({"action": "screenshot", "box": [10, 10, 10_000_000, 10_000_000]}, never, ok_press, ok_key)
    assert zoom["ok"] and zoom["width"] <= first["width"] and zoom["height"] <= first["height"]
    assert zoom["left"] >= first["left"] and zoom["top"] >= first["top"]
    view = dict(backend.view())
    backend.use_view(dict(view, desktop=(0, 0, 1, 1)))                # a monitor was unplugged since this picture
    with pytest.raises(ValueError, match="take a new screenshot"):
        backend.to_screen(5, 5)
    backend.use_view(None)                                            # an agent that has not looked yet
    with pytest.raises(ValueError, match="take a screenshot"):
        backend.to_screen(5, 5)


def test_a_window_that_cannot_be_captured_is_an_error_the_agent_can_read(backend):
    win = EditWindow()
    try:
        backend._ours = lambda _hwnd: False   # the test's window lives in this test process; the program's own do not
        time.sleep(0.4)
        r = backend.window_shot("rhobear-computer test window")
        assert (r["ok"] and r["image"][:4] == b"\x89PNG") or (r["ok"] is False and "screenshot" in r["error"])
        assert backend.window_shot("no such window anywhere")["ok"] is False
    finally:
        win.close()


# ---- ASTRA-REVIEW 021584b, on the real desktop ------------------------------------------------------------------
def test_a_stop_waits_for_the_one_input_on_its_way_and_nothing_stays_held(backend):
    """HIGH-02. The press and its last look happen under the input lock; release() takes the same lock, so a button
    pressed in the instant a Stop arrives is let go of, not left down."""
    win = EditWindow()
    try:
        time.sleep(0.4)
        r = win.rect()
        u.SetCursorPos((r.left + r.right) // 2, (r.top + r.bottom) // 2)
        looking = threading.Event()

        def slow_last_look(_x, _y):
            looking.set()
            time.sleep(0.4)                       # the Stop lands while this press is on its way

        presser = threading.Thread(target=lambda: backend.run({"action": "down"}, never, slow_last_look, ok_key))
        presser.start()
        assert looking.wait(5)
        started = time.monotonic()
        backend.release()                         # what every Stop ends with
        waited = time.monotonic() - started
        presser.join(5)
        time.sleep(0.1)
        assert waited > 0.2, "release waited for the press already on its way"
        assert backend._held == set() and not u.GetAsyncKeyState(0x01) & 0x8000, "and let go of it"
    finally:
        win.close()


def test_a_key_that_would_type_is_checked_against_the_field_as_it_goes_out(backend):
    """HIGH-03. Keys and shortcuts go through the same last look as typed text."""
    win = EditWindow()
    try:
        time.sleep(0.4)

        def password_now():
            raise Refused("password_field", "the focus is in a password field now")

        for params in ({"action": "key", "key": "a"}, {"action": "hotkey", "keys": ["shift", "b"]}):
            with pytest.raises(Refused):
                backend.run(params, never, ok_press, ok_key, password_now)
        time.sleep(0.3)
        assert win.text() == "", "nothing reached the field"
        assert backend.run({"action": "key", "key": "c"}, never, ok_press, ok_key)["ok"]
        assert win.settled_text("c") == "c"
    finally:
        win.close()


def test_an_agent_cannot_bring_forward_or_capture_this_programs_own_windows(backend, ui):
    """HIGH-04. focus and window_shot never pick the consent question, whatever title the agent asks for."""
    answers = []
    asker = threading.Thread(target=lambda: answers.append(ui.ask_consent({"door": "remote", "client": "Test agent",
                                                                              "session": "s"})), daemon=True)
    asker.start()
    try:
        assert wait_for(lambda: u.FindWindowW("#32770", ui_win.CONSENT_TITLE))
        r = backend.run({"action": "focus", "title": ui_win.CONSENT_TITLE}, never, ok_press, ok_key)
        assert r["ok"] is False and "no window matched" in r["error"]
        r = backend.window_shot(ui_win.CONSENT_TITLE)
        assert r["ok"] is False and "no visible window" in r["error"]
    finally:
        ui.dismiss_consent()
        asker.join(5)
    assert answers == [False]


def test_the_real_dispatch_path_refuses_the_consent_question_and_the_tray_icon(backend, ui, monkeypatch):
    """HIGH-04, end to end: the agent's own call, the real guard (WindowFromPoint, the foreground window, the tray
    icon's rectangle) and the real backend, with a real consent question on the screen."""
    from conftest import LOCAL, FakeLog

    from rhobear_computer.app import OwnerControls
    from rhobear_computer.core import Computer
    from rhobear_computer.safety import Gate

    log = FakeLog()
    gate = Gate(lambda _agent: True, {"trust_local": True, "session_idle_minutes": 15}, log)
    computer = Computer(backend, OwnerControls(guard_win, ui), ui, gate, log)
    answers = []
    asker = threading.Thread(target=lambda: answers.append(ui.ask_consent({"door": "remote", "client": "Test agent",
                                                                              "session": "s"})), daemon=True)
    asker.start()
    try:
        box = None

        def find_box():
            nonlocal box
            box = u.FindWindowW("#32770", ui_win.CONSENT_TITLE)
            return bool(box)

        assert wait_for(find_box)
        no = u.FindWindowExW(box, None, "Button", "&No")
        assert no
        b = wt.RECT()
        u.GetWindowRect(no, ctypes.byref(b))
        shot = computer.call(LOCAL, {"action": "screenshot", "maxdim": 4000})
        assert shot.ok
        st = backend.view()

        def in_picture(x, y):
            return (x - st["left"]) * st["scale"], (y - st["top"]) * st["scale"]

        x, y = in_picture((b.left + b.right) // 2, (b.top + b.bottom) // 2)
        r = computer.call(LOCAL, {"action": "click", "x": x, "y": y})
        assert not r.ok and r.text.startswith("own_controls"), r.text
        u.SetForegroundWindow(box)
        assert wait_for(lambda: guard_win.own_window_foreground() is True), "the question has the keyboard"
        r = computer.call(LOCAL, {"action": "key", "key": "enter"})
        assert not r.ok and r.text.startswith("own_controls"), r.text
        # The tray icon lives in the shell's window, so it is asked of the UI: a rectangle Windows reports is ours.
        icon = (st["left"] + 40, st["top"] + 40, st["left"] + 60, st["top"] + 60)
        monkeypatch.setattr(ui, "tray_icon_rect", lambda: icon)
        r = computer.call(LOCAL, {"action": "click", "x": in_picture(50 + st["left"], 50 + st["top"])[0],
                                  "y": in_picture(50 + st["left"], 50 + st["top"])[1]})
        assert not r.ok and r.text.startswith("own_controls"), r.text
    finally:
        ui.dismiss_consent()
        asker.join(5)
    assert answers == [False], "nothing the agent sent answered the question"


def test_every_capture_failure_is_an_error_the_agent_can_read(backend, monkeypatch):
    """LOW-01. Each Windows call that can fail is checked, deterministically."""
    win = EditWindow()
    try:
        backend._ours = lambda _hwnd: False   # the test's window lives in this test process; the program's own do not
        time.sleep(0.4)
        title = "rhobear-computer test window"
        assert backend.window_shot(title)["ok"]
        monkeypatch.setattr(screen_win.user32, "IsHungAppWindow", lambda _hwnd: True)
        assert "not responding" in backend.window_shot(title)["error"]
        monkeypatch.setattr(screen_win.user32, "IsHungAppWindow", lambda _hwnd: False)
        monkeypatch.setattr(screen_win.user32, "PrintWindow", lambda *_a: 0)
        assert "did not let itself be captured" in backend.window_shot(title)["error"]
        monkeypatch.undo()
        monkeypatch.setattr(screen_win.gdi32, "GetDIBits", lambda *_a: 0)
        assert "could not read" in backend.window_shot(title)["error"]
        monkeypatch.undo()
        monkeypatch.setattr(screen_win.gdi32, "CreateCompatibleBitmap", lambda *_a: 0)
        assert "could not capture" in backend.window_shot(title)["error"]
    finally:
        win.close()


# ---- ASTRA-REVIEW 3450d60 ---------------------------------------------------------------------------------------
def test_a_window_whose_owner_windows_cannot_name_is_refused_not_passed(backend, monkeypatch):
    """HIGH-04: GetWindowThreadProcessId failing is not "someone else's window"."""
    win = EditWindow()
    try:
        time.sleep(0.4)
        r = win.rect()
        cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
        assert guard_win.own_window_at(cx, cy) is True, "the test's window is this process's own"
        monkeypatch.setattr(guard_win.user32, "GetWindowThreadProcessId", lambda *_a: 0)
        assert guard_win.own_window_at(cx, cy) is None
        assert guard_win.own_window_foreground() is None
    finally:
        win.close()


def test_the_shell_notification_area_is_recognised_where_the_tray_icon_can_sit(backend):
    """HIGH-04: with no rectangle for the icon, the taskbar stands in for it."""
    win = EditWindow()
    try:
        time.sleep(0.4)
        r = win.rect()
        assert guard_win.on_shell_tray((r.left + r.right) // 2, (r.top + r.bottom) // 2) is False
        bar = u.FindWindowW("Shell_TrayWnd", None)
        if bar:                                            # a runner whose desktop has a taskbar
            b = wt.RECT()
            u.GetWindowRect(bar, ctypes.byref(b))
            assert guard_win.on_shell_tray(b.right - 5, (b.top + b.bottom) // 2) is True
    finally:
        win.close()


def test_a_window_that_never_draws_itself_holds_nothing_past_stop_or_the_deadline(backend, monkeypatch):
    """HIGH-02: PrintWindow waits on the window; the capture gives up at Stop or at its deadline, and the desktop
    is free for the next call at once."""
    win = EditWindow()
    released = threading.Event()
    real = screen_win.user32.PrintWindow
    try:
        backend._ours = lambda _hwnd: False
        time.sleep(0.4)
        title = "rhobear-computer test window"
        monkeypatch.setattr(screen_win.user32, "PrintWindow", lambda *a: (released.wait(20), real(*a))[1])
        stop_at = time.monotonic() + 0.3
        started = time.monotonic()
        r = backend.window_shot(title, None, lambda: time.monotonic() >= stop_at)
        assert r["ok"] is False and r["code"] == "stopped" and time.monotonic() - started < 1.5
        r = backend.window_shot(title)
        assert r["ok"] is False and "still waiting" in r["error"], "no second thread piles up on the same window"
        assert backend.run({"action": "screenshot"}, never, ok_press, ok_key)["ok"], "the desktop is not held"
        released.set()
        backend._capturing.join(5)
        released.clear()
        backend.capture_deadline_s = 0.5
        started = time.monotonic()
        r = backend.window_shot(title)
        assert r["ok"] is False and "in time" in r["error"] and time.monotonic() - started < 2
        released.set()
        backend._capturing.join(5)
        monkeypatch.setattr(screen_win.user32, "PrintWindow", real)
        assert backend.window_shot(title)["ok"], "and a window that answers is captured as before"
    finally:
        released.set()
        win.close()


def test_stop_during_a_stuck_window_capture_ends_the_call_and_the_next_one_runs(backend, ui, monkeypatch):
    """HIGH-02 end to end: the agent's own call through the real core, gate and backend."""
    from conftest import LOCAL, FakeLog

    from rhobear_computer.app import OwnerControls
    from rhobear_computer.core import Computer
    from rhobear_computer.safety import Gate

    win = EditWindow()
    released = threading.Event()
    real = screen_win.user32.PrintWindow
    try:
        backend._ours = lambda _hwnd: False
        time.sleep(0.4)
        log = FakeLog()
        now = [1000.0]
        gate = Gate(lambda _agent: True, {"trust_local": True, "session_idle_minutes": 15}, log, clock=lambda: now[0])
        computer = Computer(backend, OwnerControls(guard_win, ui), ui, gate, log)
        monkeypatch.setattr(screen_win.user32, "PrintWindow", lambda *a: (released.wait(20), real(*a))[1])
        results = []
        caller = threading.Thread(target=lambda: results.append(
            computer.call(LOCAL, {"action": "window_shot", "title": "rhobear-computer test window"})), daemon=True)
        caller.start()
        assert wait_for(lambda: backend._capturing is not None and backend._capturing.is_alive())
        started = time.monotonic()
        gate.stop("owner")
        caller.join(3)
        assert not caller.is_alive() and time.monotonic() - started < 2, "Stop ended the call"
        assert results and not results[0].ok
        now[0] += 11                       # past the Stop cooldown, as when the owner lets the agent in again
        r = computer.call(LOCAL, {"action": "screenshot"})
        assert r.ok, "the agent let in again is served while the old capture still waits"
    finally:
        released.set()
        win.close()


def test_focus_reports_what_windows_actually_did(backend, monkeypatch):
    """MEDIUM (3450d60): a focus Windows refused is an error, not a success."""
    win = EditWindow()
    try:
        backend._ours = lambda _hwnd: False
        time.sleep(0.4)
        r = backend.run({"action": "focus", "title": "rhobear-computer test window"}, never, ok_press, ok_key)
        assert r["ok"] is True and screen_win.user32.GetForegroundWindow() == win.top
        monkeypatch.setattr(screen_win.user32, "SetForegroundWindow", lambda _hwnd: 0)
        monkeypatch.setattr(screen_win.user32, "GetForegroundWindow", lambda: None)
        r = backend.run({"action": "focus", "title": "rhobear-computer test window"}, never, ok_press, ok_key)
        assert r["ok"] is False and "did not bring" in r["error"]
    finally:
        win.close()


def test_focus_and_capture_never_pick_a_window_whose_owner_windows_cannot_name(backend, monkeypatch):
    """ASTRA-REVIEW c28ace8 HIGH-1: the backend picks windows by the guard's one fail-closed ownership rule."""
    win = EditWindow()
    try:
        time.sleep(0.4)
        title = "rhobear-computer test window"
        assert guard_win.owns_window(win.top) is True, "the test's window is this process's own"
        monkeypatch.setattr(guard_win.user32, "GetWindowThreadProcessId", lambda *_a: 0)
        assert guard_win.owns_window(win.top) is None
        r = backend.run({"action": "focus", "title": title}, never, ok_press, ok_key)
        assert r["ok"] is False and "no window matched" in r["error"]
        assert "no visible window" in backend.window_shot(title)["error"]
    finally:
        win.close()


# ---- Rho's glow and cua's glide (the look the owner chose) -----------------------------------------------------------
def test_the_glow_is_on_every_screen_in_screenshots_clicks_pass_through_and_the_halo_follows_the_glide(backend, ui):
    import mss
    from rhobear_computer import glow_win
    assert ui.indicator(True, "Test agent (remote)") is True
    assert wait_for(lambda: len(ui.glow.edges) == len(glow_win.monitors()) and ui.glow.halo)
    time.sleep(0.4)
    with mss.mss() as m:
        mon = m.monitors[1]
        shot = m.grab({"left": mon["left"], "top": mon["top"] + mon["height"] // 2, "width": 2, "height": 1})
    b, g, r = shot.raw[0], shot.raw[1], shot.raw[2]
    assert abs(r - glow_win.ACCENT[0]) < 40 and abs(g - glow_win.ACCENT[1]) < 40 and abs(b - glow_win.ACCENT[2]) < 40, \
        "the accent edge is what a screenshot sees at the screen's edge"
    assert guard_win.own_window_at(mon["left"] + 1, mon["top"] + mon["height"] // 2) is False, "clicks pass through"
    backend.run({"action": "screenshot"}, never, ok_press, ok_key)
    st = backend._state
    backend.run({"action": "move", "x": 400 * st["scale"], "y": 300 * st["scale"]}, never, ok_press, ok_key)
    assert wait_for(lambda: ui.glow.cur["tx"] == st["left"] + 400 and ui.glow.cur["ty"] == st["top"] + 300)
    assert wait_for(lambda: abs(ui.glow.cur["x"] - (st["left"] + 400)) < 2), "the halo eased onto the cursor"
    ui.indicator(False)
    assert wait_for(lambda: ui.glow.edges == [] and ui.glow.halo is None)


def test_the_edge_really_breathes_on_screen_and_showing_it_again_and_again_leaks_nothing(backend, ui):
    """ASTRA-REVIEW 91eba40 MEDIUM-01/02."""
    import mss
    gdi = lambda: ctypes.windll.user32.GetGuiResources(ctypes.windll.kernel32.GetCurrentProcess(), 0)  # noqa: E731
    assert ui.indicator(True, "Test agent (remote)") is True
    with mss.mss() as m:
        mon = m.monitors[1]
        spot = {"left": mon["left"] + 45, "top": mon["top"] + mon["height"] // 2, "width": 1, "height": 1}
        seen = set()
        end = time.monotonic() + 2.6
        while time.monotonic() < end:
            seen.add(bytes(m.grab(spot).raw[:3]))
            time.sleep(0.1)
    assert len(seen) >= 3, "the glow 45px in changes as it breathes (%d shades)" % len(seen)
    ui.indicator(False)
    assert wait_for(lambda: ui.glow.edges == [])
    before = gdi()
    for _ in range(20):
        assert ui.indicator(True, "Test agent (remote)") is True
        ui.indicator(False)
    assert wait_for(lambda: ui.glow.edges == [] and ui.glow.halo is None)
    assert gdi() - before < 10, "GDI objects come back after every show"
