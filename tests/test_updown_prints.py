"""Offline Limitless print evidence, including ambiguous and overlapping clocks."""

import gzip
from hashlib import sha256
import json

import pytest

from operations.analysis.updown_prints import analyse, main

START = 1797589800
T = START * 1000 + 30_000
SLUG = f"btc-up-or-down-5-min-{START}"


def trade(qty=10, p=0.6, delta=0, token="Up", side="Buy"):
    return [T + delta, token, side, p, qty]


def book(delta, asks, bids=None):
    bids = [[0.5, 50]] if bids is None else bids

    def mirror(levels):
        return [[round(1 - p, 3), q] for p, q in levels]

    return [
        T + delta,
        0,
        [
            ["1", None, asks, bids, T + delta - 20, T + delta],
            ["2", None, mirror(bids), mirror(asks), T + delta - 20, T + delta],
        ],
    ]


def write(root, events, observations, errors=(), slug=SLUG, folder=START, audit=True):
    path = root / "rest" / str(folder)
    path.mkdir(parents=True, exist_ok=True)
    tape = path / "btc.limitless.gz"
    tape.write_bytes(gzip.compress("".join(json.dumps(row) + "\n" for row in observations).encode()))
    report = dict(
        errors=list(errors),
        rows=len(observations),
        transport="rest",
        sha256=sha256(tape.read_bytes()).hexdigest(),
        capped=False,
    )
    end = START + (900 if "-15-" in slug else 300)
    metadata = dict(
        slug=slug,
        up="1",
        down="2",
        start=START,
        end=end,
        external_slug=f"btc-updown-{(end - START) // 60}m-{START}",
        strike_text="44000",
        source="https://data.chain.link/streams/btc-usd-twap-60s-streams",
    )
    data = dict(markets=[metadata], rejected=[], limitless=report)
    (path / "btc.json").write_text(json.dumps(data))
    if audit:
        public = dict(
            slug=slug,
            total=len(events),
            exact_tokens_and_source=True,
            market_status="RESOLVED",
            lm_strike="44000",
            pm_closed=True,
            trades=events,
            ignored_private="do-not-copy",
        )
        (root / f"{slug}.audit.json").write_text(json.dumps(public))
    return tape


def pair(pre=100, post=90):
    return [book(-100, [[0.6, pre]]), book(150, [[0.6, post]])]


def test_cli_counts_partial_support_without_claiming_full_size(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write(tmp_path / "data/live/updown_limitless", [trade()], pair())
    monkeypatch.setattr("sys.argv", ["updown_prints"])
    main()
    file = tmp_path / "data/results/updown_prints.json"
    first = file.read_bytes()
    main()
    assert first == file.read_bytes() and b"do-not-copy" not in first
    result = json.loads(first)
    row = result["groups"][0]
    assert row["status"] == "exact" and row["supported_shares"] == 10
    assert row["prints"][0]["price_match"]
    assert row["levels"][0]["supported_fraction"] == 0.1
    assert result["summary"]["best_supported_fraction"] == 0.1
    for q in ("10", "50", "100"):
        stats = result["summary"]["sizes"][q]
        assert stats["displayed_top8"] == 1
        assert stats["group_supported"] == stats["single_supported"] == int(q == "10")


def test_same_liquidity_not_reused_for_mirrored_prints(tmp_path):
    events = [trade(4), trade(6, 0.4, 5, "Down", "Sell")]
    write(tmp_path, events, pair())
    result = analyse(tmp_path)
    summary = result["summary"]
    assert summary["prints"] == 2 and summary["groups"] == 1
    assert summary["sizes"]["10"]["group_supported"] == 1
    assert summary["sizes"]["10"]["single_supported"] == 0
    assert summary["best_supported_fraction"] == 0.1
    assert all(e["price_match"] for e in result["groups"][0]["prints"])


def test_false_individual_match_disallowed_for_combined_prints(tmp_path):
    write(tmp_path, [trade(10), trade(5, delta=1)], pair())
    g = analyse(tmp_path)["groups"][0]
    assert g["status"] == "quantity_mismatch" and g["supported_shares"] == 0


def test_multilevel_vwap_must_match_volume_on_every_level(tmp_path):
    pre = book(-150, [[0.6, 4], [0.62, 10], [0.65, 20]])
    write(tmp_path, [trade(10, 0.612)], [pre, book(90, [[0.62, 4], [0.65, 20]])])
    report = analyse(tmp_path)
    g = report["groups"][0]
    assert g["status"] == "exact" and g["prints"][0]["prior_vwap"] == 0.612
    assert report["summary"]["at_price_supported_fraction"] == pytest.approx(10 / 14)
    assert [level["supported_fraction"] for level in g["levels"]] == [1, 0.6]
    write(tmp_path, [trade(10, 0.612)], [pre, book(90, [[0.62, 5], [0.65, 19]])])
    assert analyse(tmp_path)["groups"][0]["status"] == "quantity_mismatch"


def test_sell_and_down_prices_use_matching_side(tmp_path):
    events = [trade(50, 0.5, 0, "Down", "Buy"), trade(100, 0.6, 1)]
    write(tmp_path, events, [book(-150, [[0.6, 100]]), book(90, [[0.62, 5]], [[0.45, 30]])])
    result = analyse(tmp_path)
    assert result["summary"]["exact_groups"] == 2
    assert {g["yes_side"] for g in result["groups"]} == {"asks", "bids"}
    assert result["summary"]["sizes"]["100"]["group_supported"] == 1


def test_inflight_book_cannot_disentangle_overlapping_prints(tmp_path):
    observations = [book(-100, [[0.6, 100]]), book(10, [[0.6, 95]]), book(150, [[0.6, 90]])]
    write(tmp_path, [trade(3, delta=-15), trade(7, delta=0)], observations)
    result = analyse(tmp_path)
    assert result["summary"]["groups"] == 1
    assert result["groups"][0]["before_ms"] == [T - 120, T - 100]
    assert result["groups"][0]["after_ms"] == [T + 130, T + 150]
    assert result["groups"][0]["supported_shares"] == 10
    assert [p["after_request_ms"] for p in result["groups"][0]["prints"]] == [T - 10, T + 130]
    assert result["summary"]["exact_single_groups"] == 0
    assert result["summary"]["print_statuses"] == {"exact": 2}


def test_touching_brackets_share_only_the_boundary_book(tmp_path):
    observations = [book(-100, [[0.6, 10]]), book(50, [[0.6, 6]]), book(130, [[0.61, 2]])]
    write(tmp_path, [trade(4), trade(6, delta=100)], observations)
    report = analyse(tmp_path)
    assert report["summary"]["exact_single_groups"] == 2
    assert report["summary"]["max_group_supported_shares"] == 6
    assert report["summary"]["supported_at_price_shares"] == 10
    assert report["summary"]["sizes"]["10"]["group_supported"] == 0
    assert report["markets"][SLUG]["during_capture"] == 2


def test_tied_response_is_never_prior_to_print(tmp_path):
    write(tmp_path, [trade(), trade(20, delta=-300)], [book(0, [[0.6, 100]]), book(100, [[0.6, 90]])])
    report = analyse(tmp_path)
    assert report["summary"]["print_statuses"] == {"no_before": 2}
    assert report["markets"][SLUG]["during_capture"] == 1
    assert report["groups"][0]["prints"][-1]["before_receipt_ms"] is None


@pytest.mark.parametrize(
    "events,observations,errors,status",
    [
        ([trade()], pair(), [[T, "ValueError", "crossed", SLUG]], "rejection_gap"),
        ([trade()], pair(), [[T, "ValueError", "crossed"]], "rejection_gap"),
        ([trade()], pair(), [[T, "ValueError", "crossed", "other"]], "exact"),
        ([trade()], pair()[:1], [], "no_after"),
        ([trade()], pair()[1:], [], "no_before"),
        ([trade()], [book(-990, [[0.6, 100]]), pair()[1]], [], "stale"),
        ([trade()], [pair()[0], book(80, [[0.6, 90]], [])], [], "one_sided"),
        ([trade()], [pair()[0], book(80, [[0.59, 50]])], [], "unobserved_level"),
        ([trade(50)], pair(1, 1), [], "insufficient_depth"),
        ([trade(10, 0.61)], pair(), [], "price_mismatch"),
        ([trade(5), trade(5)], pair(), [], "duplicate_print"),
    ],
)
def test_ambiguities(tmp_path, events, observations, errors, status):
    write(tmp_path, events, observations, errors)
    group = analyse(tmp_path)["groups"][0]
    assert group["status"] == status
    if status != "exact":
        assert group["supported_shares"] == 0


def test_offset_adjusts_event_on_both_sides_of_bracket(tmp_path):
    write(tmp_path, [trade(delta=1431)], pair())
    assert analyse(tmp_path)["groups"][0]["status"] == "no_after"
    assert analyse(tmp_path, offset_ms=1431)["groups"][0]["status"] == "exact"


def test_repeat_15m_audit_across_segments_is_once_only(tmp_path):
    slug = f"btc-up-or-down-15-min-{START}"
    write(tmp_path, [trade()], pair(), slug=slug)
    write(tmp_path, [trade()], [book(350000, [[0.6, 4]])], slug=slug, folder=START + 300)
    result = analyse(tmp_path)
    assert result["summary"]["prints"] == result["by_duration"]["15m"]["groups"] == 1
    assert result["markets"][slug]["accepted"] == 3


def test_no_gap_credit_between_files(tmp_path):
    write(tmp_path, [trade()], pair()[:1])
    write(tmp_path, [trade()], pair()[1:], folder=START + 1)
    assert analyse(tmp_path)["groups"][0]["status"] == "segment_gap"


@pytest.mark.parametrize("correction,use", [(None, False), (11, False), (-10, True)])
def test_clock_check_keeps_market_inventory_but_excludes_unverified_tapes(tmp_path, correction, use):
    root = tmp_path / "updown_limitless"
    write(root, [trade()], pair())
    assert analyse(root)["clock_blocks"] == {"legacy": 1}
    timing = tmp_path / "updown_timing"
    timing.mkdir()
    assert analyse(root)["clock_blocks"] == {"excluded": 1}
    report = dict(start=START, until=START + 300, end_minus_anchor_ms=correction)
    (timing / f"{START}.json").write_text(json.dumps(report))
    result = analyse(root)
    assert result["markets"][SLUG]["accepted"] == 2
    assert result["markets"][SLUG]["eligible"] == 2 * use
    assert result["markets"][SLUG]["during_capture"] == int(use)
    assert result["markets"][SLUG]["during_capture_all"] == 1
    assert result["clock_blocks"] == {"eligible" if use else "excluded": 1}
    assert result["summary"]["exact_groups"] == int(use)
    assert f"../updown_timing/{START}.json" in result["hashes"]


def test_missing_audit_distinct_from_empty_history(tmp_path):
    write(tmp_path, [], pair(), audit=False)
    report = analyse(tmp_path)
    assert report["markets"][SLUG]["audit"] == "missing"
    assert report["audit_states"] == {"missing": 1}
    assert report["summary"]["best_supported_fraction"] is None
    write(tmp_path, [], pair())
    assert analyse(tmp_path)["markets"][SLUG]["audit"] == "complete"


def test_public_aggregate_does_not_include_provisional_or_unverified_data(tmp_path):
    write(tmp_path, [trade()], pair())
    path = tmp_path / f"{SLUG}.audit.json"
    data = json.loads(path.read_text())
    path.write_text(json.dumps(dict(data, market_status="FUNDED")))
    assert analyse(tmp_path)["summary"]["prints"] == 0
    for key, value in [("lm_strike", "44001"), ("exact_tokens_and_source", False)]:
        path.write_text(json.dumps({**data, key: value}))
        with pytest.raises(ValueError):
            analyse(tmp_path)


def test_group_uses_print_order_and_does_not_drop_small_fills(tmp_path):
    events = [trade(5, 0.61, 1), trade(4, 0.6)]
    write(tmp_path, events, [book(-150, [[0.6, 4], [0.61, 20]]), book(60, [[0.61, 15]])])
    result = analyse(tmp_path)
    assert result["summary"]["max_group_supported_shares"] == 9
    assert result["summary"]["max_single_supported_shares"] == 0
    assert result["summary"]["displayed_at_price_shares"] == 24
    assert result["summary"]["at_price_supported_fraction"] == pytest.approx(9 / 24)
    events[0][0] = T
    write(tmp_path, events, pair())
    assert analyse(tmp_path)["groups"][0]["status"] == "ambiguous_sequence"


def test_error_if_mirrored_book_is_missing_or_independent(tmp_path):
    observations = pair()
    observations[1][2][1][3][0][1] = 13
    write(tmp_path, [trade()], observations)
    with pytest.raises(ValueError):
        analyse(tmp_path)


def test_compact_top8_is_a_hard_limit(tmp_path):
    levels = [[round(0.6 + i * 0.001, 3), 1] for i in range(9)]
    write(tmp_path, [trade(9, 0.604)], [book(-50, levels), book(100, [[0.62, 5]])])
    with pytest.raises(ValueError):
        analyse(tmp_path)


def test_malformed_input_fails_closed(tmp_path):
    bad = pair()
    bad[0][2][0][2][0][1] = float("nan")
    write(tmp_path, [trade()], bad)
    with pytest.raises(ValueError):
        analyse(tmp_path)
    tape = write(tmp_path, [trade()], pair())
    tape.write_bytes(tape.read_bytes() + b"bad")
    with pytest.raises(ValueError, match="SHA-256"):
        analyse(tmp_path)
    write(tmp_path, [trade()], pair())
    path = tmp_path / f"{SLUG}.audit.json"
    data = json.loads(path.read_text())
    path.write_text(json.dumps(dict(data, total=2)))
    with pytest.raises(ValueError):
        analyse(tmp_path)
