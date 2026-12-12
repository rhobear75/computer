"""The glow is a copy of Rho's (glow.html / glow.js): check the drawing itself, on any system."""
import pytest

pytest.importorskip("PIL")

from rhobear_computer import glow_win  # noqa: E402


def test_the_edge_is_rhos_solid_4px_accent_line_fading_into_a_soft_glow():
    rest = glow_win.edge_profile(peak=False)
    assert all(a > 0.99 for a in rest[:3]), "inset 0 0 0 4px accent"
    assert 0.3 < rest[12] < 0.99 and rest[60] < rest[12] and rest[200] < 0.02, "then the 26px and 90px glows"
    peak = glow_win.edge_profile(peak=True)
    assert peak[60] > rest[60], "the breath reaches further in at its peak (40px/120px)"


def test_the_edge_image_has_the_accent_at_the_border_a_clear_middle_and_the_esc_line_at_the_bottom():
    img = glow_win.edge_image(800, 500, "ChatGPT (remote)", peak=False)
    r, g, b, a = img.getpixel((0, 250))
    assert (r, g, b) == glow_win.ACCENT and a == 255
    assert img.getpixel((400, 250))[3] == 0, "nothing over the middle of the screen"
    line = img.crop((150, 500 - 64 - 20, 650, 500 - 64 + 6))
    assert line.getextrema()[3][1] > 60, "the 'is using your computer · press Esc to stop' line, 64px up"
    top = [img.getpixel((x, 60))[3] for x in range(150, 650)]
    assert max(top) == min(top) == img.getpixel((60, 250))[3], "at the top only the glow: no pill, no words"


def test_the_halo_carries_the_agents_name_and_a_click_throws_a_ring():
    calm = glow_win.halo_image(20, 0.0, [], "", now=0.0)
    named = glow_win.halo_image(20, 0.0, [], "Gemini (remote)", now=0.0)
    assert named.getbbox()[2] > calm.getbbox()[2] + 40, "the name chip sits beside the halo"
    clicked = glow_win.halo_image(20, 1.0, [(0.4, "ripple")], "", now=0.0)
    assert clicked.getbbox()[2] - clicked.getbbox()[0] > calm.getbbox()[2] - calm.getbbox()[0], "the ring goes out"


# ---- ASTRA-REVIEW 91eba40 HIGH-01, MEDIUM-02/03: showing is all or nothing, nothing leaks, old events are dropped --
class FakeLayer:
    made, fail = [], {}          # fail: {"create": n, "image": n, "present": n, "raise": n} -> the n-th call fails

    @classmethod
    def reset(cls, **fail):
        cls.made, cls.fail, cls.calls = [], dict(fail), {}

    @classmethod
    def _call(cls, what):
        cls.calls[what] = cls.calls.get(what, 0) + 1
        return cls.fail.get(what) == cls.calls[what]

    def __init__(self, _cls, _hinst):
        if FakeLayer._call("create"):
            raise OSError("no window")
        self.open, self.picture = True, False
        FakeLayer.made.append(self)

    def scale(self):
        return 1.0

    def alive(self):
        return self.open

    def set_image(self, _img):
        if FakeLayer._call("image"):
            self.picture = False
            raise OSError("no bitmap")
        self.picture = True

    def present(self, x=None, y=None, alpha=255):
        return self.picture and not FakeLayer._call("present")

    def raise_top(self):
        return not FakeLayer._call("raise")

    def close(self):
        self.open = False


def glow(monkeypatch, screens=((0, 0, 64, 48), (64, 0, 64, 48))):
    monkeypatch.setattr(glow_win, "edge_image", lambda w, h, *_a: __import__("PIL.Image").Image.new("RGBA", (w, h)))
    return glow_win.Glow("cls", None, layer=FakeLayer, screens=lambda: list(screens))


@pytest.mark.parametrize("fail", [{"create": 1}, {"create": 3}, {"create": 5}, {"image": 1}, {"image": 4},
                                  {"present": 2}, {"present": 3}, {"raise": 4}, {"raise": 5}])
def test_a_glow_that_cannot_be_fully_shown_says_so_and_leaves_nothing_behind(monkeypatch, fail):
    FakeLayer.reset(**fail)
    g = glow(monkeypatch)
    assert g.show("Agent") is False and g.on is False and g.edges == [] and g.halo is None
    assert all(not layer.open for layer in FakeLayer.made), "every window it made is closed"
    FakeLayer.reset()
    assert g.show("Agent") is True and g.intact(), "the next show starts clean and works"
    assert len(FakeLayer.made) == 5, "two edge windows per screen and the halo"


def test_the_same_label_shortcut_checks_the_windows_are_still_there(monkeypatch):
    FakeLayer.reset()
    g = glow(monkeypatch)
    assert g.show("Agent") is True
    g.edges[0][1].open = False                            # a window went away
    assert g.show("Agent") is True and g.intact() and len(FakeLayer.made) == 10, "rebuilt, not trusted"
    assert sum(layer.open for layer in FakeLayer.made) == 5, "and the old ones closed"


def test_cursor_events_from_another_show_or_while_hidden_are_dropped(monkeypatch):
    FakeLayer.reset()
    g = glow(monkeypatch)
    assert g.show("Agent")
    old = g.gen
    g.event({"t": "click", "x": 5, "y": 5}, old)
    assert g.cur["tx"] == 5 and g.ripples
    g.hide()
    g.event({"t": "pos", "x": 9, "y": 9}, old)            # queued before Stop, arriving after
    assert g.cur["tx"] is None
    assert g.show("Agent")
    g.event({"t": "click", "x": 7, "y": 7}, old)          # from the previous show
    assert g.cur["tx"] is None and g.ripples == [], "a fresh show starts with only its own action's events"
    g.event({"t": "pos", "x": 7, "y": 7}, g.gen)
    assert g.cur["tx"] == 7
