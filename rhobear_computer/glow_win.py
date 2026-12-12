"""The sign that an agent is using this computer, on Windows: Rho's glow.

It is a copy of the indicator the RHOBEAR crew's own desktop app (Rho) shows while an agent drives a PC, the one its
owner chose: a clear accent edge that breathes around every screen, one faint line near the bottom ("... is using
your computer · press Esc to stop"), and a halo that rides the agent's cursor and blinks with a ring on each click.
The halo carries the agent's name. Nothing here takes clicks or focus: every window is layered, click-through and
never activated. Like Rho's, it shows in screenshots, so what the owner sees is what the agent sees.

Plain Win32 (layered windows fed from Pillow images), driven from the UI thread's timer. Only exists while shown.
"""
import ctypes
import ctypes.wintypes as wt
import math
import sys
import time

WINDOWS = sys.platform == "win32"
if WINDOWS:   # the drawing below is plain Pillow and is tested on any system
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

# Rho's accent in the owner's skin ("light": --accent #086a62), and its text colour: the accent 70% toward white.
ACCENT = (0x08, 0x6A, 0x62)
EDGE_BREATH_S = 2.2           # Rho: animation breathe 2.2s ease-in-out infinite
HALO_W, HALO_H = 300, 150     # room for the ripple (radius 62) and the name chip
WS_POPUP = 0x80000000
WS_EX = 0x80000 | 0x20 | 0x8 | 0x80 | 0x08000000   # LAYERED | TRANSPARENT | TOPMOST | TOOLWINDOW | NOACTIVATE
ULW_ALPHA = 0x2


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte), ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]



def _sig(fn, restype, *argtypes):
    fn.restype, fn.argtypes = restype, list(argtypes)


if WINDOWS:
    MONITORENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HANDLE, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)
    _sig(user32.CreateWindowExW, wt.HWND, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
         ctypes.c_int, ctypes.c_int, wt.HWND, wt.HANDLE, wt.HINSTANCE, ctypes.c_void_p)
    _sig(user32.DestroyWindow, wt.BOOL, wt.HWND)
    _sig(user32.ShowWindow, wt.BOOL, wt.HWND, ctypes.c_int)
    _sig(user32.IsWindow, wt.BOOL, wt.HWND)
    _sig(user32.UpdateLayeredWindow, wt.BOOL, wt.HWND, wt.HDC, ctypes.POINTER(wt.POINT), ctypes.POINTER(wt.SIZE),
         wt.HDC, ctypes.POINTER(wt.POINT), wt.COLORREF, ctypes.POINTER(BLENDFUNCTION), wt.DWORD)
    _sig(user32.SetWindowPos, wt.BOOL, wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT)
    _sig(user32.GetDC, wt.HDC, wt.HWND)
    _sig(user32.ReleaseDC, ctypes.c_int, wt.HWND, wt.HDC)
    _sig(user32.EnumDisplayMonitors, wt.BOOL, wt.HDC, ctypes.c_void_p, MONITORENUMPROC, wt.LPARAM)
    _sig(user32.GetDpiForWindow, wt.UINT, wt.HWND)
    _sig(gdi32.CreateCompatibleDC, wt.HDC, wt.HDC)
    _sig(gdi32.DeleteDC, wt.BOOL, wt.HDC)
    _sig(gdi32.CreateDIBSection, wt.HANDLE, wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p), wt.HANDLE,
         wt.DWORD)
    _sig(gdi32.SelectObject, wt.HANDLE, wt.HDC, wt.HANDLE)
    _sig(gdi32.DeleteObject, wt.BOOL, wt.HANDLE)


def monitors() -> list:
    """(left, top, width, height) of every screen, in physical pixels."""
    out = []

    def each(_m, _dc, rect, _l):
        r = rect.contents
        out.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(each), 0)
    return out


# ---------------------------------------------------------------- drawing (pure Pillow, tested anywhere)
def _font(px: int):
    from PIL import ImageFont
    for name in ("seguisb.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf"):   # Rho: font 600 13px
        try:
            return ImageFont.truetype(name, px)
        except OSError:
            continue
    return ImageFont.load_default()


def _gauss_cover(d: float, spread: float, blur: float) -> float:
    """How much of an inset box-shadow (CSS: blur radius `blur`, spread `spread`) covers a point `d` px in from the
    edge: an erfc step at the spread, softened by a Gaussian of sigma blur/2, as browsers draw it."""
    if blur <= 0:
        return 1.0 if d < spread else 0.0
    return 0.5 * math.erfc((d - spread) / (blur / 2 * math.sqrt(2)))


def edge_profile(peak: bool, scale: float = 1.0) -> list:
    """Alpha (0..1) of the edge at each pixel in from the screen's edge. Rho's glow.html:
    box-shadow: inset 0 0 0 4px accent, inset 0 0 26px 10px accent@75%, inset 0 0 90px 24px accent@35%;
    and at the breath's peak: inset 0 0 0 3px, 0 0 40px 14px @60%, 0 0 120px 30px @25%."""
    layers = ([(3, 0, 1.0), (14, 40, 0.60), (30, 120, 0.25)] if peak else
              [(4, 0, 1.0), (10, 26, 0.75), (24, 90, 0.35)])
    reach = int(math.ceil((30 + 120 * 1.5) * scale)) + 2
    out = []
    for d in range(reach):
        clear = 1.0
        for spread, blur, alpha in layers:
            clear *= 1 - alpha * _gauss_cover(d + 0.5, spread * scale, blur * scale)
        out.append(1 - clear)
    return out


def edge_image(w: int, h: int, label: str, peak: bool, scale: float = 1.0):
    """One screen's glow as an RGBA image: the breathing edge and Rho's Esc line, bottom 64 px, centred."""
    from PIL import Image, ImageDraw, ImageFilter
    img = Image.new("RGBA", (w, h), ACCENT + (0,))
    draw = ImageDraw.Draw(img)
    for d, a in enumerate(edge_profile(peak, scale)):
        if d * 2 >= min(w, h) or a < 1 / 255:
            break
        draw.rectangle((d, d, w - 1 - d, h - 1 - d), outline=ACCENT + (round(a * 255),))
    text = "%s is using your computer · press Esc to stop" % (label or "An agent")
    font = _font(max(10, round(13 * scale)))
    tw = draw.textlength(text, font=font)
    x, y = (w - tw) / 2, h - round(64 * scale) - round(13 * scale)
    ink = tuple(round(c * 0.7 + 255 * 0.3) for c in ACCENT)
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).text((x, y + round(1 * scale)), text, font=font, fill=(0, 0, 0, round(0xAA * 0.55)))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(3 * scale)))   # text-shadow: 0 1px 6px #000a
    line = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(line).text((x, y), text, font=font, fill=ink + (round(255 * 0.55),))   # opacity .55
    img.alpha_composite(line)
    return img


def halo_image(r: float, press: float, ripples: list, label: str, now: float, scale: float = 1.0):
    """The agent's hand around its cursor (Rho's glow.js): a ring of radius 20 that breathes a little and presses in
    on a click, a faint fill, a blink ring thrown outward on each click, and the agent's name on a chip."""
    from PIL import Image, ImageDraw, ImageFilter
    w, h = round(HALO_W * scale), round(HALO_H * scale)
    cx, cy = round(75 * scale), round(75 * scale)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd, d = ImageDraw.Draw(glow), ImageDraw.Draw(img)
    rad = (r - press * 9 + math.sin(now / 0.26) * 1.2) * scale
    box = (cx - rad, cy - rad, cx + rad, cy + rad)
    gd.ellipse(box, outline=ACCENT + (230,), width=max(2, round(5 * scale)))                      # shadowBlur 16
    d.ellipse(box, fill=ACCENT + (round(255 * (0.16 + press * 0.5)),))
    d.ellipse(box, outline=ACCENT + (230,), width=max(2, round(2.5 * scale)))
    for t, kind in ripples:                                                                       # the blink
        o = 1 - t
        rr = (14 + t * (34 if kind == "drop" else 48)) * scale
        d.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), outline=ACCENT + (round(255 * o),),
                  width=max(1, round((3 * o + 1) * scale)))
        if t < 0.35:
            dot = 5 * scale
            d.ellipse((cx - dot, cy - dot, cx + dot, cy + dot), fill=(255, 255, 255, round(255 * (1 - t / 0.35))))
    if label:
        font = _font(max(10, round(12 * scale)))
        pad = round(6 * scale)
        tx, ty = cx + round(22 * scale), cy + round(20 * scale)
        tw = d.textlength(label, font=font)
        d.rounded_rectangle((tx - pad, ty - pad // 2, tx + tw + pad, ty + round(16 * scale)), radius=round(8 * scale),
                            fill=ACCENT + (235,))
        d.text((tx, ty), label, font=font, fill=(255, 255, 255, 255))
    out = glow.filter(ImageFilter.GaussianBlur(4 * scale))
    out.alpha_composite(img)
    return out


# ---------------------------------------------------------------- layered windows
def _premultiplied_bgra(img) -> bytes:
    """Windows wants per-pixel alpha premultiplied, in BGRA order."""
    from PIL import Image, ImageChops
    r, g, b, a = img.split()
    return Image.merge("RGBA", (ImageChops.multiply(b, a), ImageChops.multiply(g, a), ImageChops.multiply(r, a),
                                a)).tobytes()


class Layer:
    """One layered, click-through, never-activated topmost window and the picture it shows. It keeps its picture
    selected in its own memory DC, so a fade is an ordinary UpdateLayeredWindow with that source (the API does not
    allow ULW_ALPHA without one). Every Win32 object it made is freed by close(), whatever failed half-way."""

    def __init__(self, class_name: str, hinst):
        self.hwnd = self.mdc = self.dib = self.old = None
        self.size, self.pos = (0, 0), (0, 0)
        self.hwnd = user32.CreateWindowExW(WS_EX, class_name, "RHOBEAR Computer glow", WS_POPUP, 0, 0, 0, 0, None,
                                           None, hinst, None)
        if not self.hwnd:
            raise OSError("the glow window could not be created")

    def scale(self) -> float:
        return max(1.0, (user32.GetDpiForWindow(self.hwnd) or 96) / 96)

    def alive(self) -> bool:
        return bool(self.hwnd and user32.IsWindow(self.hwnd))

    def _free_picture(self) -> None:
        if self.mdc:
            if self.old:
                gdi32.SelectObject(self.mdc, self.old)
            gdi32.DeleteDC(self.mdc)
        if self.dib:
            gdi32.DeleteObject(self.dib)
        self.mdc = self.dib = self.old = None

    def set_image(self, img) -> None:
        """Take a new picture (RGBA). Raises when Windows refuses the bitmap; the old picture is then gone too."""
        self._free_picture()
        data = _premultiplied_bgra(img)
        w, h = img.size
        bmi = BITMAPINFOHEADER()
        bmi.biSize, bmi.biWidth, bmi.biHeight, bmi.biPlanes, bmi.biBitCount = ctypes.sizeof(bmi), w, -h, 1, 32
        screen = user32.GetDC(None)
        try:
            self.mdc = gdi32.CreateCompatibleDC(screen)
            bits = ctypes.c_void_p()
            self.dib = gdi32.CreateDIBSection(screen, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
            if not (self.mdc and self.dib and bits):
                self._free_picture()
                raise OSError("the glow picture could not be made")
            ctypes.memmove(bits, data, len(data))
            self.old = gdi32.SelectObject(self.mdc, self.dib)
            if not self.old:
                self._free_picture()
                raise OSError("the glow picture could not be selected")
            self.size = (w, h)
        finally:
            user32.ReleaseDC(None, screen)

    def present(self, x: int | None = None, y: int | None = None, alpha: int = 255) -> bool:
        """Show the picture at (x, y) (or where it is) at this overall opacity. True only when Windows did."""
        if not self.mdc:
            return False
        if x is not None:
            self.pos = (int(x), int(y))
        blend = BLENDFUNCTION(0, 0, max(0, min(255, int(alpha))), 1)   # AC_SRC_OVER, AC_SRC_ALPHA
        return bool(user32.UpdateLayeredWindow(self.hwnd, None, ctypes.byref(wt.POINT(*self.pos)),
                                               ctypes.byref(wt.SIZE(*self.size)), self.mdc,
                                               ctypes.byref(wt.POINT(0, 0)), 0, ctypes.byref(blend), ULW_ALPHA))

    def raise_top(self) -> bool:
        return bool(user32.SetWindowPos(self.hwnd, wt.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040))

    def close(self) -> None:
        self._free_picture()
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
        self.hwnd = None


class Glow:
    """Owned by the UI thread: show(label) / hide(), tick() from its timer, and the cursor events (pos, click) the
    screen backend reports. Each screen gets two stacked edge windows, the breath's two ends, cross-faded.

    show() is all or nothing: it returns True only when every window is made, drawn and on the screen; otherwise
    everything it made is taken down and the glow is off, so the next show() starts clean."""

    BREATH_EVERY_S = 0.05      # the edge re-fades at 20 Hz; the halo moves every timer tick

    def __init__(self, class_name: str, hinst, layer=Layer, screens=None):
        self.class_name, self.hinst = class_name, hinst
        self._layer, self._screens = layer, screens or monitors
        self.edges = []            # [(rest Layer, peak Layer)]
        self.halo = None
        self.on = False
        self.gen = 0               # one number per show/hide: cursor events from another show are dropped
        self.label = ""
        self._t0 = self._breathed = 0.0
        self.cur = {"x": None, "y": None, "tx": None, "ty": None, "press": 0.0}
        self.ripples = []          # [(start time, kind)]

    def layers(self) -> list:
        return [layer for pair in self.edges for layer in pair] + ([self.halo] if self.halo else [])

    def windows(self) -> list:
        return [layer.hwnd for layer in self.layers()]

    def intact(self) -> bool:
        return self.on and bool(self.edges) and self.halo is not None and all(l.alive() for l in self.layers())

    def show(self, label: str) -> bool:
        if self.intact() and label == self.label:
            return True
        self.hide()
        made, edges = [], []
        try:
            for left, top, w, h in self._screens():
                pair = (self._layer(self.class_name, self.hinst), None)
                made.append(pair[0])
                pair = (pair[0], self._layer(self.class_name, self.hinst))
                made.append(pair[1])
                scale = pair[0].scale()
                pair[0].set_image(edge_image(w, h, label, False, scale))
                pair[1].set_image(edge_image(w, h, label, True, scale))
                if not (pair[0].present(left, top, 255) and pair[1].present(left, top, 0)
                        and pair[0].raise_top() and pair[1].raise_top()):
                    raise OSError("the glow could not be put on the screen")
                edges.append(pair)
            if not edges:
                raise OSError("no screen to show the glow on")
            halo = self._layer(self.class_name, self.hinst)
            made.append(halo)
            if not halo.raise_top():
                raise OSError("the halo could not be put on the screen")
        except Exception:
            for layer in made:
                layer.close()
            self.hide()
            return False
        self.edges, self.halo = edges, halo
        self.label, self.on, self._t0 = label, True, time.monotonic()
        self.gen += 1
        return True

    def hide(self) -> None:
        for layer in self.layers():
            layer.close()
        self.edges, self.halo, self.on = [], None, False
        self.gen += 1
        self.cur = {"x": None, "y": None, "tx": None, "ty": None, "press": 0.0}
        self.ripples = []

    def event(self, ev: dict, gen: int) -> None:
        """A cursor event from the screen backend, in screen pixels: {"t": "pos"|"click", "x", "y", ...}, tagged
        with the show it was sent during. Events from before this show, or while hidden, are dropped."""
        if gen != self.gen or not self.on or ev.get("x") is None:
            return
        c = self.cur
        c["tx"], c["ty"] = ev["x"], ev["y"]
        if c["x"] is None:
            c["x"], c["y"] = ev["x"], ev["y"]
        if ev.get("t") == "click":
            c["press"] = 1.0
            self.ripples.append((time.monotonic(), "drop" if ev.get("button") == "drop" else "ripple"))

    def tick(self) -> None:
        """One frame: the breath, and the halo easing after the agent's cursor (Rho: 0.32 of the way per frame). The
        halo is only moved, never raised again, so it does not climb over the owner's own windows."""
        if not self.on:
            return
        now = time.monotonic()
        if now - self._breathed >= self.BREATH_EVERY_S:
            self._breathed = now
            w = 0.5 - 0.5 * math.cos(2 * math.pi * ((now - self._t0) / EDGE_BREATH_S))   # ease-in-out, and back
            for _rest, peak in self.edges:
                if not peak.present(alpha=round(255 * w)):
                    peak.present(alpha=255)   # a breath Windows did not draw: hold the edge fully lit, never dark
        c = self.cur
        if self.halo is None or c["x"] is None:
            return
        c["x"] += (c["tx"] - c["x"]) * 0.32
        c["y"] += (c["ty"] - c["y"]) * 0.32
        c["press"] = max(0.0, c["press"] - 0.06)
        self.ripples = [(t0, k) for t0, k in self.ripples if now - t0 < 0.52]
        scale = self.halo.scale()
        img = halo_image(20, c["press"], [((now - t0) / 0.52, k) for t0, k in self.ripples], self.label, now, scale)
        try:
            self.halo.set_image(img)
            self.halo.present(round(c["x"] - 75 * scale), round(c["y"] - 75 * scale))
        except OSError:
            pass
