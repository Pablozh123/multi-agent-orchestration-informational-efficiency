from collections import defaultdict

import pytest

from operations.analysis.updown_ten import (
    rescue,
    nearby,
    compare,
    inspect_case,
    split,
)


def quote(cost=6, epoch=0, request=None, receipt=1000):
    return cost, 0.57, ("s", "file", epoch), request, receipt, [[0.57, 12]], [0.55, 10]


def sample():
    pm = dict(up="p", down="q", end=300, rate=0.05, slug="btc-updown-5m-0")
    lm = dict(up="a", down="b", delay_ms=250)
    case = dict(
        t=1000,
        side="up",
        pm_cost=4.1,
        pm_limit=0.4,
        dex_limit=0.57,
        status="pair",
        market=pm["slug"],
        pm_at_limit_usd=4.12,
        full_at_limits_usd=0.02,
        adverse_usd=0.1,
        no_hedge_usd=-4.1,
        quantity=10,
        ordered_strikes=True,
    )
    tape = defaultdict(dict)
    tape[1000] = {"p": quote(4.1), "q": quote(), "b": quote(5.8, request=920)}
    tape[1200] = {"p": quote(4.1)}
    for t in (1750, 1800, 1850):
        tape[t]["b"] = quote(5.8, request=1650, receipt=1740)
    tape[1900]["b"] = quote(5.8, request=1760, receipt=1880)
    tape[2200]["q"] = quote(6.3)
    return pm, lm, case, tape


def test_never_reuse_earlier_price_or_another_connection_for_emergency_buy():
    pm, lm, case, tape = sample()
    r = rescue(case, tape, pm, lm)
    assert r == dict(status="paired", arrival_ms=1200, net=-0.4)
    tape[2200]["q"] = quote(5.7, epoch=1)
    assert rescue(case, tape, pm, lm)["net"] == -4.1
    assert rescue(case, tape, pm, dict(lm, delay_ms=500))["status"] == "unknown"
    assert 2450 not in tape


def test_no_certain_fallback_when_quantity_or_first_fill_is_unknown():
    pm, lm, case, tape = sample()
    tape[2200]["q"] = quote(None)
    assert rescue(case, tape, pm, lm)["status"] == "insufficient"
    assert rescue(dict(case, status="partial"), tape, pm, lm) is None
    assert rescue(dict(case, status="unknown_pm"), tape, pm, lm) is None
    assert rescue(case, tape, dict(pm, end=2), lm)["net"] == -4.1


def test_public_print_requires_correct_time_direction_price_and_size():
    p = dict(created_ms=1800, outcome="Down", direction="Buy", price=0.56, shares=10)

    def group(record, status="exact"):
        return dict(prints=[record], status=status)

    events = [
        group(p),
        group(dict(p, created_ms=3801)),
        group(dict(p, direction="Sell")),
        group(dict(p, price=0.59)),
        group(dict(p, outcome="Up")),
        group(dict(p, shares=6), "quantity_mismatch"),
        group(dict(p, created_ms=1690)),
    ]
    answer = nearby(events, "Down", 0.57, 1750)
    assert answer["before"]["shares"] == 10
    assert answer["after"]["shares"] == 16
    assert answer["after"]["exact_single_ge10"] == 1
    assert answer["after"]["largest"] == 10
    assert not nearby([dict(prints=[p, p], status="exact")], "Down", 0.57, 1750)[
        "after"
    ]["exact_single_ge10"]


def test_post_signal_audit_cannot_rewrite_selection_or_turn_missing_into_success():
    pm, lm, case, tape = sample()
    case.update(shares=10)
    seen = inspect_case(case, tape, pm, lm)
    assert seen["initial_lm_depth"] == 12
    assert seen["rechecked_lm_depth"] == 12
    assert seen["release_ms"] == 750
    assert seen["recheck_request_ms"] == 760
    del tape[1800]["b"]
    assert inspect_case(case, tape, pm, lm)["rechecked_lm_depth"] is None
    assert case["t"] == 1000 and "release_ms" not in case


def test_aggregate_keeps_failed_entries_and_never_sums_unrelated_scenarios():
    _, _, case, _ = sample()
    pair = dict(
        case,
        rescue=dict(net=-0.4),
        rechecked_lm_depth=13,
        prints=nearby([], "Down", 0.57, 1750),
    )
    fail = dict(
        pair,
        status="unknown_pm",
        rescue=None,
        adverse_usd=-4.12,
        no_hedge_usd=-4.12,
        rechecked_lm_depth=None,
    )
    assert compare([pair, fail])["stress_usd"] == pytest.approx(-4.02)
    assert compare([pair, fail])["if_all_full_hedges_fail_with_rescue"] == -4.52
    assert compare([pair])["one_failure_at_limits_usd"] == -4.12
    assert compare([])["stress_usd"] is None
    assert compare([fail])["break_even_pct"] is None


def test_blocks_must_belong_to_correct_unique_utc_round():
    assert split([1797716778, 1797717008, 1797723908]) == (
        [1797716778, 1797717008],
        [1797723908],
    )
    with pytest.raises(ValueError):
        split([1797716778, 1797716781])
    with pytest.raises(ValueError):
        split([1797731108])


def test_public_trade_checks_depth_visible_before_release_and_censors_missing_data():
    from operations.analysis.updown_ten import prior_size

    trade = dict(
        outcome="Down", direction="Buy", shares=12, created_ms=1350, price=0.57
    )
    market = dict(up="p", down="d", delay_ms=250)
    grid = {t: {"d": quote(request=950, receipt=980)} for t in range(1050, 1350, 50)}
    grid[1350] = {"d": quote(epoch=2, request=1290, receipt=1350)}
    assert prior_size(grid, market, trade) == 12
    assert prior_size(grid, market, dict(trade, price=0.56)) == 0
    assert prior_size(grid, market, dict(trade, direction="Sell")) is None
    grid[1150]["d"] = quote(epoch=1)
    assert prior_size(grid, market, trade) is None
    grid.pop(1150)
    assert prior_size(grid, market, trade) is None
