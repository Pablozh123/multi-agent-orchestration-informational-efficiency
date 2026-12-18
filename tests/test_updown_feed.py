import json
from unittest.mock import Mock

import pytest

from operations.collectors.updown_feed import market, frame, cex, confirm


def metadata():
    return dict(slug="btc-updown-5m-1800", eventStartTime="1970-01-01T00:30:00Z",
                endDate="1970-01-01T00:35:00Z", outcomes='["Down","Up"]',
                acceptingOrders=True, orderMinSize=5, positionIds=["1", "2"],
                feeSchedule={"rate": .05, "exponent": 1}, feesEnabled=True, version="v2",
                resolutionSource="https://data.chain.link/streams/btc-usd-twap-60s-streams",
                description='resolve to "Up" if the 60-second time-weighted average price (TWAP) greater than or equal to',
                events=[{"eventMetadata": {"priceToBeat": 100}}])


def test_public_metadata():
    get = Mock()
    get.return_value.json.return_value = metadata()
    m = market("btc", 300, 1800, get)
    assert m["up"] == "2" and m["strike"] == 100 and m["end"] == 2100
    for k, v in [("slug", "other"), ("description", "spot"), ("orderMinSize", 0),
                 ("resolutionSource", "wrong"), ("feeSchedule", {}), ("acceptingOrders", False)]:
        get.return_value.json.return_value = {**metadata(), k: v}
        with pytest.raises(ValueError):
            market("btc", 300, 1800, get)


def test_frame():
    token = "2"
    books = {}
    msg = dict(event_type="book", timestamp="101", asset_id=token,
               asks=[dict(price=".55", size="5")], bids=[])
    assert frame(books, [msg], {token}) == [[token, 101, [(.55, 5)], []]]
    change = dict(asset_id=token, price=".55", size="0", side="SELL")
    event = dict(event_type="price_change", price_changes=[change], timestamp="103")
    assert frame(books, event, {token}) == [[token, 103, [], []]]
    change["size"] = "nan"
    with pytest.raises(ValueError):
        frame(books, event, {token})


def test_cex():
    msg = dict(e="aggTrade", s="BTCUSDT", p="100", T=1000)
    assert cex(json.dumps(msg), "btc") == [1000, 100.0]
    with pytest.raises(ValueError):
        cex(json.dumps(msg), "eth")


def test_confirm_only_matching_missing_strike():
    msg = {**metadata(), "events": [{}]}
    get = Mock()
    get.return_value.json.return_value = msg
    m = market("btc", 300, 1800, get)
    assert m["strike"] is None
    get.return_value.json.return_value = {**metadata(), "positionIds": ["3", "2"]}
    with pytest.raises(ValueError):
        confirm("btc", m, get)
    get.return_value.json.return_value = metadata()
    confirm("btc", m, get)
    assert m["strike"] == 100 and m["strike_at"] >= m["received_ms"]
