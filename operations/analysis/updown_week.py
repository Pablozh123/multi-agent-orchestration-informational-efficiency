"""Separate BTC 15m and 5m holdouts before the discovery interval. Offline by default."""
from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable
import hashlib
import inspect
import json
from math import isclose
from pathlib import Path
import re
import time

import requests

from operations.analysis import updown_history as hist
from operations.analysis import updown_trade_pairs as pairs

END = hist.START
START = END - 7*86400
ROOT = Path("data/live/btc_week")
FREEZE = ROOT / "rule.json"
ERRORS = (requests.RequestException, ValueError, TypeError, KeyError, IndexError)


def schedule(minutes: int = 15) -> list[int]:
    if minutes not in (5, 15):
        raise ValueError("unsupported interval")
    return list(range(START, END, minutes*60))


def anchors(row: dict) -> tuple[list, int]:
    kept, overlaps = [], 0
    start = row["start"]*1000
    for t, side, action, price, q in sorted(row["trades"]):
        if action != "Buy" or q < 10 or not start <= t < start+900000:
            continue
        if kept and t-kept[-1][0] <= 10000:
            overlaps += 1
            continue
        kept.append((t, side, price, q))
    return kept, overlaps


def in_round(row: dict) -> list:
    """Clip 5m observations before applying the unchanged frozen 15m anchor function."""
    start = row["start"] * 1000
    return [z for z in row["trades"] if start <= z[0] < start+row["minutes"]*60000]


def freeze(root: Path = ROOT, minutes: int = 15) -> None:
    path = root / "rule.json"
    funcs = (anchors, pairs.prior_signal, pairs.hedge, pairs.first_full, pairs.totals)
    if minutes == 5:
        funcs += (in_round,)
    rules = dict(start=START, end=END, asset="BTC", minutes=minutes,
                 selection="LM taker BUY >=10 inside round, earliest wins overlapping +/-5s. "
                           "Last opposite PM second -5..-1s has full size and floor >0. "
                           "First full opposite PM second +1..+5s or LM alone at resolution. "
                           "No transfers across seconds. Count missing data separately.",
                 sha256={f.__name__: hashlib.sha256(inspect.getsource(f).encode()).hexdigest()
                         for f in funcs})
    if not path.exists():
        root.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as out:
            json.dump(dict(at_ms=time.time_ns()//10**6, rules=rules), out, indent=2)
    if json.loads(path.read_bytes())["rules"] != rules:
        raise ValueError("Frozen selection or settlement code changed")


def get_client(session: requests.Session, sources: list) -> Callable:
    next_lm = next_pm = 0.

    def get(url: str, params: dict | None = None) -> dict:
        nonlocal next_lm, next_pm
        lm = url.startswith(hist.LM)
        for attempt in range(3):
            time.sleep(max(0., (next_lm if lm else next_pm) - time.monotonic()))
            if lm:
                next_lm = time.monotonic() + .51
            else:
                next_pm = time.monotonic() + .3
            now = time.time_ns()//10**6
            try:
                r = session.get(url, params=params, timeout=(3, 8), allow_redirects=False)
            except requests.RequestException:
                if attempt == 2:
                    raise
                time.sleep(1+attempt)
                continue
            sources.append([now, url, r.status_code, hashlib.sha256(r.content).hexdigest()])
            if r.status_code == 200:
                return json.loads(r.content)
            if r.status_code not in (429, 500, 502, 503, 504):
                break
            time.sleep(max(2**attempt, int(r.headers.get("Retry-After", "0"))))
        raise requests.HTTPError("public GET failed")
    return get


def fetch_market(t: int, get: Callable, minutes: int = 15) -> dict:
    if t not in schedule(minutes):
        raise ValueError("outside holdout")
    slug, partner = f"btc-up-or-down-{minutes}-min-{t}", f"btc-updown-{minutes}m-{t}"
    end = (t+minutes*60)*1000
    lm, pm = get(hist.LM+slug), get(hist.PM+partner)
    meta = lm["metadata"]
    if (lm["slug"] != slug or meta["externalSlug"] != partner or lm["tradeType"] != "clob"
            or lm["expirationTimestamp"] != end or hist.ms(pm["endDate"]) != end
            or meta["chainlinkDataStream"]["streamUrl"] != hist.SOURCE or meta["fee"] is not True
            or lm["settings"].get("creatorFeePct", 0) != 0 or lm["venue"].get("feeModuleType") != "COLLATERAL"):
        raise ValueError("contract")
    match = re.search(r"was \$([0-9]+\.[0-9]+)", lm["description"])
    strike = (pm["events"][0].get("eventMetadata") or {}).get("priceToBeat")
    lm_win = hist.winner(lm["payoutNumerators"]) if lm["status"] == "RESOLVED" else None
    if lm_win and lm["winningOutcomeIndex"] != ("Up", "Down").index(lm_win):
        raise ValueError("LM payout")
    return dict(start=t, slug=slug, partner=partner, minutes=minutes, lm_rate=.05,
                lm_strike=match[1] if match else None, pm_strike=strike,
                lm=lm_win, pm=hist.winner(json.loads(pm["outcomePrices"])) if pm["closed"] else None,
                condition=pm["conditionId"], tokens=pm["positionIds"], **pairs.terms(partner, pm),
                trades=hist.events(hist.LM+slug, lm, get))


def fetch_pm(row: dict, get: Callable) -> dict | None:
    buys, _ = anchors(dict(row, trades=in_round(row)))
    if not buys:
        return None
    if not re.fullmatch("0x[0-9a-fA-F]{64}", row["condition"]):
        raise ValueError("condition")
    return dict(partner=row["partner"], anchors=[b[0] for b in buys],
                **pairs.prints(row["partner"], row["condition"], row["tokens"], buys, get))


def capture(mode: str, root: Path, minutes: int, follow_seconds: int = 0) -> None:
    folder = root / mode
    folder.mkdir(exist_ok=True)
    sources = []
    deadline = time.monotonic() + follow_seconds
    with requests.Session() as client:
        client.trust_env = False
        get = get_client(client, sources)
        for i, t in enumerate(schedule(minutes), 1):
            path = folder / f"{t}.json"
            if path.is_file() and json.loads(path.read_bytes()).get("complete"):
                continue
            sources.clear()
            try:
                if mode == "markets":
                    item = dict(complete=True, **fetch_market(t, get, minutes))
                else:
                    market = root / "markets" / path.name
                    while not market.exists() and time.monotonic() < deadline:
                        time.sleep(.5)
                    if not market.exists():
                        continue
                    row = json.loads(market.read_bytes())
                    if not row["complete"]:
                        continue
                    item = fetch_pm(row, get)
                    if item is None:
                        continue
            except ERRORS as exc:
                item = dict(complete=False, error=type(exc).__name__)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(dict(item, sources=sources), allow_nan=False)+"\n", encoding="utf-8")
            tmp.replace(path)
            if i <= 3 or i%48 == 0 or not item["complete"]:
                print(mode, i, t, item.get("error"), len(sources), flush=True)


def report(root: Path, minutes: int = 15) -> dict:
    """Apply the frozen screen first. Settlement is not an input to selection."""
    counts = Counter()
    digest = hashlib.sha256()
    details, scored, markets = [], [], []
    periods = schedule(minutes)

    def read(kind: str, t: int) -> dict | None:
        path = root / kind / f"{t}.json"
        if not path.is_file():
            return None
        raw = path.read_bytes()
        digest.update(raw)
        record = json.loads(raw)
        counts["http_responses"] += len(record["sources"])
        if not record["complete"]:
            counts[f"failed_{kind}"] += 1
            return None
        return record

    for t in periods:
        m = read("markets", t)
        if m is None:
            continue
        if m["start"] != t or m["minutes"] != minutes or m["partner"] != f"btc-updown-{minutes}m-{t}":
            raise ValueError("mismatched contract")
        counts["markets"] += 1
        counts["lm_prints"] += len(m["trades"])
        settled = m["lm"] in ("Up", "Down") and m["lm"] == m["pm"]
        counts["same_outcome"] += settled
        comparable = (m["lm_strike"] is not None and m["pm_strike"] is not None
                      and isclose(float(m["lm_strike"]), m["pm_strike"], rel_tol=1e-12))
        counts["same_strike"] += comparable
        trades = in_round(m)
        markets.append(m)
        buys, duplicates = anchors(dict(m, trades=trades))
        counts["overlaps"] += duplicates
        counts["eligible"] += len(buys)
        if not buys:
            continue
        counts["markets_with_buys"] += 1
        pm = read("prints", t)
        if pm is None:
            counts["missing_pm"] += len(buys)
            continue
        if pm["partner"] != m["partner"] or pm["anchors"] != [b[0] for b in buys]:
            raise ValueError("mismatched tape")
        counts["tapes"] += 1
        counts["pages"] += pm["pages"]
        counts["scanned"] += pm["scanned"]
        if not comparable:
            counts["strike_unavailable"] += len(buys)
            continue
        market = {**m, "rows": pm["rows"]}
        for buy in buys:
            prior = pairs.prior_signal(buy, market, t)
            selected = prior["floor"] is not None and prior["floor"] > 0
            counts["covered"] += prior["floor"] is not None
            counts["missing_prior"] += prior["floor"] is None
            counts["selected"] += selected
            case = dict(slug=m["partner"], lm_ms=buy[0], side=buy[1], price=buy[2],
                        quantity=buy[3], prior=prior, selected=selected)
            if selected and settled:
                outcome = pairs.first_full(buy, market, m["lm"], t+minutes*60)
                scored.append(outcome)
                case.update(later=outcome, winner=m["lm"])
            elif selected:
                counts["unscored"] += 1
            details.append(case)
    complete = (counts["markets"] == len(periods) and counts["missing_pm"] == 0
                and counts["unscored"] == 0 and counts["strike_unavailable"] == 0)
    stats = hist.summarize(markets)
    bins = {str(t): stats["by_remaining_s"][str(t)] for t in hist.BANDS if t <= minutes*60}
    return dict(start_s=START, end_s=END, scheduled=len(periods), complete=complete, minutes=minutes,
                activity=stats["window"], strikes=stats["strikes"], by_remaining_s=bins,
                complete_markets=counts["markets"], missing_markets=len(periods)-counts["markets"],
                anchors=counts["eligible"], missing_pm_anchors=counts["missing_pm"],
                covered=counts["covered"], missing_prior=counts["missing_prior"],
                selected=counts["selected"], unscored=counts["unscored"], later=pairs.totals(scored),
                counters=dict(counts), sha256=digest.hexdigest(), cases=details)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", choices=["markets", "prints"])
    parser.add_argument("--minutes", type=int, choices=(5, 15), default=15)
    parser.add_argument("--follow-seconds", type=int, choices=range(0, 3001), default=0, metavar="N")
    args = parser.parse_args()
    root = ROOT if args.minutes == 15 else ROOT / "5m"
    freeze(root, args.minutes)
    if args.capture:
        capture(args.capture, root, args.minutes, args.follow_seconds)
    else:
        result = report(root, args.minutes)
        result["freeze"] = json.loads((root / "rule.json").read_bytes())
        suffix = "" if args.minutes == 15 else "_5m"
        output = Path(f"data/results/updown_week{suffix}.json")
        output.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8")
        print({k: v for k, v in result.items() if k not in ("cases", "freeze")})
