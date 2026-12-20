import duckdb
import pytest
from operations.analysis.updown_offset_replay import windows, attach


def test_only_fixed_price_window_and_requested_slugs(tmp_path):
    path = tmp_path / "day.parquet"
    db = duckdb.connect()
    db.execute("""create table quotes as select 'btc-updown-5m-300' market_slug,make_timestamp(t) local_timestamp,
               make_timestamp(t-1000) as "timestamp",kind event_type,
               [0.5] ask_prices,[20.] ask_sizes,[0.4] bid_prices,[30.] bid_sizes,
               NULL pc_price,NULL pc_size,NULL pc_side,NULL best_ask,NULL best_bid
               from (values (330000000,'book'),(359000000,'book'),(360000000,'price_change'),
                 (360000000,'market_resolved'),(363000000,'book'),(365000000,'book')) d(t,kind)""")
    db.execute("copy quotes to ? (format parquet)", [str(path)])
    db.close()
    results = list(windows(path, [300]))
    assert len(results) == 1 and results[0][0] == 300
    assert [e[0] for e in results[0][1]] == [359000000, 360000000, 363000000]
    assert not list(windows(path, [600]))


def test_archive_disagreement_stops_instead_of_choosing_a_winner():
    contract = dict(winner="Up", sha256="d" * 64, check="payout_only")
    event = dict(start=300)
    assert attach(event, contract, "yes")["settlement"]["winner"] == "Up"
    assert attach(event, contract, None)["settlement"]["winner"] == "Up"
    with pytest.raises(ValueError):
        attach(event, contract, "no")
    assert "settlement" not in event
