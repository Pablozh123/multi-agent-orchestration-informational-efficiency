from collections import Counter
from operations.analysis.updown_exit_books import sample, windows


def snapshot(us: int):
    return (
        us,
        us - 5000,
        "book",
        [0.52],
        [110],
        [0.49],
        [15],
        None,
        None,
        None,
        None,
        None,
    )


def test_exit_grids_use_fresh_prior_levels_on_both_sides_and_stop_at_eof():
    grid = sample(
        [snapshot(89_950_000), snapshot(90_201_000), snapshot(90_351_000)],
        90,
        Counter(),
    )
    assert grid[0]["up"]["bids"] == [[0.49, 15]]
    assert grid[0]["down"]["asks"] == [[0.51, 15]]
    assert 200 not in grid and 350 not in grid and 500 not in grid
    assert sample([snapshot(90_000_001)], 90, Counter()) == {}


def test_can_sell_retained_bids_without_asks():
    row = list(snapshot(90_000_000))
    row[3:5] = [[], []]
    b = sample([tuple(row)], 90, Counter())[0]
    assert b["up"]["bids"] == [[0.49, 15]]
    assert b["up"]["asks"] == []
    assert b["down"]["asks"] == [[0.51, 15]]


def test_separate_times_get_separate_prior_snapshots(tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq

    dest = tmp_path / "test.parquet"
    data = []
    for sec in (89, 90, 92, 238, 240, 241):
        t = sec * 1000000
        data.append(
            dict(
                market_slug="btc-updown-5m-0",
                local_timestamp=t,
                timestamp=t,
                event_type="book",
                ask_prices=[0.51],
                ask_sizes=[120],
                bid_prices=[0.48],
                bid_sizes=[142],
                pc_price=0.48,
                pc_size=0.0,
                pc_side="BUY",
                best_ask=0.51,
                best_bid=0.48,
            )
        )
    table = pa.Table.from_pylist(data)
    for key in ("timestamp", "local_timestamp"):
        table = table.set_column(
            table.column_names.index(key), key, table[key].cast(pa.timestamp("us"))
        )
    pq.write_table(table, dest)
    r = {(s, k): rows for s, k, rows in windows(dest, [0])}
    assert r[0, 90][0][0] == 90_000_000 and r[0, 240][0][0] == 240_000_000
    assert (0, 65) not in r
