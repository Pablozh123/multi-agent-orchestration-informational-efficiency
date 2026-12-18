"""BTC historical public prints on Limitless, paired to Polymarket by contract.

No credentials or order endpoint. Only whitelisted trade fields are persisted.
https://docs.limitless.exchange/api-reference/trading/market-events
https://docs.polymarket.com/api-reference/markets/get-market-by-slug
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from math import isclose
from pathlib import Path
import re
from statistics import median, quantiles
import time

import requests

from operations.analysis.updown_archive import BANDS, expiry_band

END = int(datetime(2026, 12, 18, 11, tzinfo=timezone.utc).timestamp())
START = END - 48 * 3600
SOURCE = "https://data.chain.link/streams/btc-usd-twap-60s-streams"
LM = "https://api.limitless.exchange/markets/"
PM = "https://gamma-api.polymarket.com/markets/slug/"
ROOT = Path("data/live/updown_history")


def rounds() -> list[tuple[int, int]]:
    return [(t, m) for t in range(END - 300, START - 1, -300) for m in (5, 15)
            if t % (60*m) == 0]


def ms(value: str) -> int:
    stamp = datetime.fromisoformat(value)
    if not stamp.tzinfo:
        raise ValueError("timezone")
    return round(stamp.timestamp() * 1000)


def events(url: str, market: dict, get: Callable) -> list:
    """Entire reported trade tape, or fail this market. Empty pages omit totalRows."""
    tokens = {market["tokens"]["yes"]: "Up", market["tokens"]["no"]: "Down"}
    if len(tokens) != 2:
        raise ValueError("tokens")
    trades = []
    for page in range(1, 21):
        data = get(f"{url}/events?page={page}&limit=50")
        items = data["events"]
        if (page == 1 and items == [] and data["totalPages"] == 0
                and data.get("totalRows", 0) == 0):
            return []
        if data["page"] != page or not 0 < len(items) <= 50:
            raise ValueError("page")
        for e in items:
            p, raw, k, side = float(e["price"]), str(e["matchedSize"]), e["tokenId"], e["side"]
            if (not 0 < p < 1 or k not in tokens or type(side) is not int or side not in (0, 1)
                    or not raw.isdecimal() or not 0 < int(raw) < 10**16):
                raise ValueError("event")
            trades.append([ms(e["createdAt"]), tokens[k], ("Buy", "Sell")[side], p, int(raw)/1e6])
        if page == data["totalPages"] and len(trades) == data["totalRows"]:
            return sorted(trades)
        if page >= data["totalPages"]:
            break
    raise ValueError("incomplete")


def winner(prices: list | None) -> str | None:
    return {(1., 0.): "Up", (0., 1.): "Down"}.get(tuple(map(float, prices or [])))


def collect(start: int, minutes: int, get: Callable) -> dict:
    if minutes not in (5, 15) or start % (minutes*60) or not START <= start < END:
        raise ValueError("interval")
    slug, partner = f"btc-up-or-down-{minutes}-min-{start}", f"btc-updown-{minutes}m-{start}"
    url = LM + slug
    lm = get(url)
    end = 1000 * (start + minutes*60)
    meta = lm["metadata"]
    if (lm["slug"] != slug or lm["tradeType"] != "clob" or lm["expirationTimestamp"] != end
            or meta["externalSlug"] != partner or meta["chainlinkDataStream"]["streamUrl"] != SOURCE):
        raise ValueError("contract")
    result = winner(lm["payoutNumerators"]) if lm["status"] == "RESOLVED" else None
    if result and lm["winningOutcomeIndex"] != ("Up", "Down").index(result):
        raise ValueError("payout")
    match = re.search(r"was \$([0-9]+\.[0-9]+)", lm["description"])
    row = dict(start=start, minutes=minutes, slug=slug, partner=partner, lm=result,
               lm_strike=match[1] if match else None, pm=None, pm_strike=None)
    try:
        pm = get(PM + partner)
        if (pm["slug"] != partner or pm["resolutionSource"] != SOURCE or ms(pm["endDate"]) != end
                or json.loads(pm["outcomes"]) != ["Up", "Down"]):
            raise ValueError("contract")
        strike = (pm["events"][0].get("eventMetadata") or {}).get("priceToBeat")
        if strike is not None and not 0 < float(strike) < 1e8:
            raise ValueError("strike")
        row.update(pm=winner(json.loads(pm["outcomePrices"])) if pm["closed"] else None,
                   pm_strike=strike)
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
        row["pm_error"] = type(exc).__name__
    row["trades"] = events(url, lm, get)
    return row


def capture(root: Path, schedule: Iterable[tuple[int, int]], session: requests.Session) -> None:
    """Single connection pool. At least 510 ms between Limitless request starts."""
    root.mkdir(parents=True, exist_ok=True)
    next_lm = 0.

    def get(url: str) -> dict:
        nonlocal next_lm
        for attempt in range(3):
            if url.startswith(LM):
                time.sleep(max(0., next_lm - time.monotonic()))
                next_lm = time.monotonic() + .510
            now = time.time_ns() // 10**6
            try:
                r = session.get(url, timeout=(3, 6), allow_redirects=False)
            except requests.RequestException:
                if attempt == 2:
                    raise
                time.sleep(2**attempt)
                continue
            sources.append(dict(ms=now, url=url, status=r.status_code,
                                sha256=hashlib.sha256(r.content).hexdigest()))
            if r.status_code == 200:
                return json.loads(r.content)
            if r.status_code not in (429, 500, 502, 503, 504):
                break
            time.sleep(max(2**attempt, int(r.headers.get("Retry-After", "0"))))
        raise requests.HTTPError("public GET")

    for i, (start, minutes) in enumerate(schedule, 1):
        path = root / f"btc-up-or-down-{minutes}-min-{start}.json"
        if path.exists():
            old = json.loads(path.read_bytes())
            if "trades" in old and "pm_error" not in old:
                continue
        sources = []
        try:
            row = collect(start, minutes, get)
        except (requests.RequestException, ValueError, KeyError, TypeError, IndexError) as exc:
            row = dict(start=start, minutes=minutes, error=type(exc).__name__)
        row["sources"] = sources
        path.write_text(json.dumps(row, allow_nan=False) + "\n", encoding="utf-8")
        if i <= 3 or i % 48 == 0:
            print(i, path.name, row.get("error"), len(row.get("trades", [])), flush=True)


def distribution(values: Iterable[float]) -> dict:
    data = list(values)
    if not data:
        return {}
    points = quantiles(data, n=100, method="inclusive") if len(data) > 1 else data * 99
    return {f"p{q}": round(points[q-1], 8) for q in (25, 50, 75, 90, 95, 99)}


def activity(records: list[tuple[str, float]], denominator: int, detail: bool = False) -> dict:
    """Each market counts at most once per size threshold, even with many trades."""
    def percent(count: int, n: int) -> float | None:
        return round(100*count/n, 5) if n else None

    sizes = defaultdict(list)
    for slug, quantity in records:
        sizes[slug].append(quantity)
    peak = [max(q) for q in sizes.values()]
    metrics = dict(markets=len(sizes), trades=len(records), markets_ge={}, trades_ge={},
                   pct_active=percent(len(sizes), denominator))
    for threshold in (10, 50, 100):
        metrics["markets_ge"][str(threshold)] = sum(q >= threshold for q in peak)
        metrics["trades_ge"][str(threshold)] = sum(q >= threshold for _, q in records)
    if detail:
        counts = [len(q) for q in sizes.values()] + [0] * (denominator - len(sizes))
        hits = metrics["markets_ge"]
        metrics.update(pct_all_ge={k: percent(v, denominator) for k, v in hits.items()},
                       pct_active_ge={k: percent(v, len(sizes)) for k, v in hits.items()},
                       shares=distribution(q for _, q in records),
                       trades_per_market=distribution(counts),
                       active_market_median_shares=distribution(median(q) for q in sizes.values()),
                       active_market_max_shares=distribution(peak))
    return metrics


def summarize(rows: list[dict]) -> dict:
    good = [r for r in rows if "trades" in r]
    n = len(good)
    paired = [r for r in good if r["lm"] and r["pm"]]
    different = [r["slug"] for r in paired if r["lm"] != r["pm"]]
    strikes = [(r["slug"], Decimal(r["lm_strike"]), Decimal(str(r["pm_strike"])))
               for r in good if r["lm_strike"] and r["pm_strike"] is not None]
    outside = [slug for slug, lm, pm in strikes if not isclose(lm, pm, rel_tol=1e-12)]
    buckets, sides, hours = defaultdict(list), defaultdict(list), defaultdict(list)
    reported, window, first = [], [], []
    for row in good:
        start, seconds = row["start"], row["minutes"] * 60
        group = (start // 3600 % 24) // 4 * 4
        hours[group].append(row["slug"])
        elapsed = []
        for stamp, token, side, price, quantity in row["trades"]:
            if (type(stamp) is not int or token not in ("Up", "Down") or side not in ("Buy", "Sell")
                    or not 0 < price < 1 or not 0 < quantity < 1e10):
                raise ValueError("invalid persisted trade")
            item = (row["slug"], quantity)
            reported.append(item)
            remaining = ((start + seconds)*1000 - stamp)/1000
            if 0 < remaining <= seconds:
                window.append(item)
                elapsed.append(seconds - remaining)
                buckets[str(expiry_band(remaining))].append(item)
                sides[f"{token}_{side}"].append(item)
            else:
                buckets["before" if remaining > seconds else "after"].append(item)
        if elapsed:
            first.append(min(elapsed))
    utc = {}
    for h, slugs in sorted(hours.items()):
        selected = set(slugs)
        utc[f"{h:02d}-{h+4:02d}"] = dict(complete=len(slugs),
            **activity([x for x in window if x[0] in selected], len(slugs)))
    return dict(complete=n, failed=len(rows)-n, reported=activity(reported, n, True),
                window=activity(window, n, True), first_print_after_start_s=distribution(first),
                by_remaining_s={k: activity(buckets[k], n) for k in ("before", *map(str, BANDS), "after")},
                by_side={k: activity(v, n) for k, v in sorted(sides.items())}, utc_by_start=utc,
                payouts=dict(comparable=len(paired), same=len(paired)-len(different), different=different),
                strikes=dict(comparable=len(strikes), equal_decimal=sum(a == b for _, a, b in strikes),
                             within_tolerance=len(strikes)-len(outside), outside=outside))


def report(root: Path) -> dict:
    digest = hashlib.sha256()
    records, codes = [], Counter()
    for t, minutes in rounds():
        path = root / f"btc-up-or-down-{minutes}-min-{t}.json"
        if not path.is_file():
            raise ValueError(f"Missing capture: {path}")
        data = path.read_bytes()
        digest.update(data)
        row = json.loads(data)
        if (row["start"], row["minutes"]) != (t, minutes) or row.get("slug", path.stem) != path.stem:
            raise ValueError(f"Inconsistent capture: {path}")
        codes.update(item["status"] for item in row["sources"])
        records.append(row)
    return dict(start_s=START, end_s=END, scheduled=len(records), status_counts=dict(codes),
                digest_sha256=digest.hexdigest(), source=SOURCE,
                method="MINED /events prints, one market per size threshold, no historical books or fills for us. "
                       "reported includes all slug events, window uses start <= createdAt < end. "
                       "Time buckets are inclusive upper bounds in seconds left. "
                       "equal_decimal compares parsed representations, relative tolerance 1e-12.",
                all=summarize(records),
                **{f"{m}m": summarize([r for r in records if r["minutes"] == m]) for m in (5, 15)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true", help="Fetch missing public market histories")
    if parser.parse_args().capture:
        with requests.Session() as client:
            client.trust_env = False
            capture(ROOT, rounds(), client)
    result = report(ROOT)
    target = Path("data/results/updown_history.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    for key in ("all", "5m", "15m"):
        print(key, result[key]["complete"], result[key]["window"])
