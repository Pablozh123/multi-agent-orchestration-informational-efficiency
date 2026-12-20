"""Deterministic comparisons of early sales and complementary purchases on the same entries."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
import re

from operations.analysis.updown_confirmed import limit_cost
from operations.analysis.updown_pairs import ask, depth
from operations.analysis.updown_size_books import RULE
from operations.analysis.updown_sizes import trial

TRIGGERS = ("take", "stop", "both")


def methods(seconds: tuple) -> list[str]:
    return [
        "hold",
        *(f"{kind}{t}" for t in seconds for kind in ("sell", "hedge", "half")),
        *TRIGGERS,
    ]


def quote(
    book: dict, side: str, n: int, rate: float, sale: bool, share: float = 1.0
) -> tuple | None:
    """Return signed cash flow, worst price and fee for the entire leg."""
    levels = book.get(side, {}).get("bids" if sale else "asks", [])
    if share != 1:
        levels = [(p, q * share) for p, q in levels]
    m = dict(RULE, rate=rate, minimum_notional=0.0 if sale else 1.0)
    hit = ask(m, levels, n)
    if not hit:
        return None
    gross = ask(dict(m, rate=0), levels, n)[0]
    fee = hit[0] - gross
    return (gross - fee if sale else -hit[0]), hit[1], fee


def simulate(
    e: dict,
    n: int,
    policy: str,
    ms: int = 200,
    half: bool = False,
    entry: dict | None = None,
) -> dict:
    # Always compare with holding exactly the same filled entry to settlement.
    if entry is None:
        entry = trial(e, n, ms, half=half)
    r = dict(
        start=e["start"],
        hold=0.0,
        net=0.0,
        fees=0.0,
        stress=0.0,
        entry_cost=0.0,
        adverse=0.0,
    )
    if entry["status"] != "filled":
        r["status"] = entry["status"] + "_entry"
        if entry["status"] == "unknown":
            r["stress"] = -entry["max_cost"]
            if e["winner"] != e["signal"]["side"]:
                r["adverse"] = r["stress"]
        return r
    price, hold = entry["cost"], entry["net"]
    r.update(
        status="hold",
        hold=hold,
        net=hold,
        fees=entry["fee"],
        stress=hold,
        adverse=hold,
        entry_cost=price,
    )
    if policy == "hold":
        return r
    conditional = policy in TRIGGERS
    sale = conditional or policy.startswith("sell")
    qty = n // 2 if policy.startswith("half") else n
    side = e["signal"]["side"]
    target = side if sale else {"up": "down", "down": "up"}[side]
    if conditional:
        moments = (90, 240)
    elif match := re.fullmatch(r"(?:sell|hedge|half)(65|90|180|240)", policy):
        moments = (int(match[1]),)
    else:
        raise ValueError("Invalid exit policy")
    rate = e["rate"]
    r["status"] = "no_quote"
    for sec in moments:
        window = e["books"].get(sec, {})
        now = window.get(0, {})
        offer = quote(now, target, qty, rate, sale)
        if not offer:
            if target in now and r["status"] == "no_quote":
                r["status"] = "no_depth"
            continue
        if conditional:
            mark = (offer[0] - price) / n
            if not (
                (policy in ("take", "both") and mark >= 0.10 - 1e-9)
                or (policy in ("stop", "both") and mark <= -0.10 + 1e-9)
            ):
                r["status"] = "no_trigger"
                continue
        later = window.get(ms, {})
        cap = offer[1]
        valid = target in later and later[target]["epoch"] == now[target]["epoch"]
        hit = (
            quote(later, target, qty, rate, sale, 0.5 if half else 1.0)
            if valid
            else None
        )
        # Remove the old payoff on sold shares, or add the opposite payoff on hedged shares.
        settlement = qty * (target == e["winner"]) * (-1 if sale else 1)
        if not valid or (
            not sale
            and hit is None
            and depth(later[target]["asks"], cap) * (0.5 if half else 1) >= qty
        ):
            max_buy = limit_cost(dict(RULE, rate=rate), cap, qty)
            worst = 2 * cap * qty - max_buy if sale else -max_buy
            r["status"] = "unknown_exit"
            r["stress"] = r["adverse"] = min(hold, hold + settlement + worst)
        elif not hit or (hit[1] < cap if sale else hit[1] > cap):
            r["status"] = "miss_exit"
        else:
            net = hold + settlement + hit[0]
            r.update(
                status="partial_hedge" if qty < n else "closed",
                net=net,
                adverse=net,
                stress=net,
                fees=entry["fee"] + hit[2],
            )
        return r
    return r


def summarize(rows: list[dict]) -> dict:
    states = Counter()
    daily = defaultdict(float)
    seen = set()
    equity = peak = drawdown = 0.0
    for row in sorted(rows, key=lambda r: r["start"]):
        s = row["start"]
        if s in seen or s % 900 not in (300, 600):
            raise ValueError("Unexpected or duplicate start")
        seen.add(s)
        states[row["status"]] += 1
        daily[datetime.fromtimestamp(s, timezone.utc).date().isoformat()] += row["net"]
        equity += row["net"]
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    totals = {
        k: round(sum(r[k] for r in rows), 6)
        for k in ("net", "hold", "stress", "adverse", "fees", "entry_cost")
    }
    closed_net = round(sum(r["net"] for r in rows if r["status"] == "closed"), 6)
    return dict(
        totals,
        signals=len(rows),
        entries=sum(r["entry_cost"] > 0 for r in rows),
        closed=states["closed"],
        closed_net=closed_net,
        remaining_net=round(totals["net"] - closed_net, 6),
        states=states,
        delta=round(totals["net"] - totals["hold"], 6),
        max_drawdown=round(drawdown, 6),
        without_best_day=round(equity - max(daily.values(), default=0.0), 6),
        days={k: round(v, 6) for k, v in daily.items()},
    )
