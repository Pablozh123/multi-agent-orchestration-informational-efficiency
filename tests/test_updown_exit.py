import pytest

from operations.analysis.updown_exit import simulate, summarize, methods


def quote(side_bid=0.55, n=50, epoch=1):
    return {
        "up": {"epoch": epoch, "bids": [[side_bid, n]], "asks": [[side_bid + 0.01, n]]},
        "down": {
            "epoch": epoch,
            "bids": [[0.99 - side_bid, n]],
            "asks": [[1 - side_bid, n]],
        },
    }


def case(winner="down", later=None):
    offer = [[0.40, 500]]
    signal = dict(t=60000, side="up", cap=0.4, offers=offer, arrivals={"200": offer})
    return dict(
        start=300,
        rate=0.05,
        winner=winner,
        signal=signal,
        books={90: {0: quote(), 200: quote() if later is None else later}},
    )


def test_full_hedge_and_exit_are_equivalent_at_complementary_quotes():
    for winner in ("up", "down"):
        e = case(winner)
        sell = simulate(e, 10, "sell90")
        hedge = simulate(e, 10, "hedge90")
        assert sell["net"] == pytest.approx(1.25625)
        assert sell["net"] == pytest.approx(hedge["net"])
        assert sell["fees"] == pytest.approx(0.24375)
        assert hedge["status"] == "closed"
        assert simulate(e, 10, "half90")["net"] == pytest.approx(
            (sell["hold"] + sell["net"]) / 2, abs=0.00001
        )


def test_unknown_miss_and_no_quote_keep_the_position_exposed():
    e = case("up", {})
    unknown = simulate(e, 10, "sell90")
    assert unknown["status"] == "unknown_exit"
    assert unknown["net"] == unknown["hold"]
    assert unknown["stress"] == pytest.approx(1.25625)
    for later in (quote(0.54), quote(n=9)):
        x = simulate(case(later=later), 10, "sell90")
        assert x["status"] == "miss_exit" and x["net"] == x["hold"]
    assert (
        simulate(case(later=quote(epoch=2)), 10, "hedge90")["status"] == "unknown_exit"
    )
    assert simulate(case(), 10, "sell240")["status"] == "no_quote"


def test_only_first_trigger_and_no_foreknowledge_of_other_books():
    e = case(later=quote(0.50))
    e["books"][240] = {0: quote(0.65), 200: quote(0.65)}
    assert simulate(e, 10, "take")["status"] == "miss_exit"
    assert simulate(e, 10, "stop")["status"] == "no_trigger"
    assert simulate(e, 10, "both")["status"] == "miss_exit"
    e["signal"]["arrivals"]["200"] = None
    r = simulate(e, 10, "sell90")
    assert r["status"] == "unknown_entry" and r["stress"] == -4.12
    assert "sell180" not in methods((90, 240))


def test_summarize_all_entries_and_paired_change():
    e = case()
    z = simulate(e, 10, "sell90")
    o = summarize([z])
    assert o["net"] == 1.25625
    assert o["hold"] == -4.12
    assert o["delta"] == 5.37625
    assert o["entries"] == 1
    assert o["closed"] == 1
    assert o["closed_net"] == o["net"]
    assert o["remaining_net"] == 0
    fallback = simulate(case(later={}), 10, "sell90")
    f = summarize([fallback])
    assert f["remaining_net"] == -4.12
    assert f["closed_net"] == 0
    assert summarize([])["net"] == 0
    with pytest.raises(ValueError):
        summarize([z, z])
