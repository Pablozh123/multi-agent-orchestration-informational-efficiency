"""Paper-only liquidity at a frozen BTC direction, decision time and price cap."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from operations.analysis.updown_confirmed import limit_cost
from operations.analysis.updown_pairs import ask, depth
from operations.analysis.updown_size_books import RULE, WAITS

SIZES = (5, 10, 20, 25, 50, 100, 200, 250, 500, 1000)
OUT = Path("data/results/updown_sizes_20261220.json")


def trial(e: dict, n: int, ms: int, *, sweep: bool = False, half: bool = False) -> dict:
    """Take each level once. Skip if the quantity was unavailable when deciding."""
    sig = e["signal"]
    m = dict(RULE, rate=e["rate"])
    initial = ask(m, sig["offers"], n)
    if initial is None or (not sweep and initial[1] > sig["cap"]):
        return dict(status="skip")
    cap = initial[1] if sweep else sig["cap"]
    levels = sig["arrivals"][str(ms)]
    if levels is None:
        return dict(status="unknown", max_cost=limit_cost(m, cap, n))
    if half:
        levels = [(p, q * 0.5) for p, q in levels]
    hit = ask(m, levels, n)
    if hit is None and depth(levels, cap) >= n:
        return dict(status="unknown", max_cost=limit_cost(m, cap, n))
    if not hit or hit[1] > cap:
        return dict(status="miss")
    cost = hit[0]
    gross = ask(dict(m, rate=0), levels, n)[0]
    return dict(
        status="filled",
        cost=cost,
        fee=cost - gross,
        net=n * (sig["side"] == e["winner"]) - cost,
        impact=max(0.0,gross - n * levels[0][0]),
        extra_cap=cap > sig["cap"],
    )


def report(
    events: list[dict], n: int, ms: int, *, sweep: bool = False, half: bool = False
) -> dict:
    counts = Counter()
    daily = defaultdict(float)
    missing, losing = defaultdict(float), defaultdict(float)
    blocks = defaultdict(float)
    seen = set()
    fees = paid = open_cost = bad_cost = impact = 0.0
    expanded = 0
    for e in events:
        s = e["start"]
        if s in seen or s % 900 not in (300, 600) or e["winner"] not in {"up", "down"}:
            raise ValueError("Invalid sample")
        seen.add(s)
        result = trial(e, n, ms, sweep=sweep, half=half)
        counts[result["status"]] += 1
        day = datetime.fromtimestamp(s, timezone.utc).date().isoformat()
        daily[day] += result.get("net", 0)
        blocks[s // 900] += result.get("net", 0)
        if result["status"] == "unknown":
            open_cost += result["max_cost"]
            missing[day] += result["max_cost"]
            if e["signal"]["side"] != e["winner"]:
                bad_cost += result["max_cost"]
                losing[day] += result["max_cost"]
        if result["status"] == "filled":
            fees += result["fee"]
            paid += result["cost"]
            impact += result["impact"]
            expanded += result["extra_cap"]
    net = sum(daily.values())
    filled = counts["filled"]
    z = dict(
        signals=len(events),
        offered=len(events) - counts["skip"],
        filled=filled,
        missed=counts["miss"],
        unknown=counts["unknown"],
        higher_limit_filled=expanded,
        cost=round(paid, 6),
        fees=round(fees, 6),
        net=round(net, 6),
        roi_pct=round(net / paid * 100, 3) if paid else None,
        impact_cents_per_share=round(100 * impact / (n * filled), 4)
        if filled
        else None,
        adverse=round(net - bad_cost, 6),
        charged=round(net - open_cost, 6),
        without_best_day=round(net - max(daily.values(), default=0), 6),
        adverse_without_best_day=round(
            net - bad_cost - max((v - losing[d] for d, v in daily.items()), default=0),
            6,
        ),
        charged_without_best_day=round(
            net
            - open_cost
            - max((v - missing[d] for d, v in daily.items()), default=0),
            6,
        ),
    )
    if ms == 200 and not half:
        z["daily"] = {k: round(v, 6) for k, v in daily.items()}
        if len(blocks) > 1:
            rng = np.random.default_rng(20261220)
            totals = rng.choice(list(blocks.values()), size=(5000, len(blocks))).sum(
                axis=1
            )
            z["block_95_usd"] = np.quantile(totals, [0.025, 0.975]).round(4).tolist()
    return z


def matched(events: list[dict], n: int, waits: tuple) -> dict:
    choices = [{t: trial(e, n, t) for t in waits} for e in events]
    common = [
        row
        for row in choices
        if all(z["status"] in ("filled", "miss") for z in row.values())
    ]
    result = {}
    pairs = {}
    for ms in waits:
        result[str(ms)] = dict(
            filled=sum(r[ms]["status"] == "filled" for r in common),
            net=round(sum(r[ms].get("net", 0) for r in common), 6),
        )
        if ms == 200 or 200 not in waits:
            continue
        both = [
            r
            for r in choices
            if all(r[t]["status"] in ("filled", "miss") for t in (ms, 200))
        ]
        pairs[str(ms)] = dict(
            count=len(both),
            net=round(sum(r[ms].get("net", 0) for r in both), 6),
            base_200=round(sum(r[200].get("net", 0) for r in both), 6),
        )
    return dict(count=len(common), by_ms=result, paired_vs_200=pairs)


def compare(events: list[dict], waits: tuple) -> dict:
    depth_now = [depth(e["signal"]["offers"], e["signal"]["cap"]) for e in events]
    after = [
        depth(e["signal"]["arrivals"]["200"], e["signal"]["cap"])
        for e in events
        if e["signal"]["arrivals"]["200"] is not None
    ]

    def quantiles(values: list[float]) -> list[float]:
        return (
            np.quantile(values, [0.1, 0.25, 0.5, 0.75, 0.9]).round(3).tolist()
            if values
            else []
        )

    results = {}
    for n in SIZES:
        fixed = {str(ms): report(events, n, ms) for ms in waits}
        results[str(n)] = dict(
            fixed=fixed,
            half=report(events, n, 200, half=True),
            sweep=report(events, n, 200, sweep=True),
            matched=matched(events, n, waits),
        )
    return dict(
        signals=len(events),
        depth_decision=quantiles(depth_now),
        depth_200ms=quantiles(after),
        depth_known=len(after),
        sizes=results,
    )


if __name__ == "__main__":
    from operations.analysis.updown_size_inputs import historical, live
    from operations.collectors.updown_offset_capture import BASE, publish

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    if parser.parse_args().live:
        events, meta = live()
        out = BASE / "sizes.json"
        study = dict(
            meta=meta,
            results=compare(events, tuple(ms for ms in WAITS if ms % 50 == 0)),
        )
    else:
        study = {}
        out = OUT
        for key in ("original", "earlier"):
            events, fast, meta = historical(key)
            study[key] = dict(
                meta=meta,
                results=compare(events, WAITS),
                fast_200ms={str(n): report(fast, n, 200) for n in SIZES},
            )
    publish(out, study)
    print(out)
