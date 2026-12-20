import json
import pytest

from operations.analysis import updown_offset_live as live
from operations.collectors.updown_offset_capture import FIRST


def test_live_gap_future_and_clock_failures_are_not_trading_results(tmp_path):
    first = tmp_path / str(FIRST)
    first.mkdir()
    (first / "btc.json").write_text(json.dumps({"start": FIRST, "residual_ms": 11}))
    r = live.analyse(tmp_path, FIRST + 500)
    assert r["received"] == 1
    assert r["scheduled"] == 576
    assert r["due"] == 2
    assert r["states"] == {"bad_clock": 1, "missing": 1}
    assert not r["statistics"]["meets_minimum"]


def test_do_not_replay_unsettled_or_wrong_identity(tmp_path):
    p = tmp_path / str(FIRST)
    p.mkdir()
    info = dict(start=FIRST, residual_ms=0, pm=dict(rows=10, capped=False))
    (p / "btc.json").write_text(json.dumps(info))
    assert live.analyse(tmp_path, FIRST + 90)["states"] == {"unsettled": 1}
    (p / "btc.json").write_text(json.dumps(dict(info, start=FIRST - 300)))
    with pytest.raises(ValueError):
        live.analyse(tmp_path, FIRST + 90)


def test_dont_require_500_trades_to_count_500_complete_markets(tmp_path):
    assert live.analyse(tmp_path, FIRST)["due"] == 0
    assert live.analyse(tmp_path, FIRST + 600000)["states"] == {"missing": 576}
