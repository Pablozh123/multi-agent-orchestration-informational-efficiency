import pytest

from operations.analysis.updown_confirmed import candidate, simulate, summarize


def books():
    pm = dict(
        venue="pm",
        slug="btc-updown-5m-0",
        start=0,
        end=300,
        minimum=5,
        strike=100,
        rate=0.05,
        up="p",
        down="x",
        source="a",
        received_ms=0,
    )
    dex = dict(
        pm,
        venue="limitless",
        slug="btc-up-or-down-5-min-0",
        up="y",
        down="d",
        delay_ms=250,
        minimum_notional=0.0001,
    )
    p = (5.225, 0.1, 1, None, 1195, [[0.1, 100]])
    d = (42.81875, 0.85, 2, 1050, 1190, [[0.85, 50]])
    tape = {
        50: {"p": p, "d": (42.81875, 0.85, 2, 0, 35, [[0.85, 50]])},
        1200: {"p": p, "d": d},
        1400: {"p": p},
        1950: {"d": d},
        2000: {"d": d},
        2050: {"d": d},
        2100: {"d": (None, None, 2, 1960, 2080, [[0.85, 40], [0.88, 20]])},
    }
    return pm, dex, tape


def test_two_independent_observations_and_adverse_resolution():
    pm, dex, tape = books()
    assert candidate(tape, 1200, pm, dex, "up", 50)
    check = simulate(tape, 1200, pm, dex, "up", 50)
    assert check["status"] == "partial"
    assert check["quantity"] == 40 and check["hedge_receipt_ms"] == 880
    assert check["adverse_usd"] == pytest.approx(40 - 5.225 - 34.255)
    assert check["no_hedge_usd"] == -5.225


def test_unconfirmed_and_unknown_legs():
    pm, dex, tape = books()
    del tape[50]["p"]
    assert not candidate(tape, 1200, pm, dex, "up", 50)
    del tape[2100]
    check = simulate(tape, 1200, pm, dex, "up", 50)
    assert check["status"] == "unknown_hedge" and check["adverse_usd"] == -5.225
    del tape[1400]
    assert simulate(tape, 1200, pm, dex, "up", 50)["status"] == "unknown_pm"


def test_fixed_decision_is_repriced_with_independent_network_delays():
    from operations.analysis.updown_confirmed import scan

    pm, dex, tape = books()
    dex["external_slug"] = pm["slug"]
    entry = scan(tape, {"p": pm, "d": dex}, 50, set())[0]
    assert entry["network_ms"][50] == ["partial", entry["adverse_usd"]]
    assert entry["network_ms"][0] == ["unknown_pm", -5.225]
    assert entry["network_ms"][850] == ["unknown_pm", -5.225]
    assert entry["full_at_limits_usd"] == pytest.approx(50 - 5.225 - 42.81875)
    assert entry["pm_at_limit_usd"] == 5.225


def test_changes_in_contract_and_liquidity_reset_confirmation():
    pm, dex, tape = books()
    assert not candidate(tape, 1200, dict(pm, strike_at=100), dex, "up", 50)
    assert not candidate(tape, 1200, dict(pm, strike=95), dex, "up", 50)
    tape[50]["d"] = (40, 0.80, 2, 0, 35, [[0.8, 50]])
    assert not candidate(tape, 1200, pm, dex, "up", 50)
    tape[50]["d"] = (43, 0.86, 0, 0, 35, [[0.86, 50]])
    assert not candidate(tape, 1200, pm, dex, "up", 50)


def test_unknown_exposure_remains_in_summary():
    pm, dex, tape = books()
    result = simulate(tape, 1200, pm, dex, "up", 50)
    del tape[2100]
    unknown = simulate(tape, 1200, pm, dex, "up", 50)
    stats = summarize([result, unknown])
    assert stats["count"] == 2
    assert stats["adverse_usd"] == pytest.approx(0.52 - 5.225)
    assert stats["no_hedge_usd"] == -10.45


def test_minimum_size_gets_no_exemption_for_notional():
    from operations.analysis.updown_pairs import ask
    from operations.analysis.updown_confirmed import LOTS

    pm, _, _ = books()
    assert LOTS == (5, 10, 50, 100)
    assert ask(pm, [[0.19, 20]], 5) is None
    assert ask(pm, [[0.20, 20]], 5) is not None


def test_directional_strike_check_uses_reported_precision():
    from operations.analysis.updown_confirmed import ordered_strikes

    pm = dict(strike=44450.76590679806)
    dex = dict(strike_text="44450.765906798100000000")
    assert ordered_strikes(pm, dex, "up")
    assert not ordered_strikes(pm, dex, "down")
    assert ordered_strikes(pm, dict(strike_text=str(pm["strike"])), "down")


def test_better_price_below_pretrade_minimum_cannot_remove_risk():
    pm, dex, tape = books()
    tape[1200]["p"] = (1.04, 0.2, 1, None, 1180, [[0.2, 5]])
    tape[1400]["p"] = (None, None, 1, None, 1380, [[0.19, 5]])
    result = simulate(tape, 1200, pm, dex, "up", 5)
    assert result["status"] == "unknown_pm" and result["adverse_usd"] == -1.04


def test_unequal_legs_use_only_the_smaller_guaranteed_payout():
    from operations.analysis.updown_confirmed import asymmetric

    pm, dex, _ = books()
    p = (1.0495, 0.01, 1, None, 1000, [[0.01, 100]], None)
    d = (48.5251, 0.969, 2, 900, 990, [[0.969, 50]], [0.96, 30])
    tape = {
        100: {1000: {"p": p}, 1200: {"p": p}, 1650: {"p": p}},
        50: {
            1000: {"d": d},
            1300: {"d": d},
            1350: {"d": d},
            1400: {"d": d},
            1450: {"d": (*d[:3], 1300, 1440, d[5])},
            1750: {"d": d},
            1800: {"d": d},
            1850: {"d": d},
            1900: {"d": (*d[:3], 1750, 1880, d[5], d[6])},
        },
    }
    r = asymmetric(tape, pm, dex, "up", 1000)
    assert r["pm_bid"] is None and r["pm_arrival_bid"] is None
    assert r["dex_bid"] == [0.96, 30]
    assert r["ack_scenarios"][250]["bid"] == [0.96, 30]
    assert r["pm_first"] == ["pair", 0.4254]
    assert r["network_ms"][50] == r["pm_first"]
    assert r["network_ms"][0] == ["unknown_first", -1.0495]
    assert r["network_ms"][200] == ["unknown_first", -1.0495]
    assert r["dex_first"] == ["pair", 0.4254]
    assert r["ack_scenarios"][250]["displayed"] == 50
    assert r["ack_scenarios"][250]["at_limits_usd"][50] == 0.4254
    assert r["ack_scenarios"][250]["at_limits_usd"][0] == -1.0495
    assert r["ack_scenarios"][1000] is None
    assert 35 < r["min_hedge"] < 36
    del tape[100][1650]
    assert asymmetric(tape, pm, dex, "up", 1000)["dex_first"] == [
        "unknown_hedge",
        -48.5251,
    ]
    assert asymmetric(tape, dict(pm, strike_at=1001), dex, "up", 1000) is None
