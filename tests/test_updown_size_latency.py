from collections import defaultdict
import gzip
from hashlib import sha256
import json

import pytest
from operations.analysis import updown_size_latency as m
from operations.analysis.updown_cex_hedge import control_case
from operations.analysis.updown_pairs import ask, snapshots


def contract():
    return dict(
        start=0,
        end=300,
        slug="btc-updown-5m-0",
        up="u",
        down="d",
        venue="pm",
        received_ms=30000,
        minimum=5,
        rate=0.05,
    )


def frame(t, lag, epoch=0, price=0.40, size=50):
    return (
        t,
        epoch,
        [
            [token, t - lag, [[px, size]], [[px - 0.01, size]]]
            for token, px in (("u", price), ("d", 1.01 - price))
        ],
    )


def test_available_on_open_is_not_a_saved_grid_tick():
    frames = [frame(59996, 20), frame(60011, 12), frame(60041, 14), frame(63000, 10)]
    result = m.measure(frames, contract(), [])
    assert result["direct"]["at_ms"] == result["grid"]["at_ms"] == 60000
    assert result["grid"]["book_age_ms"] == 24 and result["gain_ms"] == 0
    assert result["lag"] == [12, 14]
    assert result["wait"] == [39, 9]
    assert result["token_updates"] == 4


def test_true_eligibility_wait_survives_timestamp_ties():
    frames = [frame(60007, 14), frame(60007, 15, price=0.62), frame(63000, 10)]
    result = m.measure(frames, contract(), [])
    assert result["direct"]["at_ms"] == 60007 and result["grid"]["at_ms"] == 60050
    assert result["gain_ms"] == 43 and result["same_choice"]
    assert result["direct"]["side"] == "down"


def test_later_selection_can_change_and_missed_grid_is_unpaired():
    f = [frame(60004, 50), frame(60018, 18, price=0.65), frame(63000, 10)]
    assert not m.measure(f, contract(), [])["same_choice"]
    r = m.measure([frame(61981, 10), frame(63000, 10)], contract(), [])
    assert r["grid"] is None and r["direct"]["at_ms"] == 61981 and r["gain_ms"] is None


def test_unfiltered_negative_and_old_lags_are_counted_but_not_traded():
    f = [frame(60000, -2), frame(60020, 101), frame(60030, 100), frame(63000, 10)]
    result = m.measure(f, contract(), [])
    assert result["lag"] == [-2, 101, 100]
    assert result["direct"]["at_ms"] == 60030 and result["grid"] is None
    assert result["wait"] == [20]
    d = m.summarize([result])
    assert d["future"] == 1 and d["late"] == 1 and d["pooled_lag_ms"]["n"] == 3


def test_reconnect_freshness_and_minimum_are_checked_before_assignment():
    f = [
        frame(59990, 4),
        frame(60005, 10, epoch=1, size=2),
        frame(60070, 8, epoch=1),
        frame(63000, 10, epoch=1),
    ]
    r = m.measure(f, contract(), [59994])
    assert r["direct"]["at_ms"] == 60070 and r["gain_ms"] == 30


def test_grid_matches_frozen_control_and_preserves_last_fresh_book():
    frames = [
        frame(59901, 2),
        frame(60014, 40),
        frame(60075, 18),
        frame(60250, 10),
        frame(63000, 3),
    ]
    tape = defaultdict(dict)
    for t, q in snapshots(frames, defaultdict(int), offset=0):
        for token, (receipt, levels, session, _, _, bid) in q.items():
            cost, cap = ask(contract(), levels, 10)
            tape[t][token] = cost, cap, session, None, receipt, levels, bid
    r = m.measure(frames, contract(), [])
    z = control_case(tape, contract())
    assert [r["grid"][k] for k in ("at_ms", "side", "limit")] == [
        z["t"],
        z["side"],
        z["pm_limit"],
    ]


def test_clock_rejection_and_hash_boundaries(tmp_path):
    f = tmp_path / "btc.json"
    p = tmp_path / "btc.pm.gz"
    d = dict(
        start=0,
        markets=[contract()],
        residual_ms=11,
        pm=dict(rows=2, capped=False, errors=[]),
    )
    f.write_text(json.dumps(d))
    assert m.load(f, 0)["status"] == "bad_clock"
    d.update(residual_ms=2, initial={"a": 15, "b": 17}, last={"a": 1, "b": 3})
    with gzip.open(p, "wt") as stream:
        for r in (frame(60015, 20), frame(62800, 20)):
            stream.write(json.dumps(r) + "\n")
    d["pm"]["sha256"] = sha256(p.read_bytes()).hexdigest()
    f.write_text(json.dumps(d))
    assert m.load(f, 0)["status"] == "ok"
    p.write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256"):
        m.load(f, 0)


def test_stamped_updates_outside_decision_window_only_seed_state():
    frames = [frame(59980, 12), frame(60020, 17), frame(62000, 50)]
    frames[1][2][1][1] -= 1
    frames[1][2].append(["unrelated", 60010, [], []])
    event = m.measure(frames, contract(), [])
    assert sorted(event["lag"]) == [17, 18]
    assert event["token_updates"] == 2
    assert event["direct"]["at_ms"] == 60000


def test_missing_and_unusable_books_do_not_affect_medians():
    records = [dict(status="missing"), dict(status="bad_clock", residual_ms=30)]
    report = m.group(records)
    assert report["summary"]["pooled_lag_ms"] == {"n": 0}
    assert report["summary"]["abs_residual_ms"] == {"n": 0}
    assert report["summary"]["neither"] == 0
