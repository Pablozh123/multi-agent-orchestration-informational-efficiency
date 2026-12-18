import json
from unittest.mock import Mock

import pytest

from operations.analysis.updown_history import SOURCE
from operations.analysis.updown_trade_pairs import (
    load_pair, prints, terms, compare, match, focus, first_full, totals, report, prior_signal,
)

CID = "0x" + "d"*64
SLUG = "btc-updown-5m-1797538800"
LM = "btc-up-or-down-5-min-1797538800"
T = 1797538850


def trade(ts=T, **extra):
    row = dict(slug=SLUG, condition_id=CID, timestamp=ts, outcome="Down", side="BUY",
               token_id="2", price=.39, size=12, proxy_wallet="PRIVATE")
    return {**row, **extra}


def page(entries, cursor=None):
    return dict(data=entries, pagination=dict(has_more=bool(cursor), next_cursor=cursor))


def test_paginated_buys_unrelated_identities_and_guarded_stop():
    get = Mock(side_effect=[page([trade(T+7), trade(T+5)], "seek"),
                            page([trade(T-1), trade(T-6)], "later")])
    data = prints(SLUG, CID, ["1", "2"], [(1000*T, "Up", .4, 50)], get)
    assert data["rows"] == [[T+5, "Down", .39, 12], [T-1, "Down", .39, 12]]
    assert data["complete"] and data["pages"] == 2 and get.call_count == 2
    assert get.call_args_list[0].args[1]["limit"] == 50
    assert get.call_args_list[1].args[1]["cursor"] == "seek"
    assert all(c.args[1]["condition"] == CID and c.args[1]["side"] == "BUY" and
               c.args[1]["taker_only"] == "true" for c in get.call_args_list)
    assert "PRIVATE" not in json.dumps(data)


@pytest.mark.parametrize("changes", [dict(slug="x"), dict(token_id="1"),
                                    dict(condition_id="0xabc"), dict(outcome="other"),
                                    dict(side="SELL"), dict(size=0), dict(price=1)])
def test_invalid_buy_rejected(changes):
    with pytest.raises(ValueError):
        prints(SLUG, CID, ["1", "2"], [(T*1000, "Up", .6, 10)],
               Mock(return_value=page([trade(**changes)])))


def test_repeated_cursor_overlong_page_or_reversed_clock_fail():
    for batch in [page([trade()]*51), page([trade(), trade(T+1)]), page([trade()], "loop")]:
        with pytest.raises(ValueError):
            prints(SLUG, CID, ["1", "2"], [(1000*T, "Up", .3, 10)], Mock(return_value=batch))


def test_only_collateral_fee_and_same_outcomes():
    lm = dict(slug=LM, metadata=dict(fee=True, externalSlug=SLUG), settings={},
              venue=dict(feeModuleType="COLLATERAL"))
    pm = dict(slug=SLUG, conditionId=CID, resolutionSource=SOURCE, outcomes='["Up","Down"]',
              positionIds=["1", "2"], feesEnabled=True, feeSchedule=dict(rate=.05, exponent=1),
              orderMinSize=5, orderPriceMinTickSize=.01)
    old = dict(slug=LM, partner=SLUG, pm="Up", lm="Up", lm_strike="99.0", pm_strike=99)
    lm_ticks = [(1000*T, "Up", .6, 10)]
    assert load_pair(old, lm_ticks, Mock(side_effect=[lm, pm, page([trade()])]))["complete"]
    for bad in (dict(old, lm="Down"), dict(old, pm_strike=100)):
        with pytest.raises(ValueError):
            load_pair(bad, lm_ticks, Mock(side_effect=[lm, pm]))
    with pytest.raises(ValueError):
        load_pair(old, lm_ticks, Mock(side_effect=[dict(lm, venue={}), pm]))


def test_pm_terms_checked_again_and_focused_tape_extends_pre_and_post():
    pm = dict(slug=SLUG, conditionId=CID, resolutionSource=SOURCE, outcomes='["Up","Down"]',
              positionIds=["1", "2"], feesEnabled=True, feeSchedule=dict(rate=.05, exponent=1),
              orderMinSize=5, orderPriceMinTickSize=.001)
    assert terms(SLUG, pm)["min_shares"] == 5
    with pytest.raises(ValueError):
        terms(SLUG, dict(pm, orderPriceMinTickSize=-.01))
    get = Mock(return_value=page([trade(T+11), trade(T-16)]))
    result = prints(SLUG, CID, ["1", "2"], [(1000*T, "Up", .4, 50)], get, span_ms=900000)
    assert len(result["rows"]) == 2


def test_dust_notional_separate_stress_and_time_anchor():
    rule = dict(pm_rate=.05, lm_rate=.05, min_shares=5, tick=.001)
    lm = [T*1000-144, "Up", .969, 50]
    pm = [T, "Down", .01, 760]
    result = compare(lm, pm, rule)
    assert result["delta_ms"] == 144
    assert result["same_net"] is None and result["raw_net"] == pytest.approx(.95015)
    assert result["pm_q"] == 100 and result["net"] == pytest.approx(.4254)
    assert result["net_at_limit"] == result["net"] and result["limit"] == .01
    assert compare(lm, [T, "Down", .01, 99], rule)["net"] is None
    assert compare(lm, [T, "Up", .01, 100], rule) is None
    assert compare(lm, [T, "Down", .01, 7], rule) is None
    t = compare(lm, [T, "Down", .0195, 100], rule)
    assert t["pm_q"] == 51.29 and t["limit"] == .02 and t["net_at_limit"] < t["net"]


def test_windows_keep_equal_timestamps_together_and_exclude_reuse():
    lm = [T*1000, "Up", .4, 50]
    rule = dict(pm_rate=.05, lm_rate=.05, min_shares=5, tick=.001, complete=True,
                rows=[[T-1, "Down", .4, 6], [T-1, "Down", .5, 54],
                      [T+2, "Down", .2, 10], [T+6, "Down", .05, 99]])
    result = match([lm], rule)[0]
    assert result["1s"]["eligible"] == 1 and result["5s"]["eligible"] == 2
    assert result["1s"]["pool"]["quantity"] == 50
    assert result["1s"]["pool"]["vwap"] == pytest.approx(.49)
    assert result["1s"]["best_equal"]["pm_price"] == .5
    assert result["1s"]["best_after"] is None
    assert result["5s"]["best_after"]["pm_price"] == .2
    with pytest.raises(ValueError, match="overlap"):
        match([lm, lm], rule)


def test_focus_clock_stress_never_bridges_missing_seconds():
    lm = [T*1000-144, "Up", .969, 50]
    data = dict(pm_rate=.05, lm_rate=.05, min_shares=5, tick=.001,
                rows=[[T-1, "Down", .11, 40], [T, "Down", .01, 60],
                      [T, "Down", .01, 80], [T+2, "Down", .01, 402],
                      [T+42, "Down", .01, 120]])
    info = focus(lm, data, T-800, T+100)
    assert info["delay_to_next_ms"]["0"] == info["delay_to_next_ms"]["2000"] == 2144
    assert info["delay_to_next_ms"]["5000"] == 42144
    assert info["last_prior"]["delta_ms"] == -856
    assert info["cent_groups"][0]["max_print"] == 80
    assert info["cent_groups"][0]["shares"] == 140
    assert info["first_cent_stress"]["delta_ms"] == 2144
    assert info["first_cent_stress"]["net"] == .4254


def test_first_later_full_second_no_cross_second_or_price_selection():
    market = dict(pm_rate=.05, lm_rate=.05, min_shares=5, tick=.001,
                  rows=[[T+5, "Down", .1, 80], [T+3, "Down", .45, 20],
                        [T+3, "Down", .5001, 30], [T+2, "Down", .2, 15],
                        [T+1, "Down", .2, 15], [T, "Down", .1, 100]])
    lm = [T*1000, "Up", .6, 50]
    r = first_full(lm, market, "Down", T+100)
    assert r["delta_ms"] == 3000 and r["first_ms"] == 1000
    assert r["pm_q"] == 50 and r["limit"] == .501
    assert r["net"] == pytest.approx(50-30-.6-25.05-.625)
    assert r["unhedged"] == -30.6
    early_end = first_full(lm, market, "Up", T+3)
    assert early_end["net"] is None and early_end["unhedged"] == 19.4
    sums = totals([r, early_end])
    assert sums["negative"] == sums["missing"] == 1 and sums["positive"] == 0
    assert sums["only_first"]["missing"] == 2
    assert sums["only_first"]["including_unhedged"] == pytest.approx(-11.2)
    assert sums["lm_only"] == pytest.approx(-11.2)


def test_top_up_notional_observed_quantity_and_settlement():
    lm = [T*1000-144, "Up", .969, 50]
    data = dict(pm_rate=.05, lm_rate=.05, min_shares=5, tick=.001,
                rows=[[T+1, "Down", .01, 90], [T+2, "Down", .01, 110]])
    r = first_full(lm, data, "Down", T+100)
    assert r["pm_q"] == 100 and r["delta_ms"] == 2144
    assert r["floor"] == .4254 and r["net"] == 50.4254
    assert totals([r])["only_first"]["missing"] == 1


def test_missing_opposite_or_late_print_counts_only_lm():
    lm = [T*1000, "Up", .5, 10]
    data = dict(pm_rate=.05, lm_rate=.05, min_shares=5, tick=.001,
                rows=[[T+1, "Up", .1, 100], [T+6, "Down", .1, 100]])
    r = first_full(lm, data, "Down", T+100)
    assert r["net"] is None and r["first_ms"] is None
    assert totals([r])["including_unhedged"] == -5.125


def test_prescreen_latest_prior_only_has_no_outcome_or_future_input():
    lm = [T*1000, "Up", .6, 50]
    m = dict(pm_rate=.05, lm_rate=.05, min_shares=5, tick=.001,
             rows=[[T-2, "Down", .3, 50], [T-3, "Down", .2, 100]])
    baseline = prior_signal(lm, m, T-50)
    assert baseline["delta_ms"] == -2000 and baseline["floor"] > 0
    m["rows"] += [[T+1, "Down", .99, 100], [T, "Down", .9, 10]]
    assert prior_signal(lm, m, T-50) == baseline
    m["rows"].append([T-1, "Down", .1, 1])
    assert prior_signal(lm, m, T-50)["floor"] is None


def test_report_distinguishes_unhedged_and_excludes_pre_start(tmp_path):
    row = dict(start=T-50, minutes=5, pm="Down", lm="Down", partner=SLUG, trades=[])
    m = dict(slug=SLUG, complete=True, pm_rate=.05, lm_rate=.05, min_shares=5,
             tick=.001, pages=1, scanned=2, rows=[[T-2, "Down", .3, 50], [T+2, "Down", .65, 50]])
    f = tmp_path / (SLUG+".json")
    f.write_text(json.dumps(m))
    cases = [(row, [[T*1000, "Up", .6, 50], [(T-60)*1000, "Up", .1, 20]])]
    r = report(cases, tmp_path)
    assert r["within"]["anchors"] == 1 and r["all"]["anchors"] == 2
    assert r["prescreen"]["later"]["negative"] == 1
    f.write_text(json.dumps(dict(m, complete=False)))
    with pytest.raises(ValueError, match="Incomplete"):
        report(cases, tmp_path)
