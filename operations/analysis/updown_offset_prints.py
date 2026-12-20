"""Offline YES-side checks and external BUY corroboration. All archive times in microseconds."""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter, defaultdict
from itertools import groupby
import json
from pathlib import Path
from typing import NamedTuple, Iterator

import duckdb

from operations.analysis.updown_pm_prints import FRESH
from operations.analysis.updown_reclock import digest
from operations.collectors.updown_offset_history import DAYS, FILES, ROOT, REVISION
from operations.collectors.updown_offset_contracts import STARTS

FRESH_US = FRESH * 1000
CONTROL = Path("data/results/updown_offset_history_20261220.json")
OUT = Path("data/results/updown_offset_prints_20261220.json")


class Trade(NamedTuple):
    ts: int
    received: int
    outcome: str
    side: str
    price: float
    size: float


def classify(bid: float, ask: float, p: Trade) -> str:
    """Expected trade price if this is the YES book versus the NO book."""
    if bid is None or ask is None or not 0 < bid < ask < 1:
        return "invalid"
    normal, other = (ask, 1 - bid) if p.side == "BUY" else (bid, 1 - ask)
    if abs(normal - other) < 0.10 - 1e-10:
        return "ambiguous"
    if p.outcome == "no":
        normal, other = other, normal
    if abs(p.price - normal) <= 0.01 + 1e-10:
        return "yes"
    if abs(p.price - other) <= 0.01 + 1e-10:
        return "inverted"
    return "neither"


def contrast(start: int, quotes: list, trades: list[Trade]) -> list:
    """Match the last quote received strictly before the print's exchange time."""
    s = start * 1_000_000
    quotes = sorted(quotes, key=lambda b: b[1])
    recv = [q[1] for q in quotes]
    result = []
    for p in sorted(trades, key=lambda t: (t.ts, t.received)):
        if not s <= p.ts <= p.received < s + 55_000_000:
            continue
        i = bisect_left(recv, p.ts) - 1
        label = "stale"
        if i >= 0:
            ts, at, bid, ask = quotes[i]
            if s <= ts <= at and p.ts - ts <= FRESH_US:
                label = classify(bid, ask, p)
        result.append((p.outcome, label))
    return result


def orientation(sample: dict) -> dict:
    result = {}
    for token in ("yes", "no"):
        counts = Counter()
        first = Counter()
        markets = Counter()
        for pairs in sample.values():
            labels = [label for outcome, label in pairs if outcome == token]
            counts.update(labels)
            good = [v for v in labels if v in {"yes", "inverted", "neither"}]
            if good:
                first[good[0]] += 1
                delta = good.count("yes") - good.count("inverted")
                markets["yes" if delta > 0 else "inverted" if delta < 0 else "tie"] += 1
        separated = sum(counts[k] for k in ("yes", "inverted", "neither"))
        result[token] = dict(
            counts=counts,
            first=first,
            market_votes=markets,
            separated=separated,
            aligned_pct=round(100 * counts["yes"] / separated, 3)
            if separated
            else None,
            first_aligned_pct=round(100 * first["yes"] / first.total(), 3)
            if first
            else None,
        )
    return result


def inspect(event: dict, trades: list[Trade]) -> dict:
    start = event["start"]
    d = event["decision"]
    target = {"down": "no", "up": "yes"}.get(d["side"])
    if (
        not target
        or d["market"] != f"btc-updown-5m-{start}"
        or event["minutes"] != 5
        or start % 900 not in (300, 600)
        or not 60000 <= d["t"] - start * 1000 < 62000
        or event["trials"]["200ms"]["status"] != "observed"
        or not 0 < d["pm_limit"] < 1
    ):
        raise ValueError("inconsistent control")
    due = (d["t"] + 200) * 1000
    end = due + 2_000_000
    buys = [
        p
        for p in trades
        if due <= p.ts <= end
        and p.outcome == target
        and p.side == "BUY"
        and p.price <= d["pm_limit"]
        and p.size >= 10
    ]
    fresh = [p for p in buys if 0 <= p.received - p.ts <= FRESH_US]
    return dict(
        start=start,
        outcome=target,
        reported=bool(buys),
        fresh=bool(fresh),
        both_in_window=any(p.received <= end for p in fresh),
        first_lag_us=min((p.ts - due for p in buys), default=None),
    )


def verify_control(report: dict, hashes: dict) -> list[dict]:
    events = report["events"]
    included = {e["start"] for e in events}
    excluded = {int(s) for s in report["excluded"]}
    if (
        report["revision"] != REVISION
        or report["planned"] != len(STARTS)
        or report["hashes"] != {k: v for k, v in hashes.items() if k.startswith("l2/")}
        or included & excluded
        or len(included) != len(events)
        or included | excluded != set(STARTS)
    ):
        raise ValueError("control and archive disagree")
    return events


def corroborate(events: list[dict], trades: dict) -> dict:
    seen = set()
    rows = []
    for event in events:
        start = event["start"]
        if start in seen or start not in STARTS:
            raise ValueError("unexpected or duplicate market")
        seen.add(start)
        if event.get("trials", {}).get("200ms", {}).get("status") == "observed":
            rows.append(inspect(event, trades.get(start, [])))
    totals = dict(
        events=len(events),
        observed=len(rows),
        without_prints=sum(not trades.get(row["start"]) for row in rows),
    )
    for field in ("reported", "fresh", "both_in_window"):
        n = sum(row[field] for row in rows)
        totals[field] = n
        totals[field + "_pct"] = round(100 * n / len(rows), 3) if rows else None
    return dict(totals, rows=rows)


def frames(db, path: Path, kind: str) -> Iterator[tuple]:
    columns = {
        "trades": "outcome,side,price,size",
        "book": "list_max(bid_prices),list_min(ask_prices)",
        "price_change": "best_bid,best_ask",
    }
    event = "last_trade_price" if kind == "trades" else kind
    cutoff = 65_000_000 if kind == "trades" else 55_000_000
    cursor = db.execute(
        f"""SELECT market_slug, epoch_us(timestamp), epoch_us(local_timestamp), {columns[kind]}
        FROM read_parquet(?, hive_partitioning=false)
        WHERE event_type=? AND epoch_us(timestamp)%900000000>=300000000
          AND epoch_us(timestamp)%300000000<?""",
        [str(path), event, cutoff],
    )
    while chunk := cursor.fetchmany(8192):
        yield from chunk


def load_day(db, path: Path, slots: set[int]) -> dict:
    result = defaultdict(list)
    for market, ts, recv, token, side, price, qty in frames(db, path, "trades"):
        start = ts // 300_000_000 * 300
        if start not in slots or market != f"btc-updown-5m-{start}":
            continue
        if (
            token not in ("yes", "no")
            or side not in ("BUY", "SELL")
            or not 0 < price < 1
            or not qty > 0
        ):
            raise ValueError("invalid trade")
        result[start].append(Trade(ts, recv, token, side, price, qty))
    return result


def match_day(db, path: Path, kind: str, trades: dict) -> dict:
    result = {}
    for market, group in groupby(frames(db, path, kind), key=lambda row: row[0]):
        start = int(market.rsplit("-", 1)[-1])
        if start not in trades:
            continue
        if market != f"btc-updown-5m-{start}" or start in result:
            raise ValueError("market mismatch or split input")
        result[start] = contrast(start, [q[1:] for q in group], trades[start])
    for start in trades.keys() - result.keys():
        result[start] = contrast(start, [], trades[start])
    return result


def open_read():
    return duckdb.connect(
        config=dict(
            threads=1,
            memory_limit="110MB",
            temp_directory="",
            autoinstall_known_extensions=False,
            autoload_known_extensions=False,
        )
    )


def analyse() -> dict:
    methods = ("book", "price_change")
    hashes = {}
    trades = {}
    samples = {k: {} for k in methods}
    daily = {}
    with open_read() as db:
        for day in DAYS:
            paths = {}
            for kind in ("trades", "l2"):
                name = f"{kind}/date=2026-08-{day}/part-0.parquet"
                paths[kind] = ROOT / name
                hashes[name] = digest(paths[kind])
                if hashes[name] != FILES[name][1]:
                    raise ValueError("archive digest mismatch")
            tape = load_day(db, paths["trades"], set(STARTS))
            if tape.keys() & trades.keys():
                raise ValueError("duplicate archive day")
            daily[day] = dict(markets_with_trades=len(tape))
            for kind in methods:
                sample = match_day(db, paths["l2"], kind, tape)
                samples[kind].update(sample)
                daily[day][kind] = orientation(sample)
                print(day, kind, daily[day][kind]["yes"]["aligned_pct"], flush=True)
            for s, prints in tape.items():
                trades[s] = [t for t in prints if t.ts >= s * 1_000_000 + 60_000_000]
    result = dict(
        revision=REVISION,
        hashes=hashes,
        scheduled=len(STARTS),
        by_day=daily,
        alignment={k: orientation(v) for k, v in samples.items()},
    )
    events = verify_control(json.loads(CONTROL.read_bytes()), hashes)
    result["control_sha256"] = digest(CONTROL)
    result["purchases"] = corroborate(events, trades)
    return result


if __name__ == "__main__":
    OUT.write_text(
        json.dumps(analyse(), allow_nan=False, indent=2) + "\n", encoding="utf8"
    )
