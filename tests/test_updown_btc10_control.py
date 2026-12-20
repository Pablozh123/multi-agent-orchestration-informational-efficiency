from datetime import datetime, timezone
import json

import pytest

from operations.analysis import updown_btc10_control as c
from operations.analysis.updown_cex_hedge import control_case
from operations.analysis.updown_pairs import ask


def market(start=0, minutes=5):
    return dict(
        start=start,
        end=start + 60 * minutes,
        slug=f"btc-updown-{minutes}m-{start}",
        venue="pm",
        minimum=5,
        rate=0.05,
        up="u",
        down="d",
        strike=40000.0,
    )


def quote(levels, t, session=1):
    cost, limit = ask(market(), levels, 10) or (None, None)
    return cost, limit, session, None, t - 10, levels, [0.05, 3]


def books(start=0):
    t = start * 1000 + 60000
    return {
        t: {"u": quote([[0.4, 30]], t), "d": quote([[0.6, 40]], t)},
        t + 150: {"u": quote([[0.41, 30]], t + 150)},
        t + 200: {"u": quote([[0.38, 6], [0.40, 8]], t + 200)},
        t + 350: {"u": quote([[0.39, 30]], t + 350, session=2)},
        t + 500: {"u": quote([[0.39, 30]], t + 500)},
        t + 1000: {"u": quote([[0.4, 30]], t + 1000)},
    }


def test_keeps_control_case_frozen_and_only_varies_execution():
    tape = books()
    event = c.observe(tape, market())
    assert event["decision"] == control_case(tape, market())
    assert event["decision"]["t"] == 60000
    assert event["decision"]["side"] == "up"
    assert event["max_cost_usd"] == 4.12
    assert event["quotes"]["up"]["receipt_ms"] == 59990
    assert event["quotes"]["down"]["top_ask"] == [0.6, 40]
    assert event["quotes"]["down"]["top_bid"] == [0.05, 3]
    r = event["trials"]
    assert r["200ms"]["status"] == "observed"
    assert r["200ms"]["at_limit_shares"] == 14
    assert r["200ms"]["cost_usd"] == event["decision"]["pm_cost"]
    assert r["200ms"]["fee_usd"] == pytest.approx(
        6 * 0.05 * 0.38 * 0.62 + 4 * 0.05 * 0.4 * 0.6
    )
    assert r["200ms_half"]["status"] == "miss"
    assert r["150ms"]["status"] == "miss"
    assert r["350ms"]["status"] == "unknown_pm"
    assert r["500ms"]["status"] == "observed"
    assert r["1000ms"]["cost_usd"] == 4.12


def test_no_new_decision_on_missing_price_or_rejected_notional():
    tape = books()
    tape[60200] = {"u": quote([[0.04, 30]], 60200)}
    r = c.observe(tape, market())
    assert r["trials"]["200ms"]["status"] == "unknown_pm"
    assert r["trials"]["500ms"]["status"] == "observed"
    tape[60000].pop("d")
    tape[62000] = books()[60000]
    assert c.observe(tape, market())["decision"]["status"] == "no_pair"


def row(t, winner="Up", status="observed"):
    r = c.observe(books(t), market(t))
    r["settlement"] = {"winner": winner} if winner else None
    r["trials"]["200ms"]["status"] = status
    return r


def test_every_slot_counts_including_misses_and_no_decision():
    a = c.observe({}, market(1800))
    a["settlement"] = {"winner": "Up"}
    rows = [
        row(0),
        row(300),
        row(900, "Down"),
        row(1200, status="miss"),
        row(1500, status="unknown_pm"),
        a,
    ]
    s = c.summary(rows, "200ms")
    cost = rows[0]["decision"]["pm_cost"]
    assert s["scheduled"] == 6 and s["decisions"] == 5
    assert s["statuses"] == {"observed": 3, "unknown_pm": 1, "miss": 1, "no_pair": 1}
    assert s["wins"] == 2 and s["losses"] == 1
    assert s["cost_usd"] == pytest.approx(3 * cost)
    assert s["payout_usd"] == 20
    assert s["net_usd"] == pytest.approx(20 - 3 * cost)
    assert s["per_market_usd"] == pytest.approx((20 - 3 * cost) / 6)
    assert s["at_limit_net_usd"] == pytest.approx(20 - 3 * 4.12)
    assert s["unknown_charged_net_usd"] == pytest.approx(20 - 3 * cost - 4.12)
    assert s["drop_best_win_net_usd"] == pytest.approx(10 - 2 * cost)
    assert s["drop_best_quarter_net_usd"] == pytest.approx(-cost)


def test_pending_resolution_is_neither_a_loss_nor_a_win():
    a = row(0, None)
    s = c.summary([a], "200ms")
    assert s["wins"] == s["losses"] == 0
    assert s["unsettled"] == 1
    assert s["net_usd"] == 0
    assert s["unknown_charged_net_usd"] == -4.12


def test_frozen_window_and_schedule():
    assert c.BEGIN == int(
        datetime(2026, 12, 19, 23, 45, tzinfo=timezone.utc).timestamp()
    )
    assert c.END == int(datetime(2026, 12, 20, 1, 45, tzinfo=timezone.utc).timestamp())


def setup_blocks(root, stamps):
    (root / "updown_timing").mkdir()
    for t in stamps:
        f = root / "updown_timing" / f"{t}.json"
        f.write_text(
            json.dumps(dict(start=t, until=(t // 300 + 1) * 300, end_minus_anchor_ms=0))
        )
        path = root / "updown" / str(t) / "btc.json"
        path.parent.mkdir(parents=True)
        path.write_text("{}")


def fake_block(path, venue, market_map, tape, sources, offset):
    start = int(path.parent.name) // 300 * 300
    assert c.BEGIN <= start < c.END and offset == 0
    for mins in (5, 15):
        m = market(start if mins == 5 else start // 900 * 900, mins)
        market_map[str(mins)] = m
    tape[10].update(books(start))
    sources[path.as_posix()] = {"sha256": "digest", "tape_sha256": "hash"}


def test_all_slots_represented_even_if_we_miss_a_capture(tmp_path, monkeypatch):
    stamps = range(c.BEGIN - 300 + 8, c.END + 300, 300)
    setup_blocks(tmp_path, [t for t in stamps if t != c.BEGIN + 8])
    monkeypatch.setattr(c, "read_block", fake_block)
    monkeypatch.setattr(c, "settled", lambda *_: {"winner": "Up"})
    result = c.analyse(tmp_path)
    assert not result["complete"]
    assert len(result["events"]) == 32
    assert len(result["inputs"]) == 23
    groups = result["groups"]
    assert groups["all"]["200ms"]["statuses"] == {"observed": 30, "missing_input": 2}
    assert groups["5m_only"]["200ms"]["scheduled"] == 24
    assert groups["15m_only"]["200ms"]["scheduled"] == 8
    assert groups["5m_offset"]["200ms"]["scheduled"] == 16
    assert groups["5m_offset"]["200ms"]["wins"] == 16


def test_no_ambiguous_capture(tmp_path):
    setup_blocks(tmp_path, [c.BEGIN + 8, c.BEGIN + 9])
    with pytest.raises(ValueError, match="Duplicate"):
        c.analyse(tmp_path)


def test_missing_market_files_keep_planned_slots(tmp_path):
    folder = tmp_path / "updown_timing"
    folder.mkdir()
    (folder / f"{c.BEGIN}.json").write_text(
        json.dumps(dict(start=c.BEGIN, until=c.BEGIN + 300, end_minus_anchor_ms=0))
    )
    r = c.analyse(tmp_path)
    assert r["groups"]["all"]["200ms"]["statuses"] == {"missing_input": 32}
    assert not r["complete"]


def test_malformed_contract_is_not_a_miss(tmp_path, monkeypatch):
    setup_blocks(tmp_path, [c.BEGIN + 8])

    def bad_market(path, venue, markets, tape, sources, offset):
        fake_block(path, venue, markets, tape, sources, offset)
        markets["5"]["rate"] = float("nan")

    monkeypatch.setattr(c, "read_block", bad_market)
    with pytest.raises(ValueError, match="Inconsistent"):
        c.analyse(tmp_path)


def test_separate_hour_counts_every_scheduled_market_and_excludes_earlier_books(
    tmp_path,
):
    setup_blocks(tmp_path, [c.BEGIN + 8])
    r = c.analyse(tmp_path, 1797732000, 1797735600)
    assert not r["complete"] and not r["inputs"]
    assert r["groups"]["5m_only"]["200ms"]["scheduled"] == 12
    assert r["groups"]["15m_only"]["200ms"]["scheduled"] == 4
    with pytest.raises(ValueError):
        c.analyse(tmp_path, 1797732010, 1797735600)
