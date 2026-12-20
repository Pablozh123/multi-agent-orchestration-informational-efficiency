"""The earlier four dates form a separate, fixed validation sample."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pyarrow as pa
import pytest

from operations.collectors import updown_offset_contracts as contracts
from operations.collectors import updown_offset_history as history
from operations.collectors import updown_size_history as size


def test_isolated_archive_and_contracts():
    assert size.ROOT == Path("data/live/btc_size_history")
    assert size.DAYS == range(14, 18)
    assert len(size.STARTS) == 768 and all(t % 900 for t in size.STARTS)
    assert max(size.STARTS) + 600 == min(contracts.STARTS)
    assert set(size.FILES) & set(history.FILES) == {"markets.parquet"}
    assert sum(s for s, _ in size.FILES.values()) == 1287886709
    assert set(size.FILES) == {"markets.parquet"} | {
        f"{k}/date=2026-08-{d}/part-0.parquet"
        for k in ("l2", "trades")
        for d in size.DAYS
    }


def test_filtered_roster_uses_new_dates_without_mutating_original():
    start = datetime(2026, 8, 14, tzinfo=timezone.utc)
    stamps = [start + timedelta(minutes=5 * i) for i in range(288 * 8)]
    data = pa.table(
        dict(
            market_slug=[f"btc-updown-5m-{int(t.timestamp())}" for t in stamps],
            start_time=stamps,
            end_time=[t + timedelta(minutes=5) for t in stamps],
            l2_rows=[10] * len(stamps),
        )
    )
    assert history.select_markets(data, size.DAYS).equals(data.slice(0, 1152))
    assert history.select_markets(data).equals(data.slice(1152))


def test_new_map_does_not_extend_default_request_scope(tmp_path):
    get = Mock()
    name = next(k for k in size.FILES if k.startswith("l2/"))
    with pytest.raises(ValueError):
        history.fetch(get, name, tmp_path)
    with pytest.raises(ValueError):
        history.fetch(get, "../x", tmp_path, {"../x": (100, "bad")})
    with pytest.raises(ValueError):
        contracts.request(size.STARTS[0], get)
    get.assert_not_called()


def test_separate_allowlist_and_validated_market_read(tmp_path):
    s = size.STARTS[0]
    slug = f"btc-updown-5m-{s}"
    record = dict(
        slug=slug,
        start=s,
        end=s + 300,
        up="1",
        down="2",
        minimum=5,
        source=contracts.SOURCE,
        rate=0.01,
        fee_schedule={"exponent": 1},
        resolution="resolved",
        fees_enabled=True,
    )
    folder = tmp_path / "contracts"
    folder.mkdir()
    path = folder / f"{s}.json"
    path.write_text(json.dumps(record))
    assert size.market(s, root=tmp_path) == record
    path.write_text(json.dumps(dict(record, minimum=0)))
    with pytest.raises(ValueError):
        size.market(s, root=tmp_path)
    with pytest.raises(ValueError):
        size.market(contracts.STARTS[0], root=tmp_path)
    get = Mock()
    with pytest.raises(ValueError):
        contracts.request(contracts.STARTS[0], get, starts=size.STARTS)
    get.assert_not_called()


def test_new_allowlist_never_changes_the_default_gamma_sample():
    s = size.STARTS[0]
    response = Mock(status_code=200, content=b'{"valid":true}')
    response.json.return_value = {"valid": True}
    response.headers = {}
    get = Mock(return_value=response)
    raw, proof = contracts.request(s, get, starts=size.STARTS)
    assert raw == {"valid": True}
    assert proof["url"].endswith(f"btc-updown-5m-{s}")
    assert not get.call_args.kwargs["allow_redirects"]
    with pytest.raises(ValueError):
        contracts.request(s, get)
    assert get.call_count == 1
