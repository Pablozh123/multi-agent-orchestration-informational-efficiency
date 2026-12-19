import json
from types import SimpleNamespace

import pytest

from operations.analysis import updown_cex_hedge as c


def fixture(venue):
    if venue == "okx":
        return {
            "code": "0",
            "data": [
                dict(
                    instId="BTC-USDT-SWAP",
                    ctValCcy="BTC",
                    state="live",
                    ctType="linear",
                    settleCcy="USDT",
                    ctVal="0.01",
                    lotSz=".01",
                    minSz=".01",
                    tickSz=".1",
                )
            ],
        }
    return {
        "symbols": [
            dict(
                symbol="BTCUSDT",
                quoteAsset="USDT",
                contractType="PERPETUAL",
                status="TRADING",
                filters=[
                    dict(filterType="LOT_SIZE", minQty=".001", stepSize=".001"),
                    dict(filterType="MIN_NOTIONAL", notional="100"),
                    dict(filterType="PRICE_FILTER", tickSize=".1"),
                ],
            )
        ]
    }


def book(venue):
    d = dict(bids=[["44000.1", "1"]], asks=[["44000.2", "2"]])
    if venue == "okx":
        return {"code": "0", "data": [dict(d, ts="1797700000000")]}
    return dict(d, T=1797700000000)


@pytest.mark.parametrize("venue", ["binance", "okx"])
def test_public_mock_only(venue):
    def get(url, **kw):
        assert url.startswith("https://") and kw["allow_redirects"] is False
        item = (
            fixture(venue)
            if "instruments" in url or "exchangeInfo" in url
            else book(venue)
        )
        return SimpleNamespace(status_code=200, content=json.dumps(item).encode())

    terms = c.terms(venue, c.public(get, venue, "terms"))
    t, b, a = c.quote(venue, c.public(get, venue, "depth"), terms)
    assert t == 1797700000000
    assert b == [[44000.1, terms["unit"]]] and a == [[44000.2, terms["unit"] * 2]]


@pytest.mark.parametrize("bad", ["0", "NaN", "44000.2", "44000.3"])
def test_no_invalid_or_crossed_books(bad):
    d = book("binance")
    d["bids"][0][0] = bad
    with pytest.raises(ValueError):
        c.quote("binance", d, c.terms("binance", fixture("binance")))


def test_no_wrong_markets_or_redirects():
    d = fixture("okx")
    d["data"][0]["instId"] = "ETH-USDT-SWAP"
    with pytest.raises(ValueError):
        c.terms("okx", d)
    with pytest.raises(ValueError):
        c.public(lambda url, **kw: SimpleNamespace(status_code=302), "okx", "depth")
    with pytest.raises(KeyError):
        c.public(lambda: None, "binance", "orders")


def b(t, mid=44000, delay=90, qty=1, age=40):
    return c.Frame(t, t + delay, t + delay - age, [[mid - 1, qty]], [[mid + 1, qty]])


def test_choice_has_no_lookahead_and_cannot_retry_stale_first_request():
    tape = [b(10), b(150), b(250, age=150), b(400)]
    assert c.at(tape, 200) == tape[0]
    assert c.at(tape, 99) is None
    assert c.at(tape, 1600) is None
    assert c.next_book(tape, 105) == tape[1]
    assert c.next_book(tape, 210) is None
    assert c.next_book(tape, 401) is None
    assert c.next_book([b(101, delay=501)], 100) is None
    assert c.next_book([b(101, age=-10)], 100) is None
    assert c.next_book([b(1101)], 100) is None


def test_actual_lot_rounding_and_walk():
    bn = c.terms("binance", fixture("binance"))
    ok = c.terms("okx", fixture("okx"))
    assert c.size(bn, 44000, 10) == 0.003
    assert c.size(ok, 44000, 10) == 0.0003
    assert c.size(ok, 50000, 10) == 0.0002
    assert c.walk([[50000, 0.0001], [50002, 0.0003]], 0.0002) == pytest.approx(50001)
    assert c.walk([[50000, 0.0001]], 0.0002) is None


@pytest.mark.parametrize(
    ("side", "entry", "exit_", "payout"),
    [("up", 43999, 43901, 0), ("down", 44001, 43899, 10)],
)
def test_full_round_trip_prices_and_two_fees(side, entry, exit_, payout):
    terms = c.terms("okx", fixture("okx"))
    case = dict(t=1000, end_ms=6000, side=side, pm_cost=3, winner="Down")
    tape = [b(850), b(3000), b(6100, 43900)]
    r = c.hedge(case, tape, terms, 2000, 10)
    assert r["status"] == "both"
    fee = 0.0003 * (entry + exit_) * 0.0005
    gross = 0.0003 * (exit_ - entry) * (1 if side == "down" else -1)
    assert r["fee_usdt"] == pytest.approx(fee, abs=1e-8)
    assert r["net_usdt"] == pytest.approx(gross - fee, abs=1e-8)
    assert r["combined_at_par"] == pytest.approx(payout - 3 + gross - fee, abs=1e-8)
    assert r["entry_price"] == entry and r["exit_price"] == exit_
    assert r["entry_book"]["bid"] == [43999, 1]
    assert r["exit_book"]["ask"] == [43901, 1]
    assert r["entry_book"]["exchange_ms"] == 3050
    assert r["exit_book"]["receipt_ms"] == 6190
    assert r["break_even_bp"] > 10


def test_failing_depth_is_not_a_zero_cost_hedge():
    terms = c.terms("okx", fixture("okx"))
    case = dict(t=1000, end_ms=6000, side="up", pm_cost=3, winner="Down")
    assert (
        c.hedge(case, [b(850), b(3000, qty=0.0001), b(6100)], terms, 2000, 10)["status"]
        == "entry_depth"
    )
    assert c.hedge(case, [b(850), b(3000)], terms, 2000, 10)["status"] == "exit_unknown"
    assert (
        c.hedge(dict(case, end_ms=3100), [b(850), b(3000, delay=100)], terms, 2000, 10)[
            "status"
        ]
        == "too_late"
    )


def test_basis_requires_full_coverage_and_cannot_see_later_quotes():
    tape = [
        b(t - 95, mid=44000 if t <= 30_000 else 44100) for t in range(0, 66000, 500)
    ]
    tape.append(b(66010, mid=42000))
    x = c.basis(tape, 0, 66000, 44090, 44080)
    assert x["direction"] == "Up" and x["twap_side"] == "Down"
    assert x["close_mid"] == 44100 and x["observations"] == 60
    partial = c.basis(tape[28:], 0, 66000, 44090, 44080)
    assert partial["direction"] is None and partial["twap_side"] is None


def test_funding_selects_public_realized_timestamps_only():
    def get(url, **kw):
        assert "funding" in url and kw["allow_redirects"] is False
        row = {
            "instId": "BTC-USDT-SWAP",
            "symbol": "BTCUSDT",
            "fundingTime": "1797700000000",
        }
        raw = {"code": "0", "data": [row]} if "okx" in url else [row]
        return SimpleNamespace(status_code=200, content=json.dumps(raw).encode())

    for venue in c.PUBLIC:
        assert c.public(get, venue, "funding") == {"events": [1797700000000]}
    with pytest.raises(ValueError):
        c.public(
            lambda *a, **kw: SimpleNamespace(status_code=200, content=b"[]"),
            "binance",
            "funding",
        )


def test_reject_foreign_contract_multiplier():
    data = fixture("okx")
    data["data"][0]["ctMult"] = "10"
    with pytest.raises(ValueError):
        c.terms("okx", data)


def test_receipts_reclocked_without_touching_exchange_stamp_and_strict_hash(tmp_path):
    from hashlib import sha256

    path = tmp_path / "okx.jsonl"
    t = 1797700000000
    raw = (json.dumps([t, t + 95, t + 80, [[43000, 1]], [[43001, 1]]]) + "\n").encode()
    path.write_bytes(raw)
    anchor = dict(utc_ms=t - 1.0, origin_ns=0)
    meta = dict(
        count=1,
        sha256=sha256(raw).hexdigest(),
        venue="okx",
        anchor=anchor,
        until=t + 200,
    )
    pts = [dict(available_ns=1_000_000, anchor=dict(origin_ns=0, utc_ms=t + 9.0))]
    obs = c.read_books(tmp_path, meta, pts)
    assert (
        obs[0].asked == t + 10 and obs[0].received == t + 105 and obs[0].stamp == t + 80
    )
    path.write_bytes(raw + b"\n")
    with pytest.raises(ValueError):
        c.read_books(tmp_path, meta, pts)


def test_summary_does_not_impute_unobserved_hedges():
    case = dict(t=1000, end_ms=6000, side="up", pm_cost=3, winner="Down")
    trades = [
        c.hedge(
            case, [b(850), b(3000), b(6100)], c.terms("okx", fixture("okx")), 2000, 10
        )
    ]
    stats = c.totals(trades + [dict(status="exit_unknown")])
    assert stats["resolved_pairs"] == 1 and stats["statuses"]["exit_unknown"] == 1
    assert stats["pm_losses"] == 1 and stats["rescued"] == 0
    assert stats["perp_on_losses_usdt"] < 0 and stats["lessened"] == 0
    assert c.totals([])["perp_on_losses_usdt"] is None
    assert stats["combined_at_par"] < stats["bare_pm_usd"] == -3
    assert c.totals([dict(status="exit_unknown")])["net_usdt"] is None


def test_load_settlements_checks_identity_and_binary_outcome(tmp_path):
    p = tmp_path / "btc-up-or-down-5-min-300.audit.json"
    row = dict(
        market_status="RESOLVED",
        pm_closed=True,
        pm="Up",
        lm="Up",
        exact_tokens_and_source=True,
        slug="btc-up-or-down-5-min-300",
        pm_strike=100.1,
        pm_final=100.1,
    )
    m = dict(slug="btc-updown-5m-300", strike=100.1)
    assert c.settled(tmp_path, m) is None
    p.write_text(json.dumps(row))
    assert c.settled(tmp_path, m)["winner"] == "Up"
    for changes in (
        dict(pm_final=99),
        dict(slug="foreign"),
        dict(pm_strike=100),
        dict(pm_closed=False),
    ):
        p.write_text(json.dumps(dict(row, **changes)))
        with pytest.raises(ValueError):
            c.settled(tmp_path, m)


def test_snapshot_summary_includes_flat_and_missing_cases():
    tape = [b(t - 95, mid=44000 if t < 31000 else 44100) for t in range(0, 68000, 500)]
    markets = {
        "x": dict(start_ms=0, end_ms=66000, winner="Up", strike=44010, final=44080)
    }
    cases = [
        dict(t=1300, side="down", pm_cost=4, market="x"),
        dict(t=1300, side="down", market="x", status="unknown_pm"),
    ]
    r = c.compare(tape, c.terms("okx", fixture("okx")), markets, cases)
    assert r["basis"]["directions"] == 1
    assert r["basis"]["disagreements"] == 0
    assert r["summary"]["2000ms_10"]["resolved_pairs"] == 1
    assert len(r["scenarios"]) == 1
    assert r["summary"]["600ms_1000"]["pm_losses"] == 1


def test_control_only_first_two_sided_opportunity_and_no_backfilling():
    m = dict(start=0, slug="m", up="a", down="b")
    up = (4.1, 0.41, 0, None, 59990, [[0.41, 10]], [0.4, 1])
    down = (6.1, 0.61, 0, None, 59990, [[0.61, 10]], [0.6, 2])
    tape = {
        59950: {"a": up, "b": down},
        60000: {"a": up, "b": (*down[:-1], None)},
        60050: {"a": up, "b": down},
        60100: {"a": up, "b": down},
        60250: {"a": (4.2, 0.42, 0, None, 60240, [[0.42, 10]], [0.4, 2])},
        60300: {"a": up},
    }
    r = c.control_case(tape, m)
    assert r["status"] == "miss" and r["t"] == 60050 and r["side"] == "up"
    assert "pm_cost" not in r
    tape[60250]["a"] = up
    assert c.control_case(tape, m)["pm_cost"] == 4.1
    assert c.control_case({62000: tape[60050]}, m)["status"] == "no_pair"


def test_later_blocks_do_not_change_completed_capture(monkeypatch, tmp_path):
    monkeypatch.setattr(c, "eligible_blocks", lambda _: {0, 300, 600, 900})

    def read(path, venue, markets, tape, sources, offset, isolate):
        sources[path.as_posix()] = dict(sha256=path.parent.name)

    monkeypatch.setattr(c, "read_block", read)
    result = c.signals(tmp_path, 320000, 990000)
    assert sorted(result["source_hashes"].values()) == ["300", "300", "600", "600"]
