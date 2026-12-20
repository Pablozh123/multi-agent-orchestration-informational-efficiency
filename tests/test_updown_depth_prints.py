"""Outcome-blind audit of public trades after deep original signals."""

import pytest

from operations.analysis.updown_offset_prints import Trade
from operations.analysis.updown_depth_prints import selected, measure, summary

START = 1787011500
T = START * 1000 + 60000
DUE = (T + 200) * 1000


def signal(offers=None, side="down"):
    return dict(
        t=T,
        side=side,
        cap=0.37,
        offers=offers or [[0.35, 5], [0.37, 495], [0.38, 4000]],
    )


def trade(offset, qty=10, lag=1000, price=0.37, token="no", side="BUY"):
    return Trade(DUE + offset, DUE + offset + lag, token, side, price, qty)


def test_depth_frozen_at_original_limit_even_without_arrival_books():
    assert selected(START, signal())
    assert not selected(START, signal([[0.37, 499.999999], [0.38, 9999]]))
    assert not selected(START, None)
    with pytest.raises(ValueError):
        selected(START, signal(side="yes"))
    with pytest.raises(ValueError):
        selected(START, dict(signal(), t=T + 2000))


def test_cumulative_counts_repeated_timestamps_conservatively():
    tape = [
        trade(2500, 30),
        trade(2500, 30, lag=50),
        trade(2500, 20),
        trade(4500, 30),
        trade(220000, 19.99),
        trade(220001, 0.01),
    ]
    counts = measure(START, signal(), tape)["250ms"]
    assert counts["duplicates"] == 1
    assert counts["single"] == 30
    assert counts["cumulative"] == 100
    assert counts["one_per_timestamp"] == 80
    assert counts["fresh_cumulative"] == 100
    out = summary([measure(START, signal(), tape)])["250ms"]
    assert out["100"]["cumulative"] == 1
    assert out["100"]["one_per_timestamp"] == 0
    assert out["50"]["single"] == 0


def test_exclude_wrong_token_direction_price_and_times_even_on_delayed_receipt():
    tape = [
        trade(-1, 1000),
        trade(0, 50),
        trade(250000, 100),
        trade(250001, 200),
        trade(2000000, 500),
        trade(2000001, 1000),
        trade(500, 5000, price=0.371),
        trade(500, 6000, side="SELL"),
        trade(500, 5000, token="yes"),
    ]
    row = measure(START, signal(), tape)
    assert row["250ms"]["single"] == 100 and row["250ms"]["cumulative"] == 150
    assert row["250ms"]["fresh_single"] == 50
    assert row["2000ms"]["single"] == 500 and row["2000ms"]["cumulative"] == 850
    assert row["2000ms"]["fresh_cumulative"] == 350
    assert measure(START, signal(side="up"), tape)["250ms"]["single"] == 5000


def test_denominator_keeps_silent_signals_and_invalid_timing_out_of_fresh():
    tape = [trade(500, 50, lag=100001), trade(400, 100, lag=-1)]
    row = measure(START, signal(), tape)
    assert row["250ms"]["fresh_cumulative"] == 0
    empty = measure(START + 300, dict(signal(), t=T + 300000), [])
    result = summary([row, empty])
    assert result["signals"] == 2
    assert result["250ms"]["50"]["single_pct"] == 50
    assert result["250ms"]["100"]["fresh_single"] == 0
    with pytest.raises(ValueError, match="duplicate"):
        summary([row, row])
