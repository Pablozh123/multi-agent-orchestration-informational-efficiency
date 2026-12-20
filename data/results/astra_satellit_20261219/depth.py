"""Reconstruct displayed depth for selected test markets only.

PendulumFlow v3.1 Lean (CC BY-NC 4.0), https://archive.pendulumflow.com/formats/v3-to-v31
The explicit mirrored quotes use the retained token's clock. No independent
arrival for that side. Require a book, reconcile quotes, discard ambiguous
same-ms writes until a new absolute update of that level or a snapshot.
An uncertain ask level also blocks the consumption of more expensive offers.
No assumption of queue priority.
"""

import csv
import hashlib
import json
from collections import Counter
from datetime import date, datetime
from decimal import ROUND_HALF_UP
from decimal import Decimal as D
from itertools import groupby
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "archive"
KINDS = {"price_change", "book", "best_bid_ask"}
OPPOSITE = {"BUY": "SELL", "SELL": "BUY"}


def simulate(asks: dict, amount: int, rate: D) -> tuple:
    remaining = D(amount)
    cost = fees = D(0)
    for p in sorted(asks):
        n = min(remaining, asks[p])
        cost += n * p
        fees += n * rate * p * (1 - p)
        remaining -= n
        if not remaining:
            return cost / amount, fees.quantize(D(".00001"), rounding=ROUND_HALF_UP)
    return None, None


def expand(rows: list, yes: int, no: int) -> dict:
    assert yes != no
    result = {"YES": [], "NO": []}
    for r in rows:
        assert r["asset"] in {yes, no}
        direct, other = ("YES", "NO") if r["asset"] == yes else ("NO", "YES")
        result[direct].append(dict(r, mirror=False))
        if not r["mirror"]:
            continue
        assert r["kind"] in KINDS
        twin = r.copy()
        if r["kind"] == "book":
            for dst, src in [("bids", "asks"), ("asks", "bids")]:
                twin[dst] = [dict(price=1 - x["price"], size=x["size"]) for x in r[src]]
        else:
            if r["ask"] is not None and r["bid"] is not None:
                twin.update(bid=1 - r["ask"], ask=1 - r["bid"])
            if r["kind"] == "price_change":
                twin.update(side=OPPOSITE[r["side"]], price=1 - r["price"])
        result[other].append(twin)
    return result


def state(rows: list, cutoff: int, rate: D) -> dict:
    """At both clock cutoffs, update by venue time, with no reliance on tie order."""
    eligible = [
        r for r in rows if r["kind"] in KINDS and max(r["at"], r["recv"]) <= cutoff
    ]
    if not eligible:
        return dict(status="no_book_events")
    levels = {"BUY": {}, "SELL": {}}
    conflicts = {"BUY": set(), "SELL": set()}
    snap = None
    mirror = False
    reason = "no_snapshot"
    for t, group in groupby(eligible, key=lambda r: r["at"]):
        batch = list(group)
        books = [r for r in batch if r["kind"] == "book"]
        if books:
            snap = t
            reason = ""
            mirror = False
            for side, key in [("BUY", "bids"), ("SELL", "asks")]:
                conflicts[side].clear()
                levels[side] = {x["price"]: x["size"] for x in books[0][key]}
                if any(r[key] != books[0][key] for r in books[1:]):
                    reason = "ambiguous_snapshot"
                if any(not 0 < p < 1 or q <= 0 for p, q in levels[side].items()):
                    reason = "invalid_snapshot"
        mirror |= any(r["mirror"] for r in batch)
        updates = {}
        quotes = set()
        for r in batch:
            if r["kind"] == "price_change":
                side, p, q = r["side"], r["price"], r["qty"]
                if not (side in levels and 0 < p < 1 and q >= 0):
                    raise ValueError("price change")
                if (side, p) not in updates:
                    conflicts[side].discard(p)
                if updates.get((side, p), q) != q or (
                    books and levels[side].get(p, 0) != q
                ):
                    conflicts[side].add(p)
                updates[side, p] = q
                if q:
                    levels[side][p] = q
                else:
                    levels[side].pop(p, None)
            if r["bid"] is not None and r["ask"] is not None:
                quotes.add((r["bid"], r["ask"]))
    bid, ask = max(levels["BUY"], default=0), min(levels["SELL"], default=1)
    safe_asks = {
        p: q for p, q in levels["SELL"].items() if p < min(conflicts["SELL"], default=1)
    }
    if not reason and (
        ask >= min(conflicts["SELL"], default=2)
        or bid <= max(conflicts["BUY"], default=-1)
    ):
        reason = "ambiguous_update"
    if len(quotes) > 1:
        reason = "ambiguous_top"
    if not reason and quotes and (bid, ask) not in quotes:
        reason = "quote_mismatch"
    if not reason and bid >= ask:
        reason = "crossed"
    out = dict(
        age_s=(cutoff - t) / 1000,
        snapshot_age_s=(cutoff - snap) / 1000 if snap else None,
        mirror=int(mirror),
        uncertain_levels=sum(map(len, conflicts.values())),
    )
    if reason:
        if len(quotes) == 1:
            b, a = quotes.pop()
            out.update(quoted_bid=b if b > 0 else None, quoted_ask=a if a < 1 else None)
        return dict(out, status=reason)
    out.update(
        status="ok" if ask < 1 else "no_ask",
        bid=bid if bid > 0 else None,
        ask=ask if ask < 1 else None,
        bid_size=levels["BUY"].get(bid),
        ask_size=levels["SELL"].get(ask),
    )
    for n in (1, 10):
        out[f"vwap{n}"], out[f"fee{n}"] = simulate(safe_asks, n, rate)
    return out


def first_buy(rows: list, start: int) -> dict | None:
    buys = [
        r
        for r in rows
        if r["kind"] == "last_trade_price"
        and r["side"] == "BUY"
        and start <= r["at"] < start + 2100000
    ]
    return min(
        buys, key=lambda r: (r["at"], r["recv"], r.get("ordinal", 0)), default=None
    )


def read_events(con: duckdb.DuckDBPyConnection, day: str, targets: list) -> dict | None:
    p = CACHE / f"{day}T19.weather.parquet"
    if not p.is_file():
        return None
    manifest = json.loads((CACHE / f"{day}.manifest.json").read_bytes())
    assert manifest["mirror_rule"] == "mirror-exact-v2"
    (item,) = [
        f
        for f in manifest["files"]
        if f["category"] == "weather" and f["role"] == "lean"
    ]
    assert (
        p.name == item["file"]
        and hashlib.sha256(p.read_bytes()).hexdigest() == item["sha256"]
    )
    ids = {bytes.fromhex(t["condition"][2:]): [] for t in targets}
    assert 1 <= len(ids) <= 2 and all(len(k) == 32 for k in ids)
    # Complete local stream, as even one omitted size change may invalidate the reconstructed book.
    q = con.execute(
        """
      SELECT market,asset_id,event_type AS kind,epoch_ms(timestamp) AS "at",
          epoch_ms(timestamp)+recv_lag_ms AS recv,row_ordinal AS ordinal,mirror_dropped AS mirror,
          side, price, size AS qty, best_bid AS bid, best_ask AS ask, bids, asks
      FROM read_parquet(?) WHERE market IN (SELECT unnest(?))
        AND event_type IN ('book','price_change','best_bid_ask','last_trade_price')
      ORDER BY timestamp, recv, row_ordinal
    """,
        [str(p), list(ids)],
    )
    fields = [c[0] for c in q.description]
    while batch := q.fetchmany(50):
        for x in batch:
            r = dict(zip(fields, x))
            r["asset"] = int.from_bytes(r.pop("asset_id"), "big")
            ids[r.pop("market")].append(r)
    return ids


def replay(t: dict, events: dict | None) -> list:
    start = int(datetime.fromisoformat(t["day"] + "T19:25:00+00:00").timestamp() * 1000)
    fee = D(t["fee"])
    assert 0 <= fee <= 1
    raw = [] if events is None else events[bytes.fromhex(t["condition"][2:])]
    series = expand(raw, int(t["yes"]), int(t["no"]))
    output = []
    for side, rows in series.items():
        base = dict(day=t["day"], s=t["s"], side=side, condition=t["condition"])
        buy = first_buy(rows, start)
        if buy:
            assert buy["qty"] > 0 and 0 < buy["price"] < 1
            base.update(
                buy_delay_s=(buy["at"] - start) / 1000,
                buy_price=buy["price"],
                buy_size=buy["qty"],
                buy_recv_ms=buy["recv"] - buy["at"],
                buy_same_ms=sum(
                    1
                    for r in rows
                    if r["kind"] == "last_trade_price"
                    and r["side"] == "BUY"
                    and r["at"] == buy["at"]
                ),
            )
        for a in [0, 5, 60, 300, 900, "buy"]:
            row = dict(base, anchor=a)
            if events is None:
                row.update(status="missing_hour")
            elif not raw:
                row.update(status="missing_market")
            elif a == "buy" and not buy:
                row.update(status="no_buy")
            else:
                cutoff = buy["at"] - 1 if a == "buy" else start + 1000 * a
                row.update(delay_s=(cutoff - start) / 1000, **state(rows, cutoff, fee))
            output.append(row)
    return output


def main() -> None:
    with (ROOT / "targets.csv").open(encoding="utf-8-sig") as f:
        targets = sorted(
            [
                r
                for r in csv.DictReader(f)
                if r["s"] in {"SFO", "SEA"}
                and date(2026, 11, 24)
                <= date.fromisoformat(r["day"])
                <= date(2026, 12, 16)
            ],
            key=lambda x: (x["day"], x["s"]),
        )
    assert len({(t["day"], t["s"]) for t in targets}) == len(targets) > 0
    output = []
    with duckdb.connect(config={"threads": 3}) as con:
        for day, group in groupby(targets, key=lambda t: t["day"]):
            markets = list(group)
            data = read_events(con, day, markets)
            for t in markets:
                output.extend(replay(t, data))
    assert len(output) == len(targets) * 12
    with (ROOT / "depth_replay.csv").open("w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=list(dict.fromkeys(k for r in output for k in r))
        )
        writer.writeheader()
        writer.writerows(output)
    print(len(targets), Counter(r["status"] for r in output))
    print("t0", Counter(r["status"] for r in output if r["anchor"] == 0))
    print(
        "first BUY before hour end",
        sum("buy_delay_s" in r for r in output if r["anchor"] == 0),
    )


if __name__ == "__main__":
    main()
