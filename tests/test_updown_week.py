import json
from unittest.mock import Mock

import pytest

from operations.analysis.updown_history import SOURCE
from operations.analysis.updown_week import (
    END, START, anchors, fetch_market, get_client, schedule, fetch_pm, report, freeze, in_round,
)


def fixture():
    slug = f"btc-up-or-down-15-min-{START}"
    partner = f"btc-updown-15m-{START}"
    lm = dict(slug=slug, expirationTimestamp=(START + 900)*1000, tradeType="clob", status="RESOLVED",
              settings={}, venue=dict(feeModuleType="COLLATERAL"), tokens=dict(yes="1", no="2"),
              metadata=dict(chainlinkDataStream=dict(streamUrl=SOURCE), externalSlug=partner, fee=True),
              payoutNumerators=[1, 0], winningOutcomeIndex=0, description="was $100.0000.")
    pm = dict(slug=partner, outcomes='["Up","Down"]', conditionId="0x"+"f"*64, positionIds=["3", "4"],
              feeSchedule=dict(rate=.05, exponent=1), feesEnabled=True, orderMinSize=5,
              orderPriceMinTickSize=.001, closed=True, resolutionSource=SOURCE,
              endDate="2026-12-09T11:15:00Z", outcomePrices='["1","0"]',
              events=[dict(eventMetadata=dict(priceToBeat=100))])
    trade = dict(side=0, tokenId="2", price=.2, matchedSize="10000000",
                 createdAt="2026-12-09T11:14:10Z", profile=dict(username="PRIVATE"))
    return lm, pm, dict(events=[trade], page=1, totalRows=1, totalPages=1)


def test_week_is_adjacent_and_disjoint():
    assert len(schedule()) == len(set(schedule())) == 672
    assert min(schedule()) == START and max(schedule()) == END-900
    assert END == 1797418800
    assert all(t%900 == 0 for t in schedule())


def test_history_get_whitelist_and_fee_contract():
    session = Mock()
    lm, pm, events = fixture()
    session.get.side_effect = [Mock(status_code=200, content=json.dumps(data).encode())
                               for data in (lm, pm, events)]
    sources = []
    data = fetch_market(START, get_client(session, sources))
    assert "PRIVATE" not in json.dumps(data)
    assert len(sources) == 3 and data["lm"] == data["pm"] == "Up"
    assert data["trades"] == [[(START+850)*1000, "Down", "Buy", .2, 10.]]
    assert "limit=50" in session.get.call_args.args[0]
    assert all(x.kwargs["allow_redirects"] is False for x in session.get.call_args_list)
    with pytest.raises(ValueError):
        fetch_market(END, Mock())
    with pytest.raises(ValueError):
        fetch_market(START, Mock(side_effect=[dict(lm, venue={}), pm, events]))


def test_anchor_filter_only_taker_buys_inside_round():
    row = dict(start=START, trades=[[(START+t)*1000, "Up", side, .5, amount] for t, side, amount in
                                   [(-1, "Buy", 12), (0, "Sell", 15), (2, "Buy", 9),
                                    (10, "Buy", 10), (20, "Buy", 55), (21, "Buy", 13),
                                    (900, "Buy", 12)]])
    kept, overlaps = anchors(row)
    assert [x[3] for x in kept] == [10, 13] and overlaps == 1


def test_pm_uses_validated_prior_contract_and_window():
    row = fetch_market(START, Mock(side_effect=fixture()))
    print_row = dict(slug=row["partner"], timestamp=START+851, side="BUY", token_id="3",
                     condition_id=row["condition"], price=.52, size=20, outcome="Up", name="PRIVATE")
    get = Mock(return_value=dict(data=[print_row], pagination=dict(has_more=False, next_cursor=None)))
    out = fetch_pm(row, get)
    assert out["rows"] == [[START+851, "Up", .52, 20]]
    assert "PRIVATE" not in json.dumps(out)
    assert get.call_args.args[1]["limit"] == 50
    assert fetch_pm(dict(row, trades=[]), get) is None
    assert get.call_count == 1


def save(tmp_path, row, tape):
    for key, data in (("markets", row), ("prints", tape)):
        folder = tmp_path/key
        folder.mkdir(exist_ok=True)
        path = folder/f"{START}.json"
        path.write_text(json.dumps(dict(sources=[], complete=True, **data)))


def test_first_holdout_anchor_selection_and_missing_hedge(tmp_path):
    row = fetch_market(START, Mock(side_effect=fixture()))
    t = START+850
    pm = dict(partner=row["partner"], anchors=[t*1000],
              rows=[[t-2, "Up", .5, 10], [t+2, "Up", .95, 25]], pages=1, scanned=2)
    save(tmp_path, row, pm)
    r = report(tmp_path)
    assert r["complete_markets"] == 1 and r["missing_markets"] == 671
    assert r["covered"] == r["selected"] == r["later"]["negative"] == 1
    pm["rows"].pop()
    save(tmp_path, row, pm)
    r = report(tmp_path)
    assert r["selected"] == r["later"]["missing"] == 1
    assert r["later"]["including_unhedged"] == -2.08
    pm["rows"].append([t-1, "Up", .3, 9])
    save(tmp_path, row, pm)
    r = report(tmp_path)
    assert r["covered"] == r["selected"] == 0 and r["missing_prior"] == 1


def test_unavailable_pm_tape_is_not_no_hedge(tmp_path):
    row = fetch_market(START, Mock(side_effect=fixture()))
    folder = tmp_path/"markets"
    folder.mkdir()
    path = folder/f"{START}.json"
    path.write_text(json.dumps(dict(row, complete=True, sources=[])))
    r = report(tmp_path)
    assert r["missing_pm_anchors"] == 1 and r["later"]["missing"] == 0
    pm = dict(partner=row["partner"], anchors=[0], rows=[], pages=1, scanned=0)
    save(tmp_path, row, pm)
    with pytest.raises(ValueError):
        report(tmp_path)


def test_disagreeing_settlement_does_not_change_selection(tmp_path):
    row = fetch_market(START, Mock(side_effect=fixture()))
    row["pm"] = "Down"
    t = START+850
    pm = dict(partner=row["partner"], anchors=[t*1000],
              rows=[[t-2, "Up", .5, 10], [t+2, "Up", .1, 25]], pages=1, scanned=2)
    save(tmp_path, row, pm)
    r = report(tmp_path)
    assert r["selected"] == 1 and r["unscored"] == 1
    assert r["later"]["anchors"] == 0


def test_five_minute_capture_separate_freeze_and_window_clip(tmp_path):
    assert len(schedule(5)) == 2016 and schedule(5)[-1] == END-300
    freeze(tmp_path, 15)
    first = (tmp_path/"rule.json").read_bytes()
    freeze(tmp_path/"5m", 5)
    assert json.loads((tmp_path/"5m"/"rule.json").read_bytes())["rules"]["minutes"] == 5
    assert first == (tmp_path/"rule.json").read_bytes()
    lm, pm, events = fixture()
    lm["slug"] = lm["slug"].replace("-15-", "-5-")
    lm["expirationTimestamp"] = (START+300)*1000
    pm["slug"] = pm["slug"].replace("-15m-", "-5m-")
    lm["metadata"]["externalSlug"] = pm["slug"]
    pm["endDate"] = "2026-12-09T11:05:00Z"
    row = fetch_market(START, Mock(side_effect=[lm, pm, events]), 5)
    assert in_round(row) == []
    assert fetch_pm(row, Mock()) is None
    row["trades"] += [[(START+280)*1000, "Up", "Buy", .5, 10],
                      [(START+299)*1000, "Down", "Sell", .3, 100]]
    tape = dict(partner=row["partner"], anchors=[(START+280)*1000], pages=1, scanned=1,
                rows=[[START+279, "Down", .2, 10], [START+281, "Down", .3, 10]])
    save(tmp_path, row, tape)
    s = report(tmp_path, 5)
    assert s["anchors"] == 1 and s["selected"] == 1 and s["missing_markets"] == 2015
    assert s["activity"]["markets_ge"] == {"10": 1, "50": 1, "100": 1}
    assert s["activity"]["trades_ge"] == {"10": 2, "50": 1, "100": 1}
    assert s["strikes"]["equal_decimal"] == s["strikes"]["within_tolerance"] == 1
    assert s["by_remaining_s"]["30"]["trades_ge"] == {"10": 2, "50": 1, "100": 1}
    assert s["by_remaining_s"]["60"]["trades_ge"]["10"] == 0
    assert sum(z["trades"] for z in s["by_remaining_s"].values()) == 2


def test_tolerance_is_not_exact_decimal_and_bins_are_disjoint(tmp_path):
    row = fetch_market(START, Mock(side_effect=fixture()))
    row["pm_strike"] = 100.00000000001
    row["trades"] = [[1000*(START+900-t), "Down", "Sell", .3, 10]
                     for t in (30, 60, 120, 300, 900)]
    save(tmp_path, row, {})
    s = report(tmp_path)
    assert s["strikes"]["equal_decimal"] == 0 and s["strikes"]["within_tolerance"] == 1
    assert [s["by_remaining_s"][str(t)]["trades_ge"]["10"]
            for t in (30, 60, 120, 300, 900)] == [1]*5
