"""Bounded anonymous monitor-v2 tape. One directory per UTC five-minute interval."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import datetime
import gzip
import hashlib
import json
from pathlib import Path
import time

import requests
from websockets.sync.client import connect

from operations.pipeline.orderbook import MarketBooks
from operations.collectors.updown_clock import Anchor, now as seconds_now, ms

ROOT = Path("data/live/updown")
COINS = ("btc", "eth", "sol", "xrp", "doge", "bnb", "hype")
PM = "wss://ws-subscriptions-clob.polymarket.com/ws/market"


def market(coin: str, duration: int, start: int, get=requests.get, ref: Anchor | None = None) -> dict:
    slug = f"{coin}-updown-{duration // 60}m-{start}"
    r = get("https://gamma-api.polymarket.com/markets/slug/" + slug, timeout=5)
    r.raise_for_status()
    m = r.json()
    if (coin not in COINS or duration not in (300, 900) or m["slug"] != slug
            or m["version"] != "v2" or m["acceptingOrders"] is not True
            or m["resolutionSource"] != f"https://data.chain.link/streams/{coin}-usd-twap-60s-streams"
            or 'resolve to "Up" if the 60-second' not in m["description"]
            or 'greater than or equal to' not in m["description"]
            or datetime.fromisoformat(m["endDate"]).timestamp() != start + duration
            or datetime.fromisoformat(m["eventStartTime"]).timestamp() != start
            or not 0 < m["orderMinSize"] <= 100 or m["feesEnabled"] is not True
            or m["feeSchedule"].get("exponent") != 1 or not 0 < m["feeSchedule"]["rate"] < 1):
        raise ValueError("unsupported market")
    tokens = dict(zip(json.loads(m["outcomes"]), m["positionIds"], strict=True))
    if (set(tokens) != {"Up", "Down"} or len(set(tokens.values())) != 2
            or not all(t.isdecimal() and len(t) <= 80 for t in tokens.values())):
        raise ValueError("invalid pair")
    strike = (m["events"][0].get("eventMetadata") or {}).get("priceToBeat")
    if strike is not None and not 0 < strike < 1e8:
        raise ValueError("invalid strike")
    return dict(slug=slug, start=start, end=start + duration, up=tokens["Up"], down=tokens["Down"],
                strike=strike, minimum=m["orderMinSize"], rate=m["feeSchedule"]["rate"],
                rules=m["description"], source=m["resolutionSource"], received_ms=ms(ref))


def confirm(coin: str, m: dict, get=requests.get, ref: Anchor | None = None) -> None:
    proof = market(coin, m["end"] - m["start"], m["start"], get, ref)
    if any(proof[k] != m[k] for k in ("up", "down", "source", "rate", "slug")):
        raise ValueError("contract changed")
    if proof["strike"] is not None:
        m.update(strike=proof["strike"], strike_at=proof["received_ms"])


def frame(books: dict, payload: dict | list, tokens: set) -> list:
    """Emit both sides after the entire frame, avoiding transient crossed pairs."""
    changed = {}
    for event in payload if isinstance(payload, list) else [payload]:
        kind = event.get("event_type")
        if kind == "book" and (token := event["asset_id"]) in tokens:
            books[token] = {s: dict(map(MarketBooks._level, event[s])) for s in ("asks", "bids")}
            changed[token] = int(event["timestamp"])
        if kind == "price_change":
            for change in event["price_changes"]:
                token = change["asset_id"]
                if token not in books:
                    continue
                side = books[token][{"BUY": "bids", "SELL": "asks"}[change["side"]]]
                price, size = MarketBooks._level(change)
                if size:
                    side[price] = size
                else:
                    side.pop(price, None)
                changed[token] = int(event["timestamp"])
    return [[t, stamp, sorted(books[t]["asks"].items())[:8],
             sorted(books[t]["bids"].items(), reverse=True)[:8]] for t, stamp in changed.items()]


def cex(raw: str, coin: str) -> list:
    msg = json.loads(raw)
    if (msg["s"] != coin.upper() + "USDT" or msg["e"] != "aggTrade"
            or not 0 < float(msg["p"]) < 1e8 or not 0 < int(msg["T"]) < 4102444800000):
        raise ValueError("bad tick")
    return [int(msg["T"]), float(msg["p"])]


def trades(payload: dict | list, tokens: set) -> list:
    result = []
    for event in payload if isinstance(payload, list) else [payload]:
        if (event.get("event_type") != "last_trade_price" or event.get("asset_id") not in tokens
                or event.get("side") not in ("BUY", "SELL")):
            continue
        try:
            price, size = MarketBooks._level(event)
            stamp = int(event["timestamp"])
        except (ValueError, KeyError, TypeError, OverflowError):
            continue
        if 0 < size < 1e10 and 0 < stamp < 4102444800000:
            result.append([event["asset_id"], stamp, event["side"], price, size])
    return result


def capture(path: Path, coin: str, until: float, tokens: set | None, ref: Anchor | None = None) -> dict:
    url = PM if tokens else f"wss://stream.binance.com:443/ws/{coin}usdt@aggTrade"
    count = size = 0
    errors = []
    prints = []
    with gzip.open(path, "xt", encoding="ascii", compresslevel=1) as out:
        while seconds_now(ref) < until and len(errors) < 4 and size < 400_000_000:
            books = {}
            try:
                with connect(url, open_timeout=5, close_timeout=1, max_size=4000000) as ws:
                    if tokens:
                        ws.send(json.dumps(dict(assets_ids=sorted(tokens), type="market")))
                    ping = time.monotonic()
                    while seconds_now(ref) < until and size < 400_000_000:
                        if tokens and time.monotonic() - ping >= 8:
                            ws.send("PING")
                            ping = time.monotonic()
                        try:
                            raw = ws.recv(timeout=1)
                        except TimeoutError:
                            continue
                        now = ms(ref)
                        if raw == "PONG" or now >= until * 1000:
                            continue
                        if tokens:
                            payload = json.loads(raw)
                            if ref and len(prints) < 100_000:
                                prints.extend([now, len(errors), t] for t in trades(payload, tokens))
                            rows = frame(books, payload, tokens)
                        else:
                            rows = cex(raw, coin)
                        if rows:
                            line = json.dumps([now, len(errors), rows], separators=(",", ":")) + "\n"
                            size += out.write(line)
                            count += 1
            except Exception as exc:
                errors.append([ms(ref), type(exc).__name__, str(exc)[:90]])
                time.sleep(.5)
    with path.open("rb") as src:
        digest = hashlib.file_digest(src, "sha256").hexdigest()
    report = dict(rows=count, errors=errors, capped=size >= 400_000_000, sha256=digest)
    if ref and tokens:
        raw = json.dumps(prints, separators=(",", ":"), allow_nan=False).encode()
        path.with_suffix(".prints").write_bytes(raw)
        report.update(prints=len(prints), prints_sha256=hashlib.sha256(raw).hexdigest(),
                      prints_capped=len(prints) >= 100_000)
    return report


def fresh(url: str, **options):
    return requests.get(url, params={"_": time.monotonic_ns()}, headers={"Cache-Control": "no-cache"},
                        allow_redirects=False, **options)


def record(coin: str, path: Path, start: int, until: float, ref: Anchor | None = None) -> None:
    markets = []
    failed = []
    for seconds in (300, 900):
        try:
            markets.append(market(coin, seconds, start // seconds * seconds, ref=ref))
        except (requests.RequestException, ValueError, KeyError, TypeError, IndexError) as exc:
            failed.append([seconds, type(exc).__name__, str(exc)[:100]])
    tokens = {m[k] for m in markets for k in ("up", "down")}
    manifest = dict(markets=markets, rejected=failed)
    if tokens:
        with ThreadPoolExecutor(2) as pool:
            jobs = {k: pool.submit(capture, path / f"{coin}.{k}.gz", coin, until, t, ref)
                    for k, t in (("pm", tokens), ("cex", None))}
            for retry in ((15, 30, 60, 100, 150) if ref else (60,)):
                if not any(m["strike"] is None for m in markets):
                    break
                time.sleep(max(0, min(until, start + retry) - seconds_now(ref)))
                for m in markets:
                    if m["strike"] is not None or seconds_now(ref) >= until:
                        continue
                    try:
                        confirm(coin, m, get=fresh if ref else requests.get, ref=ref)
                    except (requests.RequestException, ValueError, KeyError, TypeError, IndexError):
                        pass  # Missing strike excludes cross-contract pairs.
            manifest.update({k: j.result() for k, j in jobs.items()})
    (path / f"{coin}.json").write_text(json.dumps(manifest, indent=2))
    print(coin, {k: manifest.get(k, {}).get("rows") for k in ("pm", "cex")}, failed, flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seconds", type=int, choices=range(1, 3601), metavar="SECONDS")
    parser.add_argument("coins", nargs="+", choices=COINS)
    args = parser.parse_args()
    end = time.time() + args.seconds
    while time.time() < end:
        current = time.time()
        if current % 300 < 8:
            time.sleep(max(0, min(end - current, 8 - current % 300)))
            if time.time() >= end:
                break
        now = int(time.time())
        start = now // 300 * 300
        path = ROOT / str(now)
        path.mkdir(parents=True)
        with ProcessPoolExecutor(len(args.coins)) as pool:
            jobs = [pool.submit(record, c, path, start, min(end, start + 300)) for c in set(args.coins)]
            for job in jobs:
                job.result()
        if time.time() + 1 < min(end, start + 300):
            break


if __name__ == "__main__":
    main()
