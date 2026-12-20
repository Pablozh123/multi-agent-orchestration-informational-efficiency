"""Offline receipt-time BTC 5m replay for the fixed August sample."""

from collections import Counter, defaultdict
from collections.abc import Iterator
from datetime import datetime, timezone
from itertools import groupby
import json
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

from operations.analysis.updown_btc10_control import observe
from operations.analysis.updown_offset import aggregate
from operations.analysis.updown_offset_book import reconstruct, priced
from operations.analysis.updown_reclock import digest
from operations.collectors.updown_offset_contracts import STARTS, SOURCE
from operations.collectors.updown_offset_history import (
    ROOT,
    REVISION,
    DAYS,
    FILES,
    MARKETS,
)

OUT = Path("data/results/updown_offset_history_20261220.json")


def windows(path: Path, starts: list[int]) -> Iterator:
    """Stream the last prior snapshot and following deltas. Never query outcome fields."""
    with duckdb.connect(
        config={
            "threads": 2,
            "memory_limit": "850MB",
            "preserve_insertion_order": False,
        }
    ) as db:
        db.execute("create temporary table wanted (market_slug varchar,s bigint)")
        db.executemany(
            "insert into wanted values (?,?)",
            [(f"btc-updown-5m-{s}", s) for s in starts],
        )
        db.execute(
            """create temporary table anchors as
         select market_slug,s,max(epoch_us(local_timestamp)) as first_us
         from read_parquet(?) join wanted using(market_slug)
         where event_type='book' and epoch_us(local_timestamp)<=s*1000000+59800000
         group by market_slug,s""",
            [str(path)],
        )
        cursor = db.execute(
            """select s, epoch_us(local_timestamp) as recv, epoch_us("timestamp"),
             event_type,ask_prices,ask_sizes,bid_prices,bid_sizes,
             pc_price,pc_size,pc_side,best_ask,best_bid
         from read_parquet(?,file_row_number=true) join anchors using(market_slug)
         where event_type in ('book','price_change')
          and epoch_us(local_timestamp)>=first_us and epoch_us(local_timestamp)<s*1000000+65000000
         order by s,recv,file_row_number""",
            [str(path)],
        )
        stream = (r for page in iter(lambda: cursor.fetchmany(50), []) for r in page)
        for s, rows in groupby(stream, lambda r: r[0]):
            yield s, [row[1:] for row in rows]


def attach(event: dict, contract: dict, winner: str | None) -> dict:
    expected = {"Up": "yes", "Down": "no"}[contract["winner"]]
    if winner is not None and winner != expected:
        raise ValueError("Archive outcome conflicts with Gamma")
    return dict(
        event,
        settlement=dict(
            winner=contract["winner"],
            sha256=contract["sha256"],
            check=contract["check"],
            archive=winner,
        ),
    )


def market(s: int) -> dict:
    c = json.loads((ROOT / "contracts" / f"{s}.json").read_bytes())
    if (
        c["slug"] != f"btc-updown-5m-{s}"
        or c["start"] != s
        or c["end"] != s + 300
        or c["up"] == c["down"]
        or c["minimum"] != 5
        or c["source"] != SOURCE
        or not 0 < c["rate"] < 1
        or c["fee_schedule"]["exponent"] != 1
        or c["resolution"] != "resolved"
        or not c["fees_enabled"]
    ):
        raise ValueError("Unverified historical contract")
    return c


def study() -> dict:
    info = json.loads((ROOT / "manifest.json").read_bytes())
    if info["revision"] != REVISION or digest(ROOT / MARKETS) != info["markets_sha256"]:
        raise ValueError("Archive version mismatch")
    roster = pq.read_table(
        ROOT / MARKETS, columns=["market_slug", "winning_outcome"]
    ).to_pylist()
    outcomes = {r["market_slug"]: r["winning_outcome"] for r in roster}
    if len(outcomes) != len(roster):
        raise ValueError("Duplicate markets")
    groups = defaultdict(list)
    counts = Counter()
    seen = set()
    issues = {}
    source_hashes = {}
    for day in DAYS:
        name = f"l2/date=2026-08-{day}/part-0.parquet"
        path = ROOT / name
        source_hashes[name] = digest(path)
        if source_hashes[name] != FILES[name][1]:
            raise ValueError("Book hash mismatch")
        schedule = [
            s for s in STARTS if datetime.fromtimestamp(s, timezone.utc).day == day
        ]
        for s, rows in windows(path, schedule):
            if s in seen or s not in schedule:
                raise ValueError("Unexpected market")
            seen.add(s)
            grid = reconstruct(rows, s, counts)
            if not any(60000 <= t - s * 1000 < 62000 for t in grid):
                issues[s] = "no_fresh_window"
                continue
            c = market(s)
            base = {k: c[k] for k in ("start", "end", "up", "down", "minimum", "slug")}
            for key, rate in [
                ("current", 0.05),
                ("contract", c["rate"]),
                ("high", 0.07),
            ]:
                m = dict(base, venue="pm", rate=rate)
                choice = observe(priced(grid, m), m)
                groups[key].append(attach(choice, c, outcomes[c["slug"]]))
        print(day, len(seen), len(issues), counts, flush=True)
    for s in set(STARTS) - seen:
        issues[s] = "missing_book"
    primary = groups["current"]
    if not primary or len(primary) + len(issues) != len(STARTS):
        raise ValueError("Missing sample accounting")
    verified = [e for e in primary if e["settlement"]["check"] == "payout_and_prices"]
    return dict(
        protocol="docs/project/BTC500_2026-12-20.md",
        revision=REVISION,
        hashes=source_hashes,
        planned=len(STARTS),
        excluded=issues,
        diagnostics=counts,
        archive_missing_outcome=sum(
            e["settlement"]["archive"] is None for e in primary
        ),
        rates=Counter(e["rate"] for e in groups["contract"]),
        scenarios={k: aggregate(v) for k, v in groups.items()},
        checked_prices=aggregate(verified),
        events=primary,
    )


if __name__ == "__main__":
    report = study()
    temp = OUT.with_suffix(".tmp")
    temp.write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf8"
    )
    temp.replace(OUT)
    print(report["scenarios"]["current"]["by_delay"]["200ms"])
