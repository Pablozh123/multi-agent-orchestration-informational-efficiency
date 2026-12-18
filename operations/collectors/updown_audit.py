"""Audit completed BTC rounds from public Limitless REST capture manifests.

Offline by default. --fetch requests only missing, matured slugs. Rerun after
settlement or a failed page. An incomplete audit never becomes an input.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import datetime
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import time

import requests

from operations.analysis.updown_settlement import resolution
from operations.collectors.updown_clock import Anchor

ROOT = Path("data/live/updown_limitless")
LIMITLESS = "https://api.limitless.exchange/markets/"
GAMMA = "https://gamma-api.polymarket.com/markets/slug/"
SOURCE = "https://data.chain.link/streams/btc-usd-twap-60s-streams"
PAGE_SIZE = 47
MAX_PAGES = 50


def ms(utc: str) -> int:
    stamp = datetime.fromisoformat(utc)
    if stamp.tzinfo is None:
        raise ValueError("Missing event timezone")
    return round(stamp.timestamp() * 1000)


def validate_market(m: dict) -> None:
    start, end = m["start"], m["end"]
    duration = end - start
    if (type(start) is not int or type(end) is not int or duration not in (300, 900)
            or start % duration or not 0 < start < 4102444800
            or m["slug"] != f"btc-up-or-down-{duration // 60}-min-{start}"
            or m["external_slug"] != f"btc-updown-{duration // 60}m-{start}"
            or m["source"] != SOURCE or not 0 < float(m["strike_text"]) < 1e8
            or m["up"] == m["down"]
            or not all(isinstance(t, str) and t.isdecimal() and len(t) <= 80 for t in (m["up"], m["down"]))):
        raise ValueError("Invalid BTC market")


def captures(root: Path) -> tuple[dict, dict]:
    """Keep disjoint capture ranges separate, in their recorded UTC milliseconds."""
    markets, windows = {}, defaultdict(list)
    for path in sorted((root / "rest").glob("[0-9]*/btc.json")):
        meta = json.loads(path.read_bytes())
        report = meta["limitless"]
        if report["transport"] != "rest":
            raise ValueError("Expected REST manifest")
        current, ranges = {}, {}
        for m in meta["markets"]:
            validate_market(m)
            slug = m["slug"]
            previous = markets.setdefault(slug, m)
            if any(previous[k] != m[k] for k in ("up", "down", "strike_text")) or m["up"] in current:
                raise ValueError("Conflicting market in capture")
            current[m["up"]] = m
        tape = path.with_suffix(".limitless.gz")
        with tape.open("rb") as src:
            if hashlib.file_digest(src, "sha256").hexdigest() != report["sha256"]:
                raise ValueError(f"SHA-256 mismatch: {tape}")
        count = 0
        with gzip.open(tape) as src:
            for count, line in enumerate(src, 1):
                received, _, (up, down) = json.loads(line)
                m = current[up[0]]
                if (down[0] != m["down"] or type(received) is not int
                        or up[4:] != down[4:] or not up[4] <= up[5] == received < m["end"] * 1000):
                    raise ValueError("Invalid token or REST timestamp")
                span = ranges.setdefault(m["slug"], [received, received, 0])
                span[1] = received
                span[2] += 1
        if count != report["rows"]:
            raise ValueError("Capture row count mismatch")
        for slug, span in ranges.items():
            windows[slug].append(span)
    return markets, windows


def trade(event: dict, m: dict) -> list:
    price, size, side = float(event["price"]), str(event["matchedSize"]), event["side"]
    if (event["tokenId"] not in (m["up"], m["down"]) or type(side) is not int
            or side not in (0, 1) or not 0 < price < 1 or not size.isdecimal()
            or not 0 < int(size) < 10**16):
        raise ValueError("Invalid public fill")
    outcome = "Up" if event["tokenId"] == m["up"] else "Down"
    return [ms(event["createdAt"]), outcome, ("Buy", "Sell")[side], price, int(size) / 1e6]


def fetch(url: str, get: Callable, sources: list, clock: Callable, *, book: bool = False) -> dict:
    response = get(url, timeout=5, allow_redirects=False, headers={"Cache-Control": "no-cache"})
    sources.append(dict(at_ms=clock(), url=url, status=response.status_code,
                        cf=response.headers.get("CF-Cache-Status"), age=response.headers.get("Age"),
                        sha256=hashlib.sha256(response.content).hexdigest()))
    if response.status_code != 200:
        if book and response.status_code in (400, 404, 410):
            return {}
        raise ValueError(f"Public HTTP status {response.status_code}")
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("Invalid response")
    return data


def outcomes(m: dict, lm: dict, pm: dict) -> tuple[str, str] | None:
    validate_market(m)
    meta = lm["metadata"]
    stream = meta["chainlinkDataStream"]
    if (lm["slug"] != m["slug"] or pm["slug"] != meta["externalSlug"] or pm["slug"] != m["external_slug"]
            or (lm["tokens"]["yes"], lm["tokens"]["no"]) != (m["up"], m["down"])
            or lm["expirationTimestamp"] != m["end"] * 1000 or ms(pm["endDate"]) != m["end"] * 1000
            or ms(pm["eventStartTime"]) != m["start"] * 1000
            or stream["streamUrl"] != SOURCE or pm["resolutionSource"] != SOURCE
            or stream.get("streamType", "twap") != "twap" or stream.get("twapWindowSeconds", 60) != 60):
        raise ValueError("Settlement contract mismatch")
    if lm["status"] != "RESOLVED" or pm["closed"] is not True:
        return None
    prices = pm["events"][0].get("eventMetadata") or {}
    pm_win = resolution(dict(pm, finalPrice=prices.get("finalPrice"),
                             priceToBeat=prices.get("priceToBeat")), m["external_slug"])
    if not pm_win:
        return None
    # A resolved winner can have null numerators. A split has no binary winner.
    payout = lm.get("payoutNumerators")
    index = lm["winningOutcomeIndex"]
    if (type(index) is not int or index not in (0, 1)
            or payout is not None and tuple(map(str, payout)) != (("1", "0"), ("0", "1"))[index]):
        raise ValueError("Inconsistent Limitless outcome")
    return ("Up", "Down")[index], pm_win.title()


def activity(m: dict, get: Callable, sources: list, clock: Callable) -> list:
    """Account for every page. Retain simultaneous distinct fills, never IDs."""
    validate_market(m)
    trades, seen, prior = [], set(), set()
    for page in range(1, MAX_PAGES + 1):
        # /events accepts only page and limit. An empty first page omits totalRows.
        url = f"{LIMITLESS}{m['slug']}/events?page={page}&limit={PAGE_SIZE}"
        data = fetch(url, get, sources, clock)
        age = int(sources[-1]["age"] or 0)
        if age < 0 or sources[-1]["at_ms"] - age * 1000 < m["end"] * 1000:
            raise ValueError("Cached page predates expiry")
        rows, pages = data["events"], data["totalPages"]
        total = data.get("totalRows", 0 if rows == [] and pages == 0 else None)
        if (data.get("page", page) != page or data.get("limit", PAGE_SIZE) != PAGE_SIZE
                or not isinstance(rows, list) or len(rows) > PAGE_SIZE
                or type(total) is not int or not 0 <= total <= MAX_PAGES * PAGE_SIZE
                or type(pages) is not int or not 0 <= pages <= MAX_PAGES
                or (total == 0 and pages not in (0, 1)) or (total and (not rows or not pages))):
            raise ValueError("Invalid event page")
        if page == 1:
            expected = (total, pages)
        elif expected != (total, pages):
            raise ValueError("Event totals changed across pages")
        shapes = set()
        for event in rows:
            row = trade(event, m)
            identifier = event.get("eventId", event.get("id", event.get("tradeId")))
            if identifier is not None:
                if str(identifier) in seen:
                    raise ValueError("Duplicate public event")
                seen.add(str(identifier))
            else:
                # One transaction may contain several fills. Reject ambiguous
                # page overlap without collapsing distinct fills on a page.
                shape = (event.get("txHash"), *row)
                if shape in prior:
                    raise ValueError("Ambiguous anonymous page overlap")
                shapes.add(shape)
            trades.append(row)
        prior.update(shapes)
        if page >= pages:
            break
    if len(trades) != total:
        raise ValueError("Incomplete event history")
    return sorted(trades)


def inspect(m: dict, windows: list, get: Callable, clock: Callable) -> dict | None:
    validate_market(m)
    sources = []
    url = LIMITLESS + m["slug"]
    lm = fetch(f"{url}?_={clock()}", get, sources, clock)
    pm = fetch(f"{GAMMA}{m['external_slug']}?_={clock()}", get, sources, clock)
    result = outcomes(m, lm, pm)
    if result is None:
        return None
    prices = pm["events"][0]["eventMetadata"]
    book = fetch(f"{url}/orderbook?_={clock()}", get, sources, clock, book=True)
    fields = sorted(book.keys() & {"tokenId", "marketSlug", "timestamp", "bids", "asks", "lastTradePrice"})
    post = dict(status=sources[-1]["status"], fields=fields,
                sizes=[len(book.get(k, [])) for k in ("bids", "asks")])
    trades = activity(m, get, sources, clock)
    return dict(slug=m["slug"], market_status=lm["status"], pm_closed=pm["closed"],
                pm_final=prices["finalPrice"], pm_strike=prices["priceToBeat"], lm_strike=m["strike_text"],
                pm=result[1], lm=result[0], exact_tokens_and_source=True, book_at_check=post,
                total=len(trades), trades=trades, sources=sources,
                snapshots=sum(n for _, _, n in windows),
                trades_during_capture=sum(any(a <= t[0] <= b for a, b, _ in windows) for t in trades))


def run(root: Path, get: Callable | None, clock: Callable, wait_seconds: int = 60,
        max_markets: int = 50) -> Counter:
    markets, windows = captures(root)
    counts = Counter()
    for slug, m in sorted(markets.items(), key=lambda pair: pair[1]["end"]):
        target = root / f"{slug}.audit.json"
        if target.exists():
            old = json.loads(target.read_bytes())
            if (old.get("slug") != slug or not old.get("exact_tokens_and_source")
                    or old.get("market_status") != "RESOLVED" or old.get("pm_closed") is not True
                    or old.get("pm") not in ("Up", "Down") or old.get("lm") not in ("Up", "Down")
                    or old.get("snapshots") != sum(n for _, _, n in windows[slug])
                    or not isinstance(old.get("trades"), list) or len(old["trades"]) != old.get("total")):
                counts["incomplete_existing"] += 1
            else:
                counts["existing"] += 1
            continue
        if clock() < (m["end"] + wait_seconds) * 1000:
            counts["waiting"] += 1
            continue
        if get is None or counts["requested"] >= max_markets:
            counts["ready"] += 1
            continue
        counts["requested"] += 1
        try:
            data = inspect(m, windows[slug], get, clock)
        except (requests.RequestException, KeyError, TypeError, IndexError, ValueError) as exc:
            counts["failed"] += 1
            print(slug, type(exc).__name__, flush=True)
            continue
        if data is None:
            counts["pending"] += 1
            continue
        # Publish only complete files. A parallel collector cannot clobber a prior audit.
        with tempfile.TemporaryDirectory(dir=root) as folder:
            staged = Path(folder) / "complete"
            staged.write_text(json.dumps(data, allow_nan=False, indent=2), encoding="utf-8")
            target.hardlink_to(staged)
        counts["written"] += 1
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--wait-seconds", type=int, default=60)
    parser.add_argument("--max-markets", type=int, default=50)
    args = parser.parse_args()
    if args.wait_seconds <= 0 or not 1 <= args.max_markets <= 50:
        parser.error("Require positive wait and 1 to 50 markets")
    ref = Anchor(time.monotonic_ns(), time.time_ns() / 1e6)
    with requests.Session() as session:
        session.trust_env = False
        counts = run(ROOT, session.get if args.fetch else None, ref.ms, args.wait_seconds, args.max_markets)
    print(json.dumps(counts, sort_keys=True))
    if counts["failed"] or counts["incomplete_existing"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
