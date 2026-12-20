import pytest

from operations.analysis.updown_ten_evidence import offset, combined_depth


def sample(t, cost=4, status="observed"):
    return dict(
        start=t,
        minutes=5,
        decision=dict(side="up", market=f"btc-updown-5m-{t}"),
        trials={"200ms": dict(status=status, cost_usd=cost, fee_usd=0.1)},
        max_cost_usd=cost,
        settlement=dict(winner="Up"),
    )


def test_drops_simultaneous_starts_and_preserves_failures_by_quarter():
    rows = [sample(0), sample(300), sample(600), sample(1200, status="unknown_pm")]
    prints = [
        dict(market=e["decision"]["market"], covered=True, checked_single=True)
        for e in rows[:3]
    ]
    r = offset(rows, prints)
    assert r["scheduled"] == 3 and r["unknown_charged_net_usd"] == 8
    assert r["without_best_quarter_usd"] == -4 and r["positive_quarters"] == 1
    assert r["matching_public_buy"] == 2
    assert r["resampled_totals_usd"] == [-8, 24]
    with pytest.raises(ValueError):
        offset(rows + rows[1:2], prints)
    with pytest.raises(ValueError):
        offset(rows, prints[:2])


def test_combining_depth_counts_starts_not_unweighted_percentages():
    a = dict(contracts={"a": {}}, depth={"test": dict(full=0, starts=1)})
    b = dict(contracts={"b": {}}, depth={"test": dict(full=9, starts=9)})
    assert combined_depth([a, b])["test"]["full_pct_all"] == 90
    with pytest.raises(ValueError):
        combined_depth([a, a])
