"""Synthetic causality, price-level conservation and cache checks."""

from hashlib import sha256
import gzip
import json

import pytest

from operations.analysis import updown_pm_prints as pm


START = 1797589800
BASE = START * 1000
MARKET = dict(slug=f"btc-updown-5m-{START}", up="1", down="2", start=START, end=START + 300,
              minimum=5, rate=.05, received_ms=BASE, source="https://data.chain.link/streams/btc-usd-twap-60s-streams")


def book(received, *, price=.5, qty=100, stamp=None, epoch=0, bid=.49, levels=None):
    return [BASE + received, epoch, [["1", BASE + (received - 10 if stamp is None else stamp),
                                     levels if levels is not None else [[price, qty]], [[bid, 20]]]]]


def trade(t=100, *, received=111, token="1", side="BUY", price=.5, qty=50, epoch=0):
    return [BASE + received, epoch, [token, BASE + t, side, price, qty]]


def sample(prints, frames, errors=(), guard=False):
    result = pm.compare([MARKET], prints, frames, list(errors))
    return pm.summarize(result["guard" if guard else "base"][MARKET["slug"]])


def test_exchange_before_receipt_and_no_same_millisecond_lookahead():
    # Books received on or after the reported trade, even before receipt of
    # the print, cannot retrospectively establish the pre-trade price.
    frames = [book(95), book(100, price=.55), book(101, price=.56), book(120, qty=50)]
    result = sample([trade(received=130)], frames)
    assert result["exact_groups"] == result["single_exact"] == 1
    assert result["supported_shares"] == 50
    assert result["sizes"]["50"]["exact"] == 1
    assert result["sizes"]["100"]["pre_best"] == 1
    assert result["sizes"]["100"]["exact"] == 0
    assert sample([trade()], frames[1:])["statuses"] == {"no_before": 1}


def test_guard_reselects_prior_book_without_selection_on_outcome():
    frames = [book(89, qty=80), book(90), book(120, qty=50)]
    strict = sample([trade()], frames, guard=True)
    normal = sample([trade()], frames)
    assert strict["mean_prior_lead_ms"] == 11 and strict["exact_groups"] == 0
    assert normal["mean_prior_lead_ms"] == 10 and normal["exact_groups"] == 1
    assert normal["best_supported_fraction"] == .5
    assert normal["max_single_supported_shares"] == 50
    assert strict["displayed_best_shares"] == 80


def test_multi_level_buy_conserves_depth_and_distinguishes_prints():
    before = book(90, levels=[[.5, 20], [.51, 70], [.52, 200]])
    after = book(125, levels=[[.51, 40], [.52, 200]])
    buys = [trade(qty=20), trade(qty=30, price=.51)]
    r = sample(buys, [before, after])
    assert r["exact_groups"] == 1 and r["buy_prints"] == 2
    assert r["single_exact"] == 0
    assert r["displayed_at_price_shares"] == 90 and r["supported_shares"] == 50
    assert r["at_price_supported_fraction"] == pytest.approx(50 / 90)
    assert r["max_group_supported_shares"] == 50 and r["max_single_supported_shares"] == 0
    assert r["sizes"]["50"]["pre_best"] == 0
    assert r["sizes"]["50"]["pre_top8"] == 1
    assert r["sizes"]["50"]["exact"] == 1
    assert sample([trade(qty=30, price=.51)], [before, after])["statuses"] == {"walk_mismatch": 1}
    after = book(125, levels=[[.51, 39], [.52, 200]])
    assert sample(buys, [before, after])["statuses"] == {"quantity_mismatch": 1}


@pytest.mark.parametrize(("prints", "frames", "reason"), [
    ([trade()], [book(90), book(120, stamp=100)], "no_after"),
    ([trade()], [book(90, stamp=0), book(125, qty=50)], "exact"),
    ([trade()], [book(90, stamp=-1), book(125, qty=50)], "stale_before"),
    ([trade()], [book(90, stamp=91), book(125, qty=50)], "future_before"),
    ([trade()], [book(90), book(205, qty=50)], "stale_after"),
    ([trade()], [book(90, bid=.5), book(125, qty=50)], "locked_before"),
    ([trade()], [book(90), book(120, bid=.52), book(125, qty=50)], "locked_after"),
    ([trade()], [book(90, levels=[]), book(125, qty=50)], "one_sided_before"),
    ([trade()], [book(90, qty=40), book(125, price=.51)], "insufficient_depth"),
    ([trade()], [book(90, price=.51), book(125, qty=50)], "price_missing"),
    ([trade(received=201)], [book(90), book(125, qty=50)], "late_print"),
    ([trade(received=99)], [book(90), book(125, qty=50)], "future_print"),
    ([trade(), trade()], [book(90), book(125, price=.51)], "duplicate_print"),
    ([trade(), trade(token="2", side="SELL")], [book(90), book(125, qty=50)], "complement_sell"),
])
def test_no_false_confirmation(prints, frames, reason):
    result = sample(prints, frames)
    assert result["statuses"] == {reason: 1}
    assert result["supported_shares"] == (50 if reason == "exact" else 0)


def test_overlapping_prints_or_connection_loss_do_not_reuse_decrease():
    shared = sample([trade(), trade(104, received=119)], [book(90), book(125, qty=50)])
    assert shared["statuses"] == {"other_print": 2}
    assert shared["supported_shares"] == 0
    disconnected = sample([trade()], [book(90), book(125, epoch=1)], [BASE + 115])
    assert not disconnected["exact_groups"]
    assert sample([trade()], [book(90), book(125, qty=50), book(135)], [BASE + 113])["exact_groups"] == 0


def test_gap_within_bracket_or_between_competing_decreases():
    interrupted = [book(90), book(101, stamp=100, bid=.5), book(125, qty=50)]
    assert sample([trade()], interrupted)["statuses"] == {"bad_intermediate": 1}
    # The second print lies beyond the first post-book's market timestamp,
    # yet both would claim the same decrement on the local receipt clock.
    overlapping = sample([trade(), trade(110, received=119)], [
        book(95), book(122, stamp=105, qty=50), book(124, stamp=115, qty=50)])
    assert overlapping["statuses"] == {"exact": 1, "other_print": 1}
    assert overlapping["supported_shares"] == 50


def test_distinct_blocks_aggregate_counts_without_summing_maxima():
    one = pm.compare([MARKET], [trade()], [book(90), book(125, qty=50)], [])["base"][MARKET["slug"]]
    combined = one.copy()
    pm.merge(combined, one)
    result = pm.summarize(combined)
    assert result["blocks"] == 2 and result["supported_shares"] == 100
    assert result["max_group_supported_shares"] == 50
    assert result["buy_print_statuses"] == {"exact": 2}
    assert result["best_supported_fraction"] == .5


def test_reject_duplicate_markets_and_epoch_rewind():
    with pytest.raises(ValueError):
        pm.compare([MARKET, dict(MARKET, up="3", down="4")], [], [], [])
    with pytest.raises(ValueError):
        pm.compare([MARKET], [trade(epoch=1), trade(epoch=0)], [], [BASE + 1])


def test_cutoff_and_small_notional():
    pre = book(90, levels=[[.5, 50]])
    post = book(125, levels=[[i / 100, 10] for i in range(41, 49)], bid=.40)
    assert sample([trade()], [pre, post])["statuses"] == {"unobserved_level": 1}
    result = sample([trade(price=.02)], [book(90, price=.02, bid=.01), book(125, price=.02, bid=.01, qty=50)])
    assert result["sizes"]["10"]["pre_top8"] == 0
    assert result["sizes"]["50"]["pre_top8"] == 1


def write_capture(root, start=START, offset=10):
    path = root / "updown" / str(start)
    path.mkdir(parents=True)
    tape = path / "btc.pm.gz"
    with gzip.open(tape, "wt") as fp:
        for row in (book(90), book(125, qty=50)):
            fp.write(json.dumps(row) + "\n")
    prints = path / "btc.pm.prints"
    prints.write_bytes(json.dumps([trade()]).encode())
    meta = dict(rows=2, capped=False, errors=[], sha256=sha256(tape.read_bytes()).hexdigest(),
                prints=1, prints_capped=False, prints_sha256=sha256(prints.read_bytes()).hexdigest())
    (path / "btc.json").write_text(json.dumps(dict(markets=[MARKET], pm=meta)))
    timing = root / "updown_timing" / f"{start}.json"
    timing.parent.mkdir(exist_ok=True)
    timing.write_text(json.dumps(dict(start=start, until=start + 300, end_minus_anchor_ms=offset)))
    return path


def test_cache_verifies_tapes_and_skips_invalid_or_unfinished_blocks(tmp_path, monkeypatch):
    path = write_capture(tmp_path)
    write_capture(tmp_path, START + 300, offset=-11)
    (tmp_path / "updown" / str(START + 600)).mkdir()
    initial = pm.analyse(tmp_path, tmp_path / "cache")
    assert initial["summary"]["5m"]["exact_groups"] == 1
    assert initial["eligible_blocks"] == 1 and initial["timed_blocks"] == 2
    assert initial["markets"][MARKET["slug"]]["blocks"] == 1
    assert initial["guard_10ms"]["5m"]["exact_groups"] == 0
    assert initial["blocks"][1]["end_correction_ms"] == -11
    assert initial["used_blocks"] == 1
    monkeypatch.setattr(pm, "compare", lambda *args: pytest.fail("cache missed"))
    assert pm.analyse(tmp_path, tmp_path / "cache") == initial
    for name in ("btc.pm.prints", "btc.pm.gz"):
        file = path / name
        saved = file.read_bytes()
        file.write_bytes(b"tampered")
        with pytest.raises(ValueError, match="SHA"):
            pm.analyse(tmp_path, tmp_path / "cache")
        file.write_bytes(saved)
    cached = next((tmp_path / "cache").glob("*.json"))
    cached.write_bytes(cached.read_bytes().replace(b'"status_exact": 1', b'"status_exact": 2'))
    with pytest.raises(ValueError, match="SHA"):
        pm.analyse(tmp_path, tmp_path / "cache")


def test_capped_print_tape_excluded_and_flagged(tmp_path):
    path = write_capture(tmp_path) / "btc.json"
    manifest = json.loads(path.read_bytes())
    manifest["pm"]["prints_capped"] = True
    path.write_text(json.dumps(manifest))
    result = pm.analyse(tmp_path, tmp_path / "cache")
    assert result["eligible_blocks"] == 1 and result["used_blocks"] == 0
    assert result["blocks"][0]["prints_capped"] is True
    assert result["summary"] == {}


def test_synchronized_cutoff_keeps_complete_earlier_brackets(tmp_path):
    path = write_capture(tmp_path) / "btc.json"
    manifest = json.loads(path.read_bytes())
    manifest["pm"]["capped"] = True
    path.write_text(json.dumps(manifest))
    result = pm.analyse(tmp_path, tmp_path / "cache")
    assert result["blocks"][0]["capped"] is True
    assert result["used_blocks"] == 1
    assert result["summary"]["5m"]["exact_groups"] == 1
