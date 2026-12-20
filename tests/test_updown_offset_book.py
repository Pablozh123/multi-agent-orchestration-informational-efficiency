from collections import Counter

import pytest

from operations.analysis.updown_offset_book import archive_frames, reconstruct, priced
from operations.analysis.updown_btc10_control import observe


def book(us=59_970_100):
    return (
        us,
        us - 5100,
        "book",
        [0.42, 0.44],
        [3, 14],
        [0.41, 0.4],
        [11, 12],
        None,
        None,
        None,
        None,
        None,
    )


def delta(us=60_191_100, price=0.42, qty=0, best=0.44):
    return (
        us,
        us - 5100,
        "price_change",
        None,
        None,
        None,
        None,
        price,
        qty,
        "SELL",
        best,
        0.41,
    )


def market():
    return dict(
        start=0,
        end=300,
        slug="btc-updown-5m-0",
        up="up",
        down="down",
        venue="pm",
        rate=0.05,
        minimum=5,
    )


def test_snapshot_mirror_round_up_and_replacement():
    frames = list(archive_frames([book(), delta()], Counter()))
    assert frames[0][0] == 59971
    assert frames[0][2][1][2] == [[0.59, 11], [0.6, 12]]
    assert frames[0][2][1][3] == [[0.58, 3], [0.56, 14]]
    assert frames[1][2][0][2] == [[0.44, 14]]
    rows = [book(), delta(qty=8, best=0.42)]
    assert list(archive_frames(rows, Counter()))[-1][2][0][2][0] == [0.42, 8]


def test_mismatch_requires_fresh_snapshot_and_invalidates_old_quotes():
    rows = [book(), delta(best=0.41), delta(60_210_100), book(60_220_100)]
    counts = Counter()
    frames = list(archive_frames(rows, counts))
    assert counts["mismatches"] == 1
    assert frames[1][2][0][1] == 0 and frames[-1][1] != frames[0][1]
    assert frames[-1][2][0][2][0] == [0.42, 3]
    with pytest.raises(ValueError):
        list(archive_frames([book(), delta(qty=-1)], Counter()))


def test_no_lookahead_no_fill_at_a_worse_limit_and_repriced_fees():
    rows = [
        book(),
        delta(60_000_001, qty=3, best=0.42),
        delta(60_187_100),
        book(60_200_001),
        book(63_100_000),
    ]
    snapshots = reconstruct(rows, 0, Counter())
    out = observe(priced(snapshots, market()), market())
    assert out["decision"]["t"] == 60_000
    assert out["decision"]["side"] == "up"
    assert out["trials"]["200ms"]["status"] == "observed"
    assert out["trials"]["200ms"]["cost_usd"] == pytest.approx(4.5232)
    assert out["trials"]["350ms"]["status"] == "unknown_pm"


def test_window_is_invalid_without_a_later_message():
    assert not reconstruct([book()], 0, Counter())


def test_decision_can_never_depend_on_coverage_after_second_63():
    rows = [book(), delta(60_000_001, qty=3, best=0.42)]
    grid = reconstruct(rows, 0, Counter())
    actual = observe(priced(grid, market()), market())
    assert actual["decision"]["t"] == 60_000
    assert actual["trials"]["200ms"]["status"] == "unknown_pm"
