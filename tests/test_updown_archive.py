"""Offline checks for the frozen BTC lead/lag fee sensitivity."""

import hashlib
import json
from pathlib import Path

import pytest

from operations.analysis.updown_archive import (
    check_baseline,
    checked_json,
    expiry_band,
    intervals,
    summarize,
    validate_trade,
)


def test_sha256_precedes_decoding(tmp_path: Path) -> None:
    path = tmp_path / "report.json"
    path.write_bytes(b"{}")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert checked_json(path, digest) == {}
    path.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="SHA-256"):
        checked_json(path, digest)


@pytest.mark.parametrize(
    ("seconds", "upper"), [(30, 30), (30.01, 60), (60, 60), (120, 120), (300, 300), (300.01, 900)]
)
def test_expiry_band(seconds: float, upper: int) -> None:
    assert expiry_band(seconds) == upper


def test_duration_is_metadata_only_and_can_stay_ambiguous() -> None:
    signal = {"market_id": "m", "signal_id": "s", "features": {"seconds_to_close": 100},
              "wall_ns": 1700 * 10**9}
    report = {
        "metadata": {"manifest": {"markets": ["btc-updown-5m-1500", "btc-updown-15m-900"]}},
        "references": {"s": {}},
        "arms": {"baseline": {"signals": [signal]}},
    }
    assert intervals([report]) == {"m": "unknown"}
    report["references"]["s"]["start_observed_ms"] = 1500000
    assert intervals([report]) == {"m": "5m"}
    report["references"]["s"]["start_observed_ms"] = 800000
    with pytest.raises(ValueError):
        intervals([report])


def test_frozen_trade_and_open_cost_use_each_fee_once() -> None:
    closed = {
        "entry_gross": 4, "entry_fee": 0.168, "exit_fee": 0.175,
        "net_pnl": 0.657, "block": "a",
    }
    opened = {"entry_gross": 1, "entry_fee": 0.063, "exit_fee": None,
              "net_pnl": None, "block": "b"}
    result = summarize([closed, opened])
    assert result["closed"] == result["open"] == 1
    assert result["historical_floor"] == pytest.approx(-0.406)
    assert result["net_5pct_closed"] == pytest.approx(0.755)
    assert result["open_cost_5pct"] == pytest.approx(1.045)
    assert result["floor_5pct"] == pytest.approx(-0.29)
    assert result["floor_without_best_active_block"] == pytest.approx(-1.045)
    assert result["positive_floor_blocks"] == 1
    assert result["floor_extra_half_cent_per_share_per_leg"] == pytest.approx(-0.44)
    archive = {"closed_trades": 1, "open_positions": 1, "realized_pnl": 0.657,
               "floor_pnl": -0.406, "fees_closed": 0.343, "fees_paid": 0.406}
    check_baseline(result, archive)
    with pytest.raises(ValueError, match="fees_paid"):
        check_baseline(result, {**archive, "fees_paid": 0.343})
    assert json.dumps(summarize([]), allow_nan=False)


def test_no_silent_change_of_latency_fee_or_pnl() -> None:
    signal = {"fee_rate": 0.07, "t_ns": 0, "market_id": "m"}
    trade = {
        "status": "closed", "entry_gross": 4, "entry_fee": 0.168, "exit_fee": 0.175,
        "entry_t_ns": 500_000_000, "exit_t_ns": 6_000_000_000, "market_id": "m",
        "entry_vwap": 0.4, "exit_vwap": 0.5, "shares": 10, "net_pnl": 0.657,
    }
    validate_trade(signal, trade, 500)
    validate_trade(signal, {**trade, "entry_t_ns": 350_000_000, "exit_t_ns": 5_700_000_000}, 350)
    for key in ("entry_t_ns", "exit_t_ns", "net_pnl", "shares"):
        with pytest.raises(ValueError):
            validate_trade(signal, {**trade, key: 0}, 500)
    with pytest.raises(ValueError):
        validate_trade({**signal, "fee_rate": 0.05}, trade, 500)
