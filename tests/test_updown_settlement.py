import json
from unittest.mock import Mock

import pytest

from operations.analysis.updown_settlement import analyze, fetch, resolution, score

SLUG = "btc-updown-5m-1797538500"
MARKET = dict(slug=SLUG, outcomes='["Down", "Up"]', outcomePrices='["0", "1"]',
              closed=True, acceptingOrders=False, resolutionStatus="resolved", version="v2",
              resolutionMechanism="oracle", events=[{"eventMetadata": {"priceToBeat": 11, "finalPrice": 11}}])


def test_public_resolution_and_invalid_responses():
    get = Mock()
    get.return_value.json.return_value = MARKET
    data = fetch(SLUG, get)
    assert resolution(data, SLUG) == "up"
    get.assert_called_once_with("https://gamma-api.polymarket.com/markets/slug/" + SLUG,
                                timeout=5, allow_redirects=False)
    for key, bad in [("closed", False), ("acceptingOrders", True), ("outcomePrices", ["0.01", "0.99"]),
                     ("resolutionStatus", "disputed"), ("disputed", True), ("finalPrice", 10)]:
        assert resolution({**data, key: bad}, SLUG) is None
    assert resolution({**data, "finalPrice": 10, "outcomePrices": ["1", "0"]}, SLUG) == "down"
    with pytest.raises(ValueError):
        resolution({**data, "slug": "other"}, SLUG)
    with pytest.raises(ValueError):
        fetch("../bad", get)
    assert get.call_count == 1


def test_preserve_closed_and_only_hold_first_entry():
    first = dict(slug=SLUG, side="down", gross=6, buy_fee=0.1, entry_ms=1, net_usd=0.8)
    second = dict(first, side="up", entry_ms=2, net_usd=None)
    result = score([second, first], {SLUG: "up"}, 10)
    assert result["baseline"]["floor_usd"] == 4.7
    assert result["baseline"]["known_payouts"] == 1
    assert result["first_baseline"]["net_usd"] == 0.8
    assert result["first_baseline"]["entries"] == 1
    assert result["first_hold"]["floor_usd"] == -6.1
    assert result["first_hold"]["entries"] == 1
    unknown = score([first, second], {SLUG: None}, 10)
    assert unknown["baseline"]["unknown"] == 1
    assert unknown["baseline"]["floor_usd"] == -5.3
    assert unknown["baseline"]["net_usd"] is None
    assert unknown["first_hold"]["unknown"] == 1


def test_split_uses_signal_time_and_never_reenters_held_slug(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    snap = Mock(return_value={"winner": "up", "sha256": "mock"})
    monkeypatch.setattr("operations.analysis.updown_settlement.snapshot", snap)
    t = dict(slug=SLUG, signal_ms=900, delay_ms=200, side="up", entry_ms=1100,
             gross=4, buy_fee=0.1, net_usd=0.5)
    second = dict(t, signal_ms=1000, entry_ms=1200, net_usd=None)
    early = dict(second, slug="doge-updown-15m-1797538500")
    fade = dict(second, slug="eth-updown-15m-1797538500", side="down")
    def ledger(closed, opened):
        return {"200": dict(closed=closed, open=opened, lower_usd=0.5 * closed - 4.1 * opened)}
    source = dict(rules=dict(shares=10, forward_from_signal_ms=1000),
                  trades=[t, second], earlier_trades=[early], fade_trades=[fade],
                  total=ledger(1, 1), split={
                      "training": dict(base=ledger(1, 0), earlier=ledger(0, 0), fade=ledger(0, 0)),
                      "forward": dict(base=ledger(0, 1), earlier=ledger(0, 1), fade=ledger(0, 1)),
                  })
    path = tmp_path / "data/results/updown_impulse.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(source))
    report = analyze(False)
    assert snap.call_count == 3
    forward = report["split"]["forward"]
    assert report["split"]["training"]["base"]["200"]["first_hold"]["net_usd"] == 5.9
    assert forward["base"]["200"]["first_hold"]["entries"] == 0
    assert forward["base"]["200"]["baseline"]["net_usd"] == 5.9
    assert forward["earlier"]["200"]["baseline"]["net_usd"] == 5.9
    assert forward["fade"]["200"]["baseline"]["net_usd"] == -4.1
    source["split"]["training"]["base"] = ledger(1, 1)
    path.write_text(json.dumps(source))
    with pytest.raises(ValueError):
        analyze(False)
