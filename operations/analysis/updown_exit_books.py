"""Offline bounded slices for sell and complementary-buy decisions. No payouts."""

import argparse
from collections import Counter
from collections.abc import Iterator
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path

import duckdb

from operations.analysis.updown_offset_book import archive_frames
from operations.analysis.updown_pairs import snapshots
from operations.analysis.updown_reclock import digest
from operations.collectors import updown_depth_history as control
from operations.collectors import updown_offset_history as recent
from operations.collectors import updown_size_history as earlier
from operations.collectors.updown_offset_contracts import STARTS
from operations.collectors.updown_offset_capture import publish

SECONDS = (65, 90, 180, 240)
DELAYS = (200, 350, 500)
CACHE = Path("data/live/btc_exit_books_v2")


def windows(path: Path, starts: list[int]) -> Iterator:
    with duckdb.connect(
        config={
            "threads": 2,
            "memory_limit": "800MB",
            "preserve_insertion_order": False,
        }
    ) as db:
        db.execute(
            "create temporary table wanted (market_slug varchar,s bigint,sec int,t bigint)"
        )
        db.executemany(
            "insert into wanted values (?,?,?,?)",
            [
                (f"btc-updown-5m-{s}", s, k, (s + k) * 1_000_000)
                for s in starts
                for k in SECONDS
            ],
        )
        db.execute(
            """create temporary table anchors as
           select market_slug,s,sec,t,max(epoch_us(local_timestamp)) first_us
           from read_parquet(?) join wanted using (market_slug)
           where event_type='book' and epoch_us(local_timestamp)<=t
           group by market_slug,s,sec,t""",
            [str(path)],
        )
        cursor = db.execute(
            """select s,sec,epoch_us(local_timestamp) as recv,epoch_us("timestamp"),
               event_type,ask_prices,ask_sizes,bid_prices,bid_sizes,
               pc_price,pc_size,pc_side,best_ask,best_bid
           from read_parquet(?,file_row_number=true) join anchors using(market_slug)
           where event_type in ('book','price_change')
             and epoch_us(local_timestamp) between first_us and t+750000
           order by s,sec,recv,file_row_number""",
            [str(path)],
        )
        stream = (r for page in iter(lambda: cursor.fetchmany(50), []) for r in page)
        for (s, k), rows in groupby(stream, lambda r: r[:2]):
            yield s, k, [r[2:] for r in rows]


def sample(rows: list, target: int, counts: Counter) -> dict:
    ticks = snapshots(archive_frames(rows, counts), counts, offset=0)
    result = {}
    for t, q in ticks:
        ms = t - target * 1000
        if ms not in (0, *DELAYS) or not all(k in q for k in ("up", "down")):
            continue
        up, down = q["up"], q["down"]
        if up[2] != down[2]:
            continue
        result[ms] = {
            k: dict(
                asks=q[k][1],
                epoch=q[k][2],
                bids=[[round(1 - p, 6), n] for p, n in q[other][1]],
            )
            for k, other in (("up", "down"), ("down", "up"))
        }
    return result


def build(day: int) -> None:
    archive = next(m for m in (recent, earlier, control) if day in m.DAYS)
    starts = getattr(archive, "STARTS", STARTS)
    planned = [s for s in starts if datetime.fromtimestamp(s, timezone.utc).day == day]
    name = f"l2/date=2026-08-{day:02d}/part-0.parquet"
    path = archive.ROOT / name
    sha = digest(path)
    if sha != archive.FILES[name][1] or len(planned) != 192:
        raise ValueError("Unexpected market schedule or source file")
    counts = Counter()
    data = {s: {} for s in planned}
    for s, k, rows in windows(path, planned):
        if k in data[s] or k not in SECONDS:
            raise ValueError("Unexpected or duplicate checkpoint")
        data[s][k] = sample(rows, s + k, counts)
    CACHE.mkdir(parents=True, exist_ok=True)
    report = dict(day=day, source_sha256=sha, diagnostics=counts, items=data)
    publish(CACHE / f"{day}.json", report)
    print(
        day,
        counts["frames"],
        {k: sum(200 in row.get(k, {}) for row in data.values()) for k in SECONDS},
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("days", nargs="*", type=int)
    for day in parser.parse_args().days or [*earlier.DAYS, *recent.DAYS, *control.DAYS]:
        build(day)
