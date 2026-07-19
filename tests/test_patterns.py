import math

import pytest

from autodrone.patterns import base, coverage, geometric, registry
from autodrone.patterns import text as text_pattern
from autodrone.patterns.base import Anchor


def _radius(p):
    return math.hypot(p.north_m, p.east_m)


# -- geometric --------------------------------------------------------------

def test_circle_closed_and_on_radius():
    pts = geometric.circle_local(radius_m=10, alt_m=5, n_points=36)
    assert len(pts) == 37
    assert (pts[0].north_m, pts[0].east_m) == pytest.approx((pts[-1].north_m, pts[-1].east_m))
    for p in pts:
        assert _radius(p) == pytest.approx(10, abs=1e-6)
        assert p.alt_m == 5


def test_square_is_closed_rectangle():
    pts = geometric.square_local(side_m=20, alt_m=8)
    assert len(pts) == 5
    assert (pts[0].north_m, pts[0].east_m) == pytest.approx((pts[-1].north_m, pts[-1].east_m))
    for p in pts:
        assert abs(p.north_m) == pytest.approx(10)
        assert abs(p.east_m) == pytest.approx(10)


def test_polygon_vertex_count():
    pts = geometric.polygon_local(radius_m=15, sides=6, alt_m=5)
    assert len(pts) == 7  # closed


def test_circle_rejects_bad_args():
    with pytest.raises(ValueError):
        geometric.circle_local(radius_m=0, alt_m=5)
    with pytest.raises(ValueError):
        geometric.circle_local(radius_m=10, alt_m=5, n_points=4)


# -- coverage ---------------------------------------------------------------

def test_spacing_from_swath():
    assert base.spacing_from_swath(5.0, 0.2) == pytest.approx(4.0)
    with pytest.raises(ValueError):
        base.spacing_from_swath(5.0, 1.0)
    with pytest.raises(ValueError):
        base.spacing_from_swath(0.0, 0.2)


def test_boustrophedon_within_rectangle_and_serpentine():
    pts = coverage.boustrophedon_local(length_m=40, width_m=20, swath_width_m=5, overlap=0.0, alt_m=6)
    assert len(pts) >= 4 and len(pts) % 2 == 0
    for p in pts:
        assert abs(p.north_m) <= 20 + 1e-6
        assert abs(p.east_m) <= 10 + 1e-6
    # Serpentine: first lane goes -north -> +north, the lane's two ends differ.
    assert pts[0].north_m == pytest.approx(-20)
    assert pts[1].north_m == pytest.approx(+20)


def test_circular_boustrophedon_inside_disk():
    R = 15
    pts = coverage.circular_boustrophedon_local(radius_m=R, swath_width_m=5, overlap=0.2, alt_m=6)
    assert pts
    for p in pts:
        assert _radius(p) <= R + 1e-6


def test_spiral_and_concentric_inside_disk():
    R = 20
    for fn in (coverage.spiral_local, coverage.concentric_local):
        pts = fn(radius_m=R, swath_width_m=4, overlap=0.0, alt_m=5)
        assert pts
        for p in pts:
            assert _radius(p) <= R + 1e-6


def test_circular_coverage_mode_dispatch():
    with pytest.raises(ValueError):
        coverage.circular_coverage_local(10, 5, 0.2, 5, mode="zigzag")


# -- registry ---------------------------------------------------------------

def test_validate_unknown_pattern_and_param():
    errs, _ = registry.validate_params("banana", {})
    assert errs and "unknown pattern" in errs[0]
    errs, _ = registry.validate_params("circle", {"radius_m": 10, "alt_m": 5, "bogus": 1})
    assert any("unknown parameter" in e for e in errs)


def test_validate_bounds_and_missing():
    errs, _ = registry.validate_params("circle", {"radius_m": 999, "alt_m": 5})
    assert any("max" in e for e in errs)
    errs, _ = registry.validate_params("circle", {"alt_m": 5})
    assert any("missing required" in e for e in errs)


def test_validate_alt_may_be_none():
    errs, norm = registry.validate_params("circle", {"radius_m": 10})
    assert not errs
    assert norm["alt_m"] is None


def test_expand_requires_alt_resolved():
    anchor = Anchor(47.0, 8.0, alt_m=10, heading_deg=0)
    with pytest.raises(ValueError):
        registry.expand("circle", {"radius_m": 10}, anchor)  # alt unresolved
    wps = registry.expand("circle", {"radius_m": 10, "alt_m": 12}, anchor)
    assert len(wps) == 37
    assert all(w.alt_m == 12 for w in wps)


def test_agri_coverage_radius_15():
    anchor = Anchor(47.0, 8.0, alt_m=10, heading_deg=0)
    wps = registry.expand(
        "agri_coverage", {"radius_m": 15, "swath_width_m": 5, "overlap": 0.2, "alt_m": 10}, anchor)
    assert len(wps) > 4


def test_describe_for_prompt_lists_patterns():
    text = registry.describe_for_prompt()
    for name in ("circle", "square", "agri_coverage", "area_coverage", "text"):
        assert name in text


# -- text / name pattern ----------------------------------------------------

def test_text_points_within_height_band():
    h = 6.0
    pts = text_pattern.text_local("KAI", char_height_m=h, alt_m=5)
    assert pts
    for p in pts:                       # every glyph stays inside [-h/2, h/2] north
        assert -h / 2 - 1e-6 <= p.north_m <= h / 2 + 1e-6
        assert p.alt_m == 5


def test_text_is_case_insensitive():
    assert text_pattern.text_local("kai", 6, 5) == text_pattern.text_local("KAI", 6, 5)


def test_text_rejects_unknown_chars_and_empty():
    with pytest.raises(ValueError):
        text_pattern.text_local("HI!", 6, 5)      # '!' unsupported
    with pytest.raises(ValueError):
        text_pattern.text_local("   ", 6, 5)      # empty
    with pytest.raises(ValueError):
        text_pattern.text_local("WAYTOOLONGANAMEXX", 6, 5)  # > MAX_CHARS


def test_text_expands_via_registry_north_up():
    anchor = Anchor(47.0, 8.0, alt_m=10, heading_deg=90)  # heading ignored for text
    wps = registry.expand("text", {"text": "JOHN", "char_height_m": 8, "alt_m": 10}, anchor)
    assert len(wps) > 10
    assert all(w.alt_m == 10 for w in wps)


def test_text_unknown_char_surfaces_through_expand():
    anchor = Anchor(47.0, 8.0, alt_m=10, heading_deg=0)
    with pytest.raises(ValueError):
        registry.expand("text", {"text": "A@B", "char_height_m": 6, "alt_m": 10}, anchor)
