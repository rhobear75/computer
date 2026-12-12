"""The Windows desktop backend: screenshots, one-window capture, and a real mouse and keyboard.

Mouse coordinates are pixels of the LAST screenshot, so an agent clicks exactly what it saw. The cursor travels
like a hand (an eased glide, never a teleport) and typing goes one key at a time, so the owner can follow along
and stop it. While an agent drives, every system cursor becomes the teal RHOBEAR arrow; it is put back when the
agent goes quiet, on Stop and at exit.

The cursor glide is Cua Driver's default motion from cua's cursor-motion (see motion.py), Copyright (c) 2025
Cua AI, Inc., MIT License: see THIRD_PARTY_NOTICES.md.
"""
import atexit
import ctypes
import ctypes.wintypes as wt
import io
import json
import os
import socket
import threading
import time

from . import config, motion

# DPI awareness must be set before anything asks for a screen size.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor v2
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetForegroundWindow.restype = wt.HWND
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsIconic.argtypes = [wt.HWND]
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowDC.argtypes = [wt.HWND]
user32.GetWindowDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
user32.LoadCursorFromFileW.argtypes = [wt.LPCWSTR]
user32.LoadCursorFromFileW.restype = wt.HANDLE
user32.SetSystemCursor.argtypes = [wt.HANDLE, wt.DWORD]
user32.SystemParametersInfoW.argtypes = [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]
user32.IsHungAppWindow.argtypes = [wt.HWND]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD

VK_ESCAPE = 0x1B
MAX_IMAGE_DIM = 3840


class Stopped(Exception):
    pass


# ---------------------------------------------------------------- keyboard input (SendInput)
ULONG_PTR = ctypes.c_size_t


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT
_KEYEVENTF_KEYUP, _KEYEVENTF_UNICODE = 0x0002, 0x0004


# Keys this program sends itself carry this mark (dwExtraInfo), so the Esc hook can tell them from the owner's hand
# by where they came from, not by when they arrived.
OWN_KEY_MARK = 0x52484F43  # "RHOC"


def _send_vk(vk: int, up: bool = False) -> None:
    """Press or release one virtual key, marked as this program's own."""
    events = (_INPUT * 1)()
    events[0].type = 1  # INPUT_KEYBOARD
    events[0].u.ki = _KEYBDINPUT(vk, 0, _KEYEVENTF_KEYUP if up else 0, 0, OWN_KEY_MARK)
    if user32.SendInput(1, events, ctypes.sizeof(_INPUT)) != 1:
        raise OSError("Windows did not accept the key (is a system window in front?)")


def _send_unicode(ch: str) -> None:
    """Type one character exactly as given, whatever keyboard layout is active."""
    units = ch.encode("utf-16-le")
    for i in range(0, len(units), 2):
        code = int.from_bytes(units[i:i + 2], "little")
        events = (_INPUT * 2)()
        for j, flags in enumerate((_KEYEVENTF_UNICODE, _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP)):
            events[j].type = 1  # INPUT_KEYBOARD
            events[j].u.ki = _KEYBDINPUT(0, code, flags, 0, OWN_KEY_MARK)
        if user32.SendInput(2, events, ctypes.sizeof(_INPUT)) != 2:
            raise OSError("Windows did not accept the key (is a system window in front?)")


# ---------------------------------------------------------------- the teal cursor
# Every system cursor Windows can show (arrow, I-beam, wait, cross, up, size*, no, hand, app-starting, help, pin,
# person): all become the RHOBEAR arrow while an agent drives, so it never flips to the hand or the text beam.
_OCR_ALL = (32512, 32513, 32514, 32515, 32516, 32642, 32643, 32644, 32645, 32646, 32648, 32649, 32650, 32651,
            32671, 32672)
_SPI_SETCURSORS = 0x57


def make_cursor(path: str, pressed: bool = False) -> None:
    """Draw the arrow at 48 px and save it as a .cur (an .ico whose header says cursor and carries the hotspot at
    the arrow's tip). `pressed` is the click frame: the same arrow shrunk toward its tip, a shade darker, with its
    glow pulled in, as if pushed into the screen."""
    import struct
    from PIL import Image, ImageDraw, ImageFilter
    n, k = 48, 48 / 20.0
    pts = [((x - 3) * k + 2, (y - 1.5) * k + 2) for x, y in [(5, 3), (19, 11), (13, 12.6), (10, 19)]]
    if pressed:
        tx, ty = pts[0]
        pts = [(tx + (px - tx) * 0.84, ty + (py - ty) * 0.84) for px, py in pts]
    fill = (30, 178, 154, 255) if pressed else (46, 230, 200, 255)
    glow = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    ImageDraw.Draw(glow).polygon(pts, fill=(46, 230, 200, 110 if pressed else 150))
    glow = glow.filter(ImageFilter.GaussianBlur(1.2 if pressed else 2.2))
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    img.alpha_composite(glow)
    ImageDraw.Draw(img).polygon(pts, fill=fill, outline=(6, 34, 29, 255), width=2)
    buf = io.BytesIO()
    img.save(buf, format="ICO", sizes=[(n, n)])
    b = bytearray(buf.getvalue())
    struct.pack_into("<H", b, 2, 2)                                              # type 2 = cursor
    struct.pack_into("<HH", b, 10, int(round(pts[0][0])), int(round(pts[0][1])))  # hotspot at the tip
    with open(path, "wb") as f:
        f.write(bytes(b))


class TealCursor:
    """Swap every system cursor for the RHOBEAR arrow while an agent drives, and always put the owner's back."""

    def __init__(self):
        self._lock = threading.Lock()
        self._on = False
        self._file = config.path("cursor.cur")
        self._press_file = config.path("cursor-press.cur")
        atexit.register(self.restore)

    def _set_all(self, file: str) -> None:
        for ocr in _OCR_ALL:
            handle = user32.LoadCursorFromFileW(file)  # SetSystemCursor takes ownership of each handle
            if handle:
                user32.SetSystemCursor(handle, ocr)

    def show(self) -> None:
        with self._lock:
            if self._on:
                return
            try:
                if not os.path.exists(self._file):
                    make_cursor(self._file)
                self._set_all(self._file)
                self._on = True
            except Exception:
                pass

    def press(self, down: bool) -> None:
        try:
            if down and not os.path.exists(self._press_file):
                make_cursor(self._press_file, pressed=True)
            with self._lock:
                if self._on:
                    self._set_all(self._press_file if down else self._file)
        except Exception:
            pass

    def restore(self) -> None:
        with self._lock:
            if self._on:
                user32.SystemParametersInfoW(_SPI_SETCURSORS, 0, None, 0)  # reload the owner's own scheme
                self._on = False


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


_WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = [_WNDENUMPROC, wt.LPARAM]


def encode_image(img, fmt: str | None):
    """PNG (exact, the default) or JPEG (smaller, for agents far away)."""
    buf = io.BytesIO()
    if str(fmt or "png").lower() in ("jpeg", "jpg"):
        img.convert("RGB").save(buf, "JPEG", quality=80, optimize=True)
        return buf.getvalue(), "image/jpeg"
    img.save(buf, "PNG", compress_level=3)
    return buf.getvalue(), "image/png"


class Backend:
    def __init__(self):
        self.cursor = TealCursor()
        self._state = None        # the last screenshot's mapping from image pixels to screen pixels
        self._own_esc_until = 0.0
        # Optional: tell a companion overlay what the cursor is doing (JSON over UDP on 127.0.0.1). Off by default.
        port = os.environ.get("RHOBEAR_COMPUTER_OVERLAY_PORT", "")
        self._overlay = int(port) if port.isdigit() and 0 < int(port) < 65536 else None
        self._sock = None
        self.listener = None      # the UI's glow: called with every cursor event, on the acting thread
        self._pag = None
        self._held = set()        # mouse buttons an agent pressed and has not released
        self._capturing = None    # the thread of a window capture that may still be waiting on its window
        self.capture_deadline_s = 5.0
        # Every press, key and character is sent holding this lock, right after the last look (Stop, our own
        # windows, password fields); release() takes it too. A Stop changes the gate first and then lets go here, so
        # it waits for at most the one input already on its way, and nothing is sent after it.
        self._input = threading.RLock()

    # ---- helpers ----------------------------------------------------------------------------------------------
    def pag(self):
        if self._pag is None:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.PAUSE = 0.01
            self._pag = pyautogui
        return self._pag

    def emit(self, event: dict) -> None:
        """Tell the on-screen glow (and, if configured, a companion overlay) what the agent's cursor is doing."""
        listener = self.listener
        if listener is not None:
            try:
                listener(event)
            except Exception:
                pass
        if self._overlay is None:
            return
        try:
            self._sock = self._sock or socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self._sock.sendto(json.dumps(event).encode(), ("127.0.0.1", self._overlay))
        except Exception:
            pass

    @staticmethod
    def frac(x, y) -> dict:
        """A point as fractions of the whole virtual desktop, so display scaling cannot shift an overlay."""
        vx, vy, vw, vh = (user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        return {"fx": round((x - vx) / max(1, vw), 5), "fy": round((y - vy) / max(1, vh), 5), "x": x, "y": y}

    def cursor_pos(self):
        p = wt.POINT()
        user32.GetCursorPos(ctypes.byref(p))
        return p.x, p.y

    @staticmethod
    def _desktop() -> tuple:
        """The virtual desktop's left, top, width, height: it changes when a monitor is added, removed or rescaled."""
        return tuple(user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))

    def use_view(self, state) -> None:
        """Coordinates in the next action mean this picture (the calling agent's own last screenshot)."""
        self._state = state

    def view(self):
        return self._state

    def to_screen(self, x: float, y: float):
        """Map a point in the last screenshot's pixels to screen pixels."""
        st = self._state
        if not st:
            raise ValueError("there is no screenshot these coordinates could belong to; take a screenshot first")
        if st.get("desktop") != self._desktop():
            raise ValueError("the screens changed since your last screenshot (a monitor was added, removed or "
                             "rescaled); take a new screenshot before pointing at anything")
        s = float(st.get("scale") or 1.0)
        return int(round(st["left"] + x / s)), int(round(st["top"] + y / s))

    def owner_pressed_stop(self) -> bool:
        """Esc is down and it is not our own key press. The keyboard hook (ui_win) is what tells the owner's Esc
        from ours by its source, and it runs whenever an agent holds a session; this poll is the fallback for the
        moments it is not there, and can only go by time."""
        return bool(user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000) and time.monotonic() > self._own_esc_until

    # ---- capture ----------------------------------------------------------------------------------------------
    def _screenshot(self, a: dict) -> dict:
        import mss
        from PIL import Image
        monitor = int(a.get("monitor", 1) or 1)
        maxdim = max(64, min(MAX_IMAGE_DIM, int(a.get("maxdim", 1920) or 1920)))
        box = a.get("box")  # [x, y, w, h] in the previous screenshot's pixel space
        prev = self._state
        desktop = self._desktop()
        with mss.MSS() as sct:
            mons = sct.monitors
            if box and prev:
                # A zoom is a part of the picture it points into, never more: clamped before anything is allocated.
                s = float(prev.get("scale") or 1.0)
                left = min(max(prev["left"] + box[0] / s, prev["left"]), prev["left"] + prev["width"] - 1)
                top = min(max(prev["top"] + box[1] / s, prev["top"]), prev["top"] + prev["height"] - 1)
                region = {"left": int(left), "top": int(top),
                          "width": max(1, int(min(box[2] / s, prev["left"] + prev["width"] - left))),
                          "height": max(1, int(min(box[3] / s, prev["top"] + prev["height"] - top)))}
                mon_idx = prev.get("monitor", monitor)
            else:
                if monitor < 0 or monitor >= len(mons):
                    monitor = 1
                region = mons[monitor]
                mon_idx = monitor
            shot = sct.grab(region)
        if self._desktop() != desktop:
            # A monitor came or went while the picture was taken: it may not match the screen it would be used on.
            return {"ok": False, "error": "the screens changed while the screenshot was taken; take it again"}
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        w, h = img.size
        scale = float(a.get("scale") or 0) or min(1.0, maxdim / max(w, h))
        scale = max(0.05, min(4.0, scale, MAX_IMAGE_DIM / max(w, h)))
        if scale != 1.0:
            img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.BILINEAR)
        data, mime = encode_image(img, a.get("format"))
        self._state = {"monitor": mon_idx, "left": region["left"], "top": region["top"], "width": region["width"],
                       "height": region["height"], "scale": scale, "imgw": img.size[0], "imgh": img.size[1],
                       "desktop": desktop}
        return {"ok": True, "image": data, "mime": mime, "imgw": img.size[0], "imgh": img.size[1],
                "scale": round(scale, 4), "monitor": mon_idx, "left": region["left"], "top": region["top"],
                "width": region["width"], "height": region["height"]}

    def _screens(self, _a: dict) -> dict:
        import mss
        with mss.MSS() as sct:
            mons = sct.monitors
        return {"ok": True, "cursor": list(self.cursor_pos()),
                "monitors": [{"monitor": i, "left": m["left"], "top": m["top"], "width": m["width"],
                              "height": m["height"]} for i, m in enumerate(mons)]}

    def _enum_windows(self) -> list[dict]:
        res = []

        def cb(hwnd, _l):
            if not user32.IsWindowVisible(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n == 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            r = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            res.append({"hwnd": int(hwnd), "title": buf.value, "left": r.left, "top": r.top,
                        "width": r.right - r.left, "height": r.bottom - r.top,
                        "minimized": bool(user32.IsIconic(hwnd))})
            return True

        user32.EnumWindows(_WNDENUMPROC(cb), 0)
        res.sort(key=lambda w: w["width"] * w["height"], reverse=True)
        return res

    def window_list(self) -> list[dict]:
        return [{k: w[k] for k in ("title", "width", "height", "minimized")} for w in self._enum_windows()]

    @staticmethod
    def _ours(hwnd) -> bool:
        """The guard's ownership rule, failing closed: a window whose owner Windows cannot name is never picked."""
        from . import guard_win
        return guard_win.owns_window(hwnd) is not False

    def _others(self, title: str) -> list[dict]:
        """Windows whose title contains `title`, never this program's own (an agent cannot bring forward or
        capture the consent question)."""
        title = title.lower()
        return [w for w in self._enum_windows() if title and title in w["title"].lower() and not self._ours(w["hwnd"])]

    def window_shot(self, title: str, fmt: str | None = None, stop=lambda: False) -> dict:
        """Capture one window by title with PrintWindow: it works while the window is behind others. PrintWindow asks
        the window to draw itself and waits for it, so it runs on its own thread: this call gives up at Stop or after
        capture_deadline_s, and while a capture that gave up is still waiting, no other one starts."""
        from PIL import Image
        hits = [w for w in self._others(title) if not w["minimized"]]
        if not hits:
            return {"ok": False, "error": "no visible window matching %r" % title}
        win = hits[0]
        hwnd, W, H = win["hwnd"], win["width"], win["height"]
        if W <= 0 or H <= 0 or W * H > 64_000_000:
            return {"ok": False, "error": "that window has no capturable size"}
        if user32.IsHungAppWindow(hwnd):
            return {"ok": False, "error": "that window is not responding; take a screenshot instead"}
        if self._capturing is not None and self._capturing.is_alive():
            return {"ok": False, "error": "an earlier window capture is still waiting on its window; take a screenshot instead"}
        box = {}

        def capture():
            try:
                box["result"] = self._print_window(hwnd, W, H)
            except Exception as error:
                box["result"] = {"ok": False, "error": "Windows could not capture that window: %s" % error}

        worker = self._capturing = threading.Thread(target=capture, daemon=True, name="window-capture")
        worker.start()
        deadline = time.monotonic() + self.capture_deadline_s
        while worker.is_alive():
            if stop():
                return {"ok": False, "error": "Stopped by the owner.", "code": "stopped"}
            if time.monotonic() >= deadline:
                return {"ok": False, "error": "that window did not draw itself in time; take a screenshot instead"}
            worker.join(0.05)
        result = box["result"]
        if not result["ok"]:
            return result
        img = Image.frombuffer("RGBA", (W, H), result["raw"], "raw", "BGRA", 0, 1).convert("RGB")
        if max(W, H) > 1920:
            k = 1920 / max(W, H)
            img = img.resize((max(1, int(W * k)), max(1, int(H * k))), Image.BILINEAR)
        data, mime = encode_image(img, fmt)
        return {"ok": True, "title": win["title"], "w": W, "h": H, "image": data, "mime": mime}

    @staticmethod
    def _print_window(hwnd, W: int, H: int) -> dict:
        """The capture itself, on the capture thread (a window DC is released on the thread that got it)."""
        hdc = user32.GetWindowDC(hwnd)
        mdc = gdi32.CreateCompatibleDC(hdc)
        bmp = gdi32.CreateCompatibleBitmap(hdc, W, H)
        try:
            if not hdc or not mdc or not bmp:
                return {"ok": False, "error": "Windows could not capture that window"}
            gdi32.SelectObject(mdc, bmp)
            if not user32.PrintWindow(hwnd, mdc, 2):  # PW_RENDERFULLCONTENT
                return {"ok": False, "error": "that window did not let itself be captured; take a screenshot instead"}
            bi = _BITMAPINFOHEADER()
            bi.biSize, bi.biWidth, bi.biHeight, bi.biPlanes, bi.biBitCount = ctypes.sizeof(bi), W, -H, 1, 32
            buf = ctypes.create_string_buffer(W * H * 4)
            if gdi32.GetDIBits(mdc, bmp, 0, H, buf, ctypes.byref(bi), 0) != H:
                return {"ok": False, "error": "Windows could not read that window's picture; take a screenshot instead"}
        finally:
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mdc)
            user32.ReleaseDC(hwnd, hdc)
        return {"ok": True, "raw": buf.raw}

    # ---- glide ------------------------------------------------------------------------------------------------
    def glide(self, x, y, stop, duration=None, fast=False) -> None:
        """Move the cursor to (x, y) like a hand, on Cua Driver's default motion (motion.plan_move): a gentle arc,
        a relaxed reach and a small follow-through, at least 600 ms. A batch step (`fast`) plays it at twice the
        speed; an explicit `duration` stretches it to that. Stop is checked at every step."""
        x, y = int(x), int(y)
        self.cursor.show()
        x0, y0 = self.cursor_pos()
        if (x0, y0) == (x, y):
            self.emit(dict(self.frac(x, y), t="pos"))
            return
        traj = motion.plan_move((x0, y0), (x, y))
        total = traj.duration()
        if duration is not None:
            play = max(0.0, min(5.0, float(duration)))
        else:
            play = total / 2 if fast else total
        k = total / play if play > 0 else None      # None: no time to play it in, so straight to the target
        t0 = time.perf_counter()
        i = 0
        while True:
            if stop():
                raise Stopped("Stopped by the owner.")
            t = total if k is None else (time.perf_counter() - t0) * k
            s = traj.sample_at(t)
            user32.SetCursorPos(int(round(s.x)), int(round(s.y)))
            last = t >= total
            if i % 2 == 0 or last:
                self.emit(dict(self.frac(s.x, s.y), t="pos"))   # the halo always hears the target itself
            i += 1
            if last:
                break     # the last sample is the target itself (the planner pins it): no unchecked write after
            time.sleep(1 / 144)

    # ---- mouse ------------------------------------------------------------------------------------------------
    def _mouse(self, a: dict, stop, check_press) -> dict:
        g = self.pag()
        act = a["action"]
        fast = bool(a.get("fast"))
        dur = float(a["duration"]) if a.get("duration") else None
        frac, emit = self.frac, self.emit

        def pt(x, y):
            return self.to_screen(float(x), float(y))

        def button_name():
            name = str(a.get("button") or "left").lower()
            if name not in ("left", "right", "middle"):
                raise ValueError("button must be left, right or middle")
            return name

        def press(send):
            """Send one press where the cursor is, after the last look: has the owner stopped it, and is this spot
            still not ours? Both happen holding the input lock, which a Stop's release() waits for."""
            self._send(stop, lambda: check_press(*self.cursor_pos()), send)

        def hold(btn):
            self._held.add(btn)   # noted under the lock: a release() that comes next lets go of it
            g.mouseDown(button=btn)

        if act in ("move", "click", "double_click", "right_click", "middle_click", "triple_click", "scroll", "drag"):
            emit({"t": "drive", "batch": fast})

        if act == "move":
            self.glide(*pt(a["x"], a["y"]), stop, duration=dur, fast=fast)
        elif act in ("click", "double_click", "right_click", "middle_click", "triple_click"):
            if a.get("x") is not None:
                self.glide(*pt(a["x"], a["y"]), stop, duration=dur, fast=fast)
            btn = {"click": "left", "double_click": "left", "triple_click": "left",
                   "right_click": "right", "middle_click": "middle"}[act]
            clicks = {"double_click": 2, "triple_click": 3}.get(act, 1)
            if not fast:
                time.sleep(0.07)  # a beat on target before the press
            self.cursor.show()
            cx, cy = self.cursor_pos()
            emit(dict(frac(cx, cy), t="click", button=btn, n=clicks, batch=fast))
            self.cursor.press(True)   # the arrow presses into the screen, then springs back after the click
            try:
                time.sleep(0.07)
                for n in range(clicks):
                    press(lambda: g.click(button=btn))   # the last look comes before every single click

                    if n + 1 < clicks:
                        time.sleep(0.08)
                time.sleep(0.06)
            finally:
                self.cursor.press(False)
        elif act == "down":
            btn = button_name()
            press(lambda: hold(btn))
        elif act == "up":
            btn = button_name()
            with self._input:
                g.mouseUp(button=btn)
                self._held.discard(btn)
        elif act == "drag":
            if a.get("points"):
                # a drawn path (curves, circles, signatures): press at the first point and glide through the rest
                pts = [pt(p[0], p[1]) for p in a["points"]]
                total = float(a.get("duration") or (0.4 if fast else min(3.0, 0.25 + 0.04 * len(pts))))
                seg = total / max(1, len(pts) - 1)
            else:
                pts = [pt(a["x"], a["y"]), pt(a["x2"], a["y2"])]
                seg = dur or (0.12 if fast else 0.45)
            btn = button_name()
            self.glide(*pts[0], stop, fast=fast)
            time.sleep(0.05)
            emit(dict(frac(*pts[0]), t="click", button="drag", n=1, batch=fast))
            press(lambda: hold(btn))
            try:
                for q in pts[1:]:
                    self.glide(*q, stop, duration=seg)
            finally:
                with self._input:   # the button never stays down, whatever stopped the drag
                    if btn in self._held:
                        g.mouseUp(button=btn)
                        self._held.discard(btn)
            time.sleep(0.05)
            emit(dict(frac(*pts[-1]), t="click", button="drop", n=1, batch=fast))
            return {"ok": True, "screen": list(self.cursor_pos()), "points": len(pts)}
        elif act == "scroll":
            if a.get("x") is not None:
                self.glide(*pt(a["x"], a["y"]), stop, duration=dur, fast=fast)
            amount = max(-10000, min(10000, int(a.get("amount", 0) or 0)))
            press(lambda: g.scroll(amount))
        elif act == "cursor":
            pass
        else:
            raise ValueError("unknown mouse action: %r" % act)

        pos = list(self.cursor_pos())
        img = None
        if self._state:
            s = float(self._state.get("scale") or 1.0)
            img = [round((pos[0] - self._state["left"]) * s), round((pos[1] - self._state["top"]) * s)]
        return {"ok": True, "screen": pos, "img": img}

    # ---- input ------------------------------------------------------------------------------------------------
    def _send(self, stop, look, send) -> None:
        """The one way input leaves this program: holding the input lock, Stop is asked, then `look()` (which raises
        to refuse), then `send()`. Nothing else may come between the last look and the input."""
        with self._input:
            if stop():
                raise Stopped("Stopped by the owner.")
            look()
            send()

    # ---- keyboard ---------------------------------------------------------------------------------------------
    def _type(self, a: dict, stop, check_key, check_text) -> dict:
        g = self.pag()
        text = str(a.get("text", ""))
        if text == "":
            return {"ok": True, "typed": 0}
        # Type at a person's pace, one key at a time, so the owner can follow and stop it.
        pace = max(0.0, min(1.0, float(a["interval"]))) if a.get("interval") is not None else 0.055
        self.cursor.show()
        self.emit(dict(self.frac(*self.cursor_pos()), t="type", n=len(text)))
        # Keys go only to the window we started in: a notification or a new window taking focus stops the typing
        # instead of spilling the rest into whatever popped up.
        fg = user32.GetForegroundWindow()
        moved = []

        def same_window():
            if user32.GetForegroundWindow() != fg:
                moved.append(True)
                raise Stopped("focus moved")

        for i, ch in enumerate(text):
            if ch == "\r":
                continue
            began = time.perf_counter()
            if ch in "\n\t":
                # Enter and Tab cannot put a character into a field; they move the focus, which is why the field is
                # looked at again before the next character.
                look = lambda: (same_window(), check_key())   # noqa: E731
                send = lambda key={"\n": "enter", "\t": "tab"}[ch]: g.press(key)   # noqa: E731
            else:
                # Pages move the focus by themselves and the owner can take the permission back mid-text: the field
                # is looked at again before every character that would land in it.
                look = lambda: (same_window(), check_key(), check_text())   # noqa: E731
                send = lambda ch=ch: _send_unicode(ch)   # noqa: E731
            try:
                self._send(stop, look, send)
            except Stopped:
                if moved:
                    return {"ok": False, "typed": i, "error": "focus moved to another window after %d of %d keys; "
                            "stopped typing" % (i, len(text))}
                raise
            pace_left = pace - (time.perf_counter() - began)
            if pace_left > 0:
                time.sleep(pace_left)
        return {"ok": True, "typed": len(text)}

    def _key(self, a: dict, stop, check_key, check_text) -> dict:
        """One key or one shortcut. `check_text` is the password rule for keys that can make a character (the caller
        passes a no-op for the ones that cannot); it runs with the other checks, right before the keys go out."""
        g = self.pag()
        names = [str(x).lower() for x in (a.get("keys") or [a.get("key")])]
        unknown = [n for n in names if n not in g.KEYBOARD_KEYS]
        if unknown:
            raise ValueError("unknown key %r" % unknown[0])

        def send():
            if "esc" in names or "escape" in names:
                # Our own Esc is not the owner's Stop. It is sent marked as ours, so the keyboard hook knows it by
                # its source; the short time window is only for the poll in owner_pressed_stop, which cannot see it.
                self.emit({"t": "selfkey"})
                others = [n for n in names if n not in ("esc", "escape")]
                for n in others:
                    g.keyDown(n)
                try:
                    self._own_esc_until = time.monotonic() + 0.15
                    _send_vk(VK_ESCAPE)
                    time.sleep(0.02)
                    _send_vk(VK_ESCAPE, up=True)
                finally:
                    for n in reversed(others):
                        g.keyUp(n)
            elif a.get("keys"):
                g.hotkey(*names)
            else:
                g.press(names[0])

        self._send(stop, lambda: (check_key(), check_text()), send)
        return {"ok": True, "keys": names} if a.get("keys") else {"ok": True, "key": names[0]}

    def _focus(self, a: dict, stop, check_key) -> dict:
        cands = self._others(str(a.get("title", "")))
        if not cands:
            return {"ok": False, "error": "no window matched %r" % a.get("title")}
        w = cands[0]

        def send():
            if w["minimized"]:
                user32.ShowWindow(w["hwnd"], 9)  # SW_RESTORE
            # Windows only lets a process take the foreground right after input; a tap of Alt counts.
            self.pag().press("alt")
            user32.SetForegroundWindow(w["hwnd"])

        self._send(stop, check_key, send)
        for _ in range(20):                        # Windows may refuse the foreground: say so, do not claim it
            time.sleep(0.05)
            if user32.GetForegroundWindow() == w["hwnd"]:
                return {"ok": True, "focused": w["title"]}
        return {"ok": False, "error": "Windows did not bring %r to the front; click it instead" % w["title"]}

    # ---- dispatch ---------------------------------------------------------------------------------------------
    def run(self, params: dict, stop, check_press, check_key, check_text=lambda: None) -> dict:
        action = params.get("action")
        try:
            if action == "screenshot":
                return self._screenshot(params)
            if action == "screens":
                return self._screens(params)
            if action == "windows":
                return {"ok": True, "windows": self.window_list()}
            if action == "focus":
                return self._focus(params, stop, check_key)
            if action == "type":
                return self._type(params, stop, check_key, check_text)
            if action in ("key", "hotkey"):
                return self._key(params, stop, check_key, check_text)
            return self._mouse(params, stop, check_press)
        except Stopped as exc:
            self.cursor.restore()
            return {"ok": False, "error": str(exc), "code": "stopped"}

    def release(self) -> None:
        """Let go of everything: called on Stop and at exit. It waits for an input already on its way (see _send),
        so a button pressed in that instant is let go of too."""
        with self._input:
            self.cursor.restore()
            held, self._held = self._held, set()
            for button in held:
                try:
                    self.pag().mouseUp(button=button)
                except Exception:
                    pass
