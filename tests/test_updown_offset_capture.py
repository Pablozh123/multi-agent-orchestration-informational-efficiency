import json

import pytest

from operations.collectors import updown_offset_capture as c


def test_pre_capture_retry_is_bounded_and_never_uses_a_late_input(monkeypatch):
    calls = []

    def probe():
        calls.append(1)
        if len(calls) < 2:
            raise ValueError("temporary")
        return 3

    monkeypatch.setattr(c.time, "sleep", lambda _: None)
    ref = c.Anchor(c.time.monotonic_ns(), 1000)
    assert c.retry(probe, ref, 100) == 3
    calls.clear()
    with pytest.raises(ValueError):
        c.retry(probe, ref, 1)
    assert len(calls) <= 1
    with pytest.raises(ValueError):
        c.retry(lambda: int("bad"), ref, 100)


def test_fixed_prospective_window_has_no_simultaneous_start():
    slots = c.slots()
    assert len(set(slots)) == len(slots) == 576
    assert slots[0] == 1797789000
    assert all(t % 900 in (300, 600) for t in slots)
    assert slots[-1] < slots[0] + 72 * 3600
    assert len(set(t // 86400 for t in slots)) == 4


def test_capture_only_one_btc_contract_and_publish_once(tmp_path, monkeypatch):
    start = c.FIRST
    cards = []

    def market(coin, duration, s, ref):
        assert (coin, duration, s) == ("btc", 300, start)
        return {"start": s, "end": s + 300, "up": "up", "down": "down"}

    def capture(path, coin, until, tokens, ref):
        assert tokens == {"up", "down"} and until == start + 70
        cards.append(path)
        return dict(rows=123, capped=False, errors=[])

    class Clock:
        def ms(self):
            return start * 1000 + 50000

    a = Clock()
    monkeypatch.setattr(c.feed, "market", market)
    monkeypatch.setattr(c.feed, "capture", capture)
    monkeypatch.setattr(c, "calibrate", lambda previous: (a, {"offset": 1}))
    monkeypatch.setattr(c, "sleep_to", lambda *args: None)
    c.collect(tmp_path, start, a)
    result = json.loads((tmp_path / str(start) / "btc.json").read_bytes())
    assert result["pm"]["rows"] == 123 and result["residual_ms"] == 0
    with pytest.raises(FileExistsError):
        c.collect(tmp_path, start, a)
    assert len(cards) == 1


def test_skip_late_capture_before_network(tmp_path):
    class Clock:
        def ms(self):
            return c.FIRST * 1000 + 63000

    with pytest.raises(ValueError):
        c.collect(tmp_path, c.FIRST, Clock())
    with pytest.raises(ValueError):
        c.collect(tmp_path, c.FIRST - 300, Clock())


def test_audit_keeps_unresolved_markets_out(tmp_path, monkeypatch):
    a = tmp_path / str(c.FIRST)
    a.mkdir()
    (a / "btc.json").write_text("{}")
    monkeypatch.setattr(c, "fetch", lambda slug: {"slug": slug})
    monkeypatch.setattr(c, "resolution", lambda *args: None)
    c.settle(a)
    assert not (a / "outcome.json").exists()
    monkeypatch.setattr(c, "resolution", lambda *args: "down")
    c.settle(a)
    assert (
        json.loads((a / "outcome.json").read_bytes())["slug"]
        == f"btc-updown-5m-{c.FIRST}"
    )
