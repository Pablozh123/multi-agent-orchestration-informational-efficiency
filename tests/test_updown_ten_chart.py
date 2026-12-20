import pytest

from operations.analysis.updown_ten_chart import buckets, cumulative


def test_unknown_depth_stays_separate_from_disappearing_depth():
    assert buckets(dict(starts=20, full=13, unknown=4)) == (65, 15, 20)
    with pytest.raises(ValueError):
        buckets(dict(starts=20, full=18, unknown=3))


def test_ordered_curve_starts_at_zero_and_charges_unconfirmed_entries():
    start = 1797716700 * 1000
    cases = [
        dict(t=start + 240000, ordered_strikes=True, adverse_usd=-4),
        dict(t=start + 60000, ordered_strikes=False, adverse_usd=2),
        dict(t=start + 180000, ordered_strikes=True, adverse_usd=0.4),
    ]
    assert cumulative(cases) == ([0, 3, 4, 240], [0, 0.4, -3.6, -3.6])
