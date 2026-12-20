import json
from hashlib import sha256
from pathlib import Path

import pytest

from operations.analysis import updown_control_prints as p


START = 1797723900
DUE = START * 1000 + 60200
MARKET = dict(
    start=START,
    end=START + 300,
    slug=f"btc-updown-5m-{START}",
    up="u",
    down="d",
    source=p.SOURCE,
    received_ms=START * 1000 + 200,
)
EVENT = dict(
    start=START,
    minutes=5,
    decision=dict(
        t=DUE - 200, side="up", pm_limit=0.42, status="observed", market=MARKET["slug"]
    ),
    at_limit_shares=48,
    trials={"200ms": {"status": "observed", "at_limit_shares": 21}},
)


def trade(at, qty=10, price=0.42, side="BUY", token="u", lag=10):
    return [DUE + at + lag, 0, [token, DUE + at, side, price, qty]]


def inspect(*trades, cap=False, after=True):
    rows = [trade(-500)]
    rows.extend(trades)
    if after:
        rows.append(trade(3000))
    rows.sort(key=lambda r: r[0])
    meta = dict(capped=cap, prints_capped=False, errors=[])
    feed = p.parse(rows, [MARKET], meta)
    return p.inspect(EVENT, MARKET, meta, feed["u"])


def test_token_direction_price_size_and_window_are_all_binding():
    result = inspect(
        trade(-1),
        trade(0, token="d"),
        trade(1, side="SELL"),
        trade(2, price=0.43),
        trade(3, qty=9),
        trade(2001),
    )
    assert not result["reported_single"]
    assert not result["checked_single"]
    assert result["checked_shares"] == 9
    assert result["visible_signal"] == 48 and result["visible_arrival"] == 21


def test_endpoint_is_reported_even_when_received_later_and_guarded_separately():
    x = inspect(trade(2000))
    assert x["reported_single"] and x["checked_single"]
    assert not x["inner_single"] and not x["received_single"]
    x = inspect(trade(0))
    assert x["checked_single"] and not x["inner_single"] and x["received_single"]
    x = inspect(trade(10, price=0.41, lag=100))
    assert x["checked_single"] and x["inner_single"]
    assert x["first"]["after_arrival_ms"] == 10
    assert x["first"]["received_after_arrival_ms"] == 110


def test_stale_future_and_discontinued_feed_do_not_confirm_checked_hits():
    for bad in (
        inspect(trade(150, lag=101)),
        inspect(trade(200, lag=-1)),
        inspect(trade(1000), cap=True),
        inspect(trade(100), after=False),
    ):
        assert bad["reported_single"] and not bad["checked_single"]
        assert bad["first"] is None
    meta = dict(capped=False, prints_capped=False, errors=[[DUE + 500]])
    rows = [trade(-500), trade(200), trade(3000)]
    rows[-1][1] = 1
    feed = p.parse(rows, [MARKET], meta)
    assert not p.inspect(EVENT, MARKET, meta, feed["u"])["checked_single"]


def test_cumulative_is_distinct_and_duplicate_rows_count_once():
    x = inspect(trade(100, 7), trade(100, 7), trade(200, 4, price=0.40))
    assert x["checked_shares"] == 11 and not x["checked_single"]
    assert x["duplicates"] == 1
    no = inspect(trade(10, 6), trade(10, 6))
    hit = inspect(trade(10, 11))
    r = p.summary([x, no, hit])
    assert r["modelled"] == 3 and r["covered"] == 3
    assert r["checked_single"] == 1 and r["small_only_ge10"] == 1
    assert r["median_visible_arrival"] == 21
    assert r["checked_shares"] == 28
    assert p.summary([])["modelled"] == 0


@pytest.mark.parametrize(
    "rows",
    [
        [trade(200), trade(100)],
        [trade(10, token="other")],
        [trade(0, side="BROKEN")],
        [trade(0, qty=0)],
    ],
)
def test_invalid_feed_is_rejected(rows):
    with pytest.raises(ValueError):
        p.parse(rows, [MARKET], {"errors": []})


def encode(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(obj).encode()
    path.write_bytes(raw)
    return sha256(raw).hexdigest()


def fixture(root: Path):
    stamp = str(START + 8)
    folder = root / "updown" / stamp
    trades = [trade(-300), trade(40), trade(2500)]
    prints = encode(folder / "btc.pm.prints", trades)
    pm = dict(
        prints=len(trades),
        errors=[],
        capped=False,
        prints_capped=False,
        prints_sha256=prints,
    )
    manifest = encode(folder / "btc.json", dict(markets=[MARKET], pm=pm))
    clock = encode(
        root / "updown_timing" / f"{stamp}.json",
        dict(start=int(stamp), until=START + 300, end_minus_anchor_ms=5),
    )
    return dict(
        complete=True,
        start=START,
        end=START + 300,
        shares=10,
        primary="200ms",
        inputs={stamp: dict(sha256=manifest, timing_sha256=clock)},
        events=[
            EVENT,
            dict(
                start=START,
                minutes=15,
                decision=dict(status="miss", market=f"btc-updown-15m-{START}"),
            ),
        ],
    )


def test_join_counts_only_modelled_buys_and_verifies_hashes(tmp_path):
    d = fixture(tmp_path)
    x = p.window(tmp_path, d, START, START + 300)
    assert x["5m"]["checked_single"] == 1
    assert x["15m"]["modelled"] == 0
    assert x["all"]["modelled"] == 1
    f = tmp_path / "updown" / str(START + 8) / "btc.pm.prints"
    f.write_text("[]")
    with pytest.raises(ValueError, match="print"):
        p.window(tmp_path, d, START, START + 300)


def test_clock_and_control_must_match(tmp_path):
    d = fixture(tmp_path)
    with pytest.raises(ValueError):
        p.window(tmp_path, dict(d, complete=False), START, START + 300)
    d["inputs"][str(START + 8)]["timing_sha256"] = "bad"
    with pytest.raises(ValueError):
        p.window(tmp_path, d, START, START + 300)


def test_a_missing_scheduled_decision_cannot_reduce_the_denominator(tmp_path):
    d = fixture(tmp_path)
    d["events"].pop()
    with pytest.raises(ValueError, match="scheduled"):
        p.window(tmp_path, d, START, START + 300)


def test_signal_must_be_in_the_frozen_original_window():
    late = dict(EVENT, decision=dict(EVENT["decision"], t=DUE + 2100))
    with pytest.raises(ValueError):
        p.inspect(late, MARKET, dict(capped=False, prints_capped=False, errors=[]), [])


def test_only_live_control_digest_matters(tmp_path, monkeypatch):
    archive = tmp_path / "repeat.json"
    monkeypatch.setattr(p, "REPEAT", archive)
    live = {"complete": True, "start": 1797732000}

    def replay(root, begin, end):
        assert root == p.ROOT and begin == 1797732000 and end == 1797735600
        return live

    monkeypatch.setattr(p.control, "analyse", replay)
    assert p.live_control() == live
    encode(archive, dict(live=live, unused=[123]))
    monkeypatch.setattr(p.control, "analyse", None)
    assert p.live_control() == live
