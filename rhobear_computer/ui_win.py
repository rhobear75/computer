"""What the owner sees on Windows: the tray icon and its menu, the consent question, the "an agent is driving"
glow around the screen (glow_win.py), and the Esc key that stops everything.

All of it is plain Win32 through ctypes (no GUI toolkit), on one thread with one message loop.
"""
import ctypes
import ctypes.wintypes as wt
import os
import threading

from . import config, glow_win
from .safety import agent_label
from .screen_win import OWN_KEY_MARK

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HANDLE),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HANDLE), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


class GUID(ctypes.Structure):
    _fields_ = [("a", wt.DWORD), ("b", wt.WORD), ("c", wt.WORD), ("d", ctypes.c_ubyte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("uFlags", wt.UINT),
                ("uCallbackMessage", wt.UINT), ("hIcon", wt.HANDLE), ("szTip", wt.WCHAR * 128),
                ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD), ("szInfo", wt.WCHAR * 256),
                ("uVersion", wt.UINT), ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
                ("guidItem", GUID), ("hBalloonIcon", wt.HANDLE)]




class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class NOTIFYICONIDENTIFIER(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("guidItem", GUID)]


def _sig(fn, restype, *argtypes):
    fn.restype, fn.argtypes = restype, list(argtypes)


_sig(kernel32.GetModuleHandleW, wt.HMODULE, wt.LPCWSTR)
_sig(kernel32.CreateMutexW, wt.HANDLE, ctypes.c_void_p, wt.BOOL, wt.LPCWSTR)
_sig(user32.RegisterClassW, wt.ATOM, ctypes.POINTER(WNDCLASSW))
_sig(user32.UnregisterClassW, wt.BOOL, wt.LPCWSTR, wt.HINSTANCE)
_sig(user32.CreateWindowExW, wt.HWND, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
     ctypes.c_int, ctypes.c_int, wt.HWND, wt.HANDLE, wt.HINSTANCE, ctypes.c_void_p)
_sig(user32.DefWindowProcW, LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
_sig(user32.DestroyWindow, wt.BOOL, wt.HWND)
_sig(user32.GetMessageW, wt.BOOL, ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)
_sig(user32.TranslateMessage, wt.BOOL, ctypes.POINTER(wt.MSG))
_sig(user32.DispatchMessageW, LRESULT, ctypes.POINTER(wt.MSG))
_sig(user32.PostMessageW, wt.BOOL, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
_sig(user32.PostQuitMessage, None, ctypes.c_int)
_sig(user32.RegisterWindowMessageW, wt.UINT, wt.LPCWSTR)
_sig(user32.LoadImageW, wt.HANDLE, wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT)
_sig(user32.CreatePopupMenu, wt.HANDLE)
_sig(user32.AppendMenuW, wt.BOOL, wt.HANDLE, wt.UINT, ctypes.c_size_t, wt.LPCWSTR)
_sig(user32.TrackPopupMenu, wt.BOOL, wt.HANDLE, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND,
     ctypes.c_void_p)
_sig(user32.DestroyMenu, wt.BOOL, wt.HANDLE)
_sig(user32.SetForegroundWindow, wt.BOOL, wt.HWND)
_sig(user32.GetCursorPos, wt.BOOL, ctypes.POINTER(wt.POINT))
_sig(user32.ShowWindow, wt.BOOL, wt.HWND, ctypes.c_int)
_sig(user32.SetWindowPos, wt.BOOL, wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT)
_sig(user32.SetTimer, ctypes.c_size_t, wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p)
_sig(user32.KillTimer, wt.BOOL, wt.HWND, ctypes.c_size_t)
_sig(user32.GetSystemMetrics, ctypes.c_int, ctypes.c_int)
_sig(user32.SetWindowsHookExW, wt.HANDLE, ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD)
_sig(user32.UnhookWindowsHookEx, wt.BOOL, wt.HANDLE)
_sig(user32.CallNextHookEx, LRESULT, wt.HANDLE, ctypes.c_int, wt.WPARAM, wt.LPARAM)
_sig(user32.MessageBoxTimeoutW, ctypes.c_int, wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT, wt.WORD, wt.DWORD)
_sig(shell32.Shell_NotifyIconW, wt.BOOL, wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
_sig(shell32.Shell_NotifyIconGetRect, ctypes.c_long, ctypes.POINTER(NOTIFYICONIDENTIFIER), ctypes.POINTER(wt.RECT))
_sig(user32.FindWindowExW, wt.HWND, wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR)
_sig(user32.GetWindowThreadProcessId, wt.DWORD, wt.HWND, ctypes.POINTER(wt.DWORD))
_sig(user32.EndMenu, wt.BOOL)

WM_DESTROY, WM_CLOSE, WM_TIMER = 0x0002, 0x0010, 0x0113
WM_KEYDOWN, WM_SYSKEYDOWN, WM_COMMAND = 0x0100, 0x0104, 0x0111
LLKHF_INJECTED = 0x10
LLMHF_INJECTED = 0x01
_MOUSE_BUTTONS = frozenset({0x0201, 0x0202, 0x0204, 0x0205, 0x0207, 0x0208, 0x020A, 0x020B, 0x020C, 0x020E})


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wt.POINT), ("mouseData", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]
WM_LBUTTONUP, WM_RBUTTONUP, WM_CONTEXTMENU = 0x0202, 0x0205, 0x007B
WM_APP = 0x8000
WM_TRAY, WM_CALL = WM_APP + 1, WM_APP + 2
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 1, 2, 4, 0x10
MF_STRING, MF_GRAYED, MF_CHECKED, MF_SEPARATOR = 0x0, 0x1, 0x8, 0x800
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x2, 0x100, 0x80
WS_POPUP = 0x80000000
MB_YESNO, MB_OKCANCEL, MB_OK = 0x4, 0x1, 0x0
MB_ICONQUESTION, MB_ICONINFORMATION, MB_ICONWARNING = 0x20, 0x40, 0x30
MB_DEFBUTTON2, MB_SYSTEMMODAL, MB_SETFOREGROUND, MB_TOPMOST = 0x100, 0x1000, 0x10000, 0x40000
IDOK, IDYES, IDNO = 1, 6, 7
CONSENT_TITLE = config.DISPLAY_NAME + ": allow this agent?"
GLOW_TIMER, GLOW_FRAME_MS = 1, 16
VK_ESCAPE = 0x1B
INDICATOR_HOLD_S = 20.0    # the frame and cursor stay up while the agent looks and thinks between actions


def message_box(text: str, title: str = config.DISPLAY_NAME, flags: int = MB_OK | MB_ICONINFORMATION,
                timeout_s: float = 0) -> int:
    """A system message box on top of everything. Returns the button id; 32000 means it timed out."""
    wait_ms = int(timeout_s * 1000) if timeout_s > 0 else 0xFFFFFFFF  # INFINITE
    return user32.MessageBoxTimeoutW(None, text, title, flags | MB_SYSTEMMODAL | MB_SETFOREGROUND | MB_TOPMOST, 0,
                                     wait_ms)


def single_instance(name: str = "Local\\RHOBEARComputer") -> bool:
    """True when this is the only copy running for this user session. The handle is kept for the process's life."""
    ctypes.set_last_error(0)
    single_instance.handle = kernel32.CreateMutexW(None, False, name)
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def make_icon(path: str, active: bool) -> None:
    """The tray icon: the teal arrow on a dark tile; a bright tile while an agent drives."""
    from .icon import tile
    tile(64, active).save(path, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64)])


class WinUI:
    """Runs on its own thread. `menu()` returns [(label, callback | None, checked)] each time the menu opens;
    a None label is a separator and a None callback is a greyed-out line."""

    def __init__(self, backend, menu, on_escape, consent_timeout_s: float = 60):
        self.backend, self.menu, self.on_escape = backend, menu, on_escape
        self.consent_timeout_s = consent_timeout_s
        self.hwnd = None
        self.glow = None
        self._hook = None
        self._hook_proc = HOOKPROC(self._on_key)      # kept alive for as long as Windows may call it
        self._wndproc = WNDPROC(self._on_message)
        self._calls, self._calls_lock = [], threading.Lock()
        self._label = ""
        self._showing = False
        self._hide_timer = None
        self._timer_lock = threading.Lock()
        self._icons = {}
        self._ready = threading.Event()
        self._taskbar_created = 0
        self._tip = config.DISPLAY_NAME
        self._watch = False        # an agent holds a session
        self._asking = 0           # consent questions on screen
        self._frame_gen = 0        # one number per "show the frame", so a late "hide" cannot take down a newer show
        self.menu_open = False     # the owner has the tray menu open

    # ---- thread + loop ----------------------------------------------------------------------------------------
    def run(self) -> None:
        """Create the windows and pump messages until quit(). Call on the thread that should own the UI."""
        hinst = kernel32.GetModuleHandleW(None)
        cls = WNDCLASSW()
        cls.lpfnWndProc, cls.hInstance, cls.lpszClassName = self._wndproc, hinst, "RHOBEARComputerWindow"
        user32.RegisterClassW(ctypes.byref(cls))
        self.hwnd = user32.CreateWindowExW(0, cls.lpszClassName, config.APP_NAME, WS_POPUP, 0, 0, 0, 0, None, None,
                                           hinst, None)
        self.glow = glow_win.Glow(cls.lpszClassName, hinst)
        # The agent's cursor events reach the glow on this thread, whichever thread the agent acts on.
        self.backend.listener = self._glow_event
        for name, active in (("idle", False), ("active", True)):
            file = config.path("tray-%s.ico" % name)
            try:
                if not os.path.exists(file):
                    make_icon(file, active)
                self._icons[name] = user32.LoadImageW(None, file, 1, 0, 0, 0x10 | 0x40)  # ICON, LOADFROMFILE|DEFAULTSIZE
            except Exception:
                self._icons[name] = None
        self._taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self._tray(NIM_ADD)
        self._ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        self._set_hook(False)
        self._tray(NIM_DELETE)
        # The window class points at THIS object's window procedure. Take it down with the windows, or the next WinUI
        # in the same process would get windows whose messages still go to this one.
        self.backend.listener = None
        user32.KillTimer(self.hwnd, GLOW_TIMER)
        self.glow.hide()
        self.hwnd = None
        user32.UnregisterClassW(cls.lpszClassName, hinst)

    def _glow_event(self, ev: dict) -> None:
        gen = self.glow.gen        # the show this event belongs to, read now: a later show will not take it
        self.post(lambda: self.glow.event(ev, gen))

    def wait_ready(self, timeout: float = 10) -> bool:
        return self._ready.wait(timeout)

    def post(self, fn) -> None:
        """Run fn on the UI thread."""
        with self._calls_lock:
            self._calls.append(fn)
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CALL, 0, 0)

    def quit(self) -> None:
        self.post(lambda: user32.DestroyWindow(self.hwnd))

    # ---- tray -------------------------------------------------------------------------------------------------
    def _tray(self, what: int, balloon: tuple | None = None) -> None:
        data = NOTIFYICONDATAW()
        data.cbSize, data.hWnd, data.uID = ctypes.sizeof(data), self.hwnd, 1
        data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        data.uCallbackMessage = WM_TRAY
        data.hIcon = self._icons.get("active" if self._showing else "idle")
        data.szTip = self._tip[:127]
        if balloon:
            data.uFlags |= NIF_INFO
            data.szInfoTitle, data.szInfo = balloon[0][:63], balloon[1][:255]
        shell32.Shell_NotifyIconW(what, ctypes.byref(data))

    def set_tip(self, tip: str) -> None:
        def apply():
            self._tip = tip
            self._tray(NIM_MODIFY)
        self.post(apply)

    def notify(self, title: str, text: str) -> None:
        self.post(lambda: self._tray(NIM_MODIFY, balloon=(title, text)))

    def tray_icon_at(self, x: int, y: int) -> bool:
        """True when that screen point is on this program's own tray icon (which lives in the shell's window, so
        the "is this window ours" check cannot see it). False when Windows cannot say where the icon is."""
        rect = self.tray_icon_rect()
        return bool(rect) and rect[0] <= int(x) < rect[2] and rect[1] <= int(y) < rect[3]

    def tray_icon_rect(self):
        """(left, top, right, bottom) of this program's tray icon on the screen, or None when Windows cannot say."""
        ident = NOTIFYICONIDENTIFIER()
        ident.cbSize, ident.hWnd, ident.uID = ctypes.sizeof(ident), self.hwnd, 1
        rect = wt.RECT()
        try:
            if not self.hwnd or shell32.Shell_NotifyIconGetRect(ctypes.byref(ident), ctypes.byref(rect)) != 0:
                return None
        except Exception:
            return None
        return (rect.left, rect.top, rect.right, rect.bottom) if rect.right > rect.left else None

    def close_menu(self) -> None:
        self.post(user32.EndMenu)

    def _show_menu(self) -> None:
        """The tray menu. While it is open, low-level hooks note whether any press or key that reached it was
        injected; an item that widens what agents may do runs only when none was (app.OwnerOnly)."""
        from .app import MenuInput
        seen = MenuInput()

        def on_mouse(code, wparam, lparam):
            try:
                if code == 0:
                    m = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                    seen.saw(button=wparam in _MOUSE_BUTTONS, injected=bool(m.flags & LLMHF_INJECTED))
            except Exception:
                seen.saw(button=True, injected=True)      # cannot tell: counts as not the owner
            return user32.CallNextHookEx(None, code, wparam, lparam)

        def on_key(code, wparam, lparam):
            try:
                if code == 0 and wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    k = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    seen.saw(button=True, injected=bool(k.flags & LLKHF_INJECTED))
            except Exception:
                seen.saw(button=True, injected=True)
            return user32.CallNextHookEx(None, code, wparam, lparam)

        procs = (HOOKPROC(on_mouse), HOOKPROC(on_key))     # kept alive while the hooks exist
        module = kernel32.GetModuleHandleW(None)
        hooks = [user32.SetWindowsHookExW(14, procs[0], module, 0),   # WH_MOUSE_LL
                 user32.SetWindowsHookExW(13, procs[1], module, 0)]   # WH_KEYBOARD_LL
        self.menu_open = True
        try:
            self._track_menu(seen if all(hooks) else None)
        finally:
            self.menu_open = False
            for h in hooks:
                if h:
                    user32.UnhookWindowsHookEx(h)

    def _track_menu(self, seen=None) -> None:
        items = self.menu()
        handle = user32.CreatePopupMenu()
        for i, (label, callback, checked) in enumerate(items):
            if label is None:
                user32.AppendMenuW(handle, MF_SEPARATOR, 0, None)
            else:
                flags = MF_STRING | (MF_CHECKED if checked else 0) | (0 if callback else MF_GRAYED)
                user32.AppendMenuW(handle, flags, i + 1, label)
        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)  # so the menu closes when the owner clicks elsewhere
        chosen = user32.TrackPopupMenu(handle, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0,
                                       self.hwnd, None)
        user32.DestroyMenu(handle)
        if chosen and items[chosen - 1][1]:
            callback = items[chosen - 1][1]
            if getattr(callback, "owner_only", False):
                # Decided here, from the input that chose it, and carried with it: never guessed later.
                by_owner = seen is not None and seen.by_owner()
                target = lambda: callback.run(by_owner)        # noqa: E731
            else:
                target = callback
            # Menu actions may block (a question, the network): never on the UI thread.
            threading.Thread(target=target, daemon=True).start()

    # ---- the frame --------------------------------------------------------------------------------------------
    def indicator(self, on: bool, label: str = "") -> bool:
        """Show (or hide) the glow that says an agent is using this computer. Showing waits until the UI
        thread has really put the frame up and returns False if it could not: the caller then does nothing."""
        with self._timer_lock:
            if self._hide_timer:
                self._hide_timer.cancel()
                self._hide_timer = None
            self._frame_gen += 1
            gen = self._frame_gen
        if not on:
            self.post(lambda: self._set_frame(False, "", gen))
            return True
        done, shown = threading.Event(), [False]

        def show():
            try:
                shown[0] = self._set_frame(True, label, gen)
            finally:
                done.set()

        if not self._ready.wait(5):
            return False
        self.post(show)
        return done.wait(2) and shown[0]

    def indicator_idle(self) -> None:
        """The action ended: keep the frame for a while (the agent is likely thinking), then take it down."""
        with self._timer_lock:
            if self._hide_timer:
                self._hide_timer.cancel()
            gen = self._frame_gen
            self._hide_timer = threading.Timer(INDICATOR_HOLD_S, self._idle_out, args=(gen,))
            self._hide_timer.daemon = True
            self._hide_timer.start()

    def _idle_out(self, gen: int) -> None:
        with self._timer_lock:
            if gen != self._frame_gen:
                return                    # a newer action is showing the frame: this hide is stale
            # The owner's cursor comes back under the same lock a new action's indicator(True) takes, so a cursor
            # restore can never land after a newer action has started.
            self.backend.cursor.restore()
        self.post(lambda: self._set_frame(False, "", gen))

    def _set_frame(self, on: bool, label: str, gen: int) -> bool:
        """On the UI thread. A request older than the newest one is dropped, whatever order they arrive in."""
        with self._timer_lock:
            if gen != self._frame_gen:
                return on and self._showing
        ok = True
        if on:
            self._label = label
            ok = self.glow.show(label)
            if ok:
                user32.SetTimer(self.hwnd, GLOW_TIMER, GLOW_FRAME_MS, None)
            else:
                user32.KillTimer(self.hwnd, GLOW_TIMER)   # nothing to animate: the UI is not woken for it
        else:
            user32.KillTimer(self.hwnd, GLOW_TIMER)
            self.glow.hide()
        if (on and ok) != self._showing:
            self._showing = on and ok
            self._tray(NIM_MODIFY)
        return ok

    # ---- Esc --------------------------------------------------------------------------------------------------
    def watch_escape(self, on: bool) -> None:
        """Listen for the owner's Esc only while an agent holds a session or a consent question is on screen: no
        keyboard hook exists otherwise."""
        def apply():
            self._watch = bool(on)
            self._set_hook(self._watch or self._asking > 0)
        self.post(apply)

    def _set_hook(self, on: bool) -> None:
        if on and not self._hook:
            self._hook = user32.SetWindowsHookExW(13, self._hook_proc, kernel32.GetModuleHandleW(None), 0)  # WH_KEYBOARD_LL
        elif not on and self._hook:
            user32.UnhookWindowsHookEx(self._hook)
            self._hook = None

    def _on_key(self, code, wparam, lparam):
        try:
            if code == 0 and wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                key = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                # Every Esc is the owner's Stop except the one this program sent itself, which is known by its
                # source (injected, and carrying our mark), never by timing: an agent pressing Esc over and over
                # cannot make the owner's own Esc go unheard.
                ours = bool(key.flags & LLKHF_INJECTED) and key.dwExtraInfo == OWN_KEY_MARK
                if key.vkCode == VK_ESCAPE and not ours:
                    threading.Thread(target=self.on_escape, daemon=True).start()
        except Exception:
            pass
        return user32.CallNextHookEx(None, code, wparam, lparam)

    # ---- questions --------------------------------------------------------------------------------------------
    def ask_consent(self, agent: dict) -> bool:
        text = ("%s wants to see and control this computer.\n\n"
                "Allow it? You will see a glowing edge and a teal cursor while it works, and every action is logged "
                "on this computer. Press Esc at any time to stop it.\n\n"
                "No answer within %d seconds means No." % (agent_label(agent), int(self.consent_timeout_s)))
        def asking(delta):
            def apply():
                self._asking += delta
                self._set_hook(self._watch or self._asking > 0)
            self.post(apply)

        asking(+1)   # Esc is the owner's Stop while the question is up, too
        try:
            answer = message_box(text, CONSENT_TITLE, MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2, self.consent_timeout_s)
        finally:
            asking(-1)
        return answer == IDYES

    def dismiss_consent(self) -> int:
        """Stop was pressed: take any consent question off the screen, answered No. Returns how many were closed."""
        closed, hwnd = 0, None
        while True:
            hwnd = user32.FindWindowExW(None, hwnd, "#32770", CONSENT_TITLE)
            if not hwnd:
                return closed
            pid = wt.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == os.getpid():
                user32.PostMessageW(hwnd, WM_COMMAND, IDNO, 0)
                closed += 1

    # ---- messages ---------------------------------------------------------------------------------------------
    def _on_message(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_CALL:
                with self._calls_lock:
                    calls, self._calls = self._calls, []
                for fn in calls:
                    try:
                        fn()
                    except Exception:
                        pass
                return 0
            if msg == WM_TRAY and lparam in (WM_LBUTTONUP, WM_RBUTTONUP, WM_CONTEXTMENU):
                self._show_menu()
                return 0
            if msg == WM_TIMER and hwnd == self.hwnd and wparam == GLOW_TIMER:
                self.glow.tick()
                return 0
            if msg == self._taskbar_created and self._taskbar_created:
                self._tray(NIM_ADD)  # Explorer restarted: put the icon back
                return 0
            if msg == WM_DESTROY and hwnd == self.hwnd:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)
