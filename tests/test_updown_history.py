import json
from unittest.mock import Mock

import pytest

from operations.analysis.updown_history import END, SOURCE, capture, collect, events, report, rounds, summarize


START = 1797538800
SLUG = "btc-up-or-down-5-min-1797538800"
PM = "btc-updown-5m-1797538800"


def fixture():
    lm = dict(slug=SLUG, status="RESOLVED", tradeType="clob", winningOutcomeIndex=0,
              payoutNumerators=["1", "0"], expirationTimestamp=1000*(START+300),
              metadata=dict(externalSlug=PM, chainlinkDataStream=dict(streamUrl=SOURCE)),
              tokens=dict(yes="1", no="2"), description="was $333.125000000000.")
    pm = dict(slug=PM, closed=True, outcomes='["Up","Down"]', outcomePrices='["1","0"]',
              endDate="2026-12-17T20:25:00Z", resolutionSource=SOURCE,
              events=[dict(eventMetadata=dict(priceToBeat=333.125, finalPrice=334))])
    trade = dict(side=1, tokenId="2", price=.55, matchedSize="50100000",
                 createdAt="2026-12-17T20:24:10Z", profile={"username": "PRIVATE"})
    return lm, pm, trade


def test_expired_pair_and_private_fields():
    lm, pm, trade = fixture()
    page = dict(events=[trade], totalRows=1, totalPages=1, page=1)
    get = Mock(side_effect=[lm, pm, page])
    result = collect(START, 5, get)
    assert result["lm"] == result["pm"] == "Up"
    assert result["trades"] == [[(START + 250)*1000, "Down", "Sell", .55, 50.1]]
    assert "PRIVATE" not in json.dumps(result)
    assert "limit=50" in get.call_args.args[0]
    with pytest.raises(ValueError):
        collect(END, 5, get)
    assert get.call_count == 3


def test_reduced_empty_page_and_malformed_trade():
    lm, _, trade = fixture()
    assert events("url", lm, Mock(return_value={"events": [], "totalPages": 0})) == []
    for key, value in [("side", 5), ("tokenId", "3"), ("matchedSize", "-1"),
                       ("price", 1.1), ("createdAt", "2026-12-17")]:
        page = dict(events=[{**trade, key: value}], totalRows=1, totalPages=1, page=1)
        with pytest.raises(ValueError):
            events("url", lm, Mock(return_value=page))


def test_incomplete_pages_are_not_zero_activity():
    lm, _, trade = fixture()
    for page in [dict(events=[trade], totalRows=2, totalPages=1, page=1),
                 dict(events=[trade]*51, totalRows=51, totalPages=1, page=1)]:
        with pytest.raises(ValueError):
            events("url", lm, Mock(return_value=page))


def test_capture_public_get_and_status(tmp_path):
    lm, pm, _ = fixture()
    session = Mock()
    session.get.side_effect = [Mock(status_code=200, content=json.dumps(x).encode())
                               for x in [lm, pm, dict(events=[], totalPages=0)]]
    capture(tmp_path, [(START, 5)], session)
    result = json.loads((tmp_path / (SLUG + ".json")).read_text())
    assert result["trades"] == [] and len(result["sources"]) == 3
    assert all(c.kwargs["allow_redirects"] is False for c in session.get.call_args_list)
    capture(tmp_path, [(START, 5)], session)
    assert session.get.call_count == 3


def test_last_48_hours_disjoint_by_contract_and_interval():
    schedule = rounds()
    assert len(set(schedule)) == len(schedule) == 768
    for minutes in (5, 15):
        starts = [t for t, m in schedule if m == minutes]
        assert starts == list(range(END - 60*minutes, END - 48*3600 - 1, -60*minutes))


def test_prints_market_weighting_time_boundaries_and_settlement():
    lm, pm, trade = fixture()
    page = dict(events=[trade], totalPages=1, page=1, totalRows=1)
    row = collect(START, 5, Mock(side_effect=[lm, pm, page]))
    a = row["trades"][0]
    row["trades"] = [a, a[:4]+[50], [START*1000]+a[1:4]+[10],
                     [(START+300)*1000]+a[1:4]+[500], [START*1000-1]+a[1:4]+[100]]
    other = dict(row, slug="other", start=START-300, trades=[], pm="Down", pm_strike=333.12500000001)
    out = summarize([row, other, {"error": "HTTPError"}])
    assert out["complete"] == 2 and out["failed"] == 1
    assert out["reported"]["trades"] == 5 and out["window"]["trades"] == 3
    assert out["window"]["markets"] == 1
    assert out["window"]["markets_ge"] == {"10": 1, "50": 1, "100": 0}
    assert out["window"]["trades_ge"]["50"] == 2
    assert out["window"]["pct_active"] == 50
    assert out["window"]["pct_all_ge"]["50"] == 50
    assert out["window"]["pct_active_ge"]["50"] == 100
    assert out["window"]["pct_active_ge"]["100"] == 0
    assert out["window"]["shares"]["p50"] == 50
    assert out["window"]["trades_per_market"]["p50"] == 1.5
    assert out["by_remaining_s"]["60"]["markets"] == 1
    assert out["by_remaining_s"]["300"]["trades"] == 1
    assert out["by_side"]["Down_Sell"]["trades"] == 3
    assert out["payouts"]["same"] == 1 and out["payouts"]["different"] == ["other"]
    assert out["strikes"]["comparable"] == out["strikes"]["within_tolerance"] == 2
    assert out["strikes"]["equal_decimal"] == 1


def test_missing_prices_and_empty_markets_are_not_matches():
    r = summarize([dict(slug="x", start=START, minutes=5, trades=[], pm=None, lm=None,
                        pm_strike=None, lm_strike=None)])
    assert r["window"]["shares"] == {} and r["window"]["markets"] == 0
    assert r["window"]["pct_active_ge"]["10"] is None
    assert r["window"]["trades_per_market"]["p50"] == 0
    assert r["payouts"]["comparable"] == r["strikes"]["comparable"] == 0


def test_failed_pm_read_does_not_remove_limitless_history():
    lm, _, _ = fixture()
    result = collect(START, 5, Mock(side_effect=[lm, ValueError(), dict(totalPages=0, events=[])]))
    assert result["pm_error"] == "ValueError" and result["trades"] == []


def test_multiple_pages_are_assembled_in_event_time():
    lm, _, trade = fixture()
    page = dict(totalRows=51, totalPages=2)
    get = Mock(side_effect=[dict(page, page=1, events=[trade]*50),
                            dict(page, page=2, events=[dict(trade, createdAt="2026-12-17T20:24:00Z")])])
    tape = events("url", lm, get)
    assert len(tape) == 51 and tape[0][0] < tape[1][0]


def test_report_rejects_missing_misaligned_or_corrupt_capture(tmp_path, monkeypatch):
    monkeypatch.setattr("operations.analysis.updown_history.rounds", lambda: [(START, 5)])
    with pytest.raises(ValueError, match="Missing"):
        report(tmp_path)
    lm, pm, trade = fixture()
    page = dict(events=[trade], totalPages=1, page=1, totalRows=1)
    item = collect(START, 5, Mock(side_effect=[lm, pm, page]))
    f = tmp_path / (SLUG + ".json")
    f.write_text(json.dumps(dict(item, sources=[], minutes=15)))
    with pytest.raises(ValueError, match="Inconsistent"):
        report(tmp_path)
    f.write_text(json.dumps(dict(item, sources=[])))
    assert report(tmp_path)["5m"]["window"]["trades"] == 1
    item["trades"][0][2] = "unknown"
    f.write_text(json.dumps(dict(item, sources=[])))
    with pytest.raises(ValueError, match="trade"):
        report(tmp_path)
