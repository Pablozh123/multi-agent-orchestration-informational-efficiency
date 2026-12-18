"""Bounded public Limitless monitor. REST adds request and receipt milliseconds per token."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import gzip
import hashlib
import json
from pathlib import Path
import re
import time

import requests
from websockets.sync.client import connect

from operations.pipeline.orderbook import MarketBooks
from operations.collectors.updown_clock import Anchor, now as seconds_now, ms

ROOT = Path("data/live/updown_limitless")
COINS = ("btc", "eth", "sol", "xrp")
WS = "wss://ws.limitless.exchange/socket.io/?EIO=4&transport=websocket"
CAP = 100_000_000


def market(coin: str, duration: int, start: int, get=requests.get, ref: Anchor | None = None) -> dict:
    if coin not in COINS or duration not in (300, 900) or start % duration:
        raise ValueError("invalid interval")
    slug = f"{coin}-up-or-down-{duration // 60}-min-{start}"
    response = get("https://api.limitless.exchange/markets/" + slug, timeout=4, allow_redirects=False)
    response.raise_for_status()
    m = response.json()
    meta = m["metadata"]
    stream = meta["chainlinkDataStream"]
    ext = f"{coin}-updown-{duration // 60}m-{start}"
    source = f"https://data.chain.link/streams/{coin}-usd-twap-60s-streams"
    delay = m["settings"]["takerDelayMs"]
    up, down = m["tokens"]["yes"], m["tokens"]["no"]
    rules = m["description"]
    if (m["slug"] != slug or meta["externalSlug"] != ext or m["status"] != "FUNDED"
            or m["expired"] is not False or m["tradeType"] != "clob"
            or m["expirationTimestamp"] != (start + duration) * 1000 or meta["fee"] is not True
            or m["venue"].get("feeModuleType") != "COLLATERAL" or stream["enabled"] is not True
            or stream["streamType"] != "twap" or stream["twapWindowSeconds"] != 60
            or stream["streamUrl"] != source or stream["pair"] != coin.upper() + "/USD"
            or 'resolve to "Up" if' not in rules or 'greater than or equal to' not in rules
            or '60-second TWAP' not in rules or len(rules) > 10000
            or type(delay) is not int or not 0 <= delay <= 5000 or delay != meta["takerDelayMs"]
            or m["settings"].get("creatorFeePct", 0) != 0 or up == down
            or not all(isinstance(t, str) and t.isdecimal() and len(t) <= 80 for t in (up, down))):
        raise ValueError("unsupported market")
    match = re.search(r"was \$([0-9]+\.[0-9]+)", rules)
    if not match or not 0 < float(match[1]) < 1e8:
        raise ValueError("strike unavailable")
    return dict(slug=slug, external_slug=ext, start=start, end=start + duration, up=up, down=down,
                strike=float(match[1]), strike_text=match[1], delay_ms=delay, minimum=None,
                minimum_notional=.0001, rate=.05, rules=rules, source=source,
                tolerance_s=stream.get("toleranceSeconds"), received_ms=ms(ref))


def snapshot(m: dict, get, ref: Anchor | None = None) -> list:
    start_ms = ms(ref)
    url = f"https://api.limitless.exchange/markets/{m['slug']}/orderbook"
    response = get(url, params={"_": start_ms}, timeout=3, allow_redirects=False,
                   headers={"Cache-Control": "no-cache, no-store", "Pragma": "no-cache"})
    recv_ms = ms(ref)
    response.raise_for_status()
    h = response.headers
    if (int(h.get("Age", 0)) or h.get("CF-Cache-Status", "").upper() in {"HIT", "STALE", "UPDATING"}
            or "HIT" in h.get("X-Cache", "").upper()):
        raise ValueError("cached response")
    rows = frame(dict(orderbook=response.json(), marketSlug=m["slug"], timestamp=None), m)
    return [r + [start_ms, recv_ms] for r in rows]


def frame(event: dict, market_data: dict) -> list:
    book = event["orderbook"]
    if event["marketSlug"] != market_data["slug"] or book["tokenId"] != market_data["up"]:
        raise ValueError("wrong token")
    ms = None
    if event["timestamp"] is not None:
        stamp = datetime.fromisoformat(event["timestamp"])
        if stamp.tzinfo is None:
            raise ValueError("missing timezone")
        ms = round(stamp.timestamp() * 1000)

    def levels(side: str) -> list:
        parsed = [MarketBooks._level(level) for level in book[side]]
        if (any(not 0 < q <= 1e15 or not q.is_integer()
                or abs(round(p, 3) - p) > 1e-10 for p, q in parsed)
                or len(set(p for p, _ in parsed)) != len(parsed)):
            raise ValueError("bad depth")
        return [(p, q / 1e6) for p, q in sorted(parsed, reverse=side == "bids")[:8]]

    asks, bids = levels("asks"), levels("bids")
    if asks and bids and asks[0][0] <= bids[0][0]:
        raise ValueError("crossed book")
    return [[market_data["up"], ms, asks, bids],
            [market_data["down"], ms, [(round(1 - p, 3), q) for p, q in bids],
             [(round(1 - p, 3), q) for p, q in asks]]]


def stream(ws, targets: dict, until: float, session: int, ref: Anchor | None = None) -> None:
    """Only Engine.IO ping and public Socket.IO market messages are needed."""
    versions = {}
    while seconds_now(ref) < until:
        try:
            msg = ws.recv(timeout=1)
        except TimeoutError:
            continue
        now = ms(ref) if ref else int(time.time() * 1000)
        if now >= until * 1000 or msg.startswith("41/markets"):
            return
        if msg == "2":
            ws.send("3")
        elif msg.startswith("0"):
            ws.send("40/markets,")
        elif msg.startswith("40/markets,"):
            ws.send('42/markets,' + json.dumps(["subscribe_market_prices", {"marketSlugs": list(targets)}]))
        elif msg.startswith("42/markets,"):
            kind, event = json.loads(msg.partition(",")[2])
            if kind in ("error", "exception"):
                raise ValueError("subscription failed")
            if kind != "orderbookUpdate":
                continue
            slug = event["marketSlug"]
            m, out, report = targets[slug]
            version = event["version"]
            if version <= versions.get(slug, -1):
                report["stale"] += 1
                continue
            rows = frame(event, m)
            versions[slug] = version
            report["bytes"] += out.write(json.dumps([now, session, rows], separators=(",", ":")) + "\n")
            report["rows"] += 1
            if report["bytes"] >= CAP:
                return


def poll(targets: dict, until: float, ref: Anchor | None = None) -> None:
    """Each request has a new cache key. Server-side book age remains unknown."""
    network_failures = 0
    with requests.Session() as session:
        while seconds_now(ref) < until:
            for m, out, report in targets.values():
                if seconds_now(ref) >= until or report["bytes"] >= CAP or network_failures >= 10:
                    return
                t0 = time.monotonic()
                try:
                    rows = snapshot(m, session.get, ref)
                    recv = rows[0][5]
                    if recv >= until * 1000:
                        return
                    line = json.dumps([recv, len(report["errors"]), rows], separators=(",", ":"))
                    report["bytes"] += out.write(line + "\n")
                    report["rows"] += 1
                except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
                    report["errors"].append([ms(ref), type(exc).__name__, str(exc)[:100], m["slug"]])
                    if isinstance(exc, requests.RequestException):
                        network_failures += 1
                        time.sleep(min(10, 2 ** network_failures))
                time.sleep(max(0, .125 - (time.monotonic() - t0)))


def record(coin: str, path: Path, start: int, until: float, rest: bool, ref: Anchor | None = None) -> None:
    markets, rejected = [], []
    for duration in (300, 900):
        for attempt in range(6):
            if seconds_now(ref) >= until:
                break
            try:
                markets.append(market(coin, duration, start // duration * duration, ref=ref))
                break
            except (requests.RequestException, KeyError, ValueError, TypeError) as exc:
                if attempt == 5 or seconds_now(ref) >= until or isinstance(exc, requests.HTTPError):
                    rejected.append([duration, type(exc).__name__, str(exc)[:100]])
                    break
                time.sleep(2)
    report = dict(rows=0, bytes=0, stale=0, errors=[], transport="rest" if rest else "ws")
    tape = path / f"{coin}.limitless.gz"
    with gzip.open(tape, "xt", encoding="ascii", compresslevel=1) as out:
        targets = {m["slug"]: (m, out, report) for m in markets}
        if rest and targets:
            poll(targets, until, ref)
        for session in range(0 if rest else 4):
            if not targets or seconds_now(ref) >= until or report["bytes"] >= CAP:
                break
            try:
                with connect(WS, open_timeout=5, close_timeout=1, max_size=2_000_000) as ws:
                    stream(ws, targets, until, session, ref)
            except Exception as exc:
                report["errors"].append([ms(ref), type(exc).__name__, str(exc)[:100]])
                time.sleep(.5)
    with tape.open("rb") as src:
        report.update(sha256=hashlib.file_digest(src, "sha256").hexdigest(), capped=report["bytes"] >= CAP)
    manifest = dict(markets=markets, rejected=rejected, limitless=report)
    (path / f"{coin}.json").write_text(json.dumps(manifest, indent=2))
    print(coin, report["rows"], rejected, len(report["errors"]), report["errors"][:1], flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seconds", type=int, choices=range(1, 3601), metavar="SECONDS")
    parser.add_argument("coins", nargs="+", choices=COINS)
    parser.add_argument("--rest", action="store_true")
    args = parser.parse_args()
    end = time.time() + args.seconds
    while time.time() < end:
        now = int(time.time())
        start = now // 300 * 300
        path = (ROOT / "rest" if args.rest else ROOT) / str(now)
        path.mkdir(parents=True)
        until = min(end, start + 300)
        with ThreadPoolExecutor(4) as pool:
            jobs = [pool.submit(record, coin, path, start, until, args.rest) for coin in set(args.coins)]
            for job in jobs:
                job.result()
        if time.time() + 1 < until:
            break


if __name__ == "__main__":
    main()
