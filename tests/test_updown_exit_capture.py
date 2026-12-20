import gzip
import json
from types import SimpleNamespace

import pytest

from operations.analysis.updown_reclock import digest
from operations.collectors import updown_exit_capture as c

S = 1797793500


@pytest.fixture
def setup(tmp_path, monkeypatch):
    ref = SimpleNamespace(now=S * 1000, ms=lambda: ref.now)
    monkeypatch.setattr(c.offset, "BASE", tmp_path / "original")
    src = c.offset.BASE / str(S) / "btc.json"
    src.parent.mkdir(parents=True)
    market = dict(start=S, end=S + 300, slug=f"btc-updown-5m-{S}", up="11", down="22")
    c.offset.publish(src, dict(start=S, markets=[market], residual_ms=1))
    monkeypatch.setattr(
        c.offset, "calibrate", lambda old: (old, {"deribit": 1, "binance": 2})
    )
    monkeypatch.setattr(c.offset, "sleep_to", lambda t, r: setattr(r, "now", t * 1000))

    def capture(path, coin, until, tokens, clock):
        assert coin == "btc" and tokens == {"11", "22"}
        assert clock.ms() == (until - 10) * 1000
        t = (until - 2) * 1000
        asks, bids = [[0.6, 1], [0.61, 10]], [[0.5, 2], [0.49, 9]]
        frames = [
            [t - 10, 0, [["11", t - 100, asks, bids], ["22", t - 101, asks, bids]]],
            [t + 1, 0, [["22", t, asks, bids]]],
            [t + 175, 0, [["11", t + 176, asks, bids], ["22", t + 150, asks, bids]]],
            [t + 300, 0, [["11", t + 275, asks, bids]]],
            [t + 500, 1, [["11", t + 499, asks, bids]]],
        ]
        with gzip.open(path, "xt") as f:
            for frame in frames:
                f.write(json.dumps(frame) + "\n")
        return dict(
            rows=len(frames),
            sha256=digest(path),
            capped=False,
            errors=[[t + 320, "drop"]],
        )

    monkeypatch.setattr(c.feed, "capture", capture)
    return ref, src


@pytest.mark.parametrize("second", [90, 240])
def test_no_lookahead_old_book_or_carry_over_disconnect(tmp_path, setup, second):
    ref, src = setup
    assert c.read_exit(tmp_path, S, second) == {}
    c.collect(tmp_path, S, second, ref)
    books = c.read_exit(tmp_path, S, second)
    assert set(books) == {0, 200, 500}
    assert set(books[0]) == {"up"} and set(books[200]) == {"down"}
    assert books[0]["up"]["bids"] == [[0.5, 2], [0.49, 9]]
    assert books[200]["down"]["asks"][1] == [0.61, 10]
    assert books[0]["up"]["epoch"] != books[500]["up"]["epoch"]
    with pytest.raises(FileExistsError):
        c.collect(tmp_path, S, second, ref)
    src.write_bytes(src.read_bytes().replace(b'"11"', b'"99"'))
    with pytest.raises(ValueError):
        c.read_exit(tmp_path, S, second)


def test_rejects_corrupt_book_and_bad_clock(tmp_path, setup):
    ref, _ = setup
    c.collect(tmp_path, S, 90, ref)
    folder = tmp_path / str(S)
    meta = next(folder.glob("*.json"))
    manifest = json.loads(meta.read_bytes())
    c.offset.publish(meta, dict(manifest, residual_ms=11))
    assert c.read_exit(tmp_path, S, 90) == {}
    c.offset.publish(meta, manifest)
    next(folder.glob("*.gz")).write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256"):
        c.read_exit(tmp_path, S, 90)


def test_schedule_and_caps(tmp_path, setup, monkeypatch):
    ref, _ = setup
    assert len(c.STARTS) == 566 and c.STARTS[0] == S
    assert c.STARTS[-1] == c.offset.slots()[-1]
    for start, second in ((S - 600, 90), (S, 180), (S + 600, 90)):
        with pytest.raises(ValueError):
            c.collect(tmp_path, start, second, ref)
    monkeypatch.setattr(c.shutil, "disk_usage", lambda p: SimpleNamespace(free=100))
    with pytest.raises(OSError):
        c.collect(tmp_path, S, 90, ref)
    monkeypatch.setattr(c.shutil, "disk_usage", lambda p: SimpleNamespace(free=10**11))
    monkeypatch.setattr(c, "LIMIT", 100)
    with pytest.raises(OSError):
        c.collect(tmp_path, S, 90, ref)


def test_runner_only_captures_two_windows_and_skips_existing(
    tmp_path, setup, monkeypatch
):
    ref, _ = setup
    monkeypatch.setattr(c, "STARTS", [S])
    monkeypatch.setattr(c, "Anchor", lambda *_: ref)
    c.run(tmp_path)
    assert all(c.read_exit(tmp_path, S, second) for second in (90, 240))
    ref.now = S * 1000
    c.run(tmp_path)
    assert ref.now == S * 1000
