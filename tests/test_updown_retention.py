from collections import defaultdict

import pytest

from operations.analysis.updown_retention import retention, summarize, timing


def test_partial_depth_is_capped_and_unknowns_separate():
    # Six-element quote as produced by updown_pairs.read_block.
    m = {"x": dict(venue="pm", start=0, end=300)}
    v = (20.1, .4, 1, None, 990, [[.4, 50]])
    tape = {1000: {"x": v}, 1200: {"x": (None, None, 1, None, 1190, [[.4, 20], [.5, 10]])},
            2000: {"x": v}, 2200: {"x": (18, .35, 1, None, 2190, [[.35, 250]])},
            3000: {"x": v}, 3200: {"x": (18, .35, 2, None, 3180, [[.35, 260]])}}
    out = defaultdict(list)
    retention(tape, m, 50, out)
    assert summarize(out["pm_5m_50"]) == dict(
        starts=3, known=2, full=1, partial=1, unknown=1, full_pct_known=50.0,
        pct_quantity_known=70.0, pct_quantity_all=46.67)


def test_same_dex_response_cannot_confirm():
    m = {"x": dict(venue="limitless", start=0, end=900, delay_ms=500)}
    v = (20, .4, 1, 945, 995, [[.4, 50]])
    out = defaultdict(list)
    retention({1000: {"x": v}, 1550: {"x": v}}, m, 50, out)
    assert out["limitless_15m_50"] == [None]


def test_timing_drift_exclusion():
    a = dict(start=351, until=600, offsets=dict(a=1,b=3), end_minus_anchor_ms=2,
             wall_minus_anchor_start_ms=15, wall_minus_anchor_end_ms=-1420)
    assert timing(a)["valid"]
    assert timing(a)["wall_change_ms"] == -1435
    assert not timing(dict(a, end_minus_anchor_ms=None))["valid"]
    assert not timing(dict(a, end_minus_anchor_ms=-11))["valid"]
    with pytest.raises(ValueError):
        timing(dict(a, until=1000))
