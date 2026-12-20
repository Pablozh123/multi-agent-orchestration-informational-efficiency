"""Fixed August BTC five-minute universe. Read-only historical Gamma metadata."""

from collections import Counter
from collections.abc import Callable
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time

import requests

from operations.collectors.updown_audit import GAMMA, SOURCE, fetch

ROOT = Path("data/live/btc500_history/contracts")
BEGIN = int(datetime(2026, 8, 18, tzinfo=timezone.utc).timestamp())
STARTS = tuple(t for t in range(BEGIN, BEGIN + 4 * 86400, 300) if t % 900)


def request(start: int, get: Callable) -> tuple[dict, dict]:
    if type(start) is not int or start not in STARTS:
        raise ValueError("Outside August sample")
    sources = []
    slug = f"btc-updown-5m-{start}"
    pm = fetch(GAMMA + slug, get, sources, lambda: time.time_ns() // 1_000_000)
    return pm, sources[0]


def contract(start: int, m: dict) -> dict:
    """Gamma v1 uses clobTokenIds, not the positionIds of the newer live feed."""
    slug = f"btc-updown-5m-{start}"
    if (
        start not in STARTS
        or m["slug"] != slug
        or m["version"] != "v1"
        or not re.fullmatch("0x[0-9a-fA-F]{64}", m["conditionId"])
        or datetime.fromisoformat(m["eventStartTime"]).timestamp() != start
        or datetime.fromisoformat(m["endDate"]).timestamp() != start + 300
        or m["resolutionSource"] != SOURCE
        or m["resolutionMechanism"] != "oracle"
        or m["umaResolutionStatus"] != "resolved"
        or m.get("disputed")
        or m["closed"] is not True
        or m["acceptingOrders"] is not False
        or len(m["events"]) != 1
        or m["events"][0].get("slug", slug) != slug
    ):
        raise ValueError("Invalid contract or resolution")
    rules = m["description"]
    if (
        'resolve to "Up" if the time-weighted average price (TWAP) of Bitcoin'
        not in rules
        or "greater than or equal to" not in rules
        or 'resolve to "Down"' not in rules
    ):
        raise ValueError("Unexpected payout rules")
    schedule = m["feeSchedule"]
    if (
        m["feesEnabled"] is not True
        or schedule["exponent"] != 1
        or schedule["takerOnly"] is not True
        or not 0 < schedule["rate"] < 1
        or not 0 < m["orderMinSize"] <= 100
    ):
        raise ValueError("Invalid fees or minimum")
    outcomes = json.loads(m["outcomes"])
    tokens = dict(zip(outcomes, json.loads(m["clobTokenIds"]), strict=True))
    prices = dict(zip(outcomes, json.loads(m["outcomePrices"]), strict=True))
    if (
        sorted(outcomes) != ["Down", "Up"]
        or sorted(prices.values()) != ["0", "1"]
        or len(set(tokens.values())) != 2
        or not all(re.fullmatch("[0-9]{1,78}", v) for v in tokens.values())
    ):
        raise ValueError("Invalid tokens or split payout")
    winner = "Up" if prices["Up"] == "1" else "Down"
    metadata = m["events"][0].get("eventMetadata") or {}
    strike, final = metadata.get("priceToBeat"), metadata.get("finalPrice")
    for x in (strike, final):
        if x is not None and (type(x) not in (int, float) or not 0 < x < 1e8):
            raise ValueError("Invalid reference price")
    both = strike is not None and final is not None
    if both and (winner == "Up") != (final >= strike):
        raise ValueError("Outcome and oracle prices disagree")
    return dict(
        slug=slug,
        start=start,
        end=start + 300,
        up=tokens["Up"],
        down=tokens["Down"],
        minimum=m["orderMinSize"],
        rate=schedule["rate"],
        source=SOURCE,
        winner=winner,
        condition_id=m["conditionId"],
        market_id=m["id"],
        strike=strike,
        final=final,
        check="payout_and_prices" if both else "payout_only",
        rules=rules,
        payout=prices,
        version=m["version"],
        resolution=m["umaResolutionStatus"],
        mechanism=m["resolutionMechanism"],
        fees_enabled=True,
        fee_schedule=schedule,
        taker_base_fee=m.get("takerBaseFee"),
    )


def save(start: int, folder: Path, get: Callable) -> str:
    path = folder / f"{start}.json"
    if path.exists():
        saved = json.loads(path.read_bytes())
        if (
            saved["start"] != start
            or saved["slug"] != f"btc-updown-5m-{start}"
            or not re.fullmatch("[0-9a-f]{64}", saved["sha256"])
        ):
            raise ValueError("Inconsistent local evidence")
        return "present"
    market, proof = request(start, get)
    data = contract(start, market)
    data.update(
        sha256=proof["sha256"], origin=proof["url"], retrieved_ms=proof["at_ms"]
    )
    text = json.dumps(data, allow_nan=False, indent=2) + "\n"
    with path.open("x", encoding="utf-8") as out:
        out.write(text)
    return "saved"


def main() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    stats = Counter()
    with requests.Session() as session:
        session.trust_env = False
        failures = 0
        for i, t in enumerate(STARTS, 1):
            began = time.monotonic()
            try:
                status = save(t, ROOT, session.get)
            except (requests.RequestException, ValueError, KeyError, TypeError) as err:
                reason = (
                    str(err)[:72] if isinstance(err, ValueError) else type(err).__name__
                )
                stats[reason] += 1
                failures += 1
                if stats[reason] == 1:
                    print(t, reason, flush=True)
                if failures >= 5 or "403" in reason or "429" in reason:
                    break
            else:
                failures = 0
                stats[status] += 1
                if status == "present":
                    continue
            if i % 96 == 0:
                print(i, dict(stats), flush=True)
            time.sleep(max(0, 0.2 - (time.monotonic() - began)))
    print(dict(stats))
    if stats["saved"] + stats["present"] != len(STARTS):
        raise SystemExit("Incomplete historical coverage")


if __name__ == "__main__":
    main()
