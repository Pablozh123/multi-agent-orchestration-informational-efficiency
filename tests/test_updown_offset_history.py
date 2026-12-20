"""All download checks use synthetic files and HTTP responses."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from unittest.mock import MagicMock

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from operations.collectors import updown_offset_history as history


def source(
    monkeypatch,
    *,
    data=b"PAR1tinyPAR1",
    target="https://us.aws.cdn.hf.co/blob",
    size=None,
):
    spec = (len(data), sha256(data).hexdigest())
    monkeypatch.setitem(history.FILES, history.MARKETS, spec)
    origin = MagicMock(
        status_code=302,
        headers={
            "Location": target,
            "X-Repo-Commit": history.REVISION,
            "X-Linked-Size": str(len(data)),
        },
    )
    blob = MagicMock(
        status_code=200, headers={"Content-Length": str(size or len(data))}
    )
    blob.iter_content.return_value = [data[:4], data[4:]]
    for r in (origin, blob):
        r.__enter__.return_value = r
    client = MagicMock()
    client.get.side_effect = [origin, blob]
    return client, blob


def test_whitelist_and_anonymous_redirect(monkeypatch, tmp_path):
    client, _ = source(monkeypatch)
    with pytest.raises(ValueError):
        history.fetch(client, "../orders", tmp_path)
    client.get.assert_not_called()
    path = history.fetch(client, history.MARKETS, tmp_path)
    assert path.read_bytes() == b"PAR1tinyPAR1"
    assert all(
        not c.kwargs["allow_redirects"] and c.kwargs["stream"]
        for c in client.get.call_args_list
    )
    assert history.fetch(client, history.MARKETS, tmp_path) == path
    assert client.get.call_count == 2


@pytest.mark.parametrize("wrong_range", [True, False])
def test_resume_verifies_the_requested_range(monkeypatch, tmp_path, wrong_range):
    client, blob = source(monkeypatch)
    (tmp_path / "markets.partial").write_bytes(b"PAR1")
    blob.status_code = 206
    blob.headers = {
        "Content-Range": "bytes 0-7/12" if wrong_range else "bytes 4-11/12",
        "Content-Length": "8",
    }
    blob.iter_content.return_value = [b"tinyPAR1"]
    if wrong_range:
        with pytest.raises(ValueError):
            history.fetch(client, history.MARKETS, tmp_path)
    else:
        path = history.fetch(client, history.MARKETS, tmp_path)
        assert path.read_bytes() == b"PAR1tinyPAR1"
    assert client.get.call_args.kwargs["headers"]["Range"] == "bytes=4-11"


def test_refuses_excess_budget_before_network(monkeypatch, tmp_path):
    monkeypatch.setattr(history, "ROOT", tmp_path)
    monkeypatch.setattr(history, "MAX_BYTES", 1000)
    session = MagicMock()
    monkeypatch.setattr(history.requests, "Session", session)
    with pytest.raises(OSError):
        history.download()
    session.assert_not_called()


@pytest.mark.parametrize("change", ["sha", "overflow", "size", "host", "revision"])
def test_rejects_mismatches(monkeypatch, tmp_path, change):
    client, blob = source(
        monkeypatch,
        target="https://us.aws.cdn.hf.co.invalid/blobs"
        if change == "host"
        else "https://us.aws.cdn.hf.co/blobs",
        size=99 if change == "size" else None,
    )
    if change == "revision":
        monkeypatch.setattr(history, "REVISION", "different")
    if change == "sha":
        blob.iter_content.return_value = [b"PAR1fakePAR1"]
    if change == "overflow":
        blob.iter_content.return_value = [b"x" * 13]
    with pytest.raises(ValueError):
        history.fetch(client, history.MARKETS, tmp_path)
    assert not (tmp_path / history.MARKETS).exists()
    if change in ("host", "revision"):
        assert client.get.call_count == 1


def test_dated_inputs_and_budget():
    assert set(history.FILES) == {"markets.parquet"} | {
        f"{kind}/date=2026-08-{d}/part-0.parquet"
        for d in range(18, 22)
        for kind in ("l2", "trades")
    }
    assert (
        sum(s for s, _ in history.FILES.values()) < history.MAX_BYTES == 2_800_000_000
    )


def metadata():
    start = datetime(2026, 8, 18, tzinfo=timezone.utc)
    values = [start + timedelta(minutes=5 * i) for i in range(-1, 4 * 288 + 1)]
    return pa.table(
        {
            "market_slug": [f"btc-updown-5m-{int(t.timestamp())}" for t in values],
            "start_time": values,
            "end_time": [t + timedelta(minutes=5) for t in values],
            "winning_outcome": [None] * len(values),
            "resolved_received_at": [None] * len(values),
            "l2_rows": [1] * len(values),
        }
    )


def test_select_only_four_days_and_keep_all_published_metadata():
    full = metadata()
    selected = history.select_markets(full)
    assert selected.num_rows == 4 * 288 and selected.column_names == full.column_names
    assert (
        selected.column("market_slug").to_pylist()
        == full.column("market_slug").to_pylist()[1:-1]
    )
    with pytest.raises(ValueError):
        history.select_markets(full.slice(2))


def test_day_validation_detects_market_distribution_mismatch(tmp_path):
    path = tmp_path / "example.parquet"
    table = pa.table({name: ["slug"] for name in history.REQUIRED})
    for name in ("timestamp", "local_timestamp"):
        table = table.set_column(
            table.column_names.index(name), name, pa.array([0], type=pa.timestamp("us"))
        )
    pq.write_table(table, path)
    assert history.validate_day(path, {"slug": 1}) == 1
    with pytest.raises(ValueError):
        history.validate_day(path, {"other": 1})
    pq.write_table(table.drop(["pc_size"]), path)
    with pytest.raises(ValueError):
        history.validate_day(path, {"slug": 1})


def test_trades_are_limited_to_the_expected_markets(tmp_path):
    path = tmp_path / "trades.parquet"
    table = pa.table({name: ["slug"] for name in history.TRADE_COLUMNS})
    for name in ("timestamp", "local_timestamp"):
        table = table.set_column(
            table.column_names.index(name), name, pa.array([0], type=pa.timestamp("us"))
        )
    pq.write_table(table, path)
    assert history.validate_day(path, {"slug": 500}, trades=True) == 1
    with pytest.raises(ValueError):
        history.validate_day(path, {"alien": 500}, trades=True)
