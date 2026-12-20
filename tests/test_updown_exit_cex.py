import pytest

from operations.analysis import updown_exit_cex as x

T = 360000
END = 600000
TERMS = dict(minimum=0.001, notional=0, step=0.001)


def frame(asked, bid=1000, quantity=100):
    return x.cex.Frame(
        asked, asked + 25, asked + 10, [[bid, quantity]], [[bid + 1, quantity]]
    )


def books():
    return [frame(T - 100), frame(T + 600), frame(T + 2000), frame(END + 100, 995)]


def event(winner="up", size=500):
    return dict(
        start=300,
        rate=0.05,
        winner=winner,
        signal=dict(
            t=T,
            side="up",
            cap=0.4,
            offers=[[0.4, size]],
            arrivals={"200": [[0.4, 500]]},
        ),
    )


@pytest.mark.parametrize("n", [10, 25, 50, 100])
def test_actual_payout_for_each_size_and_both_cex_fees(n):
    hit = x.run(event(), n, books(), TERMS, 2000, 1)
    assert hit["status"] == "both"
    assert hit["bare_pm_usd"] == pytest.approx(n * (1 - 0.4 - 0.05 * 0.4 * 0.6))
    assert hit["btc"] == pytest.approx(n / 1000)
    assert hit["gross_usdt"] == pytest.approx(4 * n / 1000)
    assert hit["fee_usdt"] == pytest.approx(0.0005 * (1000 + 996) * n / 1000)
    assert hit["combined_at_par"] == pytest.approx(hit["bare_pm_usd"] + hit["net_usdt"])


def test_outcome_cannot_change_direction_size_or_entry():
    a = x.run(event(), 50, books(), TERMS, 600, 100)
    b = x.run(event("down"), 50, books(), TERMS, 600, 100)
    for k in (
        "btc",
        "entry_book",
        "exit_book",
        "entry_price",
        "exit_price",
        "net_usdt",
    ):
        assert a[k] == b[k]
    assert a["combined_at_par"] - b["combined_at_par"] == pytest.approx(50)


def test_unconfirmed_first_leg_never_gets_a_hedge():
    e = event()
    e["signal"]["arrivals"]["200"] = None
    assert x.run(e, 50, books(), TERMS, 2000, 1)["status"] == "pm_unknown"
    e["signal"]["arrivals"]["200"] = [[0.41, 1000]]
    assert x.run(e, 50, books(), TERMS, 2000, 1)["status"] == "pm_miss"


def test_no_retroactive_sizing_or_second_try():
    assert x.run(event(), 10, books()[1:], TERMS, 600, 1)["status"] == "no_view"
    frames = [
        frame(T - 100),
        frame(T + 600, quantity=0.001),
        frame(T + 700),
        frame(END + 100),
    ]
    assert x.run(event(), 25, frames, TERMS, 600, 1)["status"] == "entry_depth"


def test_pairing_excludes_missing_exit_and_keeps_rejected_cases():
    data = {"one": (books(), TERMS), "two": (books()[:-1], TERMS)}
    r = x.compare([event()], data, 10, 2000, 1)
    assert r["common"] == 0
    assert r["venues"]["one"]["statuses"] == {"both": 1}
    assert r["venues"]["two"]["statuses"] == {"exit_unknown": 1}
    assert r["venues"]["one"]["paired"]["bare_pm_usd"] is None


def test_bad_overlap_or_filter_fails_loudly():
    with pytest.raises(ValueError):
        x.compare([event(size=499)], {"one": (books(), TERMS)}, 10, 2000, 1)
    with pytest.raises(ValueError):
        x.compare([event(), event()], {"one": (books(), TERMS)}, 10, 2000, 1)
