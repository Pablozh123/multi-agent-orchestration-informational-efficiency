"""Score frozen paper entries against final public Gamma outcomes only.

Use --fetch to refresh unresolved slugs. The default replay is offline.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import isclose
from pathlib import Path
import re

import requests

STORE = Path("data/live/updown_settlement")
SLUG = re.compile(r"[a-z0-9]{2,12}-updown-(5m|15m)-[0-9]{10}")


def fetch(slug: str, get=requests.get) -> dict:
    if not SLUG.fullmatch(slug):
        raise ValueError("Invalid market slug")
    response = get("https://gamma-api.polymarket.com/markets/slug/" + slug,
                   timeout=5, allow_redirects=False)
    response.raise_for_status()
    market = response.json()
    fields = ("slug", "closed", "acceptingOrders", "outcomes", "outcomePrices", "endDate",
              "closedTime", "resolutionStatus", "resolutionMechanism", "disputed", "id", "version")
    metadata = market["events"][0].get("eventMetadata") or {}
    return {**{key: market[key] for key in fields if key in market},
            "finalPrice": metadata.get("finalPrice"), "priceToBeat": metadata.get("priceToBeat")}


def resolution(market: dict, slug: str) -> str | None:
    if market["slug"] != slug:
        raise ValueError("Market slug mismatch")
    outcomes = market["outcomes"]
    outcomes = json.loads(outcomes) if isinstance(outcomes, str) else outcomes
    if sorted(outcomes) != ["Down", "Up"]:
        raise ValueError("Unexpected outcomes")
    if (market.get("closed") is not True or market.get("acceptingOrders") is not False
            or market.get("disputed") or market.get("resolutionStatus") != "resolved"
            or market.get("version") != "v2" or market.get("resolutionMechanism") != "oracle"):
        return None
    final, strike = market["finalPrice"], market["priceToBeat"]
    if not all(type(n) in (int, float) and 0 < n < 1e8 for n in (final, strike)):
        return None
    prices = market["outcomePrices"]
    prices = json.loads(prices) if isinstance(prices, str) else prices
    label = "Up" if final >= strike else "Down"
    return label.lower() if prices == ["1" if side == label else "0" for side in outcomes] else None


def snapshot(slug: str, refresh: bool) -> dict:
    if not SLUG.fullmatch(slug):
        raise ValueError("Invalid slug")
    path = STORE / f"{slug}.json"
    saved = path.read_bytes() if path.exists() else None
    label = resolution(json.loads(saved), slug) if saved else None
    if refresh and not label:
        try:
            market = fetch(slug)
            label = resolution(market, slug)
            market["observed_utc"] = datetime.now(timezone.utc).isoformat()
            saved = json.dumps(market, allow_nan=False, indent=2).encode()
            path.write_bytes(saved)
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
            print(slug, type(exc).__name__)
    return {"winner": label, "sha256": sha256(saved).hexdigest() if saved else None}


def score(trades: list[dict], outcomes: dict, shares: int, prior: set[str] | None = None) -> dict:
    first = {}
    for t in sorted(trades, key=lambda trade: trade["entry_ms"]):
        if not prior or t["slug"] not in prior:
            first.setdefault(t["slug"], t)
    result = {}
    for name, entries in (("baseline", trades), ("first_baseline", first.values()),
                          ("first_hold", first.values())):
        total = costs = 0.0
        known = wins = unknown = 0
        for t in entries:
            if name != "first_hold" and t["net_usd"] is not None:
                total += t["net_usd"]
                continue
            cost = t["gross"] + t["buy_fee"]
            total -= cost
            label = outcomes[t["slug"]]
            if label is None:
                unknown += 1
                costs += cost
            else:
                known += 1
                if label == t["side"]:
                    wins += 1
                    total += shares
        result[name] = dict(entries=len(entries), known_payouts=known, wins=wins,
                            unknown=unknown, unknown_cost=round(costs, 8),
                            floor_usd=round(total, 8), net_usd=None if unknown else round(total, 8))
    return result


def reconcile(scores: dict, ledger: dict, shares: int) -> None:
    base = scores["baseline"]
    if (base["entries"] != ledger["closed"] + ledger["open"]
            or base["known_payouts"] + base["unknown"] != ledger["open"]
            or not isclose(base["floor_usd"], ledger["lower_usd"] + shares * base["wins"], abs_tol=1e-6)):
        raise ValueError("Baseline reconciliation failed")


def analyze(refresh: bool) -> dict:
    raw = Path("data/results/updown_impulse.json").read_bytes()
    source = json.loads(raw)
    shares = source["rules"]["shares"]
    arms = dict(base=source["trades"], fade=source.get("fade_trades", []),
                earlier=source.get("earlier_trades", []))
    slugs = sorted({t["slug"] for arm in arms.values() for t in arm})
    if refresh:
        STORE.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        snapshots = dict(zip(slugs, pool.map(lambda slug: snapshot(slug, refresh), slugs), strict=True))
    outcomes = {slug: m["winner"] for slug, m in snapshots.items()}
    by_delay = {}
    for delay, baseline in source["total"].items():
        trades = [t for t in source["trades"] if t["delay_ms"] == int(delay)]
        combined = score(trades, outcomes, shares)
        reconcile(combined, baseline, shares)
        by_delay[delay] = {"combined": combined}
        for interval in ("5m", "15m"):
            subset = [t for t in trades if t["slug"].split("-")[2] == interval]
            by_delay[delay][interval] = score(subset, outcomes, shares)
    split = {}
    if "split" in source:
        cut = source["rules"]["forward_from_signal_ms"]
        for window, strategies in source["split"].items():
            split[window] = {}
            for name, ledger in strategies.items():
                split[window][name] = {}
                for delay, baseline in ledger.items():
                    full = [t for t in arms[name] if t["delay_ms"] == int(delay)]
                    forward = window == "forward"
                    subset = [t for t in full if (t["signal_ms"] >= cut) == forward]
                    prior = {t["slug"] for t in full if t["signal_ms"] < cut} if forward else None
                    result = score(subset, outcomes, shares, prior)
                    reconcile(result, baseline, shares)
                    split[window][name][delay] = result
    return dict(source_sha256=sha256(raw).hexdigest(), shares=shares,
                markets=len(slugs), resolved=sum(v is not None for v in outcomes.values()),
                snapshots=snapshots, by_delay_ms=by_delay, split=split)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    report = analyze(parser.parse_args().fetch)
    Path("data/results/updown_settlement.json").write_text(
        json.dumps(report, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    print(report["resolved"], "of", report["markets"], "markets resolved")
