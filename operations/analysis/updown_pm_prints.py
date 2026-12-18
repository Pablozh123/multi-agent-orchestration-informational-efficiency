"""Offline BTC BUY-print audit against locally available Polymarket asks.

Reported trade time, local receipt and book updates are separate observations.
An exact depth decrease is compatible with the print, never proof of a fill.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from operations.analysis import updown_impulse, updown_pairs, updown_prints
from operations.analysis.updown_pairs import SIZES, eligible_blocks
from operations.analysis.updown_prints import amount, sweep

FRESH = 100
GUARD = 10
UNIT = 1_000_000
SOURCE = "https://data.chain.link/streams/btc-usd-twap-60s-streams"


@dataclass
class Window:
    at: int
    buys: list[tuple[int, Decimal, Decimal]] = field(default_factory=list)
    complement_sell: bool = False
    before: tuple | None = None
    earlier: tuple | None = None
    after: tuple | None = None


def brackets(frames: Iterable, groups: dict, tokens: dict, counts: dict) -> None:
    """One pass over the tape. Keep only immediate brackets within a connection."""
    waiting = {k: deque(v) for k, v in groups.items()}
    guarded = {k: deque(v) for k, v in groups.items()}
    pending = {k: deque(v) for k, v in groups.items()}
    previous = {}
    segment = Counter()
    last_epoch = 0
    for received, epoch, updates in frames:
        if epoch < last_epoch:
            raise ValueError("Reversed PM book connection")
        last_epoch = epoch
        for token, stamp, asks, bids in updates:
            ledger = counts[tokens[token]["slug"]]
            ledger["book_updates"] += 1
            stale = not 0 <= received - stamp <= FRESH
            locked = asks and bids and asks[0][0] <= bids[0][0]
            if stale:
                ledger["lagged_or_future_updates"] += 1
            if locked:
                ledger["locked_updates"] += 1
            key = epoch, token
            if key not in groups:
                continue
            if stale or locked or not asks or not bids or (key in previous and stamp < previous[key][1]):
                segment[key] += 1
            current = received, stamp, asks, bids, segment[key]
            pre, early, post = waiting[key], guarded[key], pending[key]
            while early and early[0].at <= received + GUARD:
                early.popleft().earlier = previous.get(key)
            while pre and pre[0].at <= received:
                pre.popleft().before = previous.get(key)
            while post and post[0].at < min(received, stamp):
                post.popleft().after = current
            previous[key] = current
    for key, rest in waiting.items():
        for window in rest:
            window.before = previous.get(key)
        for window in guarded[key]:
            window.earlier = previous.get(key)


def book(quote: tuple | None, at: int, when: str) -> tuple[str, list]:
    if quote is None:
        return "no_" + when, []
    received, stamp, asks, bids, _ = quote
    if stamp > received:
        return "future_" + when, []
    if max(at, received) - min(at, stamp) > FRESH:
        return "stale_" + when, []
    if not asks or not bids:
        return "one_sided_" + when, []
    if asks[0][0] <= bids[0][0]:
        return "locked_" + when, []
    if (len(asks) > 8 or len(bids) > 8 or not 0 < bids[0][0] < 1
            or any(a[0] >= b[0] for a, b in zip(asks, asks[1:]))):
        raise ValueError("Invalid top eight")
    return "", [(amount(p, price=True), amount(q)) for p, q in asks]


def assess(w: Window, ledger: Counter, m: dict, epoch: int, errors: list,
           prior: int, following: int) -> str:
    if not max(m["start"] * 1000, m["received_ms"]) <= w.at < m["end"] * 1000:
        return "outside_market"
    if any(t < w.at for t, _, _ in w.buys):
        return "future_print"
    if any(t - w.at > FRESH for t, _, _ in w.buys):
        return "late_print"
    if len({(p, q) for _, p, q in w.buys}) != len(w.buys):
        return "duplicate_print"
    if w.complement_sell:
        return "complement_sell"
    error, asks = book(w.before, w.at, "before")
    if error:
        return error
    error, after = book(w.after, w.at, "after")
    if error:
        return error
    if (bisect_right(errors, w.before[0]) != epoch
            or bisect_right(errors, max(w.after[0], w.buys[-1][0])) != epoch):
        return "gap"
    if w.before[4] != w.after[4]:
        return "bad_intermediate"
    # A later clean group's pre-book must be strictly newer than this
    # group's print, hence no earlier than its first post-book.
    if prior >= w.before[1] or following <= w.after[1]:
        return "other_print"
    ledger["clean_groups"] += 1
    ledger["displayed_micro"] += int(asks[0][1] * UNIT)
    ledger["prior_age_ms"] += w.at - w.before[1]
    ledger["prior_lead_ms"] += w.at - w.before[0]
    ledger["post_wait_ms"] += w.after[0] - w.at
    demand = Counter()
    for _, price, shares in w.buys:
        demand[price] += shares
    quantity = sum(demand.values())
    available = dict(asks)
    eligible = []
    for size in SIZES:
        price, _ = sweep(asks, Decimal(size))
        if size >= m["minimum"] and price is not None and price * size >= 1:
            eligible.append(size)
            ledger[f"pre_top8_{size}"] += 1
            if asks[0][1] >= size:
                ledger[f"pre_best_{size}"] += 1
    if not demand.keys() <= available.keys():
        return "price_missing"
    ledger["prices_seen"] += 1
    if any(q > available[p] for p, q in demand.items()):
        return "insufficient_depth"
    ledger["visible_at_prices"] += 1
    _, consumed = sweep(asks, quantity)
    if dict(consumed) != dict(demand):
        return "walk_mismatch"
    ledger["price_depth_match"] += 1
    ledger["touched_micro"] += int(sum(available[p] for p, _ in consumed) * UNIT)
    remaining = dict(after)
    for price, size in consumed:
        if price not in remaining and len(after) == 8 and after[-1][0] < price:
            return "unobserved_level"
        if available[price] - remaining.get(price, 0) != size:
            return "quantity_mismatch"
    ledger["supported_micro"] += int(quantity * UNIT)
    ledger["supported_best_micro"] += int(consumed[0][1] * UNIT)
    single = int(len(w.buys) == 1)
    ledger["single_exact"] += single
    ledger["max_group"] = max(ledger["max_group"], int(quantity * UNIT))
    ledger["max_single"] = max(ledger["max_single"], int(quantity * UNIT) * single)
    for size in eligible:
        if quantity >= size:
            ledger[f"exact_{size}"] += 1
            ledger[f"single_exact_{size}"] += single
    return "exact"


def compare(markets: list, prints: list, frames: Iterable, errors: list) -> dict:
    tokens = {m[side]: m for m in markets for side in ("up", "down")}
    counts = {m["slug"]: Counter(blocks=1) for m in markets}
    if len(tokens) != len(markets) * 2 or len(counts) != len(markets) or errors != sorted(errors):
        raise ValueError("Ambiguous market tokens or connection order")
    timestamps = defaultdict(dict)
    last = last_epoch = 0
    for received, epoch, (token, stamp, side, price, qty) in prints:
        if (type(received) is not int or received < last or type(epoch) is not int
                or not last_epoch <= epoch <= len(errors) or type(stamp) is not int or stamp <= 0
                or side not in ("BUY", "SELL") or token not in tokens):
            raise ValueError("Invalid PM print")
        last, last_epoch = received, epoch
        m = tokens[token]
        ledger = counts[m["slug"]]
        ledger[side.lower() + "_prints"] += 1
        price, qty = amount(price, price=True), amount(qty)
        if side == "SELL":
            # Selling Down draws on the same economic depth as buying Up.
            token = m["down"] if token == m["up"] else m["up"]
        w = timestamps[epoch, token].setdefault(stamp, Window(stamp))
        if side == "SELL":
            w.complement_sell = True
        else:
            w.buys.append((received, price, qty))
            if 0 <= received - stamp <= FRESH:
                ledger["fresh_buy_prints"] += 1
                ledger["fresh_print_lag_ms"] += received - stamp
    groups = {key: [ts[t] for t in sorted(ts)] for key, ts in timestamps.items()}
    brackets(frames, groups, tokens, counts)
    guarded = {slug: values.copy() for slug, values in counts.items()}
    for (epoch, token), series in groups.items():
        m = tokens[token]
        for i, w in enumerate(series):
            if not w.buys:
                continue
            prev = series[i-1].at if i else 0
            nxt = series[i+1].at if i+1 < len(series) else 10**16
            for window, ledgers in ((w, counts), (replace(w, before=w.earlier), guarded)):
                ledger = ledgers[m["slug"]]
                status = assess(window, ledger, m, epoch, errors, prev, nxt)
                ledger["status_" + status] += 1
                ledger["print_" + status] += len(w.buys)
    return {"base": counts, "guard": guarded}


def summarize(counts: Counter) -> dict:
    statuses = {k[7:]: v for k, v in counts.items() if k.startswith("status_")}
    prints = {k[6:]: v for k, v in counts.items() if k.startswith("print_")}
    if sum(prints.values()) != counts["buy_prints"]:
        raise ValueError("Unaccounted BUY messages")
    clean = counts["clean_groups"]
    result = {k: counts[k] for k in ("blocks", "book_updates", "lagged_or_future_updates",
              "locked_updates", "buy_prints", "sell_prints", "fresh_buy_prints", "clean_groups",
              "prices_seen", "visible_at_prices", "price_depth_match", "single_exact")}
    result.update(groups=sum(statuses.values()), statuses=statuses, buy_print_statuses=prints,
                  exact_groups=counts["status_exact"],
                  supported_shares=counts["supported_micro"] / UNIT,
                  displayed_best_shares=counts["displayed_micro"] / UNIT,
                  displayed_at_price_shares=counts["touched_micro"] / UNIT,
                  supported_best_shares=counts["supported_best_micro"] / UNIT,
                  max_group_supported_shares=counts["max_group"] / UNIT,
                  max_single_supported_shares=counts["max_single"] / UNIT,
                  mean_pre_best_shares=round(counts["displayed_micro"]/UNIT/clean, 6) if clean else None)
    result["best_supported_fraction"] = (
        counts["supported_best_micro"] / counts["displayed_micro"] if counts["displayed_micro"] else None)
    result["at_price_supported_fraction"] = (
        counts["supported_micro"] / counts["touched_micro"] if counts["touched_micro"] else None)
    for key in ("prior_age_ms", "prior_lead_ms", "post_wait_ms", "fresh_print_lag_ms"):
        n = counts["fresh_buy_prints"] if key == "fresh_print_lag_ms" else clean
        result["mean_" + key] = round(counts[key] / n, 3) if n else None
    result["sizes"] = {str(q): {k: counts[f"{k}_{q}"] for k in ("pre_best", "pre_top8", "exact", "single_exact")}
                       for q in SIZES}
    return result


def digest(path: Path) -> str:
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def checksum(counts: dict) -> str:
    return hashlib.sha256(json.dumps(counts, sort_keys=True).encode()).hexdigest()


def block(path: Path, root: Path, cache: Path, code: str, identities: dict) -> tuple[dict, dict]:
    folder = root / "updown" / path.stem
    manifest = folder / "btc.json"
    data = json.loads(manifest.read_bytes())
    info = dict(start=int(path.stem), timing_sha256=digest(path), manifest_sha256=digest(manifest),
                rejected=len(data.get("rejected", [])))
    if not data["markets"]:
        return info, {}
    for m in data["markets"]:
        duration = m["end"] - m["start"]
        if (duration not in (300, 900) or m["start"] != info["start"] // duration * duration
                or m["slug"] != f"btc-updown-{duration // 60}m-{m['start']}" or m["source"] != SOURCE):
            raise ValueError("Invalid BTC market")
        pair = (m["up"], m["down"], m["minimum"])
        if identities.setdefault(m["slug"], pair) != pair:
            raise ValueError("Inconsistent market across blocks")
    meta = data["pm"]
    tape, prints = folder / "btc.pm.gz", folder / "btc.pm.prints"
    if digest(tape) != meta["sha256"] or digest(prints) != meta["prints_sha256"]:
        raise ValueError("SHA-256 mismatch in PM inputs")
    info.update(rows=meta["rows"], prints=meta["prints"], errors=len(meta["errors"]),
                tape_sha256=meta["sha256"], prints_sha256=meta["prints_sha256"],
                capped=meta["capped"], prints_capped=meta["prints_capped"])
    # The book cap stops both streams together. Earlier complete brackets remain
    # usable. A print-only cap could hide intervening trades, so reject that case.
    if meta["prints_capped"]:
        return info, {}
    key = checksum({"info": info, "code": code})
    cached = cache / f"{path.stem}_{key}.json"
    if cached.exists():
        saved = json.loads(cached.read_bytes())
        counts = saved["counts"]
        if saved["sha256"] != checksum(counts) or saved["key"] != key:
            raise ValueError("PM cache SHA-256 mismatch")
    else:
        trades = json.loads(prints.read_bytes())
        if len(trades) != meta["prints"]:
            raise ValueError("PM print count mismatch")
        counts = compare(data["markets"], trades, updown_impulse.rows(tape, meta), [e[0] for e in meta["errors"]])
        saved = dict(key=key, counts=counts, sha256=checksum(counts))
        cached.write_text(json.dumps(saved, sort_keys=True), encoding="utf-8")
    if sum(c.get("buy_prints", 0) + c.get("sell_prints", 0) for c in counts["base"].values()) != meta["prints"]:
        raise ValueError("PM cache count mismatch")
    return info, counts


def merge(target: Counter, counts: dict) -> None:
    for k, value in counts.items():
        target[k] = max(target[k], value) if k.startswith("max_") else target[k] + value


def analyse(root: Path, cache: Path) -> dict:
    valid = eligible_blocks(root)
    if valid is None:
        raise ValueError("Missing updown_timing")
    cache.mkdir(parents=True, exist_ok=True)
    code = hashlib.sha256("".join(digest(Path(f)) for f in (
        __file__, updown_impulse.__file__, updown_prints.__file__, updown_pairs.__file__)).encode()).hexdigest()
    markets, durations, guards = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    blocks, identities = [], {}
    for path in sorted((root / "updown_timing").glob("*.json")):
        correction = json.loads(path.read_bytes())["end_minus_anchor_ms"]
        if int(path.stem) not in valid:
            blocks.append(dict(start=int(path.stem), valid=False, timing_sha256=digest(path),
                               end_correction_ms=correction))
            continue
        info, grouped = block(path, root, cache, code, identities)
        base = grouped.get("base", {})
        blocks.append(dict(info, valid=True, markets=sorted(base), end_correction_ms=correction))
        for slug, counts in base.items():
            duration = slug.split("-")[2]
            merge(markets[slug], counts)
            merge(durations[duration], counts)
            merge(guards[duration], grouped["guard"][slug])
    rules = {
        "unit": "BUY messages grouped by block, connection, token and reported PM millisecond.",
        "pre": "Last receipt strictly before PM trade stamp. Guard selects a book received strictly over 10 ms earlier.",
        "post": "First book with both PM stamp and local receipt strictly after the reported PM trade stamp.",
        "fresh": "Print receipt lag, pre-book age at trade, post wait and book receipt lag all between 0 and 100 ms.",
        "sizes": "Count eligible asks with visible shares and gross >= USD 1. Sizes and clock scenarios are not additive.",
        "exact": "Displayed ask sweep reproduces all prices and sizes. Each touched level then falls by that amount.",
        "limit": "BUY only. Public timestamp need not be match time. Repeated observations, not unique liquidity or fill probability.",
    }
    return dict(timed_blocks=len(blocks), eligible_blocks=len(valid), blocks=blocks, rules=rules,
                used_blocks=sum(bool(b.get("markets")) for b in blocks),
                code_sha256=code, freshness_ms=FRESH,
                summary={duration: summarize(c) for duration, c in durations.items()},
                guard_10ms={duration: summarize(c) for duration, c in guards.items()},
                markets={slug: summarize(c) for slug, c in sorted(markets.items())})


if __name__ == "__main__":
    path = Path("data/results/updown_pm_prints.json")
    report = analyse(Path("data/live"), path.parent / "updown_pm_prints_cache")
    path.write_text(json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"]))
