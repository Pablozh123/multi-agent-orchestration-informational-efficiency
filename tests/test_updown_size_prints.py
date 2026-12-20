"""Check frozen signals, exact windows, and independent single trades."""

import pytest

from operations.analysis.updown_offset_prints import Trade
from operations.analysis.updown_size_prints import maxima, summary, SIZES

S = 1787011500
T = S * 1000 + 60000
ARRIVAL = (T + 200) * 1000


def signal(start=S, side="down", status="miss"):
    return dict(
        start=start,
        minutes=5,
        decision=dict(
            t=start * 1000 + 60000,
            market=f"btc-updown-5m-{start}",
            side=side,
            pm_limit=0.37,
            status=status,
        ),
        trials={"200ms": dict(status=status)},
    )


def purchase(offset, qty, lag=1000, token="no", side="BUY", price=0.37):
    return Trade(ARRIVAL + offset, ARRIVAL + offset + lag, token, side, price, qty)


def test_time_basis_boundary_and_receipt_lag_are_separate():
    row = maxima(
        signal(),
        [
            purchase(-1, 500),
            purchase(0, 10),
            purchase(250000, 25),
            purchase(250001, 50),
            purchase(2000000, 100),
            purchase(2000001, 1000),
        ],
    )
    assert row["250ms"]["reported"] == 25
    assert row["250ms"]["received"] == 10
    assert row["2000ms"]["reported"] == 100
    assert row["2000ms"]["received"] == 50
    row = maxima(signal(), [purchase(1200, 200, 100001), purchase(1600, 250, -20)])
    assert row["250ms"]["reported"] == 250
    assert row["250ms"]["received"] == 200
    assert row["250ms"]["fresh"] == 0
    assert row["250ms"]["fresh_received"] == 0


def test_small_fills_are_not_combined_and_target_is_never_switched():
    trades = [
        purchase(20, 6),
        purchase(20, 6),
        purchase(30, 300, token="yes"),
        purchase(400, 500, price=0.37001),
        purchase(500, 1000, side="SELL"),
    ]
    assert maxima(signal(), trades)["2000ms"]["reported"] == 6
    assert maxima(signal(side="up"), trades)["2000ms"]["reported"] == 300


def test_full_denominator_includes_misses_and_unobserved_signals():
    rows = [
        maxima(signal(), [purchase(500, 25)]),
        maxima(signal(S + 300, status="unknown_pm"), []),
        maxima(signal(S + 900, status="observed"), []),
    ]
    result = summary(rows)
    assert result["signals"] == 3 and result["without_prints"] == 2
    assert result["250ms"]["25"]["reported"] == 1
    assert result["250ms"]["25"]["reported_pct"] == 33.333
    assert result["2000ms"]["50"]["reported"] == 0
    assert set(result["2000ms"]) == {str(s) for s in SIZES}
    with pytest.raises(ValueError, match="duplicate"):
        summary(rows + rows[:1])


@pytest.mark.parametrize(
    "change",
    [
        {"t": T - 1},
        {"t": T + 2000},
        {"side": "YES"},
        {"market": "btc-updown-5m-0"},
        {"pm_limit": 1},
    ],
)
def test_reject_unfrozen_controls(change):
    e = signal()
    e["decision"].update(change)
    with pytest.raises(ValueError):
        maxima(e, [])
