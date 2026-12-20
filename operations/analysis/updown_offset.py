"""Report the single preregistered BTC subset on distinct, resolved five-minute rounds."""

from collections import defaultdict
from datetime import datetime, timezone

import numpy as np

from operations.analysis.updown_btc10_control import DELAYS, summary

PRIMARY = "200ms"


def describe(events: list[dict], label: str) -> dict:
    result = summary(events, label)
    visible = result.pop("quarters_usd")
    unknown_winners = unknown_losers = 0
    losing_cost = 0.0
    result["gross_usd"] = round(result["net_usd"] + result["fee_usd"], 8)
    equity = peak = drawdown = 0.0
    grouped = defaultdict(float)
    for e in events:
        leg = e.get("trials", {}).get(label, e["decision"])
        profit = 0.0
        if leg["status"] == "observed":
            win = e["decision"]["side"] == e["settlement"]["winner"].lower()
            profit = 10 * win - leg["cost_usd"]
        elif leg["status"] == "unknown_pm":
            profit = -e["max_cost_usd"]
            if e["decision"]["side"] == e["settlement"]["winner"].lower():
                unknown_winners += 1
            else:
                unknown_losers += 1
                losing_cost += e["max_cost_usd"]
        elif leg["status"] not in ("miss", "no_pair"):
            raise ValueError("Invalid purchase state")
        equity += profit
        grouped[e["start"] // 900] += profit
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    if abs(equity - result["unknown_charged_net_usd"]) > 1e-6:
        raise ValueError("Unreconciled stress result")
    result["worst_drawdown_usd"] = round(drawdown, 8)
    result["unknown_winners"] = unknown_winners
    result["unknown_losers"] = unknown_losers
    result["settled_adverse_usd"] = round(result["net_usd"] - losing_cost, 8)
    result["quarters"] = len(grouped)
    result["charged_without_best_quarter_usd"] = round(
        equity - max(0, max(grouped.values())), 8
    )
    if len(grouped) > 1 and label == PRIMARY:
        for name, amounts in (
            ("resampled_95_usd", grouped),
            ("visible_resampled_95_usd", visible),
        ):
            rng = np.random.default_rng(20261220)
            v = list(amounts.values())
            totals = rng.choice(v, size=(20000, len(v))).sum(axis=1)
            result[name] = np.quantile(totals, [0.025, 0.975]).round(4).tolist()
    return result


def aggregate(events: list[dict]) -> dict:
    if not events:
        return dict(meets_minimum=False, markets=0)
    ordered = sorted(events, key=lambda e: e["start"])
    daily = defaultdict(list)
    seen = set()
    for e in ordered:
        s = e["start"]
        if (
            s in seen
            or s % 900 not in (300, 600)
            or e["minutes"] != 5
            or (e.get("settlement") or {}).get("winner") not in ("Up", "Down")
        ):
            raise ValueError("Unexpected, repeated or unsettled round")
        seen.add(s)
        daily[datetime.fromtimestamp(s, timezone.utc).date().isoformat()].append(e)
    days = {k: describe(v, PRIMARY) for k, v in daily.items()}
    by_delay = {
        k: describe(ordered, k)
        for k in DELAYS
        if all("t" not in e["decision"] or k in e["trials"] for e in ordered)
    }
    z = by_delay[PRIMARY]
    return dict(
        markets=len(ordered),
        meets_minimum=len(ordered) >= 500 and len(days) >= 2,
        by_day=days,
        by_delay=by_delay,
        visible_without_best_day_usd=round(
            z["net_usd"] - max(v["net_usd"] for v in days.values()), 8
        ),
        without_best_day_usd=round(
            z["unknown_charged_net_usd"]
            - max(v["unknown_charged_net_usd"] for v in days.values()),
            8,
        ),
    )
