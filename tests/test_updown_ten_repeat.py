import pytest

import operations.analysis.updown_ten_repeat as r


def test_distinct_intervals_and_fixed_window(monkeypatch):
    intervals = []

    def simulated(root, begin, end):
        intervals.append((begin, end))
        return {"complete": True}

    monkeypatch.setattr(r, "analyse", simulated)
    monkeypatch.setattr(
        r, "study", lambda *args: {"contract_counts": {"5m": 12, "15m": 4}}
    )
    assert len(r.replication()["retrospective"]) == 3
    assert intervals[0] == (1797732000, 1797735600)
    assert intervals[-1][1] == r.BEGIN
    assert intervals[1][1] == intervals[2][0]


def test_incomplete_data_do_not_publish_a_final_report(monkeypatch):
    monkeypatch.setattr(r, "analyse", lambda *args: {"complete": False})
    with pytest.raises(ValueError):
        r.replication()
    monkeypatch.setattr(r, "analyse", lambda *args: {"complete": True})
    monkeypatch.setattr(
        r, "study", lambda *args: {"contract_counts": {"5m": 11, "15m": 4}}
    )
    with pytest.raises(ValueError):
        r.replication()
