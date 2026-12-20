import pytest

from operations.analysis.updown_pairs import snapshots
from operations.analysis.updown_size_books import extract


def test_subtick_uses_only_prior_fresh_receipts():
    levels = [[0.4, 120]]
    frames = [(60003, 1, [["up", 60000, levels, []]]), (60125, 1, [])]
    from collections import Counter

    q = dict(snapshots(frames, Counter(), offset=0, step_ms=5))
    assert min(q) == 60005
    assert "up" in q[60100]
    assert not q[60105]
    with pytest.raises(ValueError):
        list(snapshots([], Counter(), step_ms=0))


def test_cache_keeps_original_direction_and_invalidates_reconnect():
    def q(t, session=0):
        return {
            "up": (t, [[0.42, 150]], session, None, t + 100, [0.41, 18]),
            "down": (t, [[0.59, 18]], session, None, t + 100, [0.58, 150]),
        }

    grid = {60005: q(60005), 60050: q(60050), 60205: q(60205), 60250: q(60250, 1)}
    e = extract(grid, 0)
    assert e["signal"]["side"] == "up"
    assert e["signal"]["t"] == 60050
    assert e["signal"]["arrivals"]["200"] is None
    assert e["fast"]["t"] == 60005
    assert e["fast"]["arrivals"]["200"] == [[0.42, 150]]
    assert extract({}, 0)["status"] == "gap"
