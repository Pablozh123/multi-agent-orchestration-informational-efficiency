"""One public Kalshi Eye sample and anonymous Limitless activity."""

from hashlib import sha256
import json
from unittest.mock import Mock

import duckdb
import pytest

from operations.analysis import updown_archive_depth as archive
from operations.analysis.updown_history import SOURCE

T = 1795014000000
SLUG = "btc-up-or-down-15-min-1795014000"


def sample(root, monkeypatch, levels=None):
    path = root / "mock.parquet"
    rows = []
    if levels is None:
        levels = [(800, 890, 0.6, 100), (1500, 1580, 0.6, 90), (1600, 1680, 0.6, 50)]
    for venue, recv, ask, n in levels:
        if ask is None:
            rows.append((T + venue, T + recv, SLUG, SLUG, "123", True, None, None, None))
            continue
        for side, p, q in [("ask", ask, n), ("bid", 0.5, 30)]:
            rows.append((T + venue, T + recv, SLUG, SLUG, "123", True, side, p, 1e6 * q))
    with duckdb.connect() as db:
        db.execute(
            "CREATE TABLE test (v BIGINT, r BIGINT, ticker VARCHAR, series VARCHAR, token_id VARCHAR, "
            "is_snapshot BOOLEAN, side VARCHAR, price DOUBLE, size DOUBLE)"
        )
        db.executemany("INSERT INTO test VALUES (?,?,?,?,?,?,?,?,?)", rows)
        db.execute(
            "COPY (SELECT epoch_ms(v) ts_venue,epoch_ms(r) ts_recv,ticker,series,token_id,"
            "is_snapshot,side,price,size FROM test) TO ? (FORMAT PARQUET)",
            [str(path)],
        )
    raw = path.read_bytes()
    monkeypatch.setattr(archive, "SAMPLE_HASH", sha256(raw).hexdigest())
    return raw


def fake_get(raw, market=None, trades=None):
    if market is None:
        market = dict(
            slug=SLUG,
            status="RESOLVED",
            tradeType="clob",
            expirationTimestamp=T + 900000,
            tokens=dict(yes="123", no="456"),
            metadata=dict(chainlinkDataStream=dict(streamUrl=SOURCE)),
        )
    if trades is None:
        trades = [
            dict(
                tokenId="123",
                side=0,
                matchedSize="10000000",
                price="0.6",
                createdAt="2026-11-18T15:00:01Z",
                address="private",
            )
        ]

    def response(body):
        return Mock(status_code=200, headers={}, content=b"fixture", json=Mock(return_value=body))

    first = Mock(status_code=200, iter_content=Mock(return_value=[raw]))
    return Mock(
        side_effect=[
            first,
            response(market),
            response(dict(events=trades, page=1, totalPages=1, totalRows=len(trades))),
        ]
    )


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(archive.time, "sleep", lambda _: None)


def test_fetch_public_without_personal_data_and_replay(tmp_path, monkeypatch):
    get = fake_get(sample(tmp_path, monkeypatch))
    archive.capture(tmp_path, get)
    assert get.call_count == 3
    assert get.call_args_list[0].args[0] == "https://kalshieye.com/api/v1/samples/limitless_l2.parquet"
    assert all(not call.kwargs["allow_redirects"] for call in get.call_args_list)
    assert get.call_args.args[0].endswith("/events?page=1&limit=50")
    assert b"private" not in (tmp_path / "sample_prints.json").read_bytes()
    out = archive.analyse(tmp_path)
    assert "private" not in json.dumps(out)
    assert out["coverage"]["level_rows"] == 6
    assert out["coverage"]["eligible_books"] == 3
    assert out["primary"]["exact_groups"] == out["venue_only"]["exact_groups"] == 1
    assert out["primary"]["best_supported_fraction"] == 0.1
    assert out["robust"]["same_trade_both_clocks"] == 1
    assert out["robust"]["known_before_delay"] == 0
    assert out["retention"]["100"]["pct_quantity_known"] == 50
    assert out["retention"]["50"]["full"] == 1
    assert out["retention"]["10"]["unknown"] >= 1
    assert out == archive.analyse(tmp_path)


def test_late_recorder_cannot_establish_visibility_at_print(tmp_path, monkeypatch):
    raw = sample(tmp_path, monkeypatch, [(800, 1001, 0.6, 100), (1100, 1180, 0.6, 90)])
    archive.capture(tmp_path, fake_get(raw))
    result = archive.analyse(tmp_path)
    assert result["primary"]["statuses"] == {"no_before": 1}
    assert result["venue_only"]["exact_groups"] == 1
    assert result["robust"]["same_trade_both_clocks"] == 0


@pytest.mark.parametrize("ask,at_limit,same", [(0.6, 1, 1), (0.59, 1, 0), (0.61, 0, 0)])
def test_check_prior_visibility_for_identical_single_fills(tmp_path, monkeypatch, ask, at_limit, same):
    raw = sample(tmp_path, monkeypatch, [(150, 240, ask, 10), (800, 890, 0.6, 100), (1100, 1190, 0.6, 90)])
    archive.capture(tmp_path, fake_get(raw))
    robust = archive.analyse(tmp_path)["robust"]
    assert robust["same_trade_both_clocks"] == robust["known_before_delay"] == 1
    assert robust["shares_both_clocks"] == 10
    assert robust["same_price_before_delay"] == same
    assert robust["at_limit_or_better_before_delay"] == at_limit


def test_post_expiry_book_cannot_substitute_for_live_quote(tmp_path, monkeypatch):
    raw = sample(tmp_path, monkeypatch, [(800, 900, 0.6, 100), (900000, 900010, 0.6, 90)])
    archive.capture(tmp_path, fake_get(raw))
    result = archive.analyse(tmp_path)
    assert result["primary"]["statuses"] == {"no_after": 1}
    assert result["coverage"]["eligible_books"] == 1


def test_single_empty_terminal_marker_does_not_invalidate_books_before_expiry(tmp_path, monkeypatch):
    raw = sample(tmp_path, monkeypatch, [(800, 900, 0.6, 100), (904217, 904304, None, None)])
    archive.capture(tmp_path, fake_get(raw))
    coverage = archive.analyse(tmp_path)["coverage"]
    assert coverage["empty_books"] == 1
    assert coverage["level_rows"] == 2
    assert coverage["one_sided"] == 0


def test_changed_sample_fails_before_querying_limitless(tmp_path):
    get = fake_get(b"changed file")
    with pytest.raises(ValueError):
        archive.capture(tmp_path, get)
    assert get.call_count == 1
    assert not (tmp_path / "sample_prints.json").exists()


def test_tampered_trade_counts_are_never_consumed(tmp_path, monkeypatch):
    archive.capture(tmp_path, fake_get(sample(tmp_path, monkeypatch)))
    path = tmp_path / "sample_prints.json"
    audit = json.loads(path.read_bytes())
    path.write_text(json.dumps(dict(audit, total=True)))
    with pytest.raises(ValueError):
        archive.analyse(tmp_path)


def test_no_archival_followup_after_redirect(tmp_path):
    http = Mock(return_value=Mock(status_code=302))
    with pytest.raises(ValueError):
        archive.capture(tmp_path, http)
    assert http.call_count == 1 and not list(tmp_path.iterdir())


def test_mismatched_yes_token_fails_before_reading_trades(tmp_path, monkeypatch):
    market = dict(
        slug=SLUG,
        status="RESOLVED",
        tradeType="clob",
        expirationTimestamp=T + 900000,
        tokens=dict(yes="999", no="456"),
        metadata=dict(chainlinkDataStream=dict(streamUrl=SOURCE)),
    )
    get = fake_get(sample(tmp_path, monkeypatch), market=market)
    with pytest.raises(ValueError):
        archive.capture(tmp_path, get)
    assert get.call_count == 2


@pytest.mark.parametrize(
    "levels",
    [
        [(800, 780, 0.6, 20)],
        [(800, 850, 0.5, 10)],
        [(800, 850, 0.6, 10), (810, 850, 0.6, 10)],
        [(800, 850, 0.6, 10), (810, 845, 0.6, 10)],
        [(800, 850, 0.6, 0)],
        [(800, 850, 0.6, 10), (800, 850, None, None)],
    ],
)
def test_invalid_snapshots_are_rejected(tmp_path, monkeypatch, levels):
    get = fake_get(sample(tmp_path, monkeypatch, levels))
    with pytest.raises(ValueError):
        archive.capture(tmp_path, get)
    assert get.call_count == 1
