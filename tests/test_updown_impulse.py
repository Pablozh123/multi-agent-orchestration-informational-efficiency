import gzip
import hashlib
import json

import pytest

from operations.analysis.updown_impulse import analyse, impulses, rows


START = 1797538500
MARKET = dict(slug=f"btc-updown-5m-{START}", start=START, end=START + 300,
              rate=.05, minimum=5, up="1", down="2")


def test_receive_time_return_at_threshold_and_reconnect():
    ticks = [(0, 0, [450, 100]), (999, 0, [1449, 101]), (1000, 0, [1450, 100.02]),
             (2000, 1, [2450, 98]), (6001, 1, [6451, 100])]
    assert [(t, side) for t, side, _ in impulses(ticks)] == [(1000, "up")]


def test_reject_cex_backlog_both_endpoints():
    ticks = [(0, 0, [450, 100]), (1000, 0, [1349, 101]), (2000, 0, [2450, 102])]
    assert list(impulses(ticks)) == []


def tape(root, frames, *, start=START, market=MARKET, ticks=None, errors=None):
    folder = root / str(start)
    folder.mkdir()
    data = dict(markets=[market], rejected=[])
    for feed, records in (("cex", ticks or [(0, 100), (1000, 101), (1100, 102)]), ("pm", frames)):
        out = folder / f"btc.{feed}.gz"
        with gzip.open(out, "wt") as f:
            for t, body in records:
                ts = start * 1000 + t
                msg = [[token, ts + 580, asks, bids] for token, asks, bids in body] if feed == "pm" else [ts + 450, body]
                f.write(json.dumps([start * 1000 + t, 0, msg]) + "\n")
        data[feed] = dict(sha256=hashlib.sha256(out.read_bytes()).hexdigest(), rows=len(records),
                          capped=False, errors=(errors or []) if feed == "pm" else [])
    (folder / "btc.json").write_text(json.dumps(data))
    return out


def book(t, ask=.4, bid=.39, depth=10, token="1"):
    return (t, [(token, [(ask, depth)], [(bid, depth)])])


def test_bounded_reread_includes_endpoints_and_validates_full_tape(tmp_path):
    path = tape(tmp_path, [book(10), book(11), book(12), book(13)])
    meta = json.loads((path.parent / "btc.json").read_bytes())["pm"]
    bounds = (START * 1000 + 11, START * 1000 + 12)
    assert list(rows(path, meta, bounds)) == list(rows(path, meta))[1:3]
    with pytest.raises(ValueError, match="Row count"):
        list(rows(path, dict(meta, rows=3), bounds))
    with pytest.raises(ValueError, match="SHA-256"):
        list(rows(path, dict(meta, sha256=""), bounds))


def test_bounded_reread_rejects_reversal_outside_requested_window(tmp_path):
    path = tape(tmp_path, [book(1), book(50), book(20)])
    meta = json.loads((path.parent / "btc.json").read_bytes())["pm"]
    with pytest.raises(ValueError, match="timestamp"):
        list(rows(path, meta, (0, 10)))


def test_walk_fee_deadline_and_ask_limit(tmp_path):
    tape(tmp_path, [book(999), book(1100, .44),
                    (1100, [("1", [(.4, 5), (.42, 5)], [(.39, 5)])]),
                    book(1101, .43), book(6100, .51, .5), book(6200, .61, .60), book(6201)])
    r = analyse(tmp_path)
    a = r["by_coin"]["btc"]["100"]
    assert a["closed"] == 1 and a["signals"] == 1 and a["open"] == 0
    assert a["lower_usd"] == pytest.approx(6 - 4.1 - .1209 - .12)
    assert r["by_coin"]["btc"]["150"]["skips"]["entry_limit"] == 1
    assert r["trades"][0]["exit_ms"] == START * 1000 + 6200


@pytest.mark.parametrize(("row", "key"), [(book(1100, depth=9), "entry_depth"),
                                         (book(1100, .09, .08), "entry_min"),
                                         (book(1100, .4, .4), "entry_book")])
def test_no_impossible_entries(tmp_path, row, key):
    tape(tmp_path, [book(999), row, book(6200)])
    a = analyse(tmp_path)["by_coin"]["btc"]["100"]
    assert a["skips"][key] == 1 and a["closed"] == a["open"] == 0


def test_down_stale_exit_remains_open_across_files(tmp_path):
    m = dict(MARKET, slug="btc-updown-15m-1797538500", end=START + 900)
    for start in (START, START + 300):
        tape(tmp_path, [book(999, token="2"), book(1100, token="2"), book(6300, token="2")],
             market=m, start=start, ticks=[(0, 100), (1000, 99)])
    a = analyse(tmp_path)["by_coin"]["btc"]["100"]
    assert a["signals"] == a["open"] == 1
    assert a["lower_usd"] == -4.12
    assert a["skips"]["exit_stale"] == 1


def test_pm_disconnect_and_bad_digest(tmp_path):
    path = tape(tmp_path, [book(999), book(1100), book(5999), book(6500)],
                errors=[[START * 1000 + 6000, "disconnect", ""]])
    a = analyse(tmp_path)["by_coin"]["btc"]["100"]
    assert a["open"] == 1 and a["skips"]["exit_book"] == 1
    path.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="SHA-256"):
        analyse(tmp_path)


def test_pm_freshness_expiry_and_no_fill_past_eof(tmp_path):
    tape(tmp_path, [book(919), book(1100), book(6199)], ticks=[(0, 100), (1000, 101)])
    assert analyse(tmp_path)["total"]["100"]["signals"] == 0
    tape(tmp_path, [book(920), book(1100), book(6199)], start=START + 15,
         ticks=[(0, 100), (1000, 101)])
    a = analyse(tmp_path)["total"]["100"]
    assert a["open"] == 1 and a["skips"]["exit_book"] == 1
    m = dict(MARKET, slug="next", end=START + 300)
    tape(tmp_path, [book(999), book(1500), book(7000)], start=START + 293, market=m,
         ticks=[(0, 100), (1000, 101)])
    assert analyse(tmp_path)["total"]["350"]["signals"] == 1


def test_independent_fade_frozen_split_at_signal_not_exit(tmp_path):
    cut = 1797539100
    frames = [book(999), book(999, .61, .60, token="2"),
              book(1200), book(1200, .61, .60, token="2"),
              book(6400, .5, .49), book(6400, .51, .50, token="2")]
    for i, start in enumerate((cut - 2, cut - 1)):
        market = dict(MARKET, slug=str(i), end=start + 300)
        tape(tmp_path, frames, start=start, market=market, ticks=[(0, 100), (1000, 101)])
    r = analyse(tmp_path)
    assert r["rules"]["primary_delay_ms"] == 200
    assert r["rules"]["forward_from_signal_ms"] == cut * 1000
    assert r["total"]["200"]["closed"] == 2
    assert {t["side"] for t in r["trades"]} == {"up"}
    assert {t["side"] for t in r["fade_trades"]} == {"down"}
    for window in ("training", "forward"):
        a = r["split"][window]
        assert a["base"]["200"]["closed"] == a["fade"]["200"]["closed"] == 1
        assert a["base"]["200"]["lower_usd"] > 0 > a["fade"]["200"]["lower_usd"]


def test_no_crossfeed_lookahead_or_backward_receive_clocks(tmp_path):
    tape(tmp_path, [book(1001), book(1200), book(6400)], ticks=[(0, 100), (1000, 101)])
    assert analyse(tmp_path)["total"]["200"]["signals"] == 0
    tape(tmp_path, [book(1001), book(999)], start=START + 10)
    with pytest.raises(ValueError, match="Invalid receive timestamp"):
        analyse(tmp_path)


def test_faster_feed_shifts_only_signal_and_decisions(tmp_path):
    tape(tmp_path, [book(900), book(1100), book(6300, .51, .50)],
         ticks=[(0, 100), (1000, 101)])
    r = analyse(tmp_path)
    assert r["split"]["training"]["base"]["200"]["signals"] == 0
    assert r["split"]["training"]["earlier"]["200"]["closed"] == 1
    assert r["earlier_trades"][0]["signal_ms"] == START * 1000 + 900
