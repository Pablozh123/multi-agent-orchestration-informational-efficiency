from unittest.mock import Mock

import pytest

from operations.analysis import updown_alt_binary as alt
from operations.analysis import updown_alt_kalshi as kx
from operations.collectors import updown_outfox as fox_api


def test_read_only_hyperliquid_metadata_and_book():
    post = Mock()
    post.return_value.status_code = 200
    post.return_value.content = b'{"outcomes":[{"description":"class:priceBinary|underlying:BTC|expiry:20261219-2200|targetPrice:47005.2|period:15m","outcome":14,"sideSpecs":[{"name":"Yes"},{"name":"No"}]}]}'
    result = fox_api.info(post)
    assert len(result["outcomes"]) == 1
    assert post.call_args.args == ("https://api.hyperliquid.xyz/info",)
    assert post.call_args.kwargs["json"] == {"type": "outcomeMeta"}
    assert post.call_args.kwargs["allow_redirects"] is False
    post.return_value.content = b'{"coin":"#140","time":1234,"levels":[[],[]]}'
    assert fox_api.info(post, 14)["coin"] == "#140"
    assert post.call_args.kwargs["json"] == {"type": "l2Book", "coin": "#140"}
    for bad in ("orders", -1, float("nan"), True):
        with pytest.raises(ValueError):
            fox_api.info(post, bad)
    assert post.call_count == 2


def test_bad_info_data_fails():
    post = Mock()
    post.return_value.status_code = 200
    post.return_value.content = b"{}"
    with pytest.raises(ValueError):
        fox_api.info(post)
    with pytest.raises(ValueError):
        fox_api.info(post, 1)
    post.return_value.status_code = 302
    with pytest.raises(ValueError):
        fox_api.info(post)


def fox():
    return {
        "outcome": 23,
        "name": "template:binaryPriceExternal",
        "description": "feed:https://data.chain.link/streams/btc-usd-twap-60s-streams|instrument:BTC/USD|priceDescription:BTC/USD (5-minute round; fixed early target)|seconds:60|shortName:BTC|threshold:47191.62|time:20261219-2150",
        "sideSpecs": [{"name": "template:Yes"}, {"name": "template:No"}],
        "quoteToken": "USDC",
        "venue": "fox",
    }


def test_only_active_exact_feed_and_current_round():
    from datetime import datetime

    end = int(datetime.fromisoformat("2026-12-19T21:50:00+00:00").timestamp())
    m = fox()
    d = fox_api.select({"outcomes": [m]}, end - 300)
    assert d[300]["end"] == end and d[300]["threshold"] == "47191.62"
    assert not fox_api.select({"outcomes": [m]}, end)
    for row in [
        dict(m, quoteToken="BTC"),
        dict(m, venue="other"),
        dict(m, description=m["description"].replace("seconds:60", "seconds:30")),
        dict(m, description=m["description"].replace("47191.62", "NaN")),
    ]:
        assert not fox_api.select({"outcomes": [row]}, end - 300)


def test_hl_ws_whitelist_and_no_trade_participant_data():
    import json

    ws = Mock()
    targets = fox_api.subscribe(ws, {300: fox()})
    assert set(targets) == {"#230", "#231"}
    requests = [json.loads(c.args[0]) for c in ws.send.call_args_list]
    assert len(requests) == 4 and all(r["method"] == "subscribe" for r in requests)
    assert {r["subscription"]["type"] for r in requests} == {"l2Book", "trades"}
    trade = dict(
        coin="#230", time=23567, px="0.24", sz="10", side="B", users=["not stored"]
    )
    rows = fox_api.extract(dict(channel="trades", data=[trade]), targets)
    assert rows == [["#230", 23567, "B", 0.24, 10]]
    assert fox_api.extract(dict(channel="pong"), targets) == []


def test_mirrored_books_and_prints_do_not_count_old_replayed_or_complementary_trades(
    tmp_path, monkeypatch
):
    import gzip
    import json

    monkeypatch.setattr(fox_api, "ROOT", tmp_path)
    tape = tmp_path / "fox_0.gz"
    rows = [
        ["#230", 1540, [[0.6, 50]], [[0.56, 25]]],
        ["#231", 1540, [[0.44, 25]], [[0.4, 50]]],
        ["#230", 800, "B", 0.6, 15],
        ["#230", 1600, "B", 0.6, 15],
        ["#230", 1600, "B", 0.6, 15],
        ["#231", 1600, "A", 0.4, 15],
    ]
    with gzip.open(tape, "wb") as f:
        for row in rows:
            f.write(json.dumps([1700, 0, row]).encode() + b"\n")
    data = dict(
        start=0,
        anchor=dict(origin_ns=10, utc_ms=1000),
        probes=[],
        received_ms=1250,
        end_minus_anchor_ms=0,
        rows=len(rows),
        sha256=fox_api.digest(tape),
    )
    tape.with_suffix(".json").write_text(json.dumps(data))
    counts = fox_api.mirror_report()
    assert counts["synchronous"] == counts["mirrored"] == 1
    assert counts["unique_yes_prints"] == counts["unique_yes_prints_ge_10"] == 1


def test_reject_crossed_books_bad_sizes_and_unknown_contract():
    valid = dict(
        coin="#230",
        time=23567,
        levels=[[dict(px=".24", sz="20")], [dict(px=".25", sz="10")]],
    )
    data = dict(channel="l2Book", data=valid)
    assert fox_api.extract(data, {"#230"}) == [
        ["#230", 23567, [[0.25, 10]], [[0.24, 20]]]
    ]
    with pytest.raises(ValueError):
        fox_api.extract(data, {"#231"})
    for ask in [
        dict(px=".23", sz="20"),
        dict(px=".24", sz="20"),
        dict(px=".25", sz="-1"),
        dict(px="nan", sz="25"),
    ]:
        valid["levels"][1] = [ask]
        with pytest.raises(ValueError):
            fox_api.extract(data, {"#230"})


def test_rest_quotes_have_original_times_and_validated_complement():
    post = Mock()
    post.return_value.status_code = 200
    post.return_value.content = b'{"coin":"#230","time":140,"levels":[[{"px":"0.89","sz":"100"}],[{"px":"0.91","sz":"50"}]]}'
    ref = Mock()
    ref.ms.side_effect = [250, 433]
    assert fox_api.snapshot(post, 23, ref) == [
        250,
        433,
        ["#230", 140, [[0.91, 50]], [[0.89, 100]]],
    ]
    post.return_value.content = b'{"coin":"#230","time":140,"levels":[[{"px":"0.89","sz":"100"}],[{"px":"0.88","sz":"50"}]]}'
    ref.ms.side_effect = [250, 433]
    with pytest.raises(ValueError):
        fox_api.snapshot(post, 23, ref)


def kalshi():
    return dict(
        open_time="2026-12-19T21:45:00Z",
        close_time="2026-12-19T22:00:00Z",
        status="active",
        ticker="KXBTC15M-26DEC191700-00",
        strike_type="greater_or_equal",
        floor_strike=47191.44,
        rules_primary="simple average of the sixty seconds of CF Benchmarks' BRTI",
        rules_secondary="rounded to the nearest 2 decimal places.",
        result="",
        expiration_value="",
    )


def test_kalshi_time_rule_and_settlement_validation():
    x = kalshi()
    m = kx.kalshi_market(x)
    assert m["end"] - m["start"] == 900 and m["strike"] == 47191.44
    assert (
        kx.kalshi_market(
            dict(x, status="finalized", result="no", expiration_value="47190.15")
        )["winner"]
        == "Down"
    )
    for wrong in [
        dict(x, ticker="bad"),
        dict(x, rules_primary="BTC"),
        dict(x, strike_type="greater"),
        dict(x, status="finalized", result="no", expiration_value="47191.44"),
    ]:
        with pytest.raises(ValueError):
            kx.kalshi_market(wrong)


def test_kalshi_asks_and_fees():
    b = {
        "orderbook_fp": dict(
            yes_dollars=[["0.53", "50"]], no_dollars=[["0.40", "7"], ["0.43", "8"]]
        )
    }
    assert kx.kalshi_asks(b) == [[[0.57, 8], [0.60, 7]], [[0.47, 50]]]
    assert kx.kalshi_cost([[0.6, 10]]) == 6.168
    assert kx.kalshi_cost([[0.04, 5], [0.05, 5]]) == 0.4802
    assert kx.kalshi_cost([[0.6, 9]]) is None
    b["orderbook_fp"]["yes_dollars"] = [[".58", "5"]]
    with pytest.raises(ValueError):
        kx.kalshi_asks(b)


def test_kalshi_get_uses_only_exact_market_paths():
    get = Mock()
    get.return_value.content = b'{"markets":[]}'
    get.return_value.status_code = 200
    assert kx.kalshi_get(get, "/markets", {"limit": 3}) == {"markets": []}
    with pytest.raises(ValueError):
        kx.kalshi_get(get, "/orders")
    assert get.call_count == 1


def test_outcome_reference_must_match_live_descriptor():
    import json

    m = fox()
    post = Mock()
    post.return_value.status_code = 200
    post.return_value.content = b"null"
    assert fox_api.settlement(post, m) is None
    assert post.call_args.kwargs["json"] == {"type": "settledOutcome", "outcome": 23}
    raw = dict(spec=m, settleFraction="1.0", details="47194")
    post.return_value.content = json.dumps(raw).encode()
    assert fox_api.settlement(post, m)["winner"] == "Up"
    with pytest.raises(ValueError):
        fox_api.settlement(post, dict(m, description="other"))
    post.return_value.content = json.dumps(dict(raw, settleFraction="0.5")).encode()
    assert fox_api.settlement(post, m)["winner"] is None


def book(received=3000, stamp=2800, px=0.51, n=60, epoch=0):
    return fox_api.Book(received, received - 100, stamp, epoch, [[px, n]], [[0.46, n]])


def test_receipt_freshness_and_first_independent_post_delay_book():
    sequence = [
        book(3000, 2900),
        book(3500, 3200),
        book(4100, 3850),
        book(4700, 4500, 0.50),
    ]
    assert alt.before(sequence, 2999) is None
    assert alt.before(sequence, 3000) is sequence[0]
    assert alt.before([book(3000, 1999)], 3000) is None
    assert alt.before([book(3000, 3001)], 3000) is None
    assert alt.after(sequence, 3700, 0) is sequence[2]
    assert alt.after(sequence, 3700, 1) is None
    assert alt.after([book(6000, 5800)], 3700, 0) is None
    assert alt.after([book(3750, 3720)], 3700, 0) is None


def setup_direct(venue="pm"):
    market = dict(
        venue=venue,
        source=fox_api.FEED,
        slug="btc",
        start=0,
        end=300,
        strike=123.001,
        up="a",
        down="b",
        rate=0.05,
        delay_ms=250,
    )
    fox = dict(start=0, end=300, threshold="123.00", outcome=3)
    sequence = [
        book(1800, 1600),
        book(),
        book(3500, 3300),
        book(4100, 3850),
        book(4700, 4500, 0.50),
    ]
    tape = {
        t: {"b": (4.52, 0.44, 1, None, t, [[0.44, 60]], None)}
        for t in (1900, 3000, 3200)
    }
    return tape, market, fox, sequence


def test_pair_fee_delay_minimum_and_no_cherry_picking():
    tape, market, fox, sequence = setup_direct()
    out = alt.direct(tape, market, fox, sequence, 10)
    assert out["side"] == "down"
    assert out["t"] == 3000 and out["ref"] == 1900
    assert out["limit_net"] == pytest.approx(10 - 4.4 - 0.1232 - 5.10 - 0.014)
    assert not out["minimum"]
    assert out["delays"]["300"]["status"] == "both"
    assert out["delays"]["300"]["receipt_ms"] == 1100
    sequence[3] = book(4100, 3850, 0.52)
    retry = alt.direct(tape, market, fox, sequence, 10)["delays"]["300"]
    assert retry["status"] == "first_only" and retry["stress"] == -4.52
    del tape[3200]
    missing = alt.direct(tape, market, fox, sequence, 10)["delays"]["300"]
    assert missing["status"] == "unknown_first" and missing["stress"] == -4.5232
    assert alt.direct(tape, market, fox, sequence, 50)["minimum"]


def test_wrong_order_tie_late_strike_or_worse_reference_rejected():
    tape, market, fox, sequence = setup_direct()
    for change in (
        dict(strike=123),
        dict(strike=122.9),
        dict(strike_at=1901),
        dict(end=301),
        dict(source="unknown"),
    ):
        assert alt.direct(tape, dict(market, **change), fox, sequence, 10) is None
    sequence[0] = book(1800, 1600, 0.50)
    assert alt.direct(tape, market, fox, sequence, 10) is None
    sequence[0] = book(1800, 1600, 0.51, epoch=1)
    assert alt.direct(tape, market, fox, sequence, 10) is None


def test_up_uses_complement_not_yes_ask():
    tape, market, fox, sequence = setup_direct()
    for row in tape.values():
        row["a"] = row.pop("b")
    market["strike"] = 122.999
    out = alt.direct(tape, market, fox, sequence, 10)
    assert out["side"] == "up" and out["hedge_limit"] == 0.46
    assert out["delays"]["300"]["stress"] == pytest.approx(0.866)


def test_book_clock_metadata_and_digest(tmp_path):
    import gzip
    import json

    base = {"origin_ns": 10, "utc_ms": 1000}
    m = dict(outcome=25, start=0, end=300)
    path = tmp_path / "rest_0.json"
    item = [1650, 0, ["#250", 1390, [[0.61, 10]], [[0.59, 30]]], 1550]
    with gzip.open(path.with_suffix(".gz"), "wb") as f:
        f.write(json.dumps(item).encode() + b"\n")
    data = dict(
        anchor=base,
        probes=[],
        start=0,
        end_minus_anchor_ms=5,
        rows=1,
        markets={"300": m},
        received_ms=1300,
        sha256=fox_api.digest(path.with_suffix(".gz")),
        capped=False,
    )
    path.write_text(json.dumps(data))
    markets, books, check = fox_api.read_fox(path)
    assert books[25][0].down == [[0.41, 30]]
    assert check == 5 and markets == [m]
    path.write_text(json.dumps(dict(data, end_minus_anchor_ms=11)))
    assert not fox_api.read_fox(path)[1]
    path.write_text(json.dumps(dict(data, sha256="bad")))
    with pytest.raises(ValueError):
        fox_api.read_fox(path)


def test_ordered_cross_benchmark_not_a_guarantee():
    assert kx.cover(60, 61, "Down", "Up") == "neither"
    assert kx.cover(61, 60, "Up", "Down") == "neither"
    assert kx.cover(61, 60, "Down", "Up") == "both"
    assert kx.cover(60, 60, "Down", "Up") == "equal"
    assert kx.cover(60, 61, "Down", "Down") == "one"


def test_frozen_pm_trigger_can_be_too_small_even_if_profitable():
    tape, m, fox, books = setup_direct()
    signal = {
        "t": 3000,
        "market": "btc",
        "side": "down",
        "pm_limit": 0.44,
        "status": "pair",
    }
    x = alt.replacement(signal, m, fox, books)
    assert x["enough_10"] and not x["minimum"] and x["nominal"] and x["ordered"]
    wrong = alt.replacement(signal, m, dict(fox, threshold="124"), books)
    assert wrong["enough_10"] and not wrong["ordered"] and not wrong["nominal"]
    assert not alt.replacement(signal, m, fox, [])["fresh"]


def test_first_cross_block_dedup_preserves_missing_response():
    row = dict(t=3000, market="btc", venue="pm", shares=10, missing=True)
    later = dict(row, t=5000, missing=False)
    lots = alt.first([later, row, dict(later, shares=50), dict(row, venue="limitless")])
    assert len(lots) == 3 and lots[0]["missing"]


def test_template_lookup_has_no_order_or_address_payload():
    post = Mock()
    post.return_value.status_code = 200
    post.return_value.content = b"[]"
    assert fox_api.templates(post) == []
    assert post.call_args.kwargs["json"] == {"type": "outcomeTemplates"}
    assert post.call_args.kwargs["allow_redirects"] is False
    post.return_value.content = b'{"error": "bad response"}'
    with pytest.raises(ValueError):
        fox_api.templates(post)


def test_contract_terms_match_strict_threshold_and_fallback():
    src = {
        "id": "binaryPriceExternal",
        "role": {"standaloneOutcome": {"sideNames": ["Yes", "No"]}},
        "description": "price is above {threshold} {seconds}-second TWAP from {feed} resolves to 0.5 by 24 hours",
    }
    assert fox_api.strict_template([src])["operator"] == ">"
    with pytest.raises(ValueError):
        fox_api.strict_template([dict(src, description="at or above")])
    with pytest.raises(ValueError):
        fox_api.strict_template([src, src])


def test_quote_counts_include_all_unknowns_and_minimum_floor():
    sequence = [book(3000, 2900, 0.5), book(3500, 3400, 0.51), book(4100, 4000, 0.48)]
    out = alt.support(sequence, 10)
    assert out["full"] == 6 and out["minimum"] == 0
    assert out["both_visible_again"] == 3
    assert out["no_followup"] == 2
    assert alt.support(sequence, 50)["minimum"] == 6


def test_ten_share_totals_never_promote_below_minimum_to_executable():
    tape, m, fox, books = setup_direct()
    row = alt.direct(tape, m, fox, books, 10)
    totals = alt.trade_report([row])
    assert totals["signals"] == 1 and totals["above_floor"] == 0
    assert totals["delays"]["300"]["status"] == {"both": 1}
    assert totals["delays"]["300"]["stress_usd"] == pytest.approx(
        10 - 4.52 - 5.1 - 0.014
    )
    assert totals["delays"]["300"]["stress_high_fee_usd"] == pytest.approx(
        10 - 4.52 - 5.1 - 0.14
    )
    assert alt.trade_report([])["limit_net_usd"] is None


def test_unconfirmed_diagnosis_preserves_both_price_and_delay_filters():
    tape, market, fox, sequence = setup_direct()
    del tape[1900]
    assert not alt.direct(tape, market, fox, sequence, 10)
    first = alt.direct(tape, market, fox, sequence, 10, confirm=False)
    assert first["ref"] is None
    assert first["delays"]["300"]["status"] == "both"
    assert not alt.direct(
        tape, dict(market, strike_at=3010), fox, sequence, 10, confirm=False
    )


def test_endpoint_pair_can_hide_intermediate_missing_or_worse_books():
    tape, market, fox, books = setup_direct()

    def diagnostic():
        signal = alt.direct(tape, market, fox, books, 10)
        return signal["delays"]["300"]

    assert diagnostic()["status"] == "both"
    assert not diagnostic()["sampled_throughout"]
    for t in (3050, 3100, 3150):
        tape[t] = tape[3000]
    assert diagnostic()["sampled_throughout"]
    books[2] = book(3500, 3300, 0.61)
    assert not diagnostic()["sampled_throughout"]


def test_rest_collection_rotates_markets_stops_at_close_and_replays(
    tmp_path, monkeypatch
):
    import json
    from unittest.mock import MagicMock

    start = 1797716700
    now = start * 1000
    anchor = fox_api.Anchor(0, now)
    first = fox()
    second = dict(
        first,
        outcome=42,
        description=first["description"]
        .replace("5-minute round; ", "")
        .replace("2150", "2200"),
    )

    def public_post(url, **kwargs):
        assert url == fox_api.INFO
        request = kwargs["json"]
        if request["type"] == "outcomeMeta":
            body = dict(outcomes=[first, second])
        else:
            assert request["type"] == "l2Book"
            body = dict(coin=request["coin"], time=now - 10, levels=[[], []])
        return Mock(status_code=200, content=json.dumps(body).encode())

    def advance(_):
        nonlocal now
        now += 100000

    session = MagicMock()
    session.return_value.__enter__.return_value.post.side_effect = public_post
    monkeypatch.setattr(fox_api, "ROOT", tmp_path)
    monkeypatch.setattr(fox_api.requests, "Session", session)
    monkeypatch.setattr(fox_api.time, "sleep", advance)
    monkeypatch.setattr(fox_api.Anchor, "ms", lambda _: now)
    monkeypatch.setattr(fox_api, "calibrate", lambda: (anchor, []))
    fox_api.collect(start, anchor, rest=True)
    markets, books, residual = fox_api.read_fox(tmp_path / f"rest_{start}.json")
    assert len(markets) == 2 and residual == 0
    assert [len(books[oid]) for oid in (23, 42)] == [2, 1]


def test_adaptive_minimum_funds_whole_ten_lots_and_reprices_both_legs():
    tape, market, fox, books = setup_direct()
    market.update(minimum=5)
    signal = alt.direct(tape, market, fox, books, None)
    assert signal["shares"] == 20 and signal["minimum"]
    assert signal["visible_net"] == signal["limit_net"]
    assert signal["delays"]["300"]["stress"] == signal["limit_net"]
    assert alt.first([signal, dict(signal, shares=30, t=6000)]) == [signal]
    for b in books:
        b.up[0][0] = 0.18
    assert alt.direct(tape, market, fox, books, None)["shares"] == 60
    for quote in tape.values():
        quote["b"][5][:] = [[0.78, 43.56], [0.839, 20]]
    assert not alt.direct(tape, market, fox, books, None)
    for b in books:
        b.up[0][0] = 0.09
    assert not alt.direct(tape, market, fox, books, None)


def test_first_quote_holdout_keeps_unhedged_loss_and_disallows_better_prices():
    tape, market, fox, books = setup_direct()
    template = alt.direct(tape, market, fox, books, 50, confirm=False)
    entry = dict(template, t=alt.FORWARD_MS, minutes=15, venue="limitless")
    empty = {"status": "first_only", "stress": -12.5}
    miss = dict(entry, market="other", delays={lag: empty for lag in entry["delays"]})
    rows = [
        dict(entry, t=alt.FORWARD_MS - 1),
        dict(entry, minutes=5),
        dict(entry, venue="pm"),
        entry,
        miss,
    ]
    out = alt.forward(rows)
    assert out["signals"] == 2
    assert out["delays"]["300"]["at_limits_usd"] == pytest.approx(
        entry["limit_net"] - 12.5
    )
