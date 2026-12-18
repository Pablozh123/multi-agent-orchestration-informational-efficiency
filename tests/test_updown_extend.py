import gzip
import json
from hashlib import sha256

import pytest

from operations.analysis.updown_extend import append_tail
from operations.analysis.updown_reclock import digest


def write(root, stamps, prints):
    root.mkdir(exist_ok=True, parents=True)
    tape = root / "btc.pm.gz"
    with gzip.open(tape, "wt") as f:
        for t in stamps:
            f.write(json.dumps([t, 0, []]) + "\n")
    raw = json.dumps([[t, 0, ["token", t, "BUY", 0.5, 5]] for t in prints]).encode()
    (root / "btc.pm.prints").write_bytes(raw)
    m = dict(up="token", down="no", slug="slug", source="oracle", rate=0.05)
    meta = dict(
        rows=len(stamps),
        prints=len(prints),
        errors=[],
        capped=True,
        prints_capped=False,
        sha256=digest(tape),
        prints_sha256=sha256(raw).hexdigest(),
    )
    (root / "btc.json").write_text(json.dumps(dict(markets=[m], pm=meta)))


def test_only_append_new_events_and_force_break(tmp_path):
    out, tail = tmp_path / "out", tmp_path / "tail"
    write(out, [100, 120], [110, 122])
    write(tail, [115, 120, 121, 130, 160], [121, 122, 133])
    audit = append_tail(out, tail)
    assert audit["cut_ms"] == 122 and audit["first_ms"] == 130
    with gzip.open(out / "btc.pm.gz") as f:
        assert [(t, e) for t, e, _ in map(json.loads, f)] == [
            (100, 0),
            (120, 0),
            (130, 1),
            (160, 1),
        ]
    assert [(t, e) for t, e, _ in json.loads((out / "btc.pm.prints").read_bytes())] == [
        (110, 0),
        (122, 0),
        (133, 1),
    ]
    meta = json.loads((out / "btc.json").read_bytes())["pm"]
    assert meta["rows"] == 4 and meta["prints"] == 3 and len(meta["errors"]) == 1
    assert meta["sha256"] == digest(out / "btc.pm.gz")


def test_never_merge_unrelated_or_damaged_books(tmp_path):
    out, tail = tmp_path / "out", tmp_path / "tail"
    write(out, [100], [110])
    write(tail, [120], [121])
    (tail / "btc.pm.prints").write_bytes(b"[]")
    with pytest.raises(ValueError):
        append_tail(out, tail)
    write(tail, [120], [121])
    p = tail / "btc.json"
    p.write_text(p.read_text().replace("oracle", "other"))
    with pytest.raises(ValueError):
        append_tail(out, tail)
