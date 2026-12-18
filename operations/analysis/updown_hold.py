"""Historical control for first observed simulated BTC fills in SHA-pinned blocks."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import re

import requests

from operations.analysis import updown_archive as original

HERE = original.ROOT / "data/live/updown_20261218/holdcheck"


def get_market(mid: str, get=requests.get) -> dict:
    if not re.fullmatch(r"[0-9]{1,16}", mid):
        raise ValueError("Invalid market id")
    r = get("https://gamma-api.polymarket.com/markets/" + mid, timeout=5, allow_redirects=False)
    r.raise_for_status()
    m = r.json()
    metadata = (m.get("events") or [{}])[0].get("eventMetadata") or {}
    fields = ("id", "slug", "version", "outcomes", "outcomePrices", "clobTokenIds", "positionIds",
              "eventStartTime", "endDate", "closedTime", "closed", "acceptingOrders", "disputed",
              "resolutionStatus", "umaResolutionStatus", "resolutionMechanism", "resolutionSource")
    return {**{k: m[k] for k in fields if k in m}, "priceToBeat": metadata.get("priceToBeat"),
            "finalPrice": metadata.get("finalPrice"), "observed": datetime.now(timezone.utc).isoformat()}


def label(t: dict, m: dict) -> str | None:
    def items(key: str) -> list:
        v = m[key]
        return json.loads(v) if isinstance(v, str) else v

    if (not m or m["id"] != t["market_id"] or m["slug"] != t["slug"]
            or m.get("resolutionSource") != "https://data.chain.link/streams/btc-usd-twap-60s-streams"):
        return None
    status = [m[k] for k in ("resolutionStatus", "umaResolutionStatus") if m.get(k)]
    if (not status or set(status) != {"resolved"} or m.get("closed") is not True
            or m.get("acceptingOrders") is not False or m.get("disputed")):
        return None
    for field, key in (("eventStartTime", "start"), ("endDate", "end")):
        stamp = datetime.fromisoformat(m[field])
        if stamp.tzinfo is None or stamp.timestamp() != t[key]:
            return None
    names, prices = items("outcomes"), items("outcomePrices")
    tokens = items("positionIds" if m.get("version") == "v2" else "clobTokenIds")
    if (sorted(names) != ["Down", "Up"] or sorted(prices) != ["0", "1"]
            or len(tokens) != 2 or len(set(tokens)) != 2
            or tokens[names.index(t["outcome"])] != t["token"]):
        return None
    result = names[prices.index("1")]
    final, strike = m["finalPrice"], m["priceToBeat"]
    if final is not None and strike is not None:
        if not all(type(n) in (int, float) and 0 < n < 1e8 for n in (final, strike)):
            return None
        if result != ("Up" if final >= strike else "Down"):
            return None
    return result


def select_first(fills: list[dict], minimum: float = 0) -> list[dict]:
    first = {}
    for trade in sorted(fills, key=lambda t: t["entry_ns"]):
        if trade["entry_gross"] >= minimum - 1e-9:
            first.setdefault(trade["market_id"], trade)
    if len({t["slug"] for t in first.values()}) != len(first):
        raise ValueError("Slug repeated across IDs")
    return list(first.values())


def frozen(stamp: str) -> tuple[list[dict], dict]:
    dirname = original.ARCHIVE / f"analysis_{stamp}"
    name, digest = original.INDEX[stamp]
    index = original.checked_json(dirname / name, digest)
    reports = [original.checked_json(dirname / key / "report.json", h)
               for key, h in sorted(index["report_sha256"].items())]
    reports = [r for r in reports if r["metadata"]["manifest"]["status"] == "complete"]
    intervals = original.intervals(reports)
    fills = []
    for report in reports:
        manifest = report["metadata"]["manifest"]
        arm = report["arms"]["baseline"]
        lookup = {s["signal_id"]: s for s in arm["signals"]}
        for t in arm["trades"]:
            s = lookup[t["signal_id"]]
            original.validate_trade(s, t, 500)
            duration = intervals[t["market_id"]]
            end = s["wall_ns"] / 1e9 + s["features"]["seconds_to_close"]
            start = int(end) - {"5m": 300, "15m": 900}[duration]
            slug = f"btc-updown-{duration}-{start}"
            entry_ns = s["wall_ns"] + 500_000_000
            move = s["features"]["cex_return_bps"]
            if (manifest["data_loss"] or manifest["capture_duration_s"] < 899
                    or arm["config"]["signal_source"] != "binance" or arm["latency_ms"] != 500
                    or not start <= s["wall_ns"] / 1e9 < entry_ns / 1e9 < end or end != int(end)
                    or slug not in manifest["markets"] or t["token"] != s["token"]
                    or t["outcome"] != s["outcome"] or abs(move) < 2 - 1e-8
                    or t["outcome"] != ("Up" if move > 0 else "Down")):
                raise ValueError("Unexpected archive input")
            fills.append(dict(t, slug=slug, start=start, end=int(end), interval=duration,
                              entry_ns=entry_ns, block_start=datetime.fromisoformat(manifest["started_utc"]).timestamp()))
    reference = original.analyze(stamp)
    if len(fills) != reference["all"]["closed"] + reference["all"]["open"]:
        raise ValueError("Missing archived fills")
    info = {k: reference[k] for k in ("start_utc", "end_utc", "complete_blocks", "index_sha256")}
    return fills, dict(info, archived_fills=len(fills))


def stats(trades: list[dict]) -> dict:
    buckets = defaultdict(float)
    wins = unknown = 0
    cost = fees = 0.0
    for t in trades:
        win = t["outcome"] == t["winner"]
        wins += win
        unknown += t["winner"] is None
        cost += t["entry_gross"]
        fees += t["entry_fee"]
        buckets[t["end"]] += t["shares"] * win - t["entry_gross"] - t["entry_fee"] * original.SCALE
    lower = sum(buckets.values())
    historical = lower - fees * (1 - original.SCALE)
    ranked = sorted(buckets.values(), reverse=True)
    return dict(entries=len(trades), wins=wins, unknown=unknown, expiries=len(ranked),
                positive_expiries=sum(v > 0 for v in ranked), gross_entry_usd=round(cost, 6),
                fees_7pct=round(fees, 6), fees_5pct=round(fees * original.SCALE, 6),
                fee_5pct_rounding_bound_usd=round(0.000009 * len(trades), 6),
                floor_5pct=round(lower, 6), floor_7pct=round(historical, 6),
                net_5pct=None if unknown else round(lower, 6),
                net_7pct=None if unknown else round(historical, 6),
                without_best_expiry_5pct=round(sum(ranked[1:]), 6),
                without_top_three_expiries_5pct=round(sum(ranked[3:]), 6))


def controls(trades: list[dict]) -> dict:
    sufficient = [t for t in trades if t["entry_gross"] >= 1 - 1e-9]
    return {"all": stats(trades),
            "5m": stats([t for t in trades if t["interval"] == "5m"]),
            "15m": stats([t for t in trades if t["interval"] == "15m"]),
            "minimum_1usd": stats(sufficient),
            "same_block_from_start": stats([t for t in trades if t["block_start"] <= t["start"]]),
            "same_block_minimum_1usd": stats([t for t in sufficient if t["block_start"] <= t["start"]])}


def snapshot(t: dict, refresh: bool) -> dict:
    path = HERE / "gamma" / (t["market_id"] + ".json")
    market = json.loads(path.read_bytes()) if path.exists() else {}
    if refresh and label(t, market) is None:
        try:
            market = get_market(t["market_id"])
            if market["id"] != t["market_id"] or market["slug"] != t["slug"]:
                raise ValueError("Wrong response")
            label(t, market)
            path.write_text(json.dumps(market, indent=2, allow_nan=False), encoding="utf-8")
        except (requests.RequestException, TypeError, ValueError, KeyError, IndexError) as exc:
            print("Unverified outcome", type(exc).__name__)
            market = {}
    return dict(t, winner=label(t, market))


def main(refresh: bool) -> None:
    study = {stamp: frozen(stamp) for stamp in original.INDEX}
    output = {"scope": {
        "selection": "First observed frozen BTC paper fill per market ID. 500 ms assumed entry delay. 10 shares.",
        "historical": "r=0.07 level fees. No exit fee for redemption. USD per reset block summed.",
        "counterfactual": "r=0.05 via archived entry fee times 5/7. Fills fixed.",
        "controls": "Minimum and same_block subsets exclude first fills without replacement. Same block means capture started by market open, not proof of continuous coverage.",
        "first_eligible": "Separately select earliest archived fill with gross >= USD 1. Original skips and cooldowns stay fixed.",
        "gamma": "One public GET per market ID. BTC 60s Chainlink TWAP, resolved and closed, exact 1/0, matching slug, side token, start and expiry.",
        "unknown": "Unknown pays zero only in floors. Remove best entire expiry from floors for concentration checks.",
        "limits": "Retrospective archive. No fresh depth replay, no guarantee of market fill or first possible entry.",
    }}
    pooled, eligible = [], []
    if refresh:
        (HERE / "gamma").mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for key, (fills, info) in study.items():
            settled = list(pool.map(lambda t: snapshot(t, refresh), select_first(fills)))
            first_eligible = [snapshot(t, False) for t in select_first(fills, minimum=1)]
            pooled.extend(settled)
            eligible.extend(first_eligible)
            output[key] = {"input": info, **controls(settled), "first_eligible": stats(first_eligible)}
            print(key, output[key]["all"], flush=True)
    if len(select_first(pooled)) != len(pooled):
        raise ValueError("Market overlap across samples")
    output["pooled"] = {**controls(pooled), "first_eligible": stats(eligible)}
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((HERE / "gamma").glob("*.json"))}
    manifest = json.dumps(hashes, indent=2).encode()
    if refresh:
        (HERE / "gamma_sha256.json").write_bytes(manifest)
    elif (HERE / "gamma_sha256.json").read_bytes() != manifest:
        raise ValueError("Local Gamma archive modified")
    output["gamma_manifest_sha256"] = hashlib.sha256(manifest).hexdigest()
    target = original.ROOT / "data/results/updown_hold_20261218.json"
    target.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    main(parser.parse_args().fetch)
