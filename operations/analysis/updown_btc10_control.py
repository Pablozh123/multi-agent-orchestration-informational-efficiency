"""Frozen second-half BTC ten-share control. Offline, Polymarket only."""

from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path

from operations.analysis.updown_cex_hedge import PM, control_case, settled
from operations.analysis.updown_confirmed import limit_cost
from operations.analysis.updown_pairs import (
    ask,
    delayed,
    depth,
    eligible_blocks,
    read_block,
)
from operations.analysis.updown_ten import N, START

BEGIN = START + 24 * 300
END = BEGIN + 24 * 300
ROOT = PM / "extended/data/live"
OUT = Path("data/results/updown_btc10_control_20261220.json")
DELAYS = {f"{ms}ms": (ms, 1.0) for ms in (200, 150, 350, 500, 1000)}
DELAYS["200ms_half"] = (200, 0.5)


def recheck(tape: dict, m: dict, decision: dict, wait: int, share: float) -> dict:
    t, token, cap = decision["t"], m[decision["side"]], decision["pm_limit"]
    _, q = delayed(tape, t, token, wait)
    if q is None:
        return dict(status="unknown_pm")
    levels = [(p, qty * share) for p, qty in q[5]]
    available = depth(levels, cap)
    result = dict(at_limit_shares=available, receipt_ms=q[4])
    hit = ask(m, levels, N)
    if not hit and available >= N:
        return dict(result, status="unknown_pm")
    if not hit or hit[1] > cap:
        return dict(result, status="miss")
    gross, _ = ask(dict(m, rate=0), levels, N)
    return dict(
        result, status="observed", cost_usd=hit[0], fee_usd=round(hit[0] - gross, 8)
    )


def observe(tape: dict, m: dict) -> dict:
    decision = control_case(tape, m)
    event = dict(
        start=m["start"],
        minutes=(m["end"] - m["start"]) // 60,
        decision=decision,
        rate=m["rate"],
    )
    if "t" not in decision:
        return event
    now = tape[decision["t"]]
    limit = decision["pm_limit"]
    trials = {k: recheck(tape, m, decision, *params) for k, params in DELAYS.items()}
    primary = trials["200ms"]
    if (primary["status"], primary.get("cost_usd")) != (
        decision["status"],
        decision.get("pm_cost"),
    ):
        raise ValueError("Primary replay disagrees with the original control")
    quotes = {}
    for side in ("up", "down"):
        q = now[m[side]]
        quotes[side] = dict(
            cost_usd=q[0], receipt_ms=q[4], top_ask=q[5][0], top_bid=q[6]
        )
    return dict(
        event,
        quotes=quotes,
        at_limit_shares=depth(now[m[decision["side"]]][5], limit),
        max_cost_usd=limit_cost(m, limit, N),
        trials=trials,
    )


def summary(events: list[dict], label: str) -> dict:
    """Summarise every planned slot, grouping overlapping bets by quarter-hour."""
    statuses = Counter()
    wins = losses = unsettled = 0
    paid = fees = at_limit = open_cost = best = 0.0
    quarters = defaultdict(float)
    for event in events:
        quarter = event["start"] // 900 * 900
        quarters[quarter] += 0.0
        trade = event.get("trials", {}).get(label, event["decision"])
        status = trade["status"]
        statuses[status] += 1
        outcome = event.get("settlement")
        if not outcome:
            unsettled += 1
        if status == "unknown_pm" or (status == "observed" and not outcome):
            open_cost += event["max_cost_usd"]
        if status != "observed" or not outcome:
            continue
        correct = event["decision"]["side"] == outcome["winner"].lower()
        wins += correct
        losses += not correct
        paid += trade["cost_usd"]
        fees += trade["fee_usd"]
        at_limit += event["max_cost_usd"]
        net = N * correct - trade["cost_usd"]
        best = max(best, net)
        quarters[quarter] += net
    net = N * wins - paid
    return dict(
        scheduled=len(events),
        decisions=sum("t" in r["decision"] for r in events),
        statuses=statuses,
        unsettled=unsettled,
        wins=wins,
        losses=losses,
        cost_usd=round(paid, 8),
        fee_usd=round(fees, 8),
        payout_usd=N * wins,
        net_usd=round(net, 8),
        per_market_usd=round(net / len(events), 8),
        at_limit_net_usd=round(N * wins - at_limit, 8),
        unknown_charged_net_usd=round(net - open_cost, 8),
        drop_best_win_net_usd=round(net - best, 8),
        drop_best_quarter_net_usd=round(net - max(0, max(quarters.values())), 8),
        quarters_usd={str(t): round(x, 8) for t, x in quarters.items()},
    )


def analyse(root: Path, begin: int = BEGIN, end: int = END) -> dict:
    if begin % 300 or end % 900 or end - begin < 900:
        raise ValueError(
            "Expected complete BTC periods through a quarter-hour boundary"
        )
    blocks = {}
    for stamp in eligible_blocks(root) or ():
        if begin <= stamp < end:
            start = stamp // 300 * 300
            if start in blocks:
                raise ValueError("Duplicate five-minute capture")
            blocks[start] = stamp
    inputs, events = {}, []
    for start in range(begin, end, 300):
        markets, tape, sources = {}, defaultdict(dict), {}
        b = blocks.get(start)
        path = root / "updown" / str(b) / "btc.json"
        if b is not None and path.is_file():
            timing = root / "updown_timing" / f"{b}.json"
            read_block(path, "pm", markets, {N: tape}, sources, 0)
            source = sources[path.as_posix()]
            if "strike_proofs" in source:
                raise ValueError("Unexpected external strike proof")
            inputs[str(b)] = dict(
                source, timing_sha256=sha256(timing.read_bytes()).hexdigest()
            )
        by_slug = {m["slug"]: m for m in markets.values()}
        for minutes in (5, 15) if start % 900 == 0 else (5,):
            slug = f"btc-updown-{minutes}m-{start}"
            m = by_slug.get(slug)
            if not m:
                events.append(
                    dict(
                        start=start,
                        minutes=minutes,
                        decision=dict(market=slug, status="missing_input"),
                    )
                )
                continue
            if (
                m["start"] != start
                or m["end"] != start + minutes * 60
                or m["up"] == m["down"]
                or not 0 <= m["rate"] <= 1
            ):
                raise ValueError("Inconsistent PM market identity")
            e = observe(tape, m)
            e["settlement"] = settled(root / "updown_limitless", m)
            events.append(e)
    short = [e for e in events if e["minutes"] == 5]
    groups = {
        "all": events,
        "5m_only": short,
        "15m_only": [e for e in events if e["minutes"] == 15],
        "5m_offset": [e for e in short if e["start"] % 900],
    }
    return dict(
        method="docs/project/BTC10_CONTROL_2026-12-20.md",
        start=begin,
        end=end,
        complete=all(e.get("settlement") for e in events),
        shares=N,
        primary="200ms",
        inputs=inputs,
        events=events,
        groups={
            name: {k: summary(rows, k) for k in DELAYS} for name, rows in groups.items()
        },
    )


if __name__ == "__main__":
    result = analyse(ROOT)
    if not result["inputs"]:
        raise ValueError("No holdout data")
    OUT.write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print("Complete", result["complete"], result["groups"]["all"]["200ms"])
