import pytest

from operations.analysis.updown_ten_live import (
    attach,
    statistics,
    recording_blocks,
    trade_bands,
)


def settlement():
    return dict(
        slug="btc-up-or-down-5-min-1797716700",
        exact_tokens_and_source=True,
        lm_strike="102.01",
        pm_strike=102.01,
        pm_closed=True,
        market_status="RESOLVED",
        pm="Down",
        lm="Down",
        total=0,
        trades=[],
    )


def record():
    return dict(
        market="btc-updown-5m-1797716700",
        t=1797716780000,
        start=1797716700,
        remaining_s=220,
        side="up",
        hedge_side="Down",
        ordered_strikes=True,
        pm_cost=4.0,
        dex_cost=5.8,
        pm_at_limit_usd=4.1,
        full_at_limits_usd=0.05,
        quantity=10,
        release_ms=750,
        dex_limit=0.58,
        no_hedge_usd=-4.0,
        adverse_usd=0.2,
        rechecked_lm_depth=12,
        rescue=dict(status="paired", net=-0.3),
        status="pair",
        network_ms={str(k): ["pair", 0.2] for k in (0, 50, 200, 350, 850)},
    )


def test_economic_settlement_kept_separate_from_pretrade_signal():
    c = record()
    a = attach(c, settlement(), [])
    assert a["settled_if_filled_usd"] == 0.2 and a["first_leg_alone_usd"] == -4
    assert a["matched_outcome"] and a["prints"]["after"]["shares"] == 0
    b = attach(c, dict(settlement(), lm="Up"), [])
    assert not b["matched_outcome"] and b["settled_if_filled_usd"] == -9.8
    assert c["adverse_usd"] == 0.2 and "matched_outcome" not in c


def test_different_starts_use_the_winners_of_the_selected_contracts_only():
    pm = dict(settlement(), pm="Up", slug="btc-up-or-down-5-min-1797717300")
    lm = dict(settlement(), slug="btc-up-or-down-15-min-1797716700")
    c = dict(
        record(),
        market="btc-updown-5m-1797717300",
        lm_market="btc-updown-15m-1797716700",
    )
    a = attach(c, lm, [], pm)
    assert a["settled_if_filled_usd"] == 10.2
    assert a["first_leg_alone_usd"] == 6
    with pytest.raises(ValueError):
        attach(c, lm, [], lm)
    with pytest.raises(ValueError):
        attach(c, lm, [], dict(pm, pm_closed=False))


def test_market_mismatch_and_incomplete_tape_never_justify_a_zero_print_claim():
    for invalid in (
        dict(slug="wrong"),
        dict(total=1),
        dict(exact_tokens_and_source=False),
        dict(pm_closed=False),
        dict(lm="Split"),
    ):
        with pytest.raises(ValueError):
            attach(record(), dict(settlement(), **invalid), [])


def test_no_fills_inferred_from_public_events_or_missing_orders():
    c = dict(record(), status="unknown_hedge")
    a = attach(c, settlement(), [])
    assert a["settled_if_filled_usd"] is None
    assert a["first_leg_alone_usd"] == -4
    c = dict(record(), status="partial", quantity=4, dex_cost=2.31)
    assert attach(c, settlement(), [])["settled_if_filled_usd"] == -2.31


def test_period_stats_exclude_wrong_direction_from_strict_test_only():
    a = attach(record(), settlement(), [])
    b = dict(a, ordered_strikes=False, market="btc-updown-15m-1797716700")
    result = statistics([a, b])
    assert result["all"]["signals"] == 2
    assert result["ordered"]["signals"] == 1
    assert result["by_duration"]["5m"]["stress_usd"] == 0.2
    assert result["network_ms"][50]["stress_usd"] == 0.4
    assert result["ordered_network_ms"][50]["stress_usd"] == 0.2
    assert result["ordered_time"]["middle"]["signals"] == 1
    assert result["ordered_time"]["first_60s"]["signals"] == 0
    assert result["ordered_time"]["last_60s"]["signals"] == 0
    assert result["ordered"]["post_settlement"]["first_leg_only_usd"] == -4
    assert result["ordered"]["post_settlement"]["pair_if_filled_usd"] == 0.2
    assert result["ordered"]["post_settlement"]["full_book_pairs"] == 1
    assert statistics([])["all"]["stress_usd"] is None


def test_public_volume_is_not_reused_as_one_large_buy():
    rows = [
        dict(
            status="quantity_mismatch",
            prints=[dict(direction="Buy", shares=7), dict(direction="Buy", shares=7)],
        ),
        dict(status="exact", prints=[dict(direction="Sell", shares=10)]),
        dict(status="exact", prints=[dict(direction="Buy", shares=10)]),
    ]
    r = trade_bands(rows)
    assert r["buys"] == 3 and r["buys_ge10"] == 1 and r["exact_single_buys_ge10"] == 1


def test_date_range_requires_complete_time_coverage_or_explicit_preview():
    assert recording_blocks([1797716778], preview=True) == [1797716778]
    with pytest.raises(ValueError):
        recording_blocks([1797716778], preview=False)
    with pytest.raises(ValueError):
        recording_blocks([1797716778, 1797716888], preview=True)


def test_trade_size_and_prior_display_are_joint_conditions():
    events = [
        dict(direction="Buy", shares=q, depth_before_delay=depth)
        for q, depth in [(7, 10), (15, 9), (12, 11), (25, None)]
    ]
    r = trade_bands([dict(status="quantity_mismatch", prints=[e]) for e in events])
    assert r["known_before_delay"] == 3
    assert r["displayed_ge10_before_delay"] == 2
    assert r["observed_ge10_and_displayed"] == 1
    assert not r["exact_single_buys_ge10"]


def test_new_hour_cannot_include_a_market_from_original_window():
    t = 1797732000
    stamps = list(range(t + 8, t + 3600, 300))
    assert recording_blocks(stamps, False, t, 12) == stamps
    with pytest.raises(ValueError):
        recording_blocks([stamps[0] - 300] + stamps[1:], False, t, 12)
    with pytest.raises(ValueError):
        recording_blocks(stamps[1:], False, t, 12)
