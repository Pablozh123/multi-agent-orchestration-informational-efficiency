"""Checked subset of December 5 replay, with variable payout and strict depth."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from itertools import groupby
from bisect import bisect_right
from detail import fair, load, rs
import json

ZERO, ONE = D(0), D(1)
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
ZURICH = timezone(timedelta(hours=1))


def to_ms(stamp):
    return (datetime.fromisoformat(stamp) - EPOCH) // timedelta(milliseconds=1)


def zurich(ms):
    return (
        (EPOCH + timedelta(milliseconds=ms))
        .astimezone(ZURICH)
        .isoformat(timespec="milliseconds")
    )


def nullable_price(value):
    return None if value is None or not ZERO < D(value) < ONE else D(value)


def complement(row, asset):
    mirror = row.copy()
    mirror["asset_id"] = asset
    mirror["sequence"] += row["twin_seq_delta"]
    mirror["recv_lag_ms"] += row["twin_recv_delta_ns"] // 1_000_000
    for src, dst in (("ask", "bid"), ("bid", "ask")):
        value = row["best_" + src]
        mirror["best_" + dst] = None if value is None else str(ONE - D(value))
        levels = row[src + "s"]
        mirror[dst + "s"] = (
            None
            if levels is None
            else [
                {"price": str(ONE - D(level["price"])), "size": level["size"]}
                for level in levels
            ]
        )
    if row["event_type"] == "price_change":
        mirror["price"] = str(ONE - D(row["price"]))
        mirror["side"] = {"BUY": "SELL", "SELL": "BUY"}[row["side"]]
    mirror["is_twin"] = True
    return mirror


def economics(levels, rate, payout):
    quantity = sum((size for _, size in levels), ZERO)
    fee = sum((size * rate * price * (ONE - price) for price, size in levels), ZERO)
    cost = sum((price * size for price, size in levels), ZERO)
    return {
        "shares": quantity,
        "cost_usd": cost,
        "fee_usd": fee,
        "net_usd": payout * quantity - cost - fee,
    }


def quote_timeline(rows, rate, min_order, cutoff, payout):
    sides = {"BUY": {}, "SELL": {}}
    has_snapshot = False
    best_ask = None
    best_bid = None
    snapshot_ms = None
    quantity_change = None
    quotes = []
    for ms, group in groupby(rows, key=lambda row: row["_ms"]):
        if ms >= cutoff:
            break
        for row in group:
            kind = row["event_type"]
            if kind == "book":
                sides = {
                    side: {
                        D(level["price"]): D(level["size"])
                        for level in row[key]
                        if nullable_price(level["price"]) is not None
                        and D(level["size"]) > ZERO
                    }
                    for side, key in (("BUY", "bids"), ("SELL", "asks"))
                }
                best_ask = min(sides["SELL"], default=None)
                best_bid = max(sides["BUY"], default=None)
                has_snapshot, snapshot_ms, quantity_change = True, ms, None
            elif kind in ("price_change", "best_bid_ask"):
                best_ask = nullable_price(row["best_ask"])
                best_bid = nullable_price(row["best_bid"])
                if kind == "price_change":
                    price, size = D(row["price"]), D(row["size"])
                    if size > ZERO:
                        sides[row["side"]][price] = size
                    else:
                        sides[row["side"]].pop(price, None)
                    if row["side"] == "SELL" and price == best_ask and size > ZERO:
                        quantity_change = (ms, price, size)
        ask_levels = sides["SELL"]
        known_levels = best_ask is not None and best_ask in ask_levels
        l1_coherent = min(ask_levels, default=None) == best_ask
        bid_coherent = max(sides["BUY"], default=None) == best_bid
        crossed = best_ask is not None and best_bid is not None and best_bid >= best_ask
        direct = (
            quantity_change is not None
            and quantity_change[0] == ms
            and quantity_change[1] == best_ask
        )
        size = (
            ask_levels[best_ask]
            if known_levels and (direct or has_snapshot and l1_coherent) and not crossed
            else None
        )
        if size is not None and has_snapshot and l1_coherent and bid_coherent:
            supported_levels = sorted(ask_levels.items())
            evidence = "L2 snapshot plus absolute deltas, best bid/ask agree"
        elif size is not None:
            supported_levels = [(best_ask, size)]
            evidence = "best ask level by snapshot/delta"
        else:
            supported_levels, evidence = [], None
        positive_levels = [
            (p, q)
            for p, q in supported_levels
            if payout - p - rate * p * (ONE - p) > ZERO
        ]
        minimum_order_levels = []
        remaining = min_order
        for price, amount in supported_levels:
            if remaining <= ZERO:
                break
            quantity = min(amount, remaining)
            minimum_order_levels.append((price, quantity))
            remaining -= quantity
        minimum_order = (
            economics(minimum_order_levels, rate, payout) if remaining == ZERO else None
        )
        candidate = {
            "ms": ms,
            "bid": best_bid,
            "ask": best_ask,
            "ask_size": size,
            "ask_level": economics([(best_ask, size)], rate, payout)
            if size is not None
            else None,
            "profitable_depth": economics(positive_levels, rate, payout),
            "positive_levels": positive_levels,
            "levels": supported_levels,
            "minimum_order": minimum_order,
            "snapshot_ms": snapshot_ms,
            "evidence": evidence,
        }
        if not quotes or any(
            candidate[k] != quotes[-1][k]
            for k in (
                "bid",
                "ask",
                "ask_size",
                "levels",
                "snapshot_ms",
                "minimum_order",
                "evidence",
            )
        ):
            quotes.append(candidate)
    return quotes


def case(slug_part, day, hours):
    (m,) = [x for x in fair if slug_part in x["slug"]]
    assert m["feeSchedule"]["exponent"] == 1 and m["feesEnabled"]
    rate = D(str(m["feeSchedule"]["rate"]))
    tok = m["positionIds"]
    tape = [[], []]
    for h in hours:
        for r in load(f"archive/2026-12-{day}T{h:02}/rows.json")["rows"]:
            if r["market"] != m["conditionId"]:
                continue
            side = tok.index(str(int(r["asset_id"], 16)))
            r["_ms"] = to_ms(r["timestamp"])
            tape[side].append(r)
            if r["mirror_dropped"]:
                tape[1 - side].append(complement(r, hex(int(tok[1 - side]))))
    out = []
    for i, a in enumerate(tape):
        a.sort(key=lambda x: (x["_ms"], x["sequence"], x["row_ordinal"]))
        pay = D(rs[m["conditionId"]]["payouts"][i]) / 1000000
        q = quote_timeline(
            [
                r
                for r in a
                if r["event_type"] in ("book", "price_change", "best_bid_ask")
            ],
            rate,
            D(m["orderMinSize"]),
            a[-1]["_ms"] + 1,
            pay,
        )
        out.append(
            dict(
                name=json.loads(m["outcomes"])[i],
                pay=pay,
                q=q,
                clock=[x["ms"] for x in q],
                t=a,
                rate=rate,
            )
        )
    return out


def at(book, t):
    i = bisect_right(book["clock"], t) - 1
    return book["q"][i] if i >= 0 else None


def fill(book, q, n=200):
    if not q or q["evidence"] != "L2 snapshot plus absolute deltas, best bid/ask agree":
        return None
    levels = []
    for p, s in q["levels"]:
        used = min(s, n)
        levels.append((p, used))
        n -= used
        if not n:
            return economics(levels, book["rate"], book["pay"])
    return None
