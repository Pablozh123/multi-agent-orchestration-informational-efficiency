"""Offline PM book timestamp, application receipt and first eligible 10-share decision."""

from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import json
from pathlib import Path

import numpy as np

from operations.analysis.updown_impulse import rows
from operations.analysis.updown_pairs import STEP, ask, eligible_blocks
from operations.analysis.updown_reclock import digest
from operations.collectors.updown_clock import consensus
from operations.collectors.updown_offset_capture import BASE, slots

OUT = Path("data/results/updown_size_latency_20261220.json")
PAST = (
    ("btc10_20261219", 1797723900, 1797731100),
    ("btc10_check_20261220", 1797732000, 1797735600),
)


def measure(frames: list, m: dict, errors: list) -> dict:
    """One latency per distinct PM timestamp within one WebSocket frame."""
    lo = m["start"] * 1000 + 60000
    hi = lo + 2000
    lag, wait = [], []
    updates = 0
    tokens = (m["up"], m["down"])
    changes = defaultdict(dict)
    for receipt, epoch, quotes in frames:
        stamps = set()
        for token, stamp, asks, bids in quotes:
            if token not in tokens:
                continue
            if type(stamp) is not int or stamp <= 0:
                raise ValueError("Invalid PM timestamp")
            if lo <= receipt < hi:
                updates += 1
                stamps.add(stamp)
            if receipt < hi:
                changes[receipt][token] = (epoch, stamp, asks, bids, receipt)
        for s in sorted(stamps):
            dt = receipt - s
            lag.append(dt)
            if 0 <= dt <= 100:
                wait.append(-receipt % STEP)
    latest = {}
    direct = grid = None
    for t in sorted(set(changes).union(range(lo, hi, STEP))):
        if t > frames[-1][0]:
            break
        latest.update(changes.get(t, {}))
        if t < max(lo, m["received_ms"]) or len(latest) < 2:
            continue
        prices = []
        for token in tokens:
            epoch, stamp, offers, bids, receipt = latest[token]
            if (
                bisect_right(errors, t) != epoch
                or not stamp <= receipt <= t <= stamp + 100
                or not offers
                or not bids
                or offers[0][0] <= bids[0][0]
            ):
                break
            hit = ask(m, offers, 10)
            if not hit:
                break
            prices.append(hit)
        if len(prices) != 2:
            continue
        index = 0 if prices[0][0] <= prices[1][0] else 1
        side = ("up", "down")[index]
        _, stamp, _, _, receipt = latest[m[side]]
        choice = dict(
            at_ms=t,
            side=side,
            limit=prices[index][1],
            book_age_ms=t - stamp,
            receipt_lag_ms=receipt - stamp,
            wait_ms=t - receipt,
        )
        if direct is None:
            direct = choice
        if t % STEP == 0:
            grid = choice
            break
    return dict(
        lag=lag,
        wait=wait,
        token_updates=updates,
        direct=direct,
        grid=grid,
        gain_ms=grid["at_ms"] - direct["at_ms"] if grid else None,
        same_choice=all(grid[k] == direct[k] for k in ("side", "limit"))
        if grid
        else None,
    )


def distribution(data: list) -> dict:
    if not data:
        return dict(n=0)
    a = np.asarray(data)
    return dict(
        n=len(data),
        minimum=int(a.min()),
        median=float(np.median(a)),
        mean=round(float(a.mean()), 3),
        p95=round(float(np.percentile(a, 95)), 3),
        p99=round(float(np.percentile(a, 99)), 3),
        maximum=int(a.max()),
    )


def summarize(entries: list[dict]) -> dict:
    valid = [r for r in entries if r.get("status", "ok") == "ok"]
    lags = [x for r in valid for x in r["lag"]]
    wait = [x for r in valid for x in r["wait"]]
    paired = [r for r in valid if r["grid"]]
    return dict(
        markets=len(entries),
        states=Counter(e.get("status", "ok") for e in entries),
        token_updates=sum(r["token_updates"] for r in valid),
        pooled_lag_ms=distribution(lags),
        future=sum(d < 0 for d in lags),
        late=sum(d > 100 for d in lags),
        next_grid_ms=distribution(wait),
        abs_residual_ms=distribution(
            [abs(r["residual_ms"]) for r in valid if "residual_ms" in r]
        ),
        direct_only=sum(bool(r["direct"]) and not r["grid"] for r in valid),
        neither=sum(r["direct"] is None for r in valid),
        changed_side_or_limit=sum(not r["same_choice"] for r in paired),
        paired_gain_ms=distribution([r["gain_ms"] for r in paired]),
        same_choice_gain_ms=distribution(
            [r["gain_ms"] for r in paired if r["same_choice"]]
        ),
        grid_at_open=sum(r["grid"]["at_ms"] % 300000 == 60000 for r in paired),
        grid_book_age_ms=distribution([r["grid"]["book_age_ms"] for r in paired]),
    )


def load(path: Path, start: int, timing: Path | None = None) -> dict:
    record = dict(start=start)
    if not path.exists():
        return dict(record, status="missing")
    d = json.loads(path.read_bytes())
    if timing is None:
        if d["start"] != start:
            raise ValueError("Mismatched capture")
        residual = d["residual_ms"]
    else:
        clock = json.loads(timing.read_bytes())
        residual = clock["end_minus_anchor_ms"]
        record["clock_sha256"] = digest(timing)
    record.update(manifest_sha256=digest(path), residual_ms=residual)
    if residual is None or abs(residual) > 10:
        return dict(record, status="bad_clock")
    if timing is None:
        for k in ("initial", "last"):
            record[k + "_correction_ms"] = consensus(
                {a: b for a, b in d[k].items() if b is not None}
            )
    pm = d["pm"]
    if pm["capped"] or not pm["rows"]:
        return dict(record, status="partial")
    slug = f"btc-updown-5m-{start}"
    (m,) = [m for m in d["markets"] if m["slug"] == slug]
    if m["start"] != start or m["end"] != start + 300 or m["up"] == m["down"]:
        raise ValueError("Mismatched tokens or contract")
    lo = start * 1000 + 60000
    data = list(rows(path.with_suffix(".pm.gz"), pm, (lo - 100, lo + 3000)))
    if not data:
        return dict(record, status="no_receipts")
    result = measure(data, dict(m, venue="pm"), [e[0] for e in pm["errors"]])
    return dict(
        record,
        status="ok",
        book_sha256=pm["sha256"],
        errors=len(pm["errors"]),
        **result,
    )


def group(records: list[dict]) -> dict:
    total = summarize(records)
    for record in records:
        if record["status"] == "ok":
            lags = record.pop("lag")
            record.update(
                lag_ms=distribution(lags),
                next_grid_ms=distribution(record.pop("wait")),
                future=sum(d < 0 for d in lags),
                late=sum(d > 100 for d in lags),
            )
    return dict(summary=total, markets=records)


def analyse(through: int) -> dict:
    if through not in slots():
        raise ValueError("Not a scheduled BTC offset start")
    live = [load(BASE / str(s) / "btc.json", s) for s in slots() if s <= through]
    report = dict(
        through_start=through,
        method="T+60 to <62s by receipt. Unique BTC 5m PM timestamp per WS frame. Application receive before JSON parsing. Negative and >100ms lags retained. Direct first eligible millisecond vs 50ms grid. No order latency measurement or execution.",
        clock="Monotonic UTC anchor. Residual is the closing cross-check, not an absolute accuracy guarantee. Initial correction is relative to the prior anchor. Prior windows use the archived clock correction.",
        scope="Ten shares. Inputs are complete captures with a published manifest. Settlement is not used. The grid wait of individual updates is distinct from the first decision gain.",
        current=group(live),
    )
    for name, begin, end in PAST:
        root = BASE.parent / name / "extended/data/live"
        blocks = {s // 300 * 300: s for s in eligible_blocks(root) or set()}
        records = []
        for start in range(begin, end, 300):
            if start % 900:
                if start not in blocks:
                    records.append(dict(start=start, status="missing_or_bad_clock"))
                    continue
                b = str(blocks[start])
                records.append(
                    load(
                        root / "updown" / b / "btc.json",
                        start,
                        root / "updown_timing" / (b + ".json"),
                    )
                )
        report[name] = group(records)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", type=int)
    args = parser.parse_args()
    through = args.through or max(
        t for t in slots() if (BASE / str(t) / "btc.json").is_file()
    )
    report = analyse(through)
    OUT.write_text(
        json.dumps(report, allow_nan=False, indent=2) + "\n", encoding="utf-8"
    )
    print(report["current"]["summary"])
