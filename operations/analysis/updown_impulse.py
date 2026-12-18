"""Frozen, receive-time Binance lead/lag replay, independent latency scenarios.

Only the latest eight recorded levels are visible. A full paper fill assumes
the last observed liquidity survives until the simulated taker deadline.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict, deque
from collections.abc import Iterable, Iterator
import gzip
import hashlib
from itertools import product
import json
import math
from pathlib import Path

DELAYS = (100, 150, 200, 250, 350, 500, 1000)
CLOCK_MS = 600
STALE = 100
HOLD = 5000
SHARES = 10
# Frozen before 20:25 UTC on 17 December, fade changes only the token.
FORWARD_MS = 1797539100000
PRIMARY_MS = 200
STRATEGIES = ("base", "fade", "earlier")
ADVANCE_MS = 100


def rows(path: Path, meta: dict, bounds: tuple[int, int] | None = None) -> Iterator[list]:
    """Bounded rereads skip decoding out-of-window payloads on a hash-verified tape."""
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != meta["sha256"]:
            raise ValueError(f"SHA-256 mismatch: {path}")
    previous = count = 0
    with gzip.open(path) as source:
        for count, line in enumerate(source, 1):
            if bounds is None:
                stamp, epoch, data = json.loads(line)
            else:
                prefix, connection, _ = line.split(b",", 2)
                if not prefix.startswith(b"[") or not prefix[1:].isdigit() or not connection.strip().isdigit():
                    raise ValueError(f"Invalid frame header: {path}")
                stamp, epoch = int(prefix[1:]), int(connection)
            if not isinstance(stamp, int) or stamp < previous or not 0 <= epoch <= len(meta["errors"]):
                raise ValueError(f"Invalid receive timestamp or connection: {path}")
            previous = stamp
            if bounds is not None:
                if not bounds[0] <= stamp <= bounds[1]:
                    continue
                data = json.loads(line)[2]
            yield stamp, epoch, data
    if count != meta["rows"]:
        raise ValueError(f"Row count mismatch: {path}")


def impulses(ticks: Iterable, stats: Counter | None = None, advance: int = 0) -> Iterator[tuple[int, str, float]]:
    """Latest aggTrade received at or before t-1s, never across reconnects."""
    history = deque()
    last = None
    fastest = math.inf
    for now, epoch, (exchange, price) in ticks:
        if not 0 < price < 1e8:
            raise ValueError("Invalid CEX price")
        if epoch != last:
            history.clear()
            last = epoch
        now -= advance
        age = now + CLOCK_MS - exchange
        if age < 0:
            history.clear()
            continue
        fastest = min(fastest, age)
        history.append((now, price, age))
        target = now - 1000
        while len(history) > 1 and history[1][0] <= target:
            history.popleft()
        if 0 <= target - history[0][0] <= 2000:
            move = 10000 * (price / history[0][1] - 1)
            if abs(move) >= 2 - 1e-9:
                if max(age, history[0][2]) - fastest > STALE:
                    if stats is not None:
                        stats["cex_backlog"] += 1
                    continue
                yield now, "up" if move > 0 else "down", move


def snapshots(frames: Iterable, times: set[int], errors: list) -> dict:
    """Final frame at each requested millisecond, never extrapolate past EOF."""
    deadlines = iter(sorted(times))
    due = next(deadlines, None)
    breaks = [e[0] for e in errors]
    result, books = {}, {}
    now = None
    for now, epoch, updates in frames:
        while due is not None and due < now:
            result[due] = books.copy(), bisect_right(breaks, due)
            due = next(deadlines, None)
        for token, stamp, asks, bids in updates:
            books[token] = (epoch, now, stamp, asks, bids)
    if due is not None and due == now:
        result[due] = books, bisect_right(breaks, due)
    return result


def quote(states: dict, token: str, when: int) -> tuple[str, list, list]:
    books, epoch = states.get(when, ({}, None))
    row = books.get(token)
    if not row or row[0] != epoch:
        return "book", [], []
    _, received, stamp, asks, bids = row
    if received + CLOCK_MS < stamp or when + CLOCK_MS - stamp > STALE:
        return "stale", [], []
    if not asks or not bids or bids[0][0] >= asks[0][0]:
        return "book", [], []
    return "", asks, bids


def walk(levels: list, rate: float, limit: float = 1.) -> tuple[str, float, float]:
    remaining, gross, fee = SHARES, 0., 0.
    for price, size in levels:
        if not (0 < price < 1 and 0 <= size < math.inf):
            raise ValueError("Invalid price or size")
        if price > limit + 1e-9:
            return "limit", 0., 0.
        take = min(size, remaining)
        gross += take * price
        fee += take * rate * price * (1 - price)
        remaining -= take
        if remaining <= 1e-9:
            return ("min" if gross < 1 - 1e-9 else ""), round(gross, 8), round(fee, 5)
    return "depth", 0., 0.


def attempt(m: dict, token: str, states: dict, t: int, delay: int, ask: float) -> tuple[str, dict]:
    entry, exit_at = t + delay, t + HOLD + 2 * delay
    error, asks, _ = quote(states, token, entry)
    if not error:
        error, spent, fee = walk(asks, m["rate"], min(.85, ask + .02))
    if error:
        return "entry_" + error, {}
    trade = dict(entry_ms=entry, exit_due_ms=exit_at, gross=spent, buy_fee=fee,
                 exit_ms=None, net_usd=None, sell_fee=None)
    error, _, bids = quote(states, token, exit_at)
    if not error:
        error, proceeds, sell_fee = walk(bids, m["rate"])
    if error:
        return "exit_" + error, trade
    trade.update(exit_ms=exit_at, proceeds=proceeds, sell_fee=sell_fee,
                 net_usd=round(proceeds - sell_fee - spent - fee, 8))
    return "", trade


def summary() -> dict:
    return dict(signals=0, closed=0, open=0, closed_usd=0., open_cost=0.,
                lower_usd=0., fees=0., skips=Counter())


def analyse(root: Path) -> dict:
    ledger = defaultdict(summary)
    trades = {name: [] for name in STRATEGIES}
    blocks, coins = [], set()
    busy = defaultdict(int)
    for path in sorted(root.glob("[0-9]*/*.json")):
        if int(path.parent.name) < 1797538386:
            continue
        coin = path.stem
        raw = path.read_bytes()
        info = json.loads(raw)
        block = dict(start=int(path.parent.name), coin=coin, rejected=len(info["rejected"]),
                     manifest_sha256=hashlib.sha256(raw).hexdigest())
        blocks.append(block)
        if not info["markets"]:
            continue
        cex, pm = info["cex"], info["pm"]
        stats = Counter()
        ticks = list(rows(path.with_suffix(".cex.gz"), cex))
        candidates = list(impulses(ticks, stats))
        earlier = list(impulses(ticks, advance=ADVANCE_MS))
        times = {q for t, _, _ in candidates + earlier for d in DELAYS for q in (t, t + d, t + HOLD + 2*d)}
        states = snapshots(rows(path.with_suffix(".pm.gz"), pm), times, pm["errors"])
        block.update(cex_rows=cex["rows"], pm_rows=pm["rows"], qualifying_ticks=len(candidates),
                     cex_backlog=stats["cex_backlog"],
                     pm_errors=len(pm["errors"]), cex_errors=len(cex["errors"]),
                     capped=pm["capped"] or cex["capped"])
        coins.add(coin)
        for m in info["markets"]:
            if not (0 < m["rate"] < 1 and 0 < m["minimum"] and m["up"] != m["down"]):
                raise ValueError(f"Invalid market in {path}")
            for delay, strategy in product(DELAYS, STRATEGIES):
                key = (strategy, m["slug"], delay)
                for t, direction, move in (earlier if strategy == "earlier" else candidates):
                    if (t < busy[key] or t + CLOCK_MS < m["start"] * 1000
                            or t + CLOCK_MS + HOLD + 2*delay >= m["end"] * 1000):
                        continue
                    window = "forward" if t >= FORWARD_MS else "training"
                    arm = ledger[window, strategy, coin, delay]
                    side = direction if strategy != "fade" else ("down" if direction == "up" else "up")
                    error, asks, _ = quote(states, m[side], t)
                    if error or asks[0][0] > .85 or m["minimum"] > SHARES:
                        arm["skips"]["tick_" + (error or "limit")] += 1
                        continue
                    arm["signals"] += 1
                    busy[key] = t + HOLD
                    status, trade = attempt(m, m[side], states, t, delay, asks[0][0])
                    if status:
                        arm["skips"][status] += 1
                    if not trade:
                        continue
                    trades[strategy].append(dict(
                        coin=coin, slug=m["slug"], signal_ms=t, delay_ms=delay,
                        side=side, bps=round(move, 6), ask=asks[0][0], status=status or "closed", **trade))
                    arm["fees"] += trade["buy_fee"] + (trade["sell_fee"] or 0.)
                    if status:
                        busy[key] = m["end"] * 1000
                        arm["open"] += 1
                        arm["open_cost"] += trade["gross"] + trade["buy_fee"]
                    else:
                        busy[key] = trade["exit_ms"]
                        arm["closed"] += 1
                        arm["closed_usd"] += trade["net_usd"]

    def totals(name: str, period: str | None = None, asset: str | None = None) -> dict:
        result = {str(d): summary() for d in DELAYS}
        for (window, strategy, coin, delay), row in ledger.items():
            if name == strategy and period in (None, window) and asset in (None, coin):
                for k, value in row.items():
                    result[str(delay)][k] += value
        for arm in result.values():
            arm["lower_usd"] = arm["closed_usd"] - arm["open_cost"]
            for k, value in arm.items():
                if isinstance(value, float):
                    arm[k] = round(value, 8)
        return result

    by_coin = {coin: totals("base", asset=coin) for coin in sorted(coins)}
    split = {period: {name: totals(name, period) for name in STRATEGIES}
             for period in ("training", "forward")}
    rules = dict(clock_add_ms=CLOCK_MS, pm_max_age_ms=STALE, cex_max_excess_ms=STALE,
                 forward_from_signal_ms=FORWARD_MS, primary_delay_ms=PRIMARY_MS, advance_ms=ADVANCE_MS,
                 cex_reference_stale_ms=2000, shares=SHARES, hold_ms=HOLD, cooldown_ms=HOLD,
                 threshold_bps=2, lookback_ms=1000, ask_cap=.85, max_jump=.02, minimum_usd=1,
                 fill="full displayed size, <=8 levels, independent latency arms, no live orders")
    return dict(rules=rules, blocks=blocks, by_coin=by_coin, total=totals("base"), split=split,
                trades=trades["base"], fade_trades=trades["fade"], earlier_trades=trades["earlier"])


if __name__ == "__main__":
    report = analyse(Path("data/live/updown"))
    if not report["blocks"]:
        raise SystemExit("No completed manifests")
    output = Path("data/results/updown_impulse.json")
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(len(report["blocks"]), "coin blocks")
    print(json.dumps(report["total"]))
