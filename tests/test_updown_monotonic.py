import time
from unittest.mock import Mock

import pytest

from operations.collectors import updown_clock as clock
from operations.collectors import updown_feed as pm
from operations.collectors import updown_limitless as lm


def test_both_receipts_ignore_forward_and_backward_clock_steps(monkeypatch):
    ref = clock.Anchor(1_000_000, 100_000)
    monkeypatch.setattr(time, "time_ns", iter([900000, 0]).__next__)
    monkeypatch.setattr(time, "monotonic_ns", iter([1_000_000, 101_000_000]).__next__)
    get = Mock()
    get.return_value.headers = {}
    get.return_value.json.return_value = {"tokenId": "1", "bids": [], "asks": []}
    data = lm.snapshot({"slug": "x", "up": "1", "down": "2"}, get, ref)
    assert data[0][-2:] == [100000, 100100]


def test_consensus_excludes_bad_time_source():
    assert clock.consensus({"a": 100, "b": 101, "c": -700}) == 100.5
    with pytest.raises(ValueError):
        clock.consensus({"a": 20, "b": 101})
    with pytest.raises(ValueError):
        clock.consensus({"a": 10})


def test_anchor_uses_median_of_warm_rtts(monkeypatch):
    samples = iter([(700, 80), (25, 2), (24, 3), (25, 4)])
    monkeypatch.setattr(clock, "sample", lambda *a: next(samples))
    assert clock.probe("coinbase", clock.Anchor(0, 0)) == 3


def test_public_trade_event_sanitized():
    msg = dict(
        event_type="last_trade_price",
        asset_id="1",
        price="0.3",
        side="BUY",
        size="22.15",
        timestamp="1234",
        transaction_hash="unneeded",
    )
    assert pm.trades(msg, {"1"}) == [["1", 1234, "BUY", 0.3, 22.15]]
    assert pm.trades([msg, dict(msg, asset_id="3")], {"1"}) == pm.trades(msg, {"1"})
    assert pm.trades(dict(msg, size="nan"), {"1"}) == []
    assert pm.trades(dict(msg, side="foo"), {"1"}) == []


def test_block_does_not_straddle_expiry(monkeypatch):
    from operations.collectors.updown_monitor import bounds

    assert bounds(351) == (351, 600)
    assert bounds(590) == (608, 900)
    assert bounds(605) == (608, 900)


def test_worker_uses_one_anchor_for_both_venues(monkeypatch, tmp_path):
    from operations.collectors.updown_monitor import collect

    calls = []
    for venue in (lm, pm):
        monkeypatch.setattr(venue, "ROOT", tmp_path / venue.__name__)
        monkeypatch.setattr(venue, "record", lambda *a: calls.append(a))
    ref = clock.Anchor(8, 351000)
    collect(351, 600, ref)
    assert len(calls) == 2
    for call in calls:
        assert call[0] == "btc" and call[2:4] == (300, 600)
        assert call[-1] == ref


def test_trace_waits_for_probe_before_publication(tmp_path, monkeypatch):
    import json
    from operations.collectors import updown_monitor as monitor

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(monitor, "calibrate", lambda: (clock.Anchor(10, 1), {"x": 1}))
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    monkeypatch.setattr(time, "monotonic_ns", lambda: 50)
    monitor.trace(1)
    info = json.loads((tmp_path / "data/live/updown_timing/live/50.json").read_text())
    assert info["available_ns"] == 50 and info["anchor"]["origin_ns"] == 10


def test_reserve_does_not_write_main_manifest(tmp_path, monkeypatch):
    from operations.collectors import updown_monitor as monitor

    monkeypatch.chdir(tmp_path)
    ref = clock.Anchor(time.monotonic_ns(), 380000)
    monkeypatch.setattr(monitor, "calibrate", lambda: (ref, {}))
    monkeypatch.setattr(time, "sleep", lambda n: None)
    record = Mock()
    monkeypatch.setattr(pm, "record", record)
    monitor.reserve(1)
    assert record.call_args.args[2:4] == (300, 600)
    assert (tmp_path / "data/live/reserve/300/timing.json").exists()
    assert not pm.ROOT.exists()
