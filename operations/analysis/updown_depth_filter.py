"""Preregistered follow-up. Use depth at entry, never at arrival, for selection."""

import argparse
from collections import Counter
from pathlib import Path

from operations.analysis.updown_pairs import depth
from operations.analysis.updown_size_books import WAITS
from operations.analysis.updown_size_inputs import historical, live
from operations.analysis.updown_sizes import SIZES, report, matched, trial
from operations.collectors.updown_offset_capture import BASE, publish

OUT = Path("data/results/updown_depth_filter_20261220.json")


def select(events: list[dict], threshold: int) -> list[dict]:
    return [
        e
        for e in events
        if depth(e["signal"]["offers"], e["signal"]["cap"]) >= threshold
    ]


def split(events: list[dict], orders: int) -> dict:
    """One shared book with no replenishment. Fees calculated on total quantity."""
    eligible = select(events, 10 * orders)
    stats = Counter()
    cost = net = 0.0
    for e in eligible:
        d = e["signal"]
        arrivals = d["arrivals"]["200"]
        if arrivals is None:
            stats["unknown"] += 1
            continue
        lots = min(orders, int(depth(arrivals, d["cap"]) // 10))
        if not lots:
            stats["zero"] += 1
            continue
        if trial(e, 10, 200)["status"] == "unknown":
            stats["unknown"] += 1
            continue
        z = trial(e, 10 * lots, 200)
        if z["status"] != "filled":
            raise ValueError("Volume accounting mismatch")
        stats["full" if lots == orders else "partial"] += 1
        stats["orders_visible"] += lots
        cost += z["cost"]
        net += z["net"]
    return dict(
        signals=len(eligible),
        cost=round(cost, 6),
        net=round(net, 6),
        **{
            k: stats[k]
            for k in ("zero", "partial", "full", "unknown", "orders_visible")
        },
    )


def check(events: list[dict], waits: tuple) -> dict:
    chosen = select(events, 500)
    return dict(
        signals=len(events),
        selected=len(chosen),
        plain_10=report(events, 10, 200),
        sizes_200ms={str(n): report(events, n, 200) for n in SIZES},
        sweep_200ms={
            str(n): report(events, n, 200, sweep=True) for n in (100, 500, 1000)
        },
        outside_10=report(
            [
                e
                for e in events
                if depth(e["signal"]["offers"], e["signal"]["cap"]) < 500
            ],
            10,
            200,
        ),
        filtered={
            str(n): {str(t): report(chosen, n, t) for t in waits}
            for n in (10, 25, 50, 100, 250, 500)
        },
        matched_10=matched(chosen, 10, waits),
        half={str(n): report(chosen, n, 200, half=True) for n in (10, 50, 100, 500)},
        nearby={
            str(k): report(select(events, k), 10, 200) for k in (400, 450, 550, 600)
        },
        split={str(lots): split(events, lots) for lots in (5, 10, 20, 25, 50, 100)},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    if parser.parse_args().live:
        events, meta = live()
        output = BASE / "depth.json"
        result = dict(
            meta=meta, analysis=check(events, tuple(t for t in WAITS if t % 50 == 0))
        )
    else:
        output = OUT
        result = {}
        searched = []
        for key in ("original", "earlier", "holdout"):
            events, _, meta = historical(key)
            result[key] = dict(meta=meta, analysis=check(events, WAITS))
            if meta["twap_seconds"] == 60:
                searched.extend(events)
        result["search_60s"] = dict(
            analysis=check(sorted(searched, key=lambda e: e["start"]), WAITS)
        )
    publish(output, result)
    print(output)
