import pytest

from operations.analysis.updown_exit_study import evaluate, coverage, annotate


def test_grid_keeps_missing_books_and_all_matched_controls():
    sig = dict(side="up", cap=0.4, offers=[[0.40, 500]], arrivals={"200": [[0.4, 500]]})
    events = [dict(start=300, rate=0.05, winner="up", signal=sig, books={})]
    stats = evaluate(events, (90, 240))
    a = stats["10/500/sell90"]
    assert a["states"] == {"no_quote": 1} and a["net"] == a["hold"] == 5.88
    assert stats["10/550/sell90"]["entries"] == 0
    assert stats["100/500/hedge240"]["entries"] == 1
    assert coverage(events, (90, 240))["90"]["decision"] == 0
    assert "10/500/sell65" not in stats


def test_bootstrap_uses_common_days_and_reports_control_delta():
    results = {
        "10/500/hold": {"days": {"a": 1, "b": 4}},
        "10/500/sell90": {"days": {"a": 2, "b": 3}},
    }
    annotate(results, ["a", "b"])
    assert results["10/500/hold"]["delta95"] is None
    assert results["10/500/sell90"]["delta95"][0] < 0
    with pytest.raises(ValueError):
        annotate(results, ["a", "c"])
