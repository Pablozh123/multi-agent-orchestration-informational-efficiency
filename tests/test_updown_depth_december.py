from hashlib import sha256
import gzip
import json

import pytest
from operations.analysis import updown_depth_december as d

T = 300
M = dict(
    start=T,
    end=T + 300,
    minimum=5,
    rate=0.05,
    up="u",
    down="d",
    slug=f"btc-updown-5m-{T}",
    source=d.SOURCE,
    rules='resolve to "Up" if the 60-second time-weighted average price',
    strike=99,
    received_ms=T * 1000 + 30,
)


def fixture(path, qty=500, arrival=20, residual=1, market=M):
    stamp = T + 8
    timing = path / "updown_timing" / f"{stamp}.json"
    timing.parent.mkdir()
    timing.write_text(
        json.dumps(dict(start=stamp, until=T + 300, end_minus_anchor_ms=residual))
    )
    folder = path / "updown" / str(stamp)
    folder.mkdir(parents=True)
    tape = folder / "btc.pm.gz"
    with gzip.open(tape, "wt") as stream:
        for ms, n in [(60000, qty), (60200, arrival), (64000, 0)]:
            t = T * 1000 + ms
            quotes = [
                [token, t - 10, [[p, n]], [[p - 0.01, 10]]]
                for token, p in (("u", 0.39), ("d", 0.62))
            ]
            stream.write(json.dumps([t, 0, quotes]) + "\n")
    pm = dict(
        errors=[], rows=3, capped=False, sha256=sha256(tape.read_bytes()).hexdigest()
    )
    (folder / "btc.json").write_text(json.dumps(dict(markets=[market], pm=pm)))
    audit = path / "updown_limitless" / f"btc-up-or-down-5-min-{T}.audit.json"
    audit.parent.mkdir()
    audit.write_text(
        json.dumps(
            dict(
                slug=f"btc-up-or-down-5-min-{T}",
                market_status="RESOLVED",
                pm_closed=True,
                exact_tokens_and_source=True,
                pm="Up",
                pm_strike=99,
                pm_final=101,
            )
        )
    )
    return tape, audit


def test_filter_before_arrival_and_shared_price_limit(tmp_path):
    fixture(tmp_path)
    cases, proof = d.sample(tmp_path, T, T + 300)
    assert proof[0]["depth"] == 500
    r = d.compare(cases)
    assert r["selected"] == 1
    assert r["sizes"]["10"]["filled"] == 1
    assert r["sizes"]["500"]["missed"] == 1


def test_later_liquidity_cannot_create_a_signal(tmp_path):
    fixture(tmp_path, qty=499.99, arrival=900)
    cases, _ = d.sample(tmp_path, T, T + 300)
    assert d.compare(cases)["selected"] == 0


def test_bad_clock_is_missing(tmp_path):
    fixture(tmp_path, residual=11)
    events, proof = d.sample(tmp_path, T, T + 300)
    assert not events and proof[0]["status"] == "missing_or_bad_clock"


def test_no_public_resolution_proof_no_score(tmp_path):
    _, audit = fixture(tmp_path)
    audit.rename(audit.with_suffix(".absent"))
    cases, proof = d.sample(tmp_path, T, T + 300)
    assert not cases and proof[0]["status"] == "unsettled"


def test_tape_integrity_is_checked(tmp_path):
    tape, _ = fixture(tmp_path)
    tape.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="SHA-256"):
        d.sample(tmp_path, T, T + 300)


def test_twaps_cannot_be_pooled_across_rule_changes(tmp_path):
    fixture(tmp_path, market=dict(M, rules="30-second version"))
    with pytest.raises(ValueError):
        d.sample(tmp_path, T, T + 300)
