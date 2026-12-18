from collections import Counter

import pytest

from operations.analysis.updown_pairs import ask, compatible, execution, snapshots, scan, sequential, depth


def test_monotonic_replay_rejects_unfinished_or_uncalibrated_block(tmp_path):
    import json
    from operations.analysis.updown_pairs import eligible_blocks

    assert eligible_blocks(tmp_path) is None  # legacy tapes use their recorded offset
    folder = tmp_path / "updown_timing"
    folder.mkdir()
    assert eligible_blocks(tmp_path) == set()
    for stamp, correction in ((351, 4), (608, 11), (908, None)):
        report = dict(start=stamp, until=(stamp//300+1)*300, end_minus_anchor_ms=correction)
        (folder / f"{stamp}.json").write_text(json.dumps(report))
    assert eligible_blocks(tmp_path) == {351}


def test_isolated_stream_only_resets_for_its_own_rejections():
    from operations.analysis.updown_pairs import streams

    errors = [[1050, "ValueError", "crossed", "5m"], [1150, "Timeout", "connection"]]
    markets = [dict(slug="5m", up="a"), dict(slug="15m", up="b")]
    rows = [[1000, 0, [["b"]]], [1100, 1, [["b"]]], [1200, 2, [["b"]]]]
    legs = list(streams(rows, errors, markets, True))
    assert legs[0][0] == [1050, 1150] and legs[1][0] == [1150]
    assert [x[1] for x in legs[1][1]] == [0, 0, 1]
    assert list(streams(rows, errors, markets, False)) == [([1050, 1150], rows)]


def instrument(strike=100, venue="pm"):
    return dict(source="chainlink", start=0, end=300, strike=strike,
                minimum=5, rate=.05, venue=venue, received_ms=0, slug="market",
                delay_ms=150 if venue == "pm" else 500)


def test_direction_requires_same_twap_close():
    assert compatible(instrument(99), instrument(101))
    assert not compatible(instrument(101), instrument(99))
    assert not compatible(instrument(), {**instrument(), "end": 900})
    assert not compatible(instrument(), {**instrument(), "source": "spot"})
    assert not compatible(instrument(), instrument(None, "limitless"))


def test_depth_notional_and_fees():
    m = instrument()
    assert ask(m, [[.2, 4], [.3, 6]], 10) == pytest.approx((2.695, .3))
    assert ask(m, [[.2, 9.99]], 10) is None
    assert ask(m, [[.09, 20]], 10) is None
    assert ask(m, [[.4, 10]], 4) is None
    lm = instrument(100, "limitless")
    assert ask(lm, [[.2, 4], [.3, 6]], 10)[0] == pytest.approx(2.6962)
    assert depth([[.2, 4], [.3, 6], [.31, 20]], .3) == 10
    assert depth([[.2, 4]], None) == 0


def test_no_future_or_stale_data():
    def row(t, event, session=0):
        return [t, session, [["a", event, [[.41, 15]], [[.4, 10]]]]]
    frames = [row(1005, 1580), row(1150, 1200), row(1200, 1780, 1), row(2500, 3080, 1)]
    tape = dict(snapshots(frames, Counter()))
    assert 1000 not in tape and "a" in tape[1050]
    assert "a" not in tape[1150] and "a" in tape[1200]
    assert "a" not in tape[2250]


def test_drift_stress_never_moves_the_receipt_clock():
    frames = [[1005, 0, [["a", 1640, [[.41, 10]], []]]], [1150, 0, []]]
    assert "a" not in dict(snapshots(frames, Counter()))[1050]
    later = dict(snapshots(frames, Counter(), 655))
    assert later[1050]["a"][0] == 1005 and "a" not in later[1100]


def test_legs_use_independent_arrivals_and_limits():
    up = (3, .29, 0)
    down = (6.5, .64, 0)
    first = {"a": up, "b": down}
    tape = {0: first, 200: first, 550: {"b": (7, .7, 0)}}
    assert execution(tape, 0, "a", "b", 200, 550, 10) == ("single", -3)
    tape[550] = first
    assert execution(tape, 0, "a", "b", 200, 550, 10) == ("pair", .5)
    tape[550] = {"b": (6.5, .64, 1)}
    assert execution(tape, 0, "a", "b", 200, 550, 10)[0] == "unknown"
    assert execution(tape, 0, "a", "b", 200, 700, 10)[0] == "unknown"


def test_rest_confirmation_requires_new_request_and_both_limits():
    first = {"a": (3, .29, 0), "b": (6.5, .64, 0, -20)}
    tape = {0: first, 200: first, 550: first, 600: first}
    assert execution(tape, 0, "a", "b", 200, 550, 10)[0] == "unknown"
    tape[700] = {"b": (6.5, .64, 0, 551)}
    assert execution(tape, 0, "a", "b", 200, 550, 10) == ("unknown", None)
    tape[650] = first
    assert execution(tape, 0, "a", "b", 200, 550, 10) == ("pair", .5)


def test_no_reuse_or_backfill_of_a_late_strike():
    m = {**instrument(99), "up": "a", "down": "other", "strike_at": 50}
    n = {**instrument(101), "down": "b", "up": "another", "slug": "second"}
    tape = {t: {"a": (3, .29, 0, None, t), "b": (6.5, .64, 0, None, t)} for t in (0, 50, 100, 250)}
    summary, details, seen = {}, [], set()
    for _ in range(2):
        scan(tape, [m, n], 10, summary, details, seen)
    assert [s["t"] for s in details] == [50]
    assert details[0]["results"][200] == [200, 200, "pair", .5]


def test_missed_pm_leg_does_not_cancel_partial_limitless_fill_risk():
    first = {"a": (10, .2, 0), "b": (35, .7, 0, 0)}
    tape = {0: first, 200: {"a": (None, None, 0)}, 550: first,
            600: {"b": (None, None, 0, 550, 590, [[.7, 25]])}}
    assert execution(tape, 0, "a", "b", 200, 550, 50) == ("unknown", None)


def test_diagnostic_survival_after_first_signal_expires():
    m = {**instrument(), "up": "a", "down": "b"}
    tape = {t: {"a": (3, .29, 0, None, t), "b": (6.5, .64, 0, None, t)} for t in (0, 50, 250)}
    summary, details = {}, []
    scan(tape, [m], 10, summary, details, set())
    group = summary["complete_10"]
    assert group["delays"][200]["unknown"] == 1
    assert group["all_quotes"][200]["pair"] == 1
    assert group["best_later_pair_200"]["t"] == 50
    assert group["best_later_pair_200"]["max_leg_at_limit"] == pytest.approx(6.5152)


def test_hedge_after_rest_recheck_cannot_use_earlier_pm_price():
    dex = (6., .59, 0, -30, 0)
    pm = (3.5, .34, 0, None, 0)
    tape = {0: {"l": dex, "p": pm}, 300: {"l": dex, "p": pm},
            350: {"l": dex}, 400: {"l": dex},
            450: {"l": (6., .59, 0, 330, 410), "p": pm},
            650: {"p": (4.1, .40, 0, None, 641)}}
    r = sequential(tape, 0, "l", "p", 300, 10)
    assert r["net"] == -.1 and r["hedge_ms"] == 650
    del tape[650]
    assert sequential(tape, 0, "l", "p", 300, 10)["net"] is None


def test_limit_cost_filter_excludes_bad_marginal_price():
    m = {**instrument(), "up": "a", "down": "b"}
    tape = {t: {"a": (3, .44 if t == 0 else .31, 0, None, t),
                "b": (6.5, .65, 0, None, t)} for t in (0, 50, 250)}
    summary, details = {}, []
    scan(tape, [m], 10, summary, details, set())
    assert details[0]["t"] == 0
    assert summary["complete_10"]["strict_first"][0]["t"] == 50
