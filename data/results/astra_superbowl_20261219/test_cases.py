import pytest
from study import first, depth, clean


def test_time():
    tape = [(100, 0.5, 5), (101, 0.7, 3), (101, 0.6, 2)]
    assert first(tape, 100) == (101, 0.6, 0.7, 5)
    assert first(tape, 101) is None


def test_fill():
    assert depth([[0.5, 10], [0.6, 90]], 100, 0.01) == (59.0, 0.241, 0.59241)
    assert depth([[0.5, 99]], 100, 0.01) is None


def test_mismatch():
    with pytest.raises(ValueError):
        clean(dict(condition_id="x"), {"conditionId": "y"})


def test_offline_sources(monkeypatch):
    from pathlib import Path

    monkeypatch.chdir(Path(__file__).parent)
    from analyse import anchors, history

    for name in anchors:
        obs, rows = history(name)
        assert obs["historical_ask"] is None and obs["detected_utc"] is None
        assert (
            not obs["previous_price_utc"]
            or obs["previous_price_utc"] < obs["source_utc"]
        )
        assert len(rows) == 5
        for row in rows:
            assert row["buy_utc"] is None or row["after_source_s"] > row["delay"]
            if row["high"] is not None:
                assert row["low"] <= row["high"] and row["reported_total"] > 0
    assert history("Cadillac")[0]["previous_price"] != 1
    assert history("Coinbase")[0]["buy_utc"] is None
    assert history("Namesake")[0]["yes"] == 0
    assert history("Google")[0]["yes"] == 1


def test_observed_book(monkeypatch):
    from pathlib import Path

    monkeypatch.chdir(Path(__file__).parent)
    from analyse import snapshot

    books = snapshot()
    assert len(books) == 15
    assert all(r["cost100"] >= 100 * r["ask"] - 1e-6 and r["fee100"] > 0 for r in books)
    assert next(r["cost100"] for r in books if r["company"] == "Apple") > 94


def test_ocr_baseline(monkeypatch):
    from pathlib import Path

    monkeypatch.chdir(Path(__file__).parent)
    from analyse import ocr

    labels = {r["film"]: r for r in ocr()}
    assert labels["cadillac"]["exact"] is None
    assert labels["cadillac"]["one_substitution"] == "058"
    assert labels["coinbase"]["exact"] == "052"
