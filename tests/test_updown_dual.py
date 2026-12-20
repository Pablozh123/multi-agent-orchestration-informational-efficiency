from operations.collectors.updown_dual import pair, summarize


def test_only_same_unique_token_update_on_both_connections():
    def tick(t, stamp, price=0.50):
        return [t, 0, [["u", stamp, [[price, 20]], [[0.4, 10]]]]]

    a = [tick(110, 100), tick(115, 104), tick(116, 105), tick(117, 105), tick(120, 110)]
    b = [tick(108, 100), tick(117, 104), tick(118, 105), tick(119, 110, 0.51)]
    z = pair(a, b)
    assert sorted(z) == [-2, 2]
    s = summarize(z)
    assert s["matched"] == 2
    assert s["mean_saved_vs_a_ms"] == 1
    assert s["mean_saved_vs_b_ms"] == 1
    assert summarize([]) == {"matched": 0}


def test_bounded_anonymous_streams_share_one_reference(tmp_path, monkeypatch):
    from operations.collectors import updown_dual as dual
    import json
    import pytest

    ref = type("Ref", (), {"ms": lambda self: 60000})()
    calls = []

    def capture(path, coin, end, tokens, anchor):
        assert anchor is ref and tokens == {"U", "D"} and end == 78
        calls.append(path.name)
        return dict(capped=False, rows=1, errors=[])

    monkeypatch.setattr(
        dual.feed, "market", lambda *a, **k: dict(up="U", down="D", slug="s")
    )
    monkeypatch.setattr(dual.feed, "capture", capture)
    dual.collect(tmp_path / "trial", ref)
    assert sorted(calls) == ["a.gz", "b.gz"]
    path = tmp_path / "trial" / "capture.json"
    m = json.loads(path.read_bytes())
    m["records"]["a"]["capped"] = True
    path.write_text(json.dumps(m))
    with pytest.raises(ValueError):
        dual.analyse(tmp_path)
