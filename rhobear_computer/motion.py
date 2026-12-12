"""How the agent's cursor travels: cua's cursor-motion, the motion library behind Cua Driver, ported to Python.

Ported unchanged in behaviour from trycua/cua `libs/typescript/cursor-motion` (ease.ts, path.ts, geom.ts and the
`signature_arc` style with `steady` timing from spec.ts and plan.ts, Cua Driver's defaults), at commit be0d4ec8.
Copyright (c) 2025 Cua AI, Inc., MIT License: see THIRD_PARTY_NOTICES.md. tests/test_motion.py checks it against
cua's own golden fixture.

Pure math, no platform code: plan_move() gives a Trajectory; the screen backend plays it back by time.
"""
import math
from dataclasses import dataclass

# ---------------------------------------------------------------- geom.ts
TAU = 2 * math.pi


def wrap_angle(a: float) -> float:
    """Wrap an angle into (-pi, pi] (JavaScript's % keeps the sign of the dividend, so math.fmod)."""
    r = math.fmod(a, TAU)
    if r > math.pi:
        r -= TAU
    if r < -math.pi:
        r += TAU
    return r


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _dist(a, b) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _unit(a, b):
    d = _dist(a, b) or 1
    return ((b[0] - a[0]) / d, (b[1] - a[1]) / d)


# ---------------------------------------------------------------- ease.ts
def linear(t):
    return t


def min_jerk(t):
    """Minimum-jerk: the profile of a relaxed human reach."""
    return t * t * t * (10 - 15 * t + 6 * t * t)


def smootherstep(t):
    return t * t * t * (t * (6 * t - 15) + 10)


def in_out_cubic(t):
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def in_out_sine(t):
    return 0.5 - 0.5 * math.cos(math.pi * t)


def out_cubic(t):
    return 1 - (1 - t) ** 3


def cubic_bezier(x1, y1, x2, y2, t):
    """CSS-style cubic-bezier(x1, y1, x2, y2)."""
    if t <= 0:
        return 0
    if t >= 1:
        return 1
    cx1, cx2 = min(max(x1, 0), 1), min(max(x2, 0), 1)

    def coord(a, b, u):
        v = 1 - u
        return 3 * v * v * u * a + 3 * v * u * u * b + u * u * u

    lo, hi = 0.0, 1.0
    for _ in range(52):
        mid = 0.5 * (lo + hi)
        if coord(cx1, cx2, mid) < t:
            lo = mid
        else:
            hi = mid
    return coord(y1, y2, 0.5 * (lo + hi))


_NAMED = {"linear": linear, "min_jerk": min_jerk, "smootherstep": smootherstep, "in_out_cubic": in_out_cubic,
          "in_out_sine": in_out_sine, "out_cubic": out_cubic}


def ease_fn(ease):
    """The function behind an ease: a name, {"type": name}, or {"type": "cubic_bezier", x1, y1, x2, y2}."""
    if isinstance(ease, str):
        return _NAMED[ease]
    if ease["type"] == "cubic_bezier":
        return lambda t: cubic_bezier(ease["x1"], ease["y1"], ease["x2"], ease["y2"], t)
    return _NAMED[ease["type"]]


def bump_profile(base, over, over_at):
    """Base plus a smooth bump that pushes `over` past the end, peaking at `over_at`."""
    a = max(over_at * 10, 1.5)
    b = max((1 - over_at) * 10, 1.5)
    peak = (a / (a + b)) ** a * (b / (a + b)) ** b
    return lambda tau: base(tau) + over * ((tau ** a * (1 - tau) ** b) / peak)


# ---------------------------------------------------------------- path.ts
class Path:
    """A parametric path with an arc-length table, so speed curves act on distance."""

    def __init__(self, f, n: int):
        self.f = f
        self.us, self.ss = [0.0] * (n + 1), [0.0] * (n + 1)
        prev, total = f(0), 0.0
        for i in range(1, n + 1):
            u = i / n
            p = f(u)
            total += math.hypot(p[0] - prev[0], p[1] - prev[1])
            self.us[i], self.ss[i] = u, total
            prev = p
        self.length = total
        self.p0, self.p1 = f(0), f(1)
        self.t0, self.t1 = _unit(f(1e-3), self.p0), _unit(f(1 - 1e-3), self.p1)

    def at_fraction(self, frac: float):
        """The point `frac` of the way along by distance; extrapolates past the ends."""
        length = self.length
        if length < 1e-9:
            return self.f(min(max(frac, 0), 1))
        if frac > 1:
            return (self.p1[0] + self.t1[0] * (frac - 1) * length, self.p1[1] + self.t1[1] * (frac - 1) * length)
        if frac < 0:
            return (self.p0[0] + self.t0[0] * -frac * length, self.p0[1] + self.t0[1] * -frac * length)
        target = frac * length
        lo, hi = 0, len(self.ss) - 1
        while hi - lo > 1:
            mid = (lo + hi) >> 1
            if self.ss[mid] < target:
                lo = mid
            else:
                hi = mid
        span = (self.ss[hi] - self.ss[lo]) or 1
        return self.f(_lerp(self.us[lo], self.us[hi], (target - self.ss[lo]) / span))


def _cubic(p0, p1, p2, p3):
    def at(u):
        v = 1 - u
        a, b, c, d = v * v * v, 3 * v * v * u, 3 * v * u * u, u * u * u
        return (a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1])
    return at


def cua_path(a, b, start_handle, end_handle, arc_size, arc_flow) -> Path:
    """The Cua bezier as a path."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = max(math.hypot(dx, dy), 1)
    px, py = -dy / length, dx / length
    deflection = length * arc_size
    flow = (arc_flow + 1) / 2
    c1d = deflection * (1 - 0.5 * flow)
    c2d = deflection * (1 - 0.5 * (1 - flow))
    c1 = (a[0] + dx * start_handle + px * c1d, a[1] + dy * start_handle + py * c1d)
    c2 = (b[0] - dx * end_handle + px * c2d, b[1] - dy * end_handle + py * c2d)
    return Path(_cubic(a, c1, c2, b), 256)


def natural_side(a, b) -> int:
    """Chord side that bends paths upward for horizontal moves."""
    return -1 if _unit(a, b)[0] >= 0 else 1


# ---------------------------------------------------------------- plan.ts (signature_arc, steady)
DT_MS = 1000 / 120                 # sample period, ms (120 Hz)
DEFAULT_TARGET_PT = 24             # target box assumed when a move has no element rect
REST_HEADING = math.pi / 4         # the arrow's rest heading: pointing up and to the left
TIP_ANGLE = -0.75 * math.pi
ARRIVAL_TOLERANCE_PT = 1
STEADY_FLOOR_MS = 600
DEFAULT_ARC_SIZE = 0.25


@dataclass
class Sample:
    t: float          # seconds from the start
    x: float
    y: float
    heading: float


class Trajectory:
    """A planned move, played back by time."""

    def __init__(self, samples, arrival_t):
        self.samples, self.arrival_t = samples, arrival_t

    def duration(self) -> float:
        return self.samples[-1].t if self.samples else 0.0

    def sample_at(self, t: float) -> Sample:
        """Interpolated sample at `t` seconds, clamped to the ends."""
        first, last = self.samples[0], self.samples[-1]
        if t <= first.t:
            return first
        if t >= last.t:
            return last
        lo, hi = 0, len(self.samples)
        while lo < hi:
            mid = (lo + hi) >> 1
            if self.samples[mid].t <= t:
                lo = mid + 1
            else:
                hi = mid
        a, b = self.samples[lo - 1], self.samples[lo]
        f = (t - a.t) / (b.t - a.t)
        return Sample(t, _lerp(a.x, b.x, f), _lerp(a.y, b.y, f), a.heading + wrap_angle(b.heading - a.heading) * f)


def _sample_timed(pos, ms):
    c = math.ceil(ms / DT_MS)
    n = max(c if math.isfinite(c) and c > 0 else 0, 2)
    out = []
    for i in range(n + 1):
        tau = i / n
        p = pos(tau)
        out.append([tau * ms, p[0], p[1]])
    return out


def _fitts_ms(distance, width, a=150, b=120, min_ms=300, max_ms=1000, scale=1.0):
    return min(max(a + b * math.log2(distance / max(width, 4) + 1), min_ms), max_ms) * scale


def _finish(raw, frm, to, from_heading, end_heading) -> Trajectory:
    """Headings for the arrow (it leans along its travel), then a short settle back to rest."""
    raw = raw or [[0.0, to[0], to[1]]]
    n = len(raw)
    rot = wrap_angle(from_heading - end_heading)
    samples = []
    for i in range(n):
        a, b = raw[max(i - 2, 0)], raw[min(i + 2, n - 1)]
        dt = max((b[0] - a[0]) / 1000, 1e-3)
        vx, vy = (b[1] - a[1]) / dt, (b[2] - a[2]) / dt
        speed = math.hypot(vx, vy)
        w = min(max((speed - 40) / 260, 0), 1)
        want = wrap_angle(math.atan2(vy, vx) - TIP_ANGLE) * w
        step = (raw[i][0] - raw[i - 1][0]) / 1000 if i > 0 else 0
        k = 1 - math.exp(-step * 22)
        rot += wrap_angle(want - rot) * k
        samples.append(Sample(raw[i][0] / 1000, raw[i][1], raw[i][2], end_heading + rot))
    end = samples[-1]
    t, dt = end.t, DT_MS / 1000
    for _ in range(36):
        if abs(rot) < 0.002:
            break
        t += dt
        rot -= rot * (1 - math.exp(-dt * 22))
        samples.append(Sample(t, end.x, end.y, end_heading + rot))
    last = samples[-1]
    samples[-1] = Sample(last.t, last.x, last.y, end_heading)
    hit = next((s for s in samples if math.hypot(s.x - to[0], s.y - to[1]) <= ARRIVAL_TOLERANCE_PT), None)
    return Trajectory(samples, hit.t if hit else samples[-1].t)


def plan_move(frm, to, target=None, start_handle=0.3, end_handle=0.3, arc_size=DEFAULT_ARC_SIZE, arc_flow=0.0,
              from_heading=None, end_heading=None) -> Trajectory:
    """One move in Cua Driver's default motion: the `signature_arc` style (a Cua bezier arc, a min-jerk reach and a
    small follow-through) with `steady` timing (at least 600 ms, eased in and out). `target` is the element's
    [x, y, width, height] when known; it sets the Fitts width."""
    frm, to = (float(frm[0]), float(frm[1])), (float(to[0]), float(to[1]))
    known = bool(target) and all(math.isfinite(v) for v in target) and target[2] > 0 and target[3] > 0
    h = DEFAULT_TARGET_PT / 2
    rect = list(target) if known else [to[0] - h, to[1] - h, DEFAULT_TARGET_PT, DEFAULT_TARGET_PT]
    from_heading = REST_HEADING if from_heading is None else from_heading
    end_heading = REST_HEADING if end_heading is None else end_heading
    # spec.ts: signature_arc = arc knobShape(0.16, 0.15), min_jerk, follow_through(0.018, 8 pt, 0.82), fitts x1.1
    shape_arc = 0.16 * (arc_size / DEFAULT_ARC_SIZE)
    shape_flow = min(max(0.15 + arc_flow, -1), 1)
    distance = _dist(frm, to)
    width = max(min(rect[2], rect[3]), 4)
    # plan.ts: a floor timing fixes the time at max(style's own, floor) and eases it in and out with a sine
    ms = max(_fitts_ms(distance, width, scale=1.1), STEADY_FLOOR_MS)
    path = cua_path(frm, to, start_handle, end_handle, shape_arc * natural_side(frm, to), shape_flow)
    over = min(0.018, 8 / max(distance, 1))
    profile = bump_profile(in_out_sine, over, 0.82)
    raw = _sample_timed(lambda tau: path.at_fraction(profile(tau)), ms)
    raw[0][1:], raw[-1][1:] = [frm[0], frm[1]], [to[0], to[1]]
    # steady: the sampled time is already at or above the floor, so it is kept as is
    return _finish(raw, frm, to, from_heading, end_heading)
