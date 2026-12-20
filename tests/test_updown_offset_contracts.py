from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest
from operations.collectors import updown_offset_contracts as c


def mock_response(body: dict, status: int = 200):
    return SimpleNamespace(
        status_code=status,
        headers={},
        content=json.dumps(body).encode(),
        json=lambda: body,
    )


def test_bounded_schedule():
    assert len(c.STARTS) == len(set(c.STARTS)) == 768
    assert all(t % 900 in (300, 600) for t in c.STARTS)
    assert min(c.STARTS) == int(
        datetime(2026, 8, 18, 0, 5, tzinfo=timezone.utc).timestamp()
    )
    assert max(c.STARTS) == int(
        datetime(2026, 8, 21, 23, 55, tzinfo=timezone.utc).timestamp()
    )


def test_only_one_public_slug_no_redirects_and_hashed_evidence():
    t = c.STARTS[0]

    def get(url, **kw):
        assert url == f"https://gamma-api.polymarket.com/markets/slug/btc-updown-5m-{t}"
        assert kw["allow_redirects"] is False and kw["timeout"] <= 10
        return mock_response({"slug": "supported"})

    pm, proof = c.request(t, get)
    assert pm == {"slug": "supported"} and len(proof["sha256"]) == 64
    with pytest.raises(ValueError):
        c.request(t - 300, get)
    with pytest.raises(ValueError):
        c.request(t, lambda *a, **kw: mock_response({}, 404))


def example():
    t = c.STARTS[0]
    slug = f"btc-updown-5m-{t}"
    return dict(
        slug=slug,
        id="15",
        version="v1",
        conditionId="0x" + "a" * 64,
        closed=True,
        acceptingOrders=False,
        eventStartTime="2026-08-18T00:05:00Z",
        endDate="2026-08-18T00:10:00Z",
        umaResolutionStatus="resolved",
        resolutionMechanism="oracle",
        resolutionSource=c.SOURCE,
        description='This market will resolve to "Up" if the time-weighted average price (TWAP) of Bitcoin is greater than or equal to the price at the beginning of that range. Otherwise, it will resolve to "Down".',
        clobTokenIds='["102","101"]',
        outcomes='["Down","Up"]',
        outcomePrices='["0","1"]',
        orderMinSize=5,
        feesEnabled=True,
        feeSchedule=dict(rate=0.01, exponent=1, takerOnly=True),
        events=[dict(slug=slug, eventMetadata=dict(finalPrice=100, priceToBeat=100))],
    )


def test_label_order_equality_and_historical_fee():
    record = c.contract(c.STARTS[0], example())
    assert record["winner"] == "Up" and record["final"] == record["strike"] == 100
    assert record["up"] == "101" and record["down"] == "102"
    assert record["minimum"] == 5 and record["rate"] == 0.01
    assert (
        record["fee_schedule"]["takerOnly"] and record["check"] == "payout_and_prices"
    )


def test_clear_settlement_without_prices_is_labelled_separately():
    raw = example()
    raw["events"][0]["eventMetadata"].pop("finalPrice")
    assert c.contract(c.STARTS[0], raw)["check"] == "payout_only"


@pytest.mark.parametrize(
    "change",
    [
        dict(umaResolutionStatus="proposed"),
        dict(acceptingOrders=True),
        dict(closed=False),
        dict(outcomePrices='["1","0"]'),
        dict(outcomePrices='["0.5","0.5"]'),
        dict(endDate="2026-08-18T00:15:00Z"),
        dict(feesEnabled=False),
        dict(feeSchedule={"rate": 0, "exponent": 1, "takerOnly": True}),
        dict(clobTokenIds='["1","1"]'),
        dict(description="unknown"),
        dict(resolutionSource="different"),
        dict(disputed=True),
        dict(conditionId="wrong"),
        dict(events=[{"eventMetadata": {"finalPrice": float("nan")}}]),
    ],
)
def test_invalid_terms_must_not_be_written(change):
    with pytest.raises(ValueError):
        c.contract(c.STARTS[0], {**example(), **change})


def test_capture_uses_validated_proof_and_is_idempotent(tmp_path):
    start = c.STARTS[0]
    path = tmp_path / f"{start}.json"
    assert c.save(start, tmp_path, lambda *a, **kw: mock_response(example())) == "saved"
    record = json.loads(path.read_bytes())
    assert len(record["sha256"]) == 64 and record["origin"].endswith(record["slug"])
    assert c.save(start, tmp_path, None) == "present"
    assert len(list(tmp_path.iterdir())) == 1
