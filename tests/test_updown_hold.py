from unittest.mock import Mock

import pytest

from operations.analysis.updown_hold import get_market, label, select_first, stats, controls

TRADE = dict(market_id="789", start=0, end=300, interval="5m", outcome="Up",
             token="123", entry_gross=5.0, entry_fee=0.175, entry_ns=2000, shares=10,
             slug="btc-updown-5m-0", net_pnl=None, exit_fee=None, winner="Up", block_start=-2)
GAMMA = dict(id="789", slug="btc-updown-5m-0", closed=True, acceptingOrders=False,
             resolutionSource="https://data.chain.link/streams/btc-usd-twap-60s-streams",
             umaResolutionStatus="resolved", outcomes='["Down","Up"]', outcomePrices='["0","1"]',
             eventStartTime="1970-01-01T00:00:00Z", endDate="1970-01-01T00:05:00Z",
             clobTokenIds='["456","123"]', events=[dict(eventMetadata={"priceToBeat": 5, "finalPrice": 5})])


def test_public_market_identity_and_label():
    get = Mock()
    get.return_value.json.return_value = GAMMA
    data = get_market("789", get)
    get.assert_called_once_with("https://gamma-api.polymarket.com/markets/789", timeout=5, allow_redirects=False)
    assert label(TRADE, data) == "Up"
    for key, bad in (("id", "987"), ("slug", "wrong"), ("closed", False),
                     ("outcomePrices", ["0.4", "0.6"]), ("acceptingOrders", True),
                     ("clobTokenIds", ["123", "456"]), ("outcomes", ["Up", "Down"]),
                     ("endDate", GAMMA["eventStartTime"]), ("eventStartTime", GAMMA["endDate"]),
                     ("umaResolutionStatus", "disputed"), ("finalPrice", 4), ("resolutionSource", "wrong")):
        assert label(TRADE, dict(data, **{key: bad})) is None
    with pytest.raises(ValueError):
        get_market("../bad", get)
    assert get.call_count == 1
    get.return_value.json.return_value = {k: v for k, v in GAMMA.items() if k != "events"}
    assert label(TRADE, get_market("789", get)) == "Up"


def test_first_once_and_expiry_concentration():
    late = dict(TRADE, entry_ns=3000, outcome="Down")
    other = dict(TRADE, start=-600, interval="15m", slug="btc-updown-15m--600", market_id="800")
    last = dict(TRADE, start=300, end=600, winner=None, market_id="811", slug="btc-updown-5m-300")
    trades = select_first([late, other, TRADE, last])
    assert len(trades) == 3
    result = stats(trades)
    assert result["wins"] == 2 and result["unknown"] == 1
    assert result["expiries"] == 2
    assert result["floor_5pct"] == 4.625
    assert result["floor_7pct"] == 4.475
    assert result["net_5pct"] is None
    assert result["without_best_expiry_5pct"] == -5.125


def test_partial_coverage_and_minimum_without_implicit_replacements():
    tiny = dict(TRADE, market_id="123", entry_gross=0.1, slug="btc-updown-5m-300")
    partial = dict(TRADE, market_id="890", block_start=2, slug="btc-updown-15m-0")
    results = controls([TRADE, tiny, partial])
    assert results["all"]["entries"] == 3
    assert results["minimum_1usd"]["entries"] == 2
    assert results["same_block_from_start"]["entries"] == 2
    assert results["same_block_minimum_1usd"]["entries"] == 1
    assert results["same_block_minimum_1usd"]["net_5pct"] == 4.875
    later_valid = dict(tiny, entry_ns=2500, entry_gross=2)
    assert select_first([later_valid, tiny], minimum=1.0) == [later_valid]
    assert select_first([later_valid, tiny]) == [tiny]
    assert not select_first([tiny], minimum=1.0)
