import pytest

from operations.analysis.updown_offset import describe, aggregate

START = 1797789000


def order(s=START, winner="Up", status="observed"):
    leg = dict(status=status, cost_usd=4.12, fee_usd=0.12)
    return dict(
        start=s,
        minutes=5,
        decision=dict(side="up", status=status, t=s * 1000 + 60000),
        max_cost_usd=4.12,
        settlement={"winner": winner},
        trials={"200ms": leg},
    )


def test_unknown_and_unobserved_are_distinct_and_one_day_cannot_be_validation():
    data = [
        order(),
        order(START + 300, status="unknown_pm"),
        order(START + 900, winner="Down"),
    ]
    a = describe(data, "200ms")
    assert a["net_usd"] == 1.76
    assert a["gross_usd"] == 2
    assert a["unknown_charged_net_usd"] == -2.36
    assert a["worst_drawdown_usd"] == 8.24
    assert a["wins"] == 1
    assert a["settled_adverse_usd"] == 1.76
    assert a["unknown_winners"] == 1
    assert a["unknown_losers"] == 0
    assert a["visible_resampled_95_usd"][0] < 0
    assert not aggregate(data)["meets_minimum"]


def test_only_independent_resolved_offset_markets_can_enter():
    for a in (
        [order(), order()],
        [order(START - 300)],
        [dict(order(), settlement=None)],
    ):
        with pytest.raises(ValueError):
            aggregate(a)
    assert not aggregate([])["meets_minimum"]
    a = aggregate([order(), order(START + 86400, winner="Down")])
    assert a["without_best_day_usd"] == -4.12
    assert len(a["by_day"]) == 2
