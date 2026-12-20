import pytest

from operations.analysis.updown_sizes import trial, report, matched


def example(start=300, side="up"):
    asks = [[0.4, 12], [0.41, 40]]
    signal = dict(
        side=side,
        cap=0.40,
        t=start * 1000 + 60000,
        offers=asks,
        arrivals={"150": None, "200": asks, "350": [[0.42, 30]]},
    )
    return dict(start=start, signal=signal, winner="up", rate=0.05)


def test_bigger_size_needs_fresh_depth_twice_and_no_price_chasing():
    e = example()
    assert trial(e, 20, 200)["status"] == "skip"
    assert trial(e, 10, 350)["status"] == "miss"
    assert trial(e, 10, 200, half=True)["status"] == "miss"
    assert trial(e, 20, 200, sweep=True)["cost"] == pytest.approx(8.32076)
    assert trial(e, 20, 200, sweep=True)["impact"] == pytest.approx(0.08)
    assert trial(e, 10, 200)["net"] == pytest.approx(5.88)
    assert trial(e, 100, 200, sweep=True)["status"] == "skip"


def test_uncertain_execution_worst_case_not_a_real_loss():
    events = [example(), example(86700, "down")]
    z = report(events, 10, 150)
    assert z["unknown"] == 2 and z["net"] == 0
    assert z["adverse"] == -4.12
    assert z["charged"] == -8.24
    assert z["adverse_without_best_day"] == -4.12
    assert z["charged_without_best_day"] == -4.12
    h = report(events, 10, 200)
    assert h["without_best_day"] == -4.12
    assert h["net"] == 1.76
    assert h["filled"] == 2 and h["fees"] == 0.24
    assert matched(events, 10, (150, 200))["count"] == 0
    assert matched(events, 10, (200, 350))["count"] == 2
    pair = matched(events, 10, (150, 200, 350))["paired_vs_200"]["350"]
    assert pair == {"count": 2, "net": 0, "base_200": 1.76}


def test_do_not_count_below_minimum_or_reuse_one_level():
    e = example()
    e["signal"].update(offers=[[0.11, 20]], cap=0.11, arrivals={"200": [[0.09, 20]]})
    assert trial(e, 5, 200)["status"] == "skip"
    assert trial(e, 10, 200)["status"] == "unknown"
    with pytest.raises(ValueError):
        report([e, e], 10, 200)
