"""Public BUY corroboration for original ten-share signals displaying >=500 at the limit.

No settlement or later book data enter selection. A print is evidence of someone
else's transaction, not a fill of the simulated order.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import json
from math import isfinite
from pathlib import Path

from operations.analysis import updown_offset_prints as archive
from operations.analysis.updown_offset_prints import Trade
from operations.analysis.updown_pairs import depth
from operations.analysis.updown_reclock import digest
from operations.analysis.updown_size_books import CACHE
from operations.collectors import updown_size_history as earlier

OUT = Path("data/results/updown_depth_prints_20261220.json")
SIZES = (10, 50, 100, 500)
WINDOWS = (250, 2000)


def selected(start: int, sig: dict | None) -> bool:
    if sig is None:
        return False
    if (
        start % 900 not in (300, 600)
        or sig["side"] not in ("up", "down")
        or type(sig["t"]) is not int
        or sig["t"] % 50
        or not 60000 <= sig["t"] - start * 1000 < 62000
        or not 0 < sig["cap"] < 1
        or any(not (0 < p < 1 and 0 < q and isfinite(q)) for p, q in sig["offers"])
    ):
        raise ValueError("invalid decision")
    return depth(sig["offers"], sig["cap"]) >= 500


def measure(start: int, sig: dict, trades: list[Trade]) -> dict:
    if not selected(start, sig):
        raise ValueError("missing initial depth")
    due = (sig["t"] + 200) * 1000
    target = "yes" if sig["side"] == "up" else "no"
    eligible = [
        p
        for p in trades
        if p.side == "BUY"
        and p.outcome == target
        and p.price <= sig["cap"]
        and due <= p.ts <= due + 2000000
    ]
    result = dict(
        start=start,
        arrival_us=due,
        token=target,
        limit=sig["cap"],
        depth=depth(sig["offers"], sig["cap"]),
    )
    for ms in WINDOWS:
        end = due + ms * 1000
        hits = [p for p in eligible if p.ts <= end]
        # Market, token and direction are fixed. The archive provides no trade ID.
        unique = {(p.ts, p.price, p.size) for p in hits}
        fresh = {
            (p.ts, p.price, p.size)
            for p in hits
            if p.received <= end and 0 <= p.received - p.ts <= archive.FRESH_US
        }
        largest = {}
        for ts, _, qty in unique:
            largest[ts] = max(largest.get(ts, 0), qty)
        result[f"{ms}ms"] = dict(
            duplicates=len(hits) - len(unique),
            unique=len(unique),
            single=max(largest.values(), default=0),
            cumulative=float(sum(Decimal(str(q)) for _, _, q in unique)),
            one_per_timestamp=float(sum(Decimal(str(q)) for q in largest.values())),
            fresh_single=max((q for _, _, q in fresh), default=0),
            fresh_cumulative=float(sum(Decimal(str(q)) for _, _, q in fresh)),
        )
    return result


def summary(rows: list[dict]) -> dict:
    n = len(rows)
    if n != len({r["start"] for r in rows}):
        raise ValueError("duplicate market")
    out = dict(signals=n)
    for ms in WINDOWS:
        key = f"{ms}ms"
        records = [r[key] for r in rows]
        table = out[key] = dict(
            duplicates=sum(v["duplicates"] for v in records),
            unique=sum(v["unique"] for v in records),
            without_match=sum(v["unique"] == 0 for v in records),
        )
        for size in SIZES:
            counts = table[str(size)] = {}
            for metric in (
                "single",
                "cumulative",
                "one_per_timestamp",
                "fresh_single",
                "fresh_cumulative",
            ):
                hits = sum(v[metric] >= size for v in records)
                counts[metric] = hits
                counts[metric + "_pct"] = round(100 * hits / n, 3) if n else None
    return out


def analyse() -> dict:
    inputs, rows, periods = {}, {}, {}
    with archive.open_read() as db:
        for label, source in (("earlier", earlier), ("original", archive)):
            original = 0
            batch = []
            for day in source.DAYS:
                path = CACHE / f"{day}.json"
                book = json.loads(path.read_bytes())
                name = f"trades/date=2026-08-{day}/part-0.parquet"
                tape = source.ROOT / name
                trade_hash = digest(tape)
                if (
                    book["source"] != source.FILES[name.replace("trades/", "l2/")][1]
                    or trade_hash != source.FILES[name][1]
                ):
                    raise ValueError("mismatched archive")
                items = book["items"]
                schedule = {
                    s
                    for s in source.STARTS
                    if datetime.fromtimestamp(s, timezone.utc).day == day
                }
                if (
                    len(items) != len(schedule)
                    or {e["start"] for e in items} != schedule
                ):
                    raise ValueError("incomplete daily input")
                original += sum(e["signal"] is not None for e in items)
                signals = {
                    e["start"]: e["signal"]
                    for e in items
                    if selected(e["start"], e["signal"])
                }
                trades = archive.load_day(db, tape, set(signals))
                records = [
                    measure(s, sig, trades.get(s, []))
                    for s, sig in sorted(signals.items())
                ]
                inputs[day] = dict(
                    cache_sha256=digest(path),
                    book_sha256=book["source"],
                    trades_sha256=trade_hash,
                    selected=len(records),
                )
                batch.extend(records)
            periods[label] = dict(original=original, **summary(batch))
            rows[label] = batch
    all_rows = rows["earlier"] + rows["original"]
    return dict(
        revision=archive.REVISION,
        depth_filter=500,
        delay_ms=200,
        freshness_ms=archive.FRESH_US // 1000,
        deduplication="market, token, BUY, exchange timestamp (us), price, shares",
        fresh="both timestamps in window and nonnegative receive lag <= freshness_ms",
        one_per_timestamp="largest qualifying BUY per reported exchange timestamp",
        inputs=inputs,
        periods=periods,
        overall=summary(all_rows),
        rows=all_rows,
    )


if __name__ == "__main__":
    OUT.write_text(
        json.dumps(analyse(), indent=2, allow_nan=False) + "\n", encoding="utf8"
    )
