"""Bracket Limitless BTC public prints with independent REST observations, offline.

The event time is createdAt. It is not a matching-engine timestamp. Even identical
prices and exact observed depth changes cannot identify the counterparty, establish
queue priority, or show that a hypothetical order would have filled.
"""

from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
from typing import NamedTuple

from operations.analysis.updown_impulse import rows
from operations.analysis.updown_pairs import SIZES, eligible_blocks
from operations.collectors.updown_audit import validate_market

WINDOW_MS = 1000
Levels = list[tuple[Decimal, Decimal]]


class Book(NamedTuple):
    request: int
    receipt: int
    segment: str
    asks: Levels
    bids: Levels


class Print(NamedTuple):
    at: int
    token: str
    direction: str
    price: Decimal
    shares: Decimal

    @property
    def side(self) -> str:
        # Buying Up and selling Down both remove YES asks, and vice versa.
        return "asks" if (self.token == "Up") == (self.direction == "Buy") else "bids"

    @property
    def yes_price(self) -> Decimal:
        return self.price if self.token == "Up" else 1 - self.price


def amount(value: float, *, price: bool = False) -> Decimal:
    if type(value) not in (int, float):
        raise ValueError("non-numeric amount")
    n = Decimal(str(value))
    if (
        not n.is_finite()
        or n <= 0
        or (n >= 1 if price else n >= 10**10 or n != n.quantize(Decimal(".000001")))
    ):
        raise ValueError("invalid price or share count")
    return n


def book(up: list, down: list, received: int, segment: str) -> Book:
    request = up[4]
    if (
        len(up) != 6
        or len(down) != 6
        or up[1] is not None
        or down[1] is not None
        or type(request) is not int
        or not 0 < request <= received
        or down[4:] != up[4:]
        or up[5] != received
    ):
        raise ValueError("invalid REST observation times")
    sides = []
    for side, mirror, descending in ((up[2], down[3], False), (up[3], down[2], True)):
        if len(side) > 8 or len(side) != len(mirror):
            raise ValueError("invalid top-eight depth")
        levels = [(amount(p, price=True), amount(q)) for p, q in side]
        prices = [p for p, _ in levels]
        if prices != sorted(set(prices), reverse=descending) or any(
            p + amount(other, price=True) != 1 or q != amount(size)
            for (p, q), (other, size) in zip(levels, mirror)
        ):
            raise ValueError("inconsistent complementary depth")
        sides.append(levels)
    asks, bids = sides
    if asks and bids and asks[0][0] <= bids[0][0]:
        raise ValueError("locked or crossed input")
    return Book(request, received, segment, asks, bids)


def read_json(path: Path, root: Path, hashes: dict) -> dict:
    raw = path.read_bytes()
    hashes[path.relative_to(root).as_posix()] = sha256(raw).hexdigest()
    return json.loads(raw)


def public_prints(data: dict) -> list[Print]:
    trades = data["trades"]
    if not isinstance(trades, list) or type(data["total"]) is not int or data["total"] != len(trades):
        raise ValueError("unverified or incomplete public trades")
    events = []
    for t, token, direction, p, q in trades:
        if type(t) is not int or t <= 0 or token not in ("Up", "Down") or direction not in ("Buy", "Sell"):
            raise ValueError("invalid trade")
        events.append(Print(t, token, direction, amount(p, price=True), amount(q)))
    return sorted(events)


def audit(root: Path, slug: str, hashes: dict, strike: str) -> tuple[str, list[Print]]:
    path = root / f"{slug}.audit.json"
    if not path.exists():
        return "missing", []
    data = read_json(path, root, hashes)
    if data["slug"] != slug or data["exact_tokens_and_source"] is not True or data["lm_strike"] != strike:
        raise ValueError("unverified contract")
    state = (
        "complete" if data["market_status"] == "RESOLVED" and data["pm_closed"] is True else "provisional"
    )
    return state, public_prints(data)


def sweep(levels: Levels, quantity: Decimal) -> tuple[Decimal | None, Levels]:
    """Consume only visible levels, retaining quantities per price."""
    remaining, cost = quantity, Decimal(0)
    used = []
    for price, available in levels:
        take = min(available, remaining)
        used.append((price, take))
        cost += price * take
        remaining -= take
        if not remaining:
            return cost / quantity, used
    return None, used


def compare(group: dict, events: list[Print], pre: Levels, post: Levels) -> str:
    """Use each displayed unit once. Per-print VWAPs are conditional on earlier prints."""
    group.update(
        before_yes_price=float(pre[0][0]),
        after_yes_price=float(post[0][0]),
        displayed_best=float(pre[0][1]),
        displayed_top8=float(sum(q for _, q in pre)),
    )
    if len(set(events)) < len(events):
        return "duplicate_print"  # the public projection has no stable individual ID
    if any(a.at == b.at and a.yes_price != b.yes_price for a, b in zip(events, events[1:])):
        return "ambiguous_sequence"
    remaining = dict(pre)
    for e, detail in zip(events, group["prints"]):
        price, consumed = sweep(list(remaining.items()), e.shares)
        if price is None:
            return "insufficient_depth"
        expected = price if e.token == "Up" else 1 - price
        detail.update(prior_vwap=float(expected), price_match=abs(expected - e.price) <= Decimal("1e-12"))
        for p, q in consumed:
            remaining[p] -= q
            if not remaining[p]:
                del remaining[p]
    if not all(t["price_match"] for t in group["prints"]):
        return "price_mismatch"
    after = dict(post)
    changes = []
    matched = True
    for p, old in pre:
        take = old - remaining.get(p, 0)
        if not take:
            break
        # If only better levels are shown, the old level could be below the cutoff.
        observed = p in after or (post[-1][0] > p if events[0].side == "asks" else post[-1][0] < p)
        delta = old - after.get(p, 0) if observed else None
        matched &= delta == take
        changes.append(
            dict(
                yes_price=float(p),
                displayed=float(old),
                expected=float(take),
                decrease=float(delta) if observed else None,
                supported_fraction=0.0,
            )
        )
    group["levels"] = changes
    if any(c["decrease"] is None for c in changes):
        return "unobserved_level"
    if not matched:
        return "quantity_mismatch"
    for level in changes:
        level["supported_fraction"] = level["expected"] / level["displayed"]
    group["supported_shares"] = float(sum(e.shares for e in events))
    return "exact"


def assess(
    group: dict,
    events: list[Print],
    books: list[Book],
    failures: list[int],
    first: int,
    last: int,
    offset_ms: int,
) -> str:
    if first < 0:
        return "no_before"
    if last == len(books):
        return "no_after"
    a, b = books[first], books[last]
    group.update(before_ms=list(a[:2]), after_ms=list(b[:2]))
    if a.segment != b.segment:
        return "segment_gap"
    group["rejections"] = bisect_right(failures, b.receipt) - bisect_left(failures, a.request)
    if group["rejections"]:
        return "rejection_gap"
    if max(events[-1].at - offset_ms - a.request, b.receipt + offset_ms - events[0].at) > WINDOW_MS:
        return "stale"
    if not all(x.asks and x.bids for x in books[first : last + 1]):
        return "one_sided"
    if events[0].side == "asks":
        return compare(group, events, a.asks, b.asks)
    return compare(group, events, a.bids, b.bids)


def bracket(
    slug: str, events: list[Print], books: list[Book], failures: list[int], offset_ms: int
) -> list[dict]:
    """Merge overlapping book transitions, including prints during an HTTP request."""
    requested = [b.request for b in books]
    received = [b.receipt for b in books]
    result = []
    for side in ("asks", "bids"):
        batches = []
        for event in events:
            if event.side != side:
                continue
            t = event.at - offset_ms
            i, j = bisect_left(received, t) - 1, bisect_right(requested, t)
            detail = dict(
                created_ms=event.at,
                outcome=event.token,
                direction=event.direction,
                price=float(event.price),
                shares=float(event.shares),
                before_receipt_ms=received[i] if i >= 0 else None,
                after_request_ms=requested[j] if j < len(books) else None,
            )
            if batches and i < batches[-1][1]:
                batches[-1][1] = j
                batches[-1][2].append(event)
                batches[-1][3].append(detail)
            else:
                batches.append([i, j, [event], [detail]])
        for first, last, batch, details in batches:
            group = dict(slug=slug, yes_side=side, prints=details, supported_shares=0.0)
            group["status"] = assess(group, batch, books, failures, first, last, offset_ms)
            result.append(group)
    return result


def summary(groups: list[dict]) -> dict:
    clean = [g for g in groups if "displayed_best" in g]
    exact = [g for g in clean if g["status"] == "exact"]
    singles = [g for g in exact if len(g["prints"]) == 1]
    visible = round(sum(g["displayed_best"] for g in clean), 6)
    supported = round(sum(g["levels"][0]["decrease"] for g in exact), 6)
    touched = round(sum(level["displayed"] for g in clean for level in g.get("levels", [])), 6)
    confirmed = round(sum(g["supported_shares"] for g in exact), 6)
    return dict(
        groups=len(groups),
        prints=sum(len(g["prints"]) for g in groups),
        statuses=Counter(g["status"] for g in groups),
        print_statuses=Counter(g["status"] for g in groups for _ in g["prints"]),
        clean_groups=len(clean),
        exact_groups=len(exact),
        clean_single_groups=sum(len(g["prints"]) == 1 for g in clean),
        exact_single_groups=len(singles),
        price_matched_groups=sum("levels" in g for g in clean),
        displayed_best_shares=visible,
        supported_best_shares=supported,
        best_supported_fraction=supported / visible if visible else None,
        displayed_at_price_shares=touched,
        supported_at_price_shares=confirmed,
        at_price_supported_fraction=confirmed / touched if touched else None,
        max_group_supported_shares=max((g["supported_shares"] for g in exact), default=0),
        max_single_supported_shares=max((g["supported_shares"] for g in singles), default=0),
        sizes={
            str(q): dict(
                displayed_best=sum(g["displayed_best"] >= q for g in clean),
                displayed_top8=sum(g["displayed_top8"] >= q for g in clean),
                group_supported=sum(g["supported_shares"] >= q for g in exact),
                single_supported=sum(g["supported_shares"] >= q for g in singles),
            )
            for q in SIZES
        },
    )


def during_capture(books: list[Book], events: list[Print], offset_ms: int) -> int:
    """Count events within each tape's receipt span, never across file boundaries."""
    windows = []
    for _, segment in groupby(books, key=lambda b: b.segment):
        start = next(segment).receipt
        windows.append((start, max((b.receipt for b in segment), default=start)))
    return sum(any(a <= event.at - offset_ms <= b for a, b in windows) for event in events)


def analyse(root: Path, offset_ms: int = 0) -> dict:
    paths = sorted((root / "rest").glob("*/btc.json"))
    if not paths:
        raise ValueError("No completed BTC REST captures")
    hashes, markets, groups = {}, {}, []
    counts = Counter()
    valid = eligible_blocks(root.parent)
    clock_blocks = Counter()
    # Both durations start and end within a UTC quarter hour. Bound book memory to one.
    for epoch, files in groupby(paths, key=lambda f: int(f.parent.name) // 900):
        series, errors = defaultdict(list), defaultdict(list)
        contracts = {}
        for path in files:
            segment = int(path.parent.name)
            timing = root.parent / "updown_timing" / f"{segment}.json"
            if timing.exists():
                hashes[f"../updown_timing/{segment}.json"] = sha256(timing.read_bytes()).hexdigest()
            clock_blocks["legacy" if valid is None else "eligible" if segment in valid else "excluded"] += 1
            manifest = read_json(path, root, hashes)
            report = manifest["limitless"]
            if report["transport"] != "rest":
                raise ValueError("expected a REST tape")
            counts["rejected_markets"] += len(manifest["rejected"])
            counts["discarded_books"] += len(report["errors"])
            counts["capped_tapes"] += int(report["capped"])
            active = {}
            for m in manifest["markets"]:
                validate_market(m)
                slug = m["slug"]
                pair = (m["up"], m["down"])
                previous = contracts.setdefault(slug, m)
                if (
                    m["start"] // 900 != epoch
                    or pair in active
                    or any(m[key] != previous[key] for key in ("up", "down", "strike_text"))
                ):
                    raise ValueError("inconsistent market identity")
                active[pair] = slug
            for error in report["errors"]:
                for slug in active.values():
                    if len(error) < 4 or error[3] == slug:
                        errors[slug].append(error[0])
            tape = path.with_suffix(".limitless.gz")
            hashes[tape.relative_to(root).as_posix()] = report["sha256"]
            for recv, _, (up, down) in rows(tape, report):
                slug = active.get((up[0], down[0]))
                if not slug:
                    raise ValueError("unexpected pair")
                b = book(up, down, recv, path.parent.name)
                m = contracts[slug]
                if not m["start"] * 1000 <= b.request <= b.receipt < m["end"] * 1000:
                    raise ValueError("book outside market window")
                if series[slug] and b.request <= series[slug][-1].receipt:
                    raise ValueError("overlapping BTC requests")
                series[slug].append(b)
        for slug in sorted(contracts):
            state, events = audit(root, slug, hashes, contracts[slug]["strike_text"])
            raw = series[slug]
            quotes = raw if valid is None else [b for b in raw if int(b.segment) in valid]
            markets[slug] = dict(
                audit=state,
                prints=len(events),
                accepted=len(raw),
                eligible=len(quotes),
                rejected=len(errors[slug]),
                during_capture=during_capture(quotes, events, offset_ms),
                during_capture_all=during_capture(raw, events, offset_ms),
                two_sided=sum(bool(b.asks and b.bids) for b in raw),
            )
            if state == "complete":
                groups.extend(bracket(slug, events, quotes, sorted(errors[slug]), offset_ms))
    counts.update(
        accepted_books=sum(x["accepted"] for x in markets.values()),
        eligible_books=sum(x["eligible"] for x in markets.values()),
        two_sided_books=sum(x["two_sided"] for x in markets.values()),
    )
    return dict(
        offset_ms=offset_ms,
        window_ms=WINDOW_MS,
        counts=counts,
        clock_blocks=clock_blocks,
        scope="Resolved audited BTC markets only. Compare createdAt minus offset to REST request/receipt.",
        interpretation="Best uses the best level of every clean group. At-price uses all prior levels "
        "touched by price-matched groups. Only exact depth changes support those shares. "
        "Group-weighted observations can repeat inventory and do not estimate fill probability.",
        audit_states=Counter(m["audit"] for m in markets.values()),
        hashes=hashes,
        markets=markets,
        summary=summary(groups),
        by_duration={
            d: summary([g for g in groups if f"-{d[:-1]}-min-" in g["slug"]]) for d in ("5m", "15m")
        },
        groups=groups,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offset-ms", type=int, default=0)
    args = parser.parse_args()
    result = analyse(Path("data/live/updown_limitless"), args.offset_ms)
    out = Path("data/results/updown_prints.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(result["summary"], sort_keys=True))


if __name__ == "__main__":
    main()
