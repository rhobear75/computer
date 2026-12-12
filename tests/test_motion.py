"""The cursor glide is cua's cursor-motion, ported: it must give the same numbers as cua's own golden fixture
(tests/fixtures/cua_motion_golden.json, copied unchanged from trycua/cua, MIT)."""
import json
import os

import pytest

from rhobear_computer import motion

GOLDEN = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "cua_motion_golden.json")))
TOL = 1e-5   # pixels: the fixture comes from cua's Rust build; Python's float math differs by ~1e-6 px at most


@pytest.mark.parametrize("entry", GOLDEN["eases"], ids=lambda e: json.dumps(e["ease"]))
def test_every_ease_matches_cua(entry):
    fn = motion.ease_fn(entry["ease"])
    n = len(entry["values"]) - 1
    for i, want in enumerate(entry["values"]):
        assert fn(i / n) == pytest.approx(want, abs=TOL)


@pytest.mark.parametrize("case", GOLDEN["cases"], ids=lambda c: c["name"])
def test_the_signature_arc_glide_matches_cua(case):
    p, r = case["params"], case["request"]
    traj = motion.plan_move(tuple(r["from"]), tuple(r["to"]), target=r.get("target"),
                            start_handle=p["start_handle"], end_handle=p["end_handle"],
                            arc_size=p["arc_size"], arc_flow=p["arc_flow"],
                            from_heading=r.get("from_heading"), end_heading=r.get("end_heading"))
    out = case["out"]
    assert traj.duration() == pytest.approx(out["duration"], abs=TOL)
    assert traj.arrival_t == pytest.approx(out["arrival_t"], abs=TOL)
    for t, x, y, heading in out["grid"]:
        s = traj.sample_at(t)
        assert (s.x, s.y) == pytest.approx((x, y), abs=TOL), "position at t=%s" % t
        assert s.heading == pytest.approx(heading, abs=TOL), "heading at t=%s" % t


def test_defaults_are_cua_drivers_and_the_glide_ends_exactly_on_target():
    traj = motion.plan_move((10, 10), (900, 500))
    end = traj.samples[-1]
    assert (end.x, end.y) == (900, 500)
    assert 0.6 <= traj.duration() <= 1.2, "steady timing: at least 600 ms"
    xs = [s.x for s in traj.samples]
    assert xs == sorted(xs) or max(xs) <= 900 + 8, "no wild swing: follow-through stays within 8 px"


def test_a_tiny_move_is_still_a_glide_not_a_jump():
    traj = motion.plan_move((100, 100), (101, 100))
    assert len(traj.samples) >= 3 and traj.duration() > 0
