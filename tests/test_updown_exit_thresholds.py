from datetime import datetime, timezone
import numpy as np
import pytest

from operations.analysis import updown_exit_thresholds as audit


def row(s, depth=500, arrival=500, price=0.40, side="up"):
    return dict(
        start=s,
        winner=side,
        rate=0.05,
        signal=dict(
            side="up",
            t=s * 1000 + 60000,
            cap=0.4,
            offers=[(0.4, depth), (0.41, 5000)],
            arrivals={
                "200": None if arrival is None else [(price, arrival), (0.45, 10000)]
            },
        ),
    )


def test_exact_inclusive_market_cutoff_and_distinct_previous_round():
    assert audit.CUTOVER == 1797793500
    assert (
        datetime.fromtimestamp(audit.CUTOVER, timezone.utc).isoformat()
        == "2026-12-20T19:05:00+00:00"
    )
    s = audit.CUTOVER
    live = audit.live_sections([row(s - 600), row(s)], dict(due=11))
    assert live["prior"]["signals"] == 1 and live["prospective"]["signals"] == 1
    assert live["prior"]["scheduled"] == 10 and live["prospective"]["scheduled"] == 566
    assert live["prospective"]["due"] == 1
    assert live["prospective"]["starts"] == [s]
    with pytest.raises(ValueError):
        audit.live_sections([row(s)], dict(due=9))


def test_selection_is_on_original_depth_not_arrival_and_never_raises_limit():
    s = audit.CUTOVER
    events = [row(s, 500, 25), row(s + 300, 499.99, 1000), row(s + 900, 500, None)]
    table = audit.compare(events)
    assert len(table) == 48
    by = {(v["size"], v["threshold"]): v for v in table}
    ten = by[10, 500]
    assert ten["signals"] == 2 and ten["filled"] == 1 and ten["unknown"] == 1
    assert ten["charged"] < ten["net"]
    assert by[100, 500]["missed"] == 1 and by[100, 500]["filled"] == 0
    assert by[25, 500]["filled"] == 1 and by[25, 550]["offered"] == 0
    assert by[10, 0]["signals"] == 3


def test_joint_resampling_uses_identical_draws_and_handles_constant_variants():
    x = np.array([0, 1, 4, -1, 2, 1], float)
    matrix = np.column_stack([x, 3 * x, -x, np.ones(len(x))])
    result = audit.simultaneous(matrix, draws=999)
    assert result == audit.simultaneous(matrix, draws=999)
    a, b, c, z = result["intervals"]
    assert z is None
    np.testing.assert_allclose(np.array(a) * 3, b, atol=0.00001)
    np.testing.assert_allclose(-np.array(a)[::-1], c, atol=0.00001)
    assert audit.simultaneous(np.ones((4, 2)), draws=20)["intervals"] == [None, None]


def test_calendar_groups_together_both_starts_and_keeps_empty_blocks():
    s = audit.AUGUST + 300
    events = [
        row(s),
        row(s + 300, side="down"),
        row(s + 900, arrival=None),
        row(s + 86400),
    ]
    cash = audit.quarter_totals(events)
    assert cash.shape == (8 * 96, 48)
    assert cash[0, 0] == pytest.approx(1.76)
    assert cash[1, 0] == cash[2, 0] == 0
    assert cash[96, 0] == pytest.approx(5.88)
    assert all(cash[:, audit.GRID.index((10, 550))] == 0)
    assert cash[:, 0].sum() == pytest.approx(audit.compare(events)[0]["net"])
    with pytest.raises(ValueError):
        audit.quarter_totals([row(s - 900)])


def test_archive_does_not_pool_the_thirty_second_holdout(monkeypatch):
    starts = {
        "earlier": audit.AUGUST + 300,
        "original": audit.AUGUST + 4 * 86400 + 300,
        "holdout": audit.AUGUST - 86400 + 300,
    }

    def sample(key):
        older = key == "holdout"
        event = row(starts[key], side="down" if older else "up")
        return [event], [], {"twap_seconds": 30 if older else 60}

    monkeypatch.setattr(audit, "historical", sample)
    draws = audit.simultaneous
    monkeypatch.setattr(audit, "simultaneous", lambda matrix: draws(matrix, draws=19))
    report = audit.archive_study()
    assert report["holdout"]["variants"][0]["net"] < 0
    pooled = report["combined_60s"]
    assert pooled["signals"] == 2
    assert pooled["variants"][0]["net"] == pytest.approx(11.76)
    assert pooled["variants"][0]["without_best_day"] == pytest.approx(5.88)
    assert pooled["uncertainty"]["quarter"]["blocks"] == 768
    assert pooled["uncertainty"]["day"]["blocks"] == 8
