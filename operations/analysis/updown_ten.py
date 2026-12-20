"""Frozen 19 Dec BTC replay. Prices, counterfactual risk and prints stay separate."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from statistics import median

from operations.analysis.updown_pairs import STEP, delayed, depth

START = 1797716700
N = 10


def prior_size(grid: dict, market: dict, event: dict) -> float | None:
    """Visible quantity at or below the eventual public VWAP, not an entry signal."""
    if event["direction"] != "Buy":
        return None
    token = market[event["outcome"].lower()]
    at = event["created_ms"]
    start = (at - market["delay_ms"] - 50) // STEP * STEP
    first = grid.get(start, {}).get(token)
    if not first:
        return None
    for t in range(start + STEP, at, STEP):
        row = grid.get(t, {}).get(token)
        if not row or row[2] != first[2]:
            return None
    return depth(first[5], event["price"])


def split(
    stamps: Iterable[int], begin: int = START, count: int = 48
) -> tuple[list[int], list[int]]:
    """The split is by planned UTC time, never by the number of successful recordings."""
    if begin % 900 or count <= 0 or count % 6:
        raise ValueError("Expected two whole sets of quarter-hours")
    halves = ([], [])
    seen = set()
    for stamp in sorted(stamps):
        block = (stamp - begin) // 300
        if block in seen or not 0 <= block < count:
            raise ValueError("Duplicate or out-of-scope block")
        halves[block // (count // 2)].append(stamp)
        seen.add(block)
    return halves


def rescue(case: dict, tape: dict, pm: dict, lm: dict) -> dict | None:
    """If a supposedly full hedge fails completely, try the PM complement once."""
    if case["status"] != "pair":
        return None
    t, token = case["t"], pm["down" if case["side"] == "up" else "up"]
    delay = 200 + 250 + lm["delay_ms"] + 50 + 250 + 200
    risk = dict(status="unknown", arrival_ms=delay, net=-case["pm_cost"])
    leg = tape[t][pm[case["side"]]]
    other = tape.get(t + delay, {}).get(token)
    if t + delay >= pm["end"] * 1000 or not other or other[2] != leg[2]:
        return risk
    if other[0] is None or other[1] > 0.99:
        return dict(risk, status="insufficient")
    return dict(risk, status="paired", net=round(N - case["pm_cost"] - other[0], 6))


def nearby(groups: list[dict], outcome: str, limit: float, release: int) -> dict:
    """Public BUY demand, not evidence of priority or our own execution."""
    out = {}
    for name in ("before", "after"):
        sizes, exact = [], []
        for group in groups:
            for trade in group["prints"]:
                when = trade["created_ms"]
                if (
                    trade["direction"] != "Buy"
                    or trade["outcome"] != outcome
                    or trade["price"] > limit
                    or abs(when - release) > 2000
                    or (name == "before") != (when < release)
                ):
                    continue
                sizes.append(trade["shares"])
                if group["status"] == "exact" and len(group["prints"]) == 1:
                    exact.append(trade["shares"])
        out[name] = dict(
            count=len(sizes),
            shares=round(sum(sizes), 6),
            largest=max(sizes, default=None),
            exact_single_ge10=sum(q >= N for q in exact),
        )
    return out


def inspect_case(case: dict, tape: dict, pm: dict, lm: dict) -> dict:
    """Read the independent request after a modelled successful first leg."""
    target = "down" if case["side"] == "up" else "up"
    token, t, limit = lm[target], case["t"], case["dex_limit"]
    release = 200 + 250 + lm["delay_ms"] + 50
    first = tape[t][token]
    _, last = delayed(tape, t, token, release)
    return dict(
        case,
        hedge_side=target.title(),
        release_ms=release,
        request_age_ms=t - first[3],
        initial_lm_depth=depth(first[5], limit),
        rechecked_lm_depth=depth(last[5], limit) if last else None,
        recheck_request_ms=last[3] - t if last else None,
        recheck_receipt_ms=last[4] - t if last else None,
        rescue=rescue(case, tape, pm, lm),
    )


def compare(cases: list[dict]) -> dict:
    """Totals for the same signal set. Never count absent observations as wins."""
    pairs = [c for c in cases if c["status"] == "pair"]
    rechecks = [
        c["recheck_receipt_ms"]
        for c in cases
        if c.get("recheck_receipt_ms") is not None
    ]
    settled = [c for c in pairs if c.get("settled_if_filled_usd") is not None]

    def total(values: Iterable[float]) -> float | None:
        return round(sum(values), 6) if cases else None

    z = dict(
        signals=len(cases),
        median_lm_recheck_ms=median(rechecks) if rechecks else None,
        post_settlement=dict(
            full_book_pairs=len(settled),
            pair_if_filled_usd=round(
                sum(c["settled_if_filled_usd"] for c in settled), 6
            )
            if settled
            else None,
            first_leg_only_usd=round(sum(c["first_leg_alone_usd"] for c in settled), 6)
            if settled
            else None,
            both_lose=sum(
                c["pm_winner"] != c["side"].title()
                and c["lm_winner"] != c["hedge_side"]
                for c in settled
            ),
        ),
        statuses=Counter(c["status"] for c in cases),
        stress_usd=total(c["adverse_usd"] for c in cases),
        unhedged_stress_usd=total(c["no_hedge_usd"] for c in cases),
        if_all_full_hedges_fail_with_rescue=total(
            c["rescue"]["net"] if c["rescue"] else c["adverse_usd"] for c in cases
        ),
        recovery_statuses=Counter(c["rescue"].get("status") for c in pairs),
        depth_ge10=sum((c["rechecked_lm_depth"] or 0) >= N for c in cases),
        depth_unknown=sum(c["rechecked_lm_depth"] is None for c in cases),
        nearby_buys=sum(c["prints"]["after"]["count"] > 0 for c in pairs),
        nearby_ge10=sum((c["prints"]["after"]["largest"] or 0) >= N for c in pairs),
        nearby_exact_ge10=sum(
            c["prints"]["after"]["exact_single_ge10"] > 0 for c in pairs
        ),
        break_even_pct=None,
        one_failure_at_limits_usd=None,
    )
    if not pairs:
        return z
    # Charge unknown, single and partial outcomes as in the base risk scenario.
    at_limit = sum(
        c["full_at_limits_usd"] if c["status"] == "pair" else c["adverse_usd"]
        for c in cases
    )
    savings = [c["full_at_limits_usd"] + c["pm_at_limit_usd"] for c in pairs]
    z.update(
        full_at_limits_stress_usd=round(at_limit, 6),
        one_failure_at_limits_usd=round(at_limit - max(savings), 6),
        break_even_pct=round(100 * (1 - at_limit / sum(savings)), 4),
    )
    return z
