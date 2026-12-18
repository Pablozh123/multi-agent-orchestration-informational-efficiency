import pytest

from operations.analysis.updown_report import summarize, one_leg, first_hold


def test_separate_sizes_and_missing_observations_are_not_profit():
    sample = dict(t=100, q=50, kind="cross_equal", cost=[42, 7], up="a", down="b",
                  net_at_limits=.5, max_leg_at_limit=42.5, results={"200": [300, 200, "pair", 1]},
                  sequential={"net": -.2})
    rows = [sample, dict(sample, q=10), dict(sample, t=200,
           results={"200": [300, 200, "unknown", None]}, sequential={"net": None})]
    data = summarize(rows, 50)
    assert data["signals"] == 2 and data["unknown"] == 1
    assert data["paired_net"] == 1 and data["max_exposure"] == 42.5
    assert data["sequential_observed"] == 1 and data["sequential_net"] == pytest.approx(-.2)
    assert data["stress_half_cent"] == .5
    assert data["unconfirmed_worst"] == -41.5


def test_one_leg_stress_uses_actual_payout(tmp_path):
    import json
    s = {"up": "eth-updown-5m-1", "down": "eth-up-or-down-5-min-1",
         "rechecks": [{"cost": 12.}, {"cost": 33.}], "q": 50, "kind": "cross_equal",
         "results": {"200": [200, 300, "pair", 5.]}}
    p = tmp_path / (s["down"] + ".audit.json")
    p.write_text(json.dumps(dict(slug=s["down"], pm="Down", lm="Down",
                                 exact_tokens_and_source=True, total=0)))
    r = one_leg([s], tmp_path)
    assert r["only_pm"] == -12 and r["only_limitless"] == 17
    assert r["same_outcome"] == 1 and r["public_trades"] == 0


def test_first_hold_groups_same_deadline_and_keeps_unknown():
    trade = dict(slug="btc-updown-5m-1500", entry_ms=1600000, signal_ms=1599800,
                 side="up", gross=4., buy_fee=.1, delay_ms=200)
    unresolved = "btc-updown-15m-900"
    outcome = {trade["slug"]: {"winner": "up"}, unresolved: {"winner": None}}
    r = first_hold([dict(trade, entry_ms=1700000, gross=7.), trade, dict(trade, slug=unresolved)],
                   outcome, 200)
    assert r["unknown"] == 1 and r["entries"] == 2 and r["by_expiry"] == {1800: 1.8}
    assert r["by_remaining_upper_s"] == {300: 1.8}
    assert r["without_best_expiry"] == 0
