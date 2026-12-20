import json
import gzip
from hashlib import sha256
from decimal import Decimal

import pytest

from operations.analysis.updown_lm_stream import packet, listen


def test_tape_is_checked_on_parent_receipt_clock(tmp_path):
    from operations.analysis.updown_lm_stream import read_socket

    ns = 5_000_000_000
    raw = gzip.compress(b'[5100000000,"subscribe"]\n[5200000000,"system"]\n')
    f = tmp_path / "0.steady.json"
    info = dict(
        start=0, mode="steady", count=2, status="closed", sha256=sha256(raw).hexdigest()
    )
    f.write_text(json.dumps(info))
    f.with_suffix(".gz").write_bytes(raw)
    timing = dict(
        start=8, until=300, anchor=dict(utc_ms=8000, origin_ns=ns), applied_probes=[]
    )
    data, state = read_socket(f, timing)
    assert data == [[8100, "subscribe"], [8200, "system"]]
    assert state["count"] == 2 and state["status"] == "closed"
    f.write_text(json.dumps(dict(info, count=3)))
    with pytest.raises(ValueError, match="count"):
        read_socket(f, timing)
    f.with_suffix(".gz").write_bytes(b"invalid")
    with pytest.raises(ValueError, match="hash"):
        read_socket(f, timing)


SLUG = "btc-up-or-down-5-min-0"


def message(version=0):
    return dict(
        marketSlug=SLUG,
        timestamp="1970-01-01T00:00:01Z",
        version=version,
        orderbook=dict(
            tokenId="12",
            bids=[dict(price=0.4, size=2000000)],
            asks=[dict(price=0.6, size=10000000)],
        ),
    )


class Socket:
    def __init__(self):
        self.sent = []
        event = "42/markets," + json.dumps(["orderbookUpdate", message()])
        self.messages = iter(
            [
                "0{}",
                "40/markets,{}",
                "2",
                '42/markets,["system",{}]',
                event,
                event,
                "41/markets,",
            ]
        )

    def send(self, msg):
        self.sent.append(msg)

    def recv(self, timeout):
        return next(self.messages)


def test_public_snapshot_subscription_and_repeat():
    ws = Socket()
    frames = list(listen(ws, [SLUG], 1000, False, lambda: 100))
    assert ws.sent[0] == "40/markets,"
    assert json.loads(ws.sent[1].split(",", 1)[1]) == [
        "subscribe_market_prices",
        dict(marketSlugs=[SLUG]),
    ]
    assert ws.sent[2:] == ["3"]
    assert frames[0][1] == "subscribe"
    assert frames[1][1] == "system"
    assert frames[2][1:] == ["book", SLUG, "12", 0, 1000, [(0.6, 10)], [(0.4, 2)]]
    assert frames[3] == frames[2]


def test_reject_wrong_slug_crossed_and_invalid_version():
    for bad in [
        dict(marketSlug="wrong"),
        dict(version=True),
        dict(version=-1),
        dict(timestamp=None),
    ]:
        with pytest.raises(ValueError):
            packet({**message(), **bad}, [SLUG])
    m = message()
    m["orderbook"]["asks"][0]["price"] = 0.3
    with pytest.raises(ValueError, match="crossed"):
        packet(m, [SLUG])


def test_refresh_counts_subscription_separately_and_rejects_crossed():
    ws = Socket()
    m = message()
    m["orderbook"]["asks"][0]["price"] = 0.4
    ws.messages = iter(
        [
            "0{}",
            "40/markets,{}",
            "42/markets," + json.dumps(["orderbookUpdate", m]),
            "2",
            "41/markets,",
        ]
    )
    times = iter(range(0, 60_000_000_000, 1_000_000_000))
    frames = list(listen(ws, [SLUG], 40_000_000_000, True, lambda: next(times)))
    assert [f[1] for f in frames] == ["subscribe", "crossed", "subscribe"]
    assert ws.sent[-1] == ws.sent[1]


def test_extension_runs_36_blocks_and_stops_on_error_or_storage_limit(
    monkeypatch, tmp_path
):
    import operations.analysis.updown_lm_stream as stream

    class Clock:
        def ms(self):
            return 1797720000000

    calls = []

    def stub(start, ref, repeat):
        calls.append((start, repeat))
        return "closed"

    monkeypatch.setattr(stream, "record", stub)
    monkeypatch.setattr(stream, "DATA", tmp_path)
    monkeypatch.setattr(stream, "anchor", Clock)
    monkeypatch.setattr(stream.time, "sleep", lambda s: None)
    stream.capture(extend=True)
    assert sorted(calls) == [
        (t, r) for t in range(1797720300, 1797731100, 300) for r in (False, True)
    ]
    monkeypatch.setattr(stream, "record", lambda *args: "rejected")
    with pytest.raises(ValueError, match="rejected"):
        stream.capture(extend=True)
    monkeypatch.setattr(stream, "MAX_TOTAL", stream.CAP)
    with pytest.raises(ValueError, match="size"):
        stream.capture(extend=True)


def test_version_advances_are_required_after_resubscription():
    from operations.analysis.updown_lm_stream import socket_books

    market = dict(slug=SLUG, up="12")

    def update(t, v):
        return [t, "book", SLUG, "12", v, t - 20, [[0.4, 20]], [[0.39, 5]]]

    rows = [
        [990, "subscribe"],
        update(1000, 0),
        update(1010, 8),
        [1020, "subscribe"],
        update(1030, 8),
        update(1040, 7),
        update(1050, 9),
        [1060, "crossed", SLUG],
    ]
    strict, diag, counts = socket_books(rows, market, "A")
    assert (
        counts["repeated"] == 1 and counts["reversed"] == 1 and counts["fallback"] == 1
    )
    assert [b.receipt for t, b in strict if b] == [1010, 1050]
    assert [b.receipt for t, b in diag if b] == [1000, 1010, 1030, 1050]
    assert strict[-1] == (1060, None) and (1020, None) in strict
    with pytest.raises(ValueError, match="token"):
        socket_books(rows, dict(market, up="99"), "A")


def test_ten_share_limit_counts_both_buy_sides_without_lookahead():
    from operations.analysis.updown_lm_stream import coverage
    from operations.analysis.updown_prints import Book

    def level(p, q=10):
        return [(Decimal(p), Decimal(q))]

    rest = [
        Book(t - 10, t, "A", level(".60"), level(".50"))
        for t in (1000, 1100, 1200, 1300)
    ]
    ws = Book(1025, 1050, "A", level(".59"), level(".51", 6))
    result = coverage(rest, [(1050, ws), (1150, None)], 500)
    assert result["sides_10"] == 8
    assert result["compared_10"] == 2
    assert result["full_10"] == 1
    assert result["visible_quantity"] == 16
    assert result["partial_10"] == 1
    assert result["paired_books"] == 1
    assert result["paired_two_sided"] == 1
    assert result["identical_top8"] == 0
    assert result["same_best"] == 0
    assert coverage(rest, [(1050, ws)], 25)["compared_10"] == 0
    single = Book(1025, 1050, "A", level(".59"), [])
    pair = coverage([single], [(1050, single)], 500)
    assert pair["identical_top8"] == 1 and pair["paired_two_sided"] == 0
    assert pair["full_10"] == 1 and pair["same_best"] == 0


def test_fresh_receipt_cannot_rescue_old_or_future_book():
    from operations.analysis.updown_lm_stream import coverage
    from operations.analysis.updown_prints import Book

    y = [(Decimal(".6"), Decimal(11))]
    rest = [Book(1080, 1100, "A", y, [])]
    for t in (599, 1099):
        assert (
            coverage(rest, [(1090, Book(t, 1090, "A", y, []))], 500)["compared_10"] == 0
        )


def test_signal_uses_mirrored_bids_before_each_deadline():
    from operations.analysis.updown_lm_stream import signal_depth
    from operations.analysis.updown_prints import Book

    a = [(Decimal(".60"), Decimal(7)), (Decimal(".62"), Decimal(8))]
    b = [(Decimal(".51"), Decimal(9)), (Decimal(".5"), Decimal(12))]
    track = [
        (995, Book(990, 995, "A", a, b)),
        (1749, None),
        (1751, Book(1751, 1751, "A", a, b)),
    ]
    case = dict(
        t=1000,
        release_ms=750,
        recheck_receipt_ms=1000,
        hedge_side="Down",
        dex_limit=0.50,
    )
    assert signal_depth(track, case, 500) == [21, None, 21]
    assert signal_depth(track, dict(case, dex_limit=0.49), 500) == [9, None, 9]
    assert signal_depth(track, dict(case, hedge_side="Up", dex_limit=0.61), 500) == [
        7,
        None,
        7,
    ]
    assert signal_depth(track, dict(case, hedge_side="Up", dex_limit=0.59), 500) == [
        0,
        None,
        0,
    ]


def test_signal_batches_bound_to_parent_stamps_and_hashed_manifests(tmp_path):
    from operations.analysis.updown_lm_stream import read_signals, START

    stamps = [START + offset for offset in (78, 308, 608)]
    inputs = {}
    timing = tmp_path / "updown_timing"
    timing.mkdir()
    for stamp in stamps:
        (timing / f"{stamp}.json").write_text(
            json.dumps(
                dict(start=stamp, until=(stamp // 300 + 1) * 300, end_minus_anchor_ms=0)
            )
        )
        for venue in ("updown", "updown_limitless/rest"):
            key = f"{venue}/{stamp}/btc.json"
            target = tmp_path / key
            target.parent.mkdir(parents=True)
            target.write_bytes(b"{}")
            inputs[key] = dict(manifest=sha256(b"{}").hexdigest(), capped=False)
    case = dict(block=stamps[0], market="btc-updown-5m-1797716700", t=stamps[0] * 1000)
    summary = dict(stamps=stamps, valid=stamps, cases=[case], inputs=inputs)
    directory = tmp_path / "signals"
    directory.mkdir()
    batch = directory / "00.json"
    batch.write_text(json.dumps(summary))
    cases, hashes = read_signals(directory, tmp_path)
    assert list(cases) == [case]
    assert hashes == {"00.json": sha256(batch.read_bytes()).hexdigest()}
    target.write_bytes(b"changed")
    with pytest.raises(ValueError, match="manifest"):
        read_signals(directory, tmp_path)
    batch.write_text(json.dumps(dict(summary, stamps=stamps[:2])))
    with pytest.raises(ValueError, match="batch"):
        read_signals(directory, tmp_path)


def test_focus_reports_raw_conflict_and_elapsed_time_after_gap(tmp_path):
    from operations.analysis.updown_lm_stream import focus_case
    from operations.analysis.updown_prints import Book

    t = 910000
    slug = "btc-up-or-down-5-min-900"
    signal = dict(
        t=t,
        block=908,
        side="up",
        pm_limit=0.22,
        market="btc-updown-5m-900",
        hedge_side="Down",
        dex_limit=0.5,
    )
    pm = tmp_path / "updown/908"
    pm.mkdir(parents=True)
    body = [
        [ts, 0, [["3", ts - 10, [[0.22, 100]], [[0.21, 30]]]]]
        for ts in (t - 5, t + 192, t + 255)
    ]
    data = gzip.compress("".join(json.dumps(b) + "\n" for b in body).encode())
    (pm / "btc.pm.gz").write_bytes(data)
    report = dict(sha256=sha256(data).hexdigest(), rows=3, errors=[], capped=False)
    (pm / "btc.json").write_text(
        json.dumps(dict(markets=[dict(slug=signal["market"], up="3")], pm=report))
    )
    observed = [
        Book(at - 15, at, "908", [], [(Decimal(".5"), Decimal(10))])
        for at in (t - 260, t - 5, t + 230)
    ]
    ws = {
        "refresh": [
            [t - 20, "book", slug, "1", 10, t - 25, [[0.6, 5]], [[0.5, 12]]],
            [t - 10, "book", slug, "1", 0, t - 15, [[0.6, 20]], [[0.4, 8]]],
        ]
    }
    detail = focus_case(tmp_path, signal, dict(slug=slug), observed, [t - 80], ws)
    assert detail["rest_limit_run"]["observations"] == 2
    assert detail["rest_limit_run"]["first_ms"] == -5
    assert detail["rest_limit_run"]["levels"] == [(0.5, 10.0)]
    assert detail["pm"][0]["source_ms"] == -15 and detail["pm"][1]["depth"] == 100
    assert detail["pm"][0]["age_ms"] == 15
    assert detail["refresh"]["before"][-1]["version"] == 0
    assert detail["refresh"]["before"][-1]["depth"] == 0
    assert detail["refresh"]["before"][-1]["price"] == 0.6
    up = dict(signal, hedge_side="Up", dex_limit=0.65)
    book = [
        (Decimal(".6"), Decimal(2)),
        (Decimal(".65"), Decimal(9)),
        (Decimal(".7"), Decimal(45)),
    ]
    valid = [b._replace(asks=book) for b in observed]
    valid[-1] = valid[-1]._replace(asks=book[:1])
    detail = focus_case(tmp_path, up, dict(slug=slug), valid, [], ws)
    assert detail["rest_limit_run"]["levels"] == [(0.6, 2), (0.65, 9)]
    assert detail["rest_limit_run"]["observations"] == 2
    assert detail["rest_limit_run"]["last_ms"] == -5


def test_snapshot_stress_uses_actual_outcomes_pm_cost_and_ws_levels_once():
    from operations.analysis.updown_lm_stream import snapshot_stress

    case = dict(
        side="down",
        hedge_side="Up",
        shares=10,
        quantity=10,
        pm_cost=3.00295,
        dex_cost=3.42682,
        dex_limit=0.358,
        release_ms=750,
        recheck_receipt_ms=1025,
    )
    market = dict(minimum=None, rate=0.05, minimum_notional=0.0001)
    row = dict(receipt_ms=812, source_ms=804, version=17, levels=[(0.259, 2)])
    audit = dict(pm="Up", lm="Up", market_status="RESOLVED", pm_closed=True)
    stress = snapshot_stress(case, market, row, audit)
    assert stress["http_net_usd"] == 3.57023
    assert stress["ws_net_usd"] == -1.54014
    assert stress["ws_cost_usd"] == 0.53719
    assert stress["delta_usd"] == -5.11037
    assert (
        snapshot_stress(case, market, row, dict(audit, pm="Down", lm="Down"))[
            "ws_net_usd"
        ]
        == 6.45986
    )
    with pytest.raises(ValueError):
        snapshot_stress(case, market, dict(row, receipt_ms=1120), audit)
    for bad in (dict(levels=[]), dict(version=0), dict(source_ms=900)):
        with pytest.raises(ValueError):
            snapshot_stress(case, market, dict(row, **bad), audit)
    with pytest.raises(ValueError):
        snapshot_stress(case, market, row, dict(audit, pm_closed=False))


def test_ladder_stress_uses_the_same_levels_through_http_recheck():
    from operations.analysis.updown_lm_stream import ladder_stress

    case = dict(
        side="down",
        hedge_side="Up",
        shares=10,
        pm_cost=2.79855,
        dex_cost=2.69415,
        dex_limit=0.277,
        recheck_receipt_ms=1029,
    )
    market = dict(minimum=None, rate=0.05, minimum_notional=0.0001)
    run = dict(last_ms=8302, levels=[(0.224, 2), (0.244, 2), (0.277, 60)])
    audit = dict(pm="Up", lm="Up")
    result = ladder_stress(case, market, run, audit)
    assert [z["shares"] for z in result["stages"]] == [2, 4, 10]
    assert [z["net_usd"] for z in result["stages"]] == [-1.26393, 0.2296, 4.5073]
    with pytest.raises(ValueError):
        ladder_stress(case, market, dict(run, last_ms=1000), audit)


def test_overlap_checks_final_trades_and_market_identity(tmp_path):
    from operations.analysis.updown_lm_stream import analyse

    start = 900
    t = 910000
    slug = f"btc-up-or-down-5-min-{start}"
    market = dict(
        slug=slug,
        up="1",
        down="2",
        start=start,
        end=1200,
        strike_text="44000",
        source="https://data.chain.link/streams/btc-usd-twap-60s-streams",
        external_slug="btc-updown-5m-900",
    )
    root = tmp_path / "updown_limitless"
    path = root / "rest" / "908"
    path.mkdir(parents=True)

    def store(p, data):
        p.write_text(json.dumps(data))

    def tape(p, body):
        data = gzip.compress("".join(json.dumps(b) + "\n" for b in body).encode())
        p.write_bytes(data)
        return sha256(data).hexdigest()

    (tmp_path / "updown_timing").mkdir()
    store(
        tmp_path / "updown_timing/908.json",
        dict(
            start=908,
            until=1200,
            end_minus_anchor_ms=0,
            anchor=dict(origin_ns=0, utc_ms=0),
            applied_probes=[],
        ),
    )
    for mode in ("steady", "refresh"):
        socket = [
            [t * 10**6, "subscribe"],
            [(t + 10) * 10**6, "book", slug, "1", 1, t, [[0.6, 20]], [[0.5, 10]]],
        ]
        h = tape(tmp_path / f"900.{mode}.gz", socket)
        store(
            tmp_path / f"900.{mode}.json",
            dict(start=900, mode=mode, count=2, status="closed", sha256=h),
        )
    rest = [
        [
            t + 30,
            0,
            [
                ["1", None, [[0.6, 20]], [[0.5, 10]], t + 15, t + 30],
                ["2", None, [[0.5, 10]], [[0.4, 20]], t + 15, t + 30],
            ],
        ]
    ]

    def write_rest():
        h = tape(path / "btc.limitless.gz", rest)
        store(
            path / "btc.json",
            dict(
                markets=[market],
                limitless=dict(
                    transport="rest", errors=[], rows=1, sha256=h, capped=False
                ),
            ),
        )

    write_rest()
    store(
        root / f"{slug}.audit.json",
        dict(
            slug=slug,
            total=1,
            trades=[[t, "Up", "Buy", 0.6, 1]],
            exact_tokens_and_source=True,
            pm_closed=False,
            market_status="FUNDED",
            lm_strike="44000",
        ),
    )
    case = dict(
        market=market["external_slug"],
        block=908,
        t=t + 35,
        status="pair",
        ordered_strikes=False,
        lm_strike=market["strike_text"],
        dex_limit=0.50,
        hedge_side="Down",
        release_ms=750,
        initial_lm_depth=10,
        rechecked_lm_depth=10,
        recheck_receipt_ms=900,
    )
    other = dict(case, market="btc-updown-5m-600", block=608, ordered_strikes=True)
    result = analyse(tmp_path, tmp_path, (case, other))
    assert result["ten"]["steady"]["full_10"] == 2
    assert result["ten"]["steady"]["same_best"] == 1
    assert result["ten_by_duration"]["5m"]["steady"]["full_10"] == 2
    assert result["signals"][case["market"]]["steady"] == [10, None, None]
    assert result["signals"][other["market"]]["covered"] is False
    assert result["by_strike"]["unordered"]["covered"] == 1
    assert result["by_strike"]["ordered"]["covered"] == 0
    assert result["by_strike"]["unordered"]["steady"]["full"] == [1, 0, 0]
    assert result["by_strike"]["unordered"]["steady"]["known"] == [1, 0, 0]
    assert result["prints"]["rest"]["prints"] == 0
    assert result["public"]["5m"]["shares"] == 0
    audit = root / f"{slug}.audit.json"
    complete = dict(
        json.loads(audit.read_text()),
        pm_closed=True,
        market_status="RESOLVED",
        total=3,
        trades=[
            [t - 30000, "Up", "Buy", 0.6, 6],
            [t, "Down", "Buy", 0.5, 10.9],
            [t + 2000, "Up", "Sell", 0.50, 6],
        ],
    )
    store(audit, complete)
    local = analyse(tmp_path, tmp_path)
    assert local["prints"]["rest"]["prints"] == 2
    assert local["public"]["5m"] == dict(
        shares=16.9, prints=2, buys=1, buys_ge10=1, buy_shares=10.9, prints_ge10=1
    )
    rest[0][2][1][0] = "wrong"
    write_rest()
    with pytest.raises(ValueError, match="tokens"):
        analyse(tmp_path, tmp_path)
