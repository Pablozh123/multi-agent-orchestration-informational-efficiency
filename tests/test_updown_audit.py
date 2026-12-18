import gzip
from hashlib import sha256
import json
from unittest.mock import Mock

import pytest

from operations.collectors import updown_audit as audit


START = 1797589800
SLUG = "btc-up-or-down-15-min-1797589800"
EXT = "btc-updown-15m-1797589800"
SOURCE = "https://data.chain.link/streams/btc-usd-twap-60s-streams"
MARKET = dict(slug=SLUG, external_slug=EXT, start=START, end=START + 900,
              up="1", down="2", source=SOURCE, strike_text="45000.0000")
EVENT = dict(id=1, tokenId="1", side=0, price=.4, matchedSize="1250000",
             createdAt="2026-12-18T10:30:01.500Z", profile="must-not-persist")
LM = dict(slug=SLUG, metadata=dict(externalSlug=EXT, chainlinkDataStream=dict(streamUrl=SOURCE)),
          tokens=dict(yes="1", no="2"), expirationTimestamp=(START + 900) * 1000,
          status="RESOLVED", payoutNumerators=[1, 0], winningOutcomeIndex=0)
PM = dict(slug=EXT, eventStartTime="2026-12-18T10:30:00Z", endDate="2026-12-18T10:45:00Z",
          closed=True, acceptingOrders=False, resolutionSource=SOURCE, version="v2",
          outcomes='["Down", "Up"]', outcomePrices='["0","1"]', resolutionStatus="resolved",
          resolutionMechanism="oracle", events=[dict(eventMetadata=dict(priceToBeat=45000., finalPrice=45000.))])


def response(data, status=200):
    return Mock(status_code=status, content=json.dumps(data).encode(), headers={},
                json=Mock(return_value=data))


def page(events, total=None, pages=1):
    return response(dict(events=events, totalRows=len(events) if total is None else total, totalPages=pages))


def make_tape(root, start=START, m=MARKET):
    path = root / "rest" / str(start)
    path.mkdir(parents=True)
    tape = path / "btc.limitless.gz"
    with gzip.open(tape, "wt") as fp:
        for receipt in (start * 1000 + 1000, start * 1000 + 2000):
            rows = [[token, None, [], [], receipt - 50, receipt] for token in (m["up"], m["down"])]
            fp.write(json.dumps([receipt, 0, rows]) + "\n")
    metadata = dict(markets=[m], limitless=dict(transport="rest", rows=2, errors=[],
                                                sha256=sha256(tape.read_bytes()).hexdigest()))
    (path / "btc.json").write_text(json.dumps(metadata))
    (path / "eth.json").write_text("ignored")
    return tape


def test_merged_btc_windows_no_overwrite_or_identity_leak(tmp_path):
    make_tape(tmp_path)
    make_tape(tmp_path, START + 300)
    get = Mock(side_effect=[response(LM), response(PM), response({}, 400),
                            page([EVENT, dict(EVENT, id=2, side=1, tokenId="2",
                                              createdAt="2026-12-18T10:31:00Z")])])
    result = audit.run(tmp_path, get, lambda: (START + 960) * 1000)
    assert result["written"] == 1
    path = tmp_path / f"{SLUG}.audit.json"
    raw = path.read_bytes()
    out = json.loads(raw)
    assert out["snapshots"] == 4 and out["trades_during_capture"] == 1
    assert out["lm"] == out["pm"] == "Up" and out["total"] == 2
    assert out["trades"] == [[START * 1000 + 1500, "Up", "Buy", .4, 1.25],
                             [START * 1000 + 60000, "Down", "Sell", .4, 1.25]]
    assert len(out["sources"]) == 4 and out["book_at_check"]["status"] == 400
    assert all(call.kwargs["allow_redirects"] is False for call in get.call_args_list)
    assert b"must-not-persist" not in raw
    assert audit.run(tmp_path, get, lambda: (START + 1000) * 1000)["existing"] == 1
    assert get.call_count == 4 and path.read_bytes() == raw


def test_pending_then_retry_without_claiming_unresolved(tmp_path):
    make_tape(tmp_path)
    get = Mock(side_effect=[response(dict(LM, status="FUNDED")), response(PM)])
    assert audit.run(tmp_path, get, lambda: (START + 959) * 1000)["waiting"] == 1
    get.assert_not_called()
    assert audit.run(tmp_path, get, lambda: (START + 960) * 1000)["pending"] == 1
    assert not list(tmp_path.glob("*.audit.json"))
    get = Mock(side_effect=[response(LM), response(PM), response({}, 400),
                            response({"events": [], "totalPages": 0})])
    assert audit.run(tmp_path, get, lambda: (START + 1000) * 1000)["written"] == 1
    assert json.loads((tmp_path / f"{SLUG}.audit.json").read_bytes())["total"] == 0
    assert get.call_args.args[0].endswith("/events?page=1&limit=47")


def test_validate_market_before_io_and_tape_hash(tmp_path):
    get = Mock()
    for key, value in [("slug", "../bad"), ("external_slug", "other"), ("start", START + 1),
                       ("source", "unverified"), ("up", "2")]:
        with pytest.raises(ValueError):
            audit.validate_market(dict(MARKET, **{key: value}))
    tape = make_tape(tmp_path)
    tape.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="SHA-256"):
        audit.run(tmp_path, get, lambda: (START + 1000) * 1000)
    get.assert_not_called()


def test_divergence_is_retained_but_conflicting_fields_are_rejected():
    other = dict(LM, payoutNumerators=[0, 1], winningOutcomeIndex=1)
    assert audit.outcomes(MARKET, other, PM) == ("Down", "Up")
    assert audit.outcomes(MARKET, dict(other, payoutNumerators=None), PM) == ("Down", "Up")
    spot = dict(LM["metadata"], chainlinkDataStream={"streamType": "spot", "streamUrl": SOURCE})
    for lm, pm in [(dict(other, winningOutcomeIndex=0), PM), (LM, dict(PM, endDate=PM["eventStartTime"])),
                   (dict(LM, payoutNumerators=[50, 50], winningOutcomeIndex=None), PM),
                   (dict(LM, metadata=spot), PM),
                   (dict(LM, tokens={"yes": "2", "no": "1"}), PM), (LM, dict(PM, slug="other"))]:
        with pytest.raises(ValueError):
            audit.outcomes(MARKET, lm, pm)
    assert audit.outcomes(MARKET, LM, dict(PM, outcomePrices='["1","0"]')) is None


def test_partial_existing_protected_and_offline_no_requests(tmp_path):
    make_tape(tmp_path)
    assert audit.run(tmp_path, None, lambda: (START + 960) * 1000)["ready"] == 1
    get = Mock()
    path = tmp_path / f"{SLUG}.audit.json"
    path.write_bytes(b'{"pm":null}')
    assert audit.run(tmp_path, get, lambda: (START + 960) * 1000)["incomplete_existing"] == 1
    get.assert_not_called()
    assert path.read_bytes() == b'{"pm":null}'


def test_pagination_counts_different_fills_and_rejects_overlap():
    events = [dict(EVENT, id=i) for i in range(47)]
    def read(pages):
        get = Mock(side_effect=pages)
        return audit.activity(MARKET, get, [], lambda: (START + 1000) * 1000)

    assert len(read([page(events, 48, 2), page([dict(EVENT, id=47)], 48, 2)])) == 48
    for pages in [
        [page(events, 48, 2), page([EVENT], 48, 2)],
        [page(events, 48, 2), page([dict(EVENT, id=47)], 49, 2)],
        [page(events, 48, 2), page([], 48, 2)],
        [page(events, 48, 2), response({"events": [], "totalPages": 0})],
        [response(dict(events=[EVENT], totalPages=1, totalRows=1, limit=47, page=2))],
        [response(dict(events=[EVENT], totalPages=1, totalRows=1, limit=100, page=1))],
        [page([EVENT], 2, 1)], [page([EVENT] * 51)], [page([], 50000, 1000)],
        [response({}, 429)],
    ]:
        with pytest.raises(ValueError):
            read(pages)


def test_mined_fills_across_pages_and_stale_cache(tmp_path):
    make_tape(tmp_path)
    public = {k: v for k, v in EVENT.items() if k != "id"}
    rows = [dict(public, txHash=str(i)) for i in range(47)]
    def check(last):
        get = Mock(side_effect=[response(LM), response(PM), response({}, 400),
                                page(rows, 48, 2), page([last], 48, 2)])
        return audit.run(tmp_path, get, lambda: (START + 960) * 1000)
    stale = page([EVENT])
    stale.headers = {"Age": "70", "CF-Cache-Status": "HIT"}
    get = Mock(side_effect=[response(LM), response(PM), response({}, 400), stale])
    assert audit.run(tmp_path, get, lambda: (START + 960) * 1000)["failed"] == 1
    assert check(rows[-1])["failed"] == 1
    assert check(dict(public, txHash="must-not-persist"))["written"] == 1
    out = (tmp_path / f"{SLUG}.audit.json").read_bytes()
    assert json.loads(out)["total"] == 48 and b"must-not-persist" not in out


@pytest.mark.parametrize(("key", "value"), [
    ("price", "NaN"), ("tokenId", "3"), ("side", True), ("matchedSize", 12.3),
    ("matchedSize", "-1"), ("createdAt", "2026-12-18T10:30:00"),
])
def test_invalid_trade(key, value):
    with pytest.raises(ValueError):
        audit.trade(dict(EVENT, **{key: value}), MARKET)
