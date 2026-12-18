import pytest

from operations.analysis.updown_depth_report import (
    intervals,
    confirmed_risk,
    credit,
    verify_pair,
)


def test_timing_normalizes_for_exposure_not_equal_bins():
    info = dict(
        complete=20,
        by_remaining_s={
            "30": dict(trades_ge={"10": 5}),
            "60": dict(trades_ge={"10": 0}),
            "120": dict(trades_ge={"10": 10}),
            "300": dict(trades_ge={"10": 15}),
        },
    )
    bands = intervals(info, 300)
    assert [a["per_100_market_minutes"] for a in bands] == [50, 0, 50, 25]


def test_sum_unknown_as_maximum_orphan_and_preserve_unknown():
    signals = [
        dict(status="unknown", max_leg_at_limit=31, net=None),
        dict(status="pair", net=2),
        dict(status="unconfirmed", net=None),
    ]
    r = confirmed_risk(signals)
    assert r["observed_usd"] == 2 and r["stress_usd"] == -29
    assert confirmed_risk(signals[2:])["stress_usd"] is None


def test_payout_disagreement_invalidates_economic_pair():
    a = dict(
        exact_tokens_and_source=True, pm="Up", lm="Down", pm_strike=100, lm_strike="100"
    )
    with pytest.raises(ValueError):
        verify_pair(a)
    verify_pair(dict(a, lm="Up"))
    with pytest.raises(ValueError):
        verify_pair(dict(a, lm="Up", lm_strike="101"))


def test_sizing_estimate_does_not_report_fill_rate_or_double_count():
    r = credit(
        [
            dict(status="pair", adverse_usd=1, no_hedge_usd=-20),
            dict(status="unknown_pm", adverse_usd=-2, no_hedge_usd=-2),
        ]
    )
    assert r["adverse_usd"] == -1 and r["if_hedge_fails_usd"] == -22
    assert credit([])["adverse_usd"] is None


def test_unknown_books_are_a_visible_part_of_the_chart():
    from operations.analysis.updown_depth_report import shares

    assert shares(dict(starts=40, known=30, full=20)) == (50, 25, 25)
    with pytest.raises(ValueError):
        shares(dict(starts=25, known=30, full=20))


def test_print_diagnostics_keep_old_trades_and_post_signal_demand_separate():
    from operations.analysis.updown_depth_report import nearby

    result = nearby([(999, 1020, 102), (1000, 1040, 3), (3001, 3050, 4)], 1000)
    assert result["before"]["shares"] == 102
    assert result["before"]["nearest_ms"] == -1
    assert result["before"]["nearest_receipt_ms"] == 20
    assert result["after"]["shares"] == 3
    assert nearby([], 1000)["after"]["nearest_ms"] is None


def test_join_only_complete_nonoverlapping_windows():
    from operations.analysis.updown_depth_report import combine

    r = dict(trades=3, markets=2, markets_ge={"10": 2, "50": 1, "100": 0})
    h = {"start_s": 100, "5m": dict(complete=3, window=r)}
    w = dict(
        minutes=5, end_s=100, complete=True, scheduled=2, complete_markets=2, activity=r
    )
    assert combine(h, w)["pct_ge"]["50"] == 40
    with pytest.raises(ValueError):
        combine(h, dict(w, end_s=101))
    with pytest.raises(ValueError):
        combine(h, dict(w, complete=False))


def test_timing_pools_counts_and_market_minutes_across_windows():
    from operations.analysis.updown_depth_report import timed_activity

    r = dict(trades_ge={"10": 2, "50": 1, "100": 0})
    timing = {str(k): r for k in (30, 60, 120, 300)}
    h = {"5m": dict(complete=3, by_remaining_s=dict(timing, before=r, after=r))}
    w = dict(minutes=5, complete_markets=5, by_remaining_s=timing)
    a = timed_activity(h, w)
    assert a[0]["events_ge10"] == 4 and a[0]["per_100_market_minutes"] == 100
    assert a[0]["events_ge50"] == 2 and a[0]["events_ge100"] == 0


def test_hedge_break_even_only_for_all_full_pairs_and_symmetric_failure_assumption():
    from operations.analysis.updown_depth_report import execution_risk
    from operations.analysis.updown_confirmed import NETWORK

    a = dict(
        status="pair",
        full_at_limits_usd=1,
        pm_at_limit_usd=4,
        network_ms={str(t): ["pair", 1] for t in NETWORK},
    )
    r = execution_risk([a, a])
    assert r["limits"]["hedge_break_even_pct"] == 80
    assert r["limits"]["one_failure_worst_usd"] == -3
    assert r["network_ms"][50]["stress_usd"] == 2
    assert execution_risk([dict(a, status="miss")])["limits"] is None
    assert execution_risk([])["limits"] is None
