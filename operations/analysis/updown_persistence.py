"""Recheck the first strict signals against raw, independently requested books."""

from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from typing import NamedTuple

from operations.analysis.updown_impulse import rows
from operations.analysis.updown_pairs import ask, depth

WINDOW = 5000


class Quote(NamedTuple):
    received: int  # ms relative to signal
    source: int  # PM exchange time corrected to local, or Limitless request start
    cost: float | None  # None means insufficient size within the initial limit
    partial: tuple[float, float] | None = None  # visible DEX shares and total cost
    below_minimum: bool = False


def assess(
    pm: list[Quote],
    dex: list[Quote],
    delay: int,
    pm_delay: int = 200,
    ack_ms: int | None = None,
    size: int = 50,
) -> dict:
    """One decision. Neither prices nor failures after it enter signal selection."""

    def latest(t: int) -> Quote | None:
        row = next((x for x in reversed(pm) if x.received <= t), None)
        if row and row.source <= row.received and 0 <= t - row.source <= 100:
            return row
        return None

    def fresh(row: Quote) -> bool:
        return 0 <= row.received - row.source <= 500

    broken = min(
        (
            x.received
            for book in (pm, dex)
            for x in book
            if x.received > 0 and x.cost is None
        ),
        default=None,
    )
    checks = [
        x
        for x in dex
        if x.source > 0 and fresh(x) and (broken is None or x.received < broken)
    ]
    positive = [
        x.received
        for x in checks
        if (y := latest(x.received))
        and x.cost is not None
        and y.cost is not None
        and x.cost + y.cost < size
    ]
    result = dict(
        first_break_ms=broken,
        new_requests=len(checks),
        independent_positive=len(positive),
        last_positive_ms=max(positive, default=None),
        status="unconfirmed",
        net=None,
    )
    # Select on request time only. A bad first response cannot be replaced by a later one.
    decision = next((x for x in dex if x.source >= 1000), None)
    if broken is not None and broken <= (decision.received if decision else 1000):
        result.update(status="lost")
        return result
    if not decision or decision.received > 2000 or decision.received not in positive:
        return result
    start = decision.received
    result.update(decision_ms=start, pm_arrival_ms=start + pm_delay, status="unknown")
    p = latest(start + pm_delay)
    if p:
        result.update(pm_cost=p.cost)
        if p.below_minimum:
            return result
    if ack_ms is not None:
        if not p:
            return result
        if p.cost is None:
            result.update(status="miss", net=0)
            return result
        delay += pm_delay + ack_ms
    fill = next((x for x in dex if x.source >= start + delay), None)
    if not fill or fill.received > start + delay + 1000 or not fresh(fill):
        return result
    result.update(dex_confirmed_ms=fill.received, dex_cost=fill.cost)
    if not p:
        return result
    if p.cost is None and fill.partial:
        return dict(result, status="partial_dex_only", net=-fill.partial[1],
                    partial=dict(shares=fill.partial[0], dex_cost=fill.partial[1]))
    if p.cost is not None and fill.cost is None and fill.partial:
        quantity, paid = fill.partial
        result["partial"] = dict(
            shares=quantity,
            dex_cost=paid,
            uncovered=round(size - quantity, 6),
            if_pm_wins=round(size - p.cost - paid, 6),
            if_dex_wins=round(quantity - p.cost - paid, 6),
        )
    if p.cost is not None and fill.cost is not None:
        result.update(status="pair", net=round(size - p.cost - fill.cost, 6))
    elif p.cost is not None or fill.cost is not None:
        result.update(
            status="pm_only" if fill.cost is None else "dex_only",
            net=-(p.cost or fill.cost),
        )
    else:
        result.update(status="miss", net=0)
    return result


def window(root: Path, replay: dict, signal: dict, side: str) -> list[Quote]:
    """Read the exact capture segment. Never stitch across disconnects or rejected books."""
    index = 0 if side == "up" else 1
    t, slug = signal["t"], signal[side]
    venue = "pm" if "updown" in slug else "limitless"
    wanted = t - signal["ages_ms"][index]
    for name, evidence in replay["sources"].items():
        path = root / name
        if (
            path.stem != slug.split("-")[0]
            or not 0 <= wanted - int(path.parent.name) * 1000 < 301000
        ):
            continue
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != evidence["sha256"]:
            raise ValueError("Manifest changed")
        info = json.loads(raw)
        market = next((m for m in info["markets"] if m["slug"] == slug), None)
        if not market:
            continue
        market["venue"] = venue
        meta = info[venue]
        if meta["sha256"] != evidence["tape_sha256"]:
            raise ValueError("Tape differs from signal input")
        errors = [x[0] for x in meta["errors"]]
        session = bisect_right(errors, t)
        result = []
        end = min(t + WINDOW, market["end"] * 1000 - replay["clock_ms"] - 1)
        for now, epoch, updates in rows(path.with_suffix(f".{venue}.gz"), meta, (wanted, end)):
            if epoch != session:
                continue
            for token, stamp, levels, bids, *request in updates:
                if token != market[side]:
                    continue
                if not result and now > wanted:
                    break
                source = (
                    request[0] if venue == "limitless" else stamp - replay["clock_ms"]
                )
                quote = ask(market, levels, signal["q"])
                cost = (
                    quote[0] if quote and quote[1] <= signal["limits"][index] else None
                )
                partial = None
                if levels and bids and levels[0][0] <= bids[0][0]:
                    cost = None
                elif venue == "limitless" and cost is None:
                    quantity = depth(levels, signal["limits"][index])
                    if 0 < quantity < signal["q"] and (
                        part := ask(market, levels, quantity)
                    ):
                        partial = quantity, part[0]
                below_minimum = (
                    venue == "pm" and not quote
                    and depth(levels, signal["limits"][index]) >= signal["q"]
                )
                row = Quote(now - t, source - t, cost, partial, below_minimum)
                if now <= t:
                    result = [row]
                else:
                    result.append(row)
        if result:
            if (
                result[0].cost != signal["cost"][index]
                or result[0].received != wanted - t
            ):
                raise ValueError("Initial observation mismatch")
            return result
    raise ValueError(f"Signal snapshot unavailable: {slug} at {t}")


def run(root: Path, offset: int, size: int = 50) -> dict:
    suffix = f"_{offset}" if offset != 600 else ""
    source = (root / f"data/results/updown_pairs{suffix}.json").read_bytes()
    replay = json.loads(source)
    if replay.get("clock_ms", 600) != offset:
        raise ValueError("Wrong clock scenario")
    replay["clock_ms"] = offset
    signals = replay["summary"].get(f"cross_equal_{size}", {}).get("strict_first", [])
    cases = []
    for s in signals:
        if s["q"] != size:
            raise ValueError("Wrong order size")
        pm, dex = ("up", "down") if "updown" in s["up"] else ("down", "up")
        pd, ld = (0, 1) if pm == "up" else (1, 0)
        times = s["results"]["200"]
        if times[pd] != 200 or times[ld] > 1000:
            raise ValueError("Unexpected delay")
        pm_book = window(root, replay, s, pm)
        dex_book = window(root, replay, s, dex)
        result = assess(pm_book, dex_book, times[ld], size=size)
        stress = {}
        if "decision_ms" in result:
            for ms in (150, 200, 350, 500, 1000):
                du, dd = s["results"][str(ms)][:2]
                check = assess(pm_book, dex_book, (du, dd)[ld], pm_delay=ms, size=size)
                stress[ms] = [check["status"], check["net"]]
            if s["limits"][pd] < s["limits"][ld]:
                result["pm_first"] = {}
                for ack in (50, 250, 750):
                    check = assess(pm_book, dex_book, times[ld], ack_ms=ack, size=size)
                    result["pm_first"][ack] = [
                        check["status"],
                        check["net"],
                        check.get("dex_confirmed_ms"),
                    ]
                    if "partial" in check:
                        result.setdefault("pm_first_partial", {})[ack] = check[
                            "partial"
                        ]
                # Binary stress: paired at both limits or complete loss of the PM leg.
                cost = size - s["net_at_limits"] - s["max_leg_at_limit"]
                result.update(
                    pm_limit_cost=round(cost, 6),
                    net_at_limits=s["net_at_limits"],
                    break_even_hedge_pct=round(
                        100 * cost / (cost + s["net_at_limits"]), 3
                    ),
                )
        cases.append(
            dict(
                t=s["t"],
                market=s[pm],
                pm=pm,
                immediate=times[2:],
                pm_limit=s["limits"][pd],
                dex_limit=s["limits"][ld],
                max_leg_at_limit=s["max_leg_at_limit"],
                stress=stress,
                **result,
            )
        )
    return dict(
        offset_ms=offset,
        input_sha256=sha256(source).hexdigest(),
        cases=cases,
        statuses=Counter(item["status"] for item in cases),
        observed_net=round(sum(item["net"] or 0 for item in cases), 6),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("offset", type=int)
    parser.add_argument("--size", type=int, choices=(10, 50, 100), default=50)
    args = parser.parse_args()
    report = run(args.root, args.offset, args.size)
    suffix = "" if args.size == 50 else f"_q{args.size}"
    target = args.root / f"data/results/updown_persistence_{args.offset}{suffix}.json"
    target.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(target, report["statuses"])
