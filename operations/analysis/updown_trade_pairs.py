"""Compare BTC taker buys across public feeds, without inferring quotes or fills.

Polymarket v2 uses block_timestamp in seconds. Its condition feed ignores
start/end, so page until the entire last required second has been observed.
https://docs.polymarket.com/api-reference/feeds/list-trades
https://docs.limitless.exchange/api-reference/trading/market-events
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import hashlib
import json
from math import isclose
from pathlib import Path
import re
import time

import requests

from operations.analysis.updown_history import END, LM, PM, ROOT, SOURCE, START, rounds

TRADES = "https://data-api.polymarket.com/v2/trades"
STORE = Path("data/live/btc_trade_pairs")
MAX_PAGES = 80
FOCUS = "btc-updown-15m-1797454800"


def selected() -> list:
    """Include all >=10-share buys over the 48h, flag pre-start prints separately."""
    chosen, check = [], hashlib.sha256()
    for t, minutes in rounds():
        data = (ROOT / f"btc-up-or-down-{minutes}-min-{t}.json").read_bytes()
        check.update(data)
        row = json.loads(data)
        buys = [(ts, side, p, q) for ts, side, action, p, q in row["trades"]
                if action == "Buy" and q >= 10 and START*1000 <= ts < END*1000]
        if buys:
            chosen.append((row, buys))
    saved = json.loads(Path("data/results/updown_history.json").read_text())
    if saved["digest_sha256"] != check.hexdigest():
        raise ValueError("Limitless input checksum mismatch")
    return sorted(chosen, key=lambda x: -max(b[3] for b in x[1]))


def prints(slug: str, cid: str, tokens: list, buys: list, get, span_ms: int = 5000) -> dict:
    params = dict(condition=cid, limit=50, side="BUY", taker_only="true")
    kept, seen = [], set()
    earliest = min(b[0] for b in buys) - span_ms
    count, last, complete = 0, 10**11, False
    for page in range(1, MAX_PAGES+1):
        response = get(TRADES, params.copy())
        batch, pag = response["data"], response["pagination"]
        cursor = pag["next_cursor"]
        if len(batch) > 50 or bool(cursor) != pag["has_more"] or (cursor and cursor in seen):
            raise ValueError("pagination")
        for row in batch:
            ts, q, p = row["timestamp"], float(row["size"]), float(row["price"])
            outcome = row["outcome"]
            if (type(ts) is not int or not 0 < ts <= last or row["condition_id"] != cid
                    or row["slug"] != slug or row["side"] != "BUY" or not 0 < p < 1
                    or not 0 < q < 1e10 or outcome not in ("Up", "Down")
                    or row["token_id"] != tokens[int(outcome == "Down")]):
                raise ValueError("unverified taker buy")
            count += 1
            last = ts
            if any(abs(ts*1000 - t) <= span_ms for t, *_ in buys):
                kept.append([ts, outcome, p, q])
        if not cursor or last * 1000 < earliest:
            complete = True
            break
        seen.add(cursor)
        params["cursor"] = cursor
    return dict(rows=kept, scanned=count, pages=page, complete=complete, span_ms=span_ms,
                oldest_s=last if count else None)


def terms(slug: str, pm: dict) -> dict:
    cid, tokens, fees = pm["conditionId"], pm["positionIds"], pm["feeSchedule"]
    if (pm["slug"] != slug or pm["resolutionSource"] != SOURCE
            or json.loads(pm["outcomes"]) != ["Up", "Down"]
            or not re.fullmatch("0x[0-9a-fA-F]{64}", cid) or len(set(tokens)) != 2
            or len(tokens) != 2 or pm["feesEnabled"] is not True or fees["exponent"] != 1
            or not 0 < fees["rate"] < 1 or not 0 < pm["orderMinSize"] <= 100
            or pm["orderPriceMinTickSize"] not in (.1, .01, .001, .0001)):
        raise ValueError("PM terms")
    return dict(min_shares=pm["orderMinSize"], tick=pm["orderPriceMinTickSize"], pm_rate=fees["rate"])


def tape(slug: str, pm: dict, buys: list, get) -> dict:
    data = terms(slug, pm)
    span = 900000 if slug == FOCUS else 5000
    return {**data, **prints(slug, pm["conditionId"], pm["positionIds"], buys, get, span)}


def load_pair(row: dict, buys: list, get) -> dict:
    slug = row["partner"]
    if (not re.fullmatch(r"btc-updown-(?:5|15)m-\d{10}", slug)
            or not re.fullmatch(r"btc-up-or-down-(?:5|15)-min-\d{10}", row["slug"])
            or row["lm"] not in ("Up", "Down") or row["lm"] != row["pm"]
            or not isclose(float(row["lm_strike"]), float(row["pm_strike"]), rel_tol=1e-12)):
        raise ValueError("contracts")
    lm, pm = get(LM + row["slug"], {}), get(PM + slug, {})
    if (lm["slug"] != row["slug"] or lm["metadata"]["externalSlug"] != slug
            or lm["metadata"]["fee"] is not True or lm["venue"].get("feeModuleType") != "COLLATERAL"
            or lm["settings"].get("creatorFeePct", 0) != 0):
        raise ValueError("contract fees")
    return dict(slug=slug, lm_rate=.05, **tape(slug, pm, buys, get))


def capture(cases: list) -> None:
    STORE.mkdir(parents=True, exist_ok=True)
    ready = 0.
    with requests.Session() as client:
        client.trust_env = False

        def get(url: str, params: dict) -> dict:
            nonlocal ready
            for attempt in range(3):
                time.sleep(max(0., ready - time.monotonic()))
                ready = time.monotonic() + .41
                started = time.time_ns() // 10**6
                try:
                    r = client.get(url, params=params, timeout=(3, 7), allow_redirects=False)
                except requests.RequestException:
                    if attempt == 2:
                        raise
                    time.sleep(1 + attempt)
                    continue
                sources.append([started, r.status_code, hashlib.sha256(r.content).hexdigest()])
                if r.status_code == 200:
                    return json.loads(r.content)
                if r.status_code not in (429, 500, 502, 503, 504):
                    break
                time.sleep(max(2**attempt, int(r.headers.get("Retry-After", "0"))))
            raise requests.HTTPError("public GET")

        for i, (row, buys) in enumerate(cases, 1):
            file = STORE / (row["partner"] + ".json")
            if file.exists() and json.loads(file.read_bytes()).get("complete"):
                continue
            sources = []
            try:
                data = load_pair(row, buys, get)
            except (requests.RequestException, KeyError, ValueError, IndexError, TypeError) as exc:
                data = dict(slug=row["partner"], complete=False, error=type(exc).__name__)
            data["sources"] = sources
            file.write_text(json.dumps(data, allow_nan=False) + "\n", encoding="utf-8")
            if i <= 3 or i % 10 == 0 or not data["complete"]:
                print(i, file.name, data.get("error"), len(sources), data.get("scanned"), flush=True)


def compare(lm: list, pm: list, rules: dict) -> dict | None:
    """A single printed match each side, clipped to common cents, no synthetic depth."""
    stamp, side, p, quantity = lm
    second, opposite, price, size = pm
    if side == opposite or min(quantity, size) < 10:
        return None
    q = float(Decimal(str(min(quantity, size))).quantize(Decimal(".01"), rounding=ROUND_FLOOR))
    px, tick = Decimal(str(price)), Decimal(str(rules["tick"]))
    limit = float((px/tick).to_integral_value(ROUND_CEILING)*tick)
    minimum = max(Decimal(1)/px, Decimal(str(rules["min_shares"])))
    pm_q = max(q, float(minimum.quantize(Decimal(".01"), rounding=ROUND_CEILING)))
    lm_cost = q*p + round(q*p*(1-p)*rules["lm_rate"], 5)

    def floor(amount: float, fill: float) -> float:
        fee = round(amount*fill*(1-fill)*rules["pm_rate"], 5)
        return round(q - lm_cost - amount*fill - fee, 8)

    valid = limit < 1 and pm_q <= size
    return dict(delta_ms=second*1000 - stamp, pm_price=price, pm_print=size, quantity=q,
                pm_q=pm_q, limit=limit, raw_net=floor(q, price),
                same_net=floor(q, price) if valid and q == pm_q else None,
                net=floor(pm_q, price) if valid else None,
                net_at_limit=floor(pm_q, limit) if valid else None)


def pool(lm: list, opposite: list, market: dict) -> dict | None:
    """Diagnostic only: use nearest seconds first, prorating ties across all prints."""
    groups = defaultdict(list)
    for second, _, price, qty in opposite:
        groups[abs(second*1000-lm[0])].append((price, qty))
    target = min(lm[3], sum(q for row in groups.values() for _, q in row))
    quantity = float(Decimal(str(target)).quantize(Decimal(".01"), rounding=ROUND_FLOOR))
    if quantity < 10 or quantity < market["min_shares"]:
        return None
    gross, fees, remaining = 0., 0., quantity
    for distance, group in sorted(groups.items()):
        available = sum(q for _, q in group)
        ratio = min(1., remaining/available)
        for p, q in group:
            gross += ratio*q*p
            fees += round(ratio*q*p*(1-p)*market["pm_rate"], 5)
        remaining -= ratio*available
        if remaining < 1e-9:
            break
    p = lm[2]
    net = quantity*(1-p) - round(quantity*p*(1-p)*market["lm_rate"], 5) - gross - fees
    return dict(quantity=quantity, vwap=round(gross/quantity, 10), through_ms=distance,
                net=round(net, 8) if gross >= 1-1e-9 else None)


def match(buys: list, market: dict) -> list:
    """No overlapping windows in this dataset. Reject any that could reuse a print."""
    times = sorted(b[0] for b in buys)
    if any(b-a <= 10000 for a, b in zip(times, times[1:])):
        raise ValueError("overlap in 5s matching windows")
    results = []
    for lm in buys:
        row = dict(lm_ms=lm[0], lm_outcome=lm[1], lm_price=lm[2], lm_print=lm[3])
        for window in (1, 5):
            trades = [z for z in market["rows"] if z[1] != lm[1] and abs(z[0]*1000-lm[0]) <= window*1000]
            clipped = [pair for z in trades if (pair := compare(lm, z, market))]
            equal = [p for p in clipped if p["same_net"] is not None]
            valid = [p for p in clipped if p["net"] is not None]
            later = [p for p in valid if p["delta_ms"] > 0]
            row[f"{window}s"] = dict(
                opposite=len(trades), eligible=len(equal), pool=pool(lm, trades, market),
                best_equal=max(equal, key=lambda p: p["same_net"], default=None),
                best_adjusted=max(valid, key=lambda p: p["net"], default=None),
                best_limit=max(valid, key=lambda p: p["net_at_limit"], default=None),
                best_after=max(later, key=lambda p: p["net"], default=None))
        results.append(row)
    return results


def hedge(q: float, quotes: list, market: dict) -> dict | None:
    """Require full size and $1 at observed prices. Charge the worst tick to all PM shares."""
    offers = [(Decimal(str(p)), Decimal(str(n))) for p, n in quotes]
    tick = Decimal(str(market["tick"]))
    worst = (max(offers)[0]/tick).to_integral_value(ROUND_CEILING)*tick
    if worst >= 1:
        return None
    used = cost = Decimal(0)
    for price, available in sorted(offers, reverse=True):
        minimum = max(Decimal(str(max(q, market["min_shares"]))), used+(1-cost)/price)
        needed = minimum.quantize(Decimal(".01"), rounding=ROUND_CEILING)
        if needed <= used+available:
            px, shares = float(worst), float(needed)
            fee = round(shares*px*(1-px)*market["pm_rate"], 5)
            return dict(pm_q=shares, limit=px, pm_cost=round(shares*px + fee, 8),
                        pm_available=float(sum(z[1] for z in offers)))
        used += available
        cost += available*price
    return None


def prior_signal(buy: list, market: dict, start: int) -> dict:
    """Exploratory filter. Never move back from a thin last opposite second to a better one."""
    t, side, p, q = buy
    groups = defaultdict(list)
    for second, outcome, price, size in market["rows"]:
        delta = second*1000-t
        if outcome != side and -5000 <= delta <= -1000 and second >= start:
            groups[delta].append((price, size))
    at = max(groups, default=None)
    offer = hedge(q, groups[at], market) if at is not None else None
    paid = q*p + round(q*p*(1-p)*market["lm_rate"], 5)
    return dict(delta_ms=at, floor=round(q-paid-offer["pm_cost"], 8) if offer else None, **(offer or {}))


def first_full(buy: list, market: dict, winner: str, end: int) -> dict:
    """First qualifying later second, with no transfer of quantities across timestamps."""
    t, side, p, q = buy
    paid = q*p + round(q*p*(1-p)*market["lm_rate"], 5)
    groups = defaultdict(list)
    for second, outcome, price, size in market["rows"]:
        delta = second*1000 - t
        if outcome != side and 1000 <= delta <= 5000 and second < end:
            groups[delta].append((price, size))
    result = dict(first_ms=min(groups, default=None), delta_ms=None, net=None, floor=None,
                  unhedged=round(q*(side == winner) - paid, 8))
    for delta, quotes in sorted(groups.items()):
        offer = hedge(q, quotes, market)
        if offer:
            total = paid + offer["pm_cost"]
            result.update(delta_ms=delta, **offer, cost_with_fees=round(total, 8),
                          floor=round(q-total, 8),
                          net=round((q if side == winner else offer["pm_q"]) - total, 8))
            break
    return result


def totals(rows: list[dict]) -> dict:
    def summarize(first_only: bool) -> dict:
        paired = [r for r in rows if r["net"] is not None
                  and (not first_only or r["delta_ms"] == r["first_ms"])]
        net = sum(r["net"] for r in paired)
        unhedged = sum(r["unhedged"] for r in rows) - sum(r["unhedged"] for r in paired)
        return dict(anchors=len(rows), paired=len(paired), missing=len(rows)-len(paired),
                    positive=sum(r["net"] > 0 for r in paired),
                    negative=sum(r["net"] < 0 for r in paired),
                    zero=sum(r["net"] == 0 for r in paired), paired_net=round(net, 8),
                    paired_floor=round(sum(r["floor"] for r in paired), 8),
                    missing_lm_net=round(unhedged, 8), including_unhedged=round(net+unhedged, 8))
    return dict(**summarize(False), only_first=summarize(True),
                lm_only=round(sum(r["unhedged"] for r in rows), 8))


def focus(buy: list, market: dict, start: int, end: int) -> dict:
    groups = defaultdict(list)
    for ts, side, p, q in market["rows"]:
        if side != buy[1] and start <= ts < end:
            groups[ts*1000-buy[0]].append((p, q))
    before = sorted(t for t in groups if t < 0)
    cents = []
    for delta, prints_here in sorted(groups.items()):
        quantities = [q for p, q in prints_here if p == .01]
        if quantities:
            cents.append(dict(delta_ms=delta, shares=sum(quantities), max_print=max(quantities),
                              prints=len(quantities), max_group_price=max(p for p, _ in prints_here)))
    delays = {str(d): next((x["delta_ms"] for x in cents
                            if x["delta_ms"] >= d and x["max_print"] >= 100), None)
              for d in (0, 500, 1000, 2000, 5000, 10000)}
    first_cent = next((compare(buy, [(buy[0]+x["delta_ms"])//1000,
                                     "Down" if buy[1]=="Up" else "Up", .01, x["max_print"]], market)
                       for x in cents if x["delta_ms"] == delays["0"]), None)

    def prior(i: int) -> dict | None:
        if not before:
            return None
        subset = groups[before[i]]
        return dict(delta_ms=before[i], shares=round(sum(q for _, q in subset), 6),
                    lowest_price=min(p for p, _ in subset), highest_price=max(p for p, _ in subset))

    return dict(lm_ms=buy[0], remaining_ms=end*1000-buy[0], first_prior=prior(0), last_prior=prior(-1),
                cent_groups=cents, delay_to_next_ms=delays, first_cent_stress=first_cent)


def report(cases: list, root: Path) -> dict:
    rows, counts = [], defaultdict(int)
    digest = hashlib.sha256()
    detail = None
    for row, buys in cases:
        slug = row["partner"]
        raw = (root / (slug + ".json")).read_bytes()
        digest.update(raw)
        data = json.loads(raw)
        if data.get("complete") is not True or data["slug"] != slug:
            raise ValueError(f"Incomplete PM tape: {slug}")
        for k in ("pages", "scanned"):
            counts[k] += data[k]
        start = row["start"]
        end = start + 60*row["minutes"]
        for buy, candidate in zip(buys, match(buys, data), strict=True):
            prior = prior_signal(buy, data, start)
            later = first_full(buy, data, row["lm"], end)
            rows.append(dict(slug=slug, inside=start*1000 <= buy[0] < end*1000, winner=row["lm"],
                             prior=prior, later=later, **candidate))
            if slug == FOCUS:
                detail = dict(**focus(buy, data, start, end), lm_prints=len(row["trades"]))
    active = [r for r in rows if r["inside"]]
    priced = [r for r in active if r["prior"]["floor"] is not None]
    chosen = [r for r in priced if r["prior"]["floor"] > 0]
    prescreen = dict(covered=len(priced), missing=len(active)-len(priced),
                     selected=len(chosen), later=totals([r["later"] for r in chosen]))
    diagnostic = {}
    for w in ("1s", "5s"):
        diagnostic[w] = {}
        for key, field in (("best_equal", "same_net"), ("best_adjusted", "net"),
                           ("best_limit", "net_at_limit"), ("best_after", "net"), ("pool", "net")):
            values = [(r[w][key] or {}).get(field) for r in active]
            diagnostic[w][key] = dict(available=sum(v is not None for v in values),
                                      positive=sum(v is not None and v > 0 for v in values))
    return dict(markets=len(cases), **counts, pm_digest_sha256=digest.hexdigest(),
                method="Limitless createdAt ms vs PM integer block seconds. Printed taker buys only. "
                       "No executable quote or common fill inferred. Best prices are hindsight diagnostics. "
                       "Standard collateral taker fees q*r*p*(1-p), rounded to 5 decimals per leg. "
                       "PM quantity rounded up to cents for the full hedge and $1 minimum. "
                       "Later takes the first single second at +1000..5000 ms covering full LM size, "
                       "paying the highest PM price rounded up to the Gamma tick. Missing keeps the LM payout. "
                       "Prescreen is exploratory: latest opposite second at -5000..-1000 ms, LM price "
                       "not necessarily observable then. Separate scenarios must not be added.",
                all=totals([r["later"] for r in rows]), within=totals([r["later"] for r in active]),
                large=totals([r["later"] for r in active if r["lm_print"] >= 50]),
                prescreen=prescreen, diagnostic=diagnostic, focus=detail, anchors=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true")
    cases = selected()
    if parser.parse_args().capture:
        capture(cases)
    result = report(cases, STORE)
    target = Path("data/results/updown_trade_pairs.json")
    target.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    print(result["within"], result["prescreen"])
