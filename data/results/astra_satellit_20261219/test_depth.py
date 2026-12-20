"""Micro fixtures for the historical PendulumFlow lean replay."""

from decimal import Decimal as D

from depth import expand, first_buy, simulate, state


def event(kind="book", at=1000, **opts):
    row = dict(
        kind=kind,
        at=at,
        recv=at + 5,
        asset=1,
        mirror=False,
        bid=None,
        ask=None,
        price=None,
        qty=None,
        side=None,
        bids=[dict(price=D(".40"), size=D("7"))],
        asks=[dict(price=D(".43"), size=D("4")), dict(price=D(".44"), size=D("6"))],
    )
    row.update(opts)
    return row


def test_mirror_is_explicit_and_trades_never_mirror():
    rows = expand(
        [
            event(mirror=True),
            event("last_trade_price", side="BUY", price=D(".43"), qty=2),
        ],
        1,
        2,
    )
    assert len(rows["NO"]) == 1 and len(rows["YES"]) == 2
    a = state(rows["NO"], 1100, D(".01"))
    assert (a["bid"], a["ask"], a["ask_size"]) == (D(".57"), D(".60"), 7)
    assert a["mirror"] and a["vwap1"] == D(".60") and a["vwap10"] is None
    assert not expand([event()], 1, 2)["NO"]


def test_visible_book_only():
    rows = [
        event(),
        event(
            "price_change",
            1050,
            side="SELL",
            price=D(".43"),
            qty=0,
            bid=D(".40"),
            ask=D(".44"),
            recv=1075,
        ),
    ]
    before = state(rows, 1060, D(".01"))
    assert before["vwap10"] == D(".436") and before["fee1"] == D(".00245")
    assert before["ask_size"] == 4
    after = state(rows, 1080, D(".01"))
    assert after["vwap10"] is None and after["vwap1"] == D(".44")
    assert "vwap1" not in state(rows[1:], 1080, D(".01"))
    assert "vwap1" not in state(rows, 1002, D(".01"))


def test_invalid_quotes_and_ambiguous_ties():
    rows = [event(), event("best_bid_ask", 1050, bid=D(".39"), ask=D(".42"))]
    assert "vwap1" not in state(rows, 1090, 0)
    rows = [event()] + [
        event(
            "price_change",
            1050,
            side="SELL",
            price=D(".43"),
            qty=q,
            bid=D(".40"),
            ask=D(".43"),
        )
        for q in (1, 2)
    ]
    assert "vwap1" not in state(rows, 1090, 0)


def test_first_print_and_book_before():
    rows = [
        event(),
        event("last_trade_price", 1100, side="SELL"),
        event("last_trade_price", 1200, side="BUY", price=D(".43"), qty=4),
        event(
            "price_change",
            1200,
            side="SELL",
            price=D(".43"),
            qty=0,
            bid=D(".40"),
            ask=D(".44"),
            recv=1200,
        ),
    ]
    trade = first_buy(rows, 1100)
    assert trade["at"] == 1200
    assert state(rows, trade["at"] - 1, 0)["ask"] == D(".43")
    assert first_buy(rows, 1201) is None


def test_quantity_and_fees():
    assert simulate({D(".25"): D("4"), D(".50"): D("6")}, 10, D(".01")) == (
        D(".4"),
        D(".02250"),
    )
    assert simulate({D(".25"): D("0.2")}, 1, D(".01")) == (None, None)


def test_uncertainty_is_per_price_and_clears_on_next_update():
    rows = [event()] + [
        event(
            "price_change",
            1050,
            side="SELL",
            price=D(".44"),
            qty=q,
            bid=D(".40"),
            ask=D(".43"),
        )
        for q in (5, 6)
    ]
    result = state(rows, 1090, 0)
    assert result["vwap1"] == D(".43") and result["vwap10"] is None
    rows.append(
        event(
            "price_change",
            1100,
            side="SELL",
            price=D(".44"),
            qty=7,
            bid=D(".40"),
            ask=D(".43"),
        )
    )
    assert state(rows, 1130, 0)["vwap10"] == D(".436")
