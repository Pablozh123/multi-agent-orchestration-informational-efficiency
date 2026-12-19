"""Secondary test. First two-point confirmation per market, buying the cheaper PM leg first."""

from collections import Counter, defaultdict
from decimal import Decimal
import json
from math import isclose
from pathlib import Path

from operations.analysis.updown_pairs import (
    ROOT,
    SIZES,
    STEP,
    ask,
    below_minimum,
    compatible,
    delayed,
    depth,
    eligible_blocks,
    read_block,
)
from operations.analysis.updown_retention import retention, summarize as depth_summary

LOTS = (5, *SIZES)
NETWORK = (0, 50, 200, 350, 850)
HOLDOUT = 1797593400  # market starts from 11:30 UTC on 18 December


def ordered_strikes(pm: dict, dex: dict, side: str) -> bool:
    """Additional directional check on reported precision, without the original tolerance."""
    a = Decimal(str(pm["strike"]))
    b = (
        Decimal(dex["strike_text"])
        if "strike_text" in dex
        else Decimal(str(dex["strike"]))
    )
    return a <= b if side == "up" else b <= a


def limit_cost(market: dict, price: float, n: int) -> float:
    fee = round(n * price * market["rate"] * (1 - price), 5)
    return round(n * price + fee, 6)


def candidate(tape: dict, t: int, pm: dict, dex: dict, side: str, n: int) -> bool:
    """The decision uses only already visible books. Never select on subsequent fills."""
    if (
        not compatible(pm, dex)
        or not isclose(pm["strike"], dex["strike"], rel_tol=1e-12)
        or pm["start"] != dex["start"]
    ):
        return False
    return confirmed_books(tape, t, pm, dex, side, n)


def confirmed_books(tape: dict, t: int, pm: dict, dex: dict, side: str, n: int) -> bool:
    """Shared quote test after the caller checks contract compatibility."""
    a, b = pm[side], dex["down" if side == "up" else "up"]
    p, d = tape[t].get(a), tape[t].get(b)
    if not p or not d or not t - STEP < d[4] <= t or t + 2000 >= pm["end"] * 1000:
        return False
    ref = (d[3] - 1000) // STEP * STEP
    if ref < max(pm.get("strike_at", 0), dex.get("strike_at", 0)):
        return False
    before = tape.get(ref, {})
    x, y = before.get(a), before.get(b)
    if not x or not y or x[2] != p[2] or y[2] != d[2]:
        return False
    if any(v[0] is None for v in (x, y, p, d)):
        return False
    return (
        x[1] < y[1]
        and p[1] < d[1]
        and p[1] <= x[1]
        and d[1] <= y[1]
        and limit_cost(pm, x[1], n) + limit_cost(dex, y[1], n) < n - 0.0001
    )


def simulate(
    tape: dict, t: int, pm: dict, dex: dict, side: str, n: int, network_ms: int = 50
) -> dict:
    a, b = pm[side], dex["down" if side == "up" else "up"]
    limit, hedge_limit = tape[t][a][1], tape[t][b][1]
    cap = limit_cost(pm, limit, n)
    record = dict(
        t=t,
        market=pm["slug"],
        side=side,
        ordered_strikes=ordered_strikes(pm, dex, side),
        shares=n,
        start=pm["start"],
        remaining_s=(pm["end"] * 1000 - t) / 1000,
        pm_limit=limit,
        dex_limit=hedge_limit,
        pm_at_limit_usd=cap,
        full_at_limits_usd=round(n - cap - limit_cost(dex, hedge_limit, n), 6),
        status="unknown_pm",
        adverse_usd=-cap,
        no_hedge_usd=-cap,
    )
    _, p = delayed(tape, t, a, 150 + network_ms)
    if not p or below_minimum(p, limit, n):
        return record
    if p[0] is None or p[1] > limit:
        return dict(record, status="miss", adverse_usd=0, no_hedge_usd=0)
    cost = p[0]
    record.update(
        status="unknown_hedge", pm_cost=cost, adverse_usd=-cost, no_hedge_usd=-cost
    )
    due = 150 + network_ms + 250 + dex["delay_ms"] + network_ms
    _, d = delayed(tape, t, b, due)
    if not d:
        return record
    amount = min(n, depth(d[5], hedge_limit))
    hit = ask(dex, d[5], amount) if amount else None
    if not hit or hit[1] > hedge_limit:
        return dict(record, status="pm_only", quantity=0)
    return dict(
        record,
        status="pair" if amount == n else "partial",
        quantity=amount,
        hedge_receipt_ms=d[4] - t,
        dex_cost=hit[0],
        adverse_usd=round(amount - cost - hit[0], 6),
        favorable_usd=round(n - cost - hit[0], 6),
    )


def summarize(records: list[dict]) -> dict:
    return dict(
        count=len(records),
        statuses=Counter(r["status"] for r in records),
        adverse_usd=round(sum(r["adverse_usd"] for r in records), 6)
        if records
        else None,
        no_hedge_usd=round(sum(r["no_hedge_usd"] for r in records), 6)
        if records
        else None,
    )


def scan(tape: dict, markets: dict, n: int, seen: set) -> list[dict]:
    result = []
    pm = [v for k, v in markets.items() if v["venue"] == "pm" and v["up"] == k]
    dex = {v["external_slug"]: v for v in markets.values() if v["venue"] == "limitless"}
    for m in pm:
        other = dex.get(m["slug"])
        key = (m["slug"], n)
        if not other or key in seen:
            continue
        for t in sorted(tape):
            for side in ("up", "down"):
                if candidate(tape, t, m, other, side, n):
                    seen.add(key)
                    costs = {
                        ms: simulate(tape, t, m, other, side, n, ms) for ms in NETWORK
                    }
                    base = costs[50]
                    base["network_ms"] = {
                        ms: [r["status"], r["adverse_usd"]] for ms, r in costs.items()
                    }
                    result.append(base)
                    break
            if key in seen:
                break
    return result


def asymmetric(tape: dict, pm: dict, dex: dict, side: str, t: int) -> dict | None:
    """Check the 100 one-cent shares versus 50 opposite shares case in either order."""
    a, b = pm[side], dex["down" if side == "up" else "up"]
    p, d = tape[100][t].get(a), tape[50].get(t, {}).get(b)
    if (
        not p
        or not d
        or p[0] is None
        or d[0] is None
        or p[1] != 0.01
        or t + 2000 >= pm["end"] * 1000
        or t < max(pm.get("strike_at", 0), dex.get("strike_at", 0))
        or not compatible(pm, dex)
        or pm["start"] != dex["start"]
        or not isclose(pm["strike"], dex["strike"], rel_tol=1e-12)
    ):
        return None
    caps = [limit_cost(pm, p[1], 100), limit_cost(dex, d[1], 50)]
    if sum(caps) >= 50 - 0.0001:
        return None
    lag = dex["delay_ms"] + 50
    # Quantity sensitivity conditional on a full PM purchase. Every simulated
    # DEX share is charged at the original limit, even if the book improved.
    scenarios = {}
    _, pm_quote = delayed(tape[100], t, a, 200)
    for ack in (250, 1000, 2000, 5000):
        _, hedge = delayed(tape[50], t, b, 200 + ack + lag)
        scenarios[ack] = None
        if not hedge or not pm_quote or pm_quote[0] is None or pm_quote[1] > p[1]:
            continue
        visible = depth(hedge[5], d[1])
        scenarios[ack] = dict(
            displayed=visible,
            bid=hedge[6],
            request_ms=hedge[3] - t,
            receipt_ms=hedge[4] - t,
            at_limits_usd={
                q: round(q - caps[0] - limit_cost(dex, d[1], q), 6)
                for q in (0, 1, 5, 10, 20, 25, 50)
                if q <= visible
            },
        )

    def order(first_pm: bool, network_ms: int = 50) -> list:
        pm_ms = 150 + network_ms
        lm_ms = dex["delay_ms"] + network_ms
        first, second = (
            ((100, a, p), (50, b, d)) if first_pm else ((50, b, d), (100, a, p))
        )
        when, x = delayed(tape[first[0]], t, first[1], pm_ms if first_pm else lm_ms)
        if not x or below_minimum(x, first[2][1], first[0]):
            return ["unknown_first", -caps[0 if first_pm else 1]]
        if x[0] is None or x[1] > first[2][1]:
            if not first_pm:
                q = min(50, depth(x[5], d[1]))
                hit = ask(dex, x[5], q) if q else None
                if hit:
                    return ["partial_first", -hit[0]]
            return ["miss", 0]
        wait = pm_ms + 250 + lm_ms if first_pm else when - t + pm_ms
        _, y = delayed(tape[second[0]], t, second[1], wait)
        if not y or below_minimum(y, second[2][1], second[0]):
            return ["unknown_hedge", -x[0]]
        if y[0] is None or y[1] > second[2][1]:
            return ["single", -x[0]]
        return ["pair", round(50 - x[0] - y[0], 6)]

    return dict(
        t=t,
        market=pm["slug"],
        start=pm["start"],
        pm_side=side,
        ordered_strikes=ordered_strikes(pm, dex, side),
        pm_bid=p[6],
        pm_arrival_bid=pm_quote[6] if pm_quote else None,
        dex_bid=d[6],
        dex_limit=d[1],
        pm_depth=depth(p[5], p[1]),
        dex_depth=depth(d[5], d[1]),
        min_hedge=round(caps[0] / ((1 - d[1]) * (1 - dex["rate"] * d[1])), 6),
        pm_loss_usd=-caps[0],
        ack_scenarios=scenarios,
        net_at_limits=round(50 - sum(caps), 6),
        network_ms={n: order(True, n) for n in NETWORK},
        pm_first=order(True),
        dex_first=order(False),
    )


def main() -> None:
    valid = eligible_blocks(ROOT)
    if not valid:
        raise ValueError("No calibrated blocks")
    coverage, sources, seen = defaultdict(list), {}, set()
    records = {n: [] for n in LOTS}
    unequal = {}
    for start in sorted(valid):
        tape, markets = {q: defaultdict(dict) for q in LOTS}, {}
        for folder, venue in (("updown", "pm"), ("updown_limitless/rest", "limitless")):
            read_block(
                ROOT / folder / str(start) / "btc.json",
                venue,
                markets,
                tape,
                sources,
                0,
                isolate=venue == "limitless",
            )
        for n in LOTS:
            retention(tape[n], markets, n, coverage)
            records[n].extend(scan(tape[n], markets, n, seen))
        partners = {
            m["external_slug"]: m for m in markets.values() if m["venue"] == "limitless"
        }
        for token, m in markets.items():
            slug = m["slug"]
            if token != m["up"] or slug not in partners or slug in unequal:
                continue
            for t in sorted(tape[100]):
                for side in ("up", "down"):
                    case = asymmetric(tape, m, partners[slug], side, t)
                    if case:
                        unequal[slug] = case
                        break
                if slug in unequal:
                    break
        print(start, len(records[50]), flush=True)
    summary = {
        n: dict(
            total=summarize(rows),
            holdout=summarize([r for r in rows if r["start"] >= HOLDOUT]),
        )
        for n, rows in records.items()
    }
    out = dict(
        summary=summary,
        cases=records,
        unequal=list(unequal.values()),
        holdout_start=HOLDOUT,
        sources=sources,
        isolated_depth={k: depth_summary(v) for k, v in coverage.items()},
    )
    Path("data/results/updown_confirmed.json").write_text(
        json.dumps(out, indent=2, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    main()
