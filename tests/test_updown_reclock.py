import gzip
import hashlib
import json

from operations.analysis.updown_reclock import timeline, rewrite


def point(available, shift):
    return dict(
        anchor=dict(origin_ns=1000000, utc_ms=1000 + shift),
        available_ns=available * 1000000,
    )


def test_clock_changes_take_effect_at_availability_only():
    mapper = timeline(
        dict(origin_ns=1000000, utc_ms=1000), [point(5, 4), point(15, -4)]
    )
    assert mapper(1003) == 1003
    assert mapper(1004) == 1008
    assert mapper(1013) == 1017
    assert mapper(1014) == 1017
    assert mapper(1022) == 1018
    assert [mapper(t) for t in range(1000, 1050)] == sorted(
        mapper(t) for t in range(1000, 1050)
    )


def test_rest_request_keeps_precalibration_timestamp(tmp_path):
    path = tmp_path / "input.gz"
    dest = tmp_path / "output.gz"
    values = [
        [1006, 0, [["a", None, [], [], 1001, 1006]]],
        [1017, 0, [["a", None, [], [], 1009, 1017]]],
    ]
    with gzip.open(path, "wt") as f:
        for x in values:
            f.write(json.dumps(x) + "\n")
    meta = dict(rows=2, sha256=hashlib.sha256(path.read_bytes()).hexdigest(), errors=[])
    convert = timeline(dict(origin_ns=1000000, utc_ms=1000), [point(5, 4)])
    rewrite(path, dest, meta, convert, 1020, True)
    assert meta["rows"] == 1
    with gzip.open(dest) as f:
        assert json.loads(f.readline()) == [1010, 0, [["a", None, [], [], 1001, 1010]]]
    assert meta["sha256"] == hashlib.sha256(dest.read_bytes()).hexdigest()


def test_no_backfill_from_a_later_observation():
    convert = timeline(dict(origin_ns=1000000, utc_ms=1000), [point(50, 3)])
    assert convert(1025) == 1025
