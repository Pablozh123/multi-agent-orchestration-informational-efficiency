"""Bounded public read-only HIP-4 Outfox L2 data and BTC settlements."""

import gzip
import itertools
import json
import shutil
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

import requests
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from operations.analysis.updown_reclock import digest, timeline
from operations.collectors.updown_clock import Anchor, calibrate

INFO = "https://api.hyperliquid.xyz/info"
WS = "wss://api.hyperliquid.xyz/ws"
ROOT = Path("data/live/btc10_binary/measurements")
FEED = "https://data.chain.link/streams/btc-usd-twap-60s-streams"
STOP = int(datetime(2026, 12, 20, 1, 45, tzinfo=timezone.utc).timestamp())


def templates(post: Callable) -> list:
    r = post(
        INFO, json={"type": "outcomeTemplates"}, allow_redirects=False, timeout=(3, 6)
    )
    if r.status_code != 200 or len(r.content) > 1_000_000:
        raise ValueError("invalid templates")
    data = json.loads(r.content)
    if not isinstance(data, list):
        raise ValueError("invalid template list")
    return data


def strict_template(templates: list) -> dict:
    (spec,) = [d for d in templates if d["id"] == "binaryPriceExternal"]
    phrases = (
        "price is above {threshold}",
        "{seconds}-second TWAP",
        "from {feed}",
        "resolves to 0.5",
        "by 24 hours",
    )
    if spec["role"].get("standaloneOutcome", {}).get("sideNames") != [
        "Yes",
        "No",
    ] or not all(p in spec["description"] for p in phrases):
        raise ValueError("invalid binary price terms")
    return dict(
        id=spec["id"],
        operator=">",
        fallback_24h=0.5,
        sha256=sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest(),
    )


def save_terms() -> None:
    ref, _ = calibrate()
    with requests.Session() as client:
        client.trust_env = False
        result = strict_template(templates(client.post))
        data = info(client.post)
        scales = Counter(
            str(m.get("deployerFeeScale"))
            for m in data["outcomes"]
            if m.get("venue") == "fox"
        )
        result.update(
            global_scale=data.get("feeScale"), fox_scales=scales, received_ms=ref.ms()
        )
    ROOT.mkdir(exist_ok=True, parents=True)
    (ROOT / f"terms_{result['received_ms']}.json").write_text(
        json.dumps(result, allow_nan=False)
    )


def info(post: Callable, outcome: int | None = None) -> dict:
    if outcome is not None and (type(outcome) is not int or not 0 < outcome < 10**8):
        raise ValueError("unknown outcome")
    payload = (
        {"type": "outcomeMeta"}
        if outcome is None
        else {"type": "l2Book", "coin": f"#{10 * outcome}"}
    )
    r = post(INFO, json=payload, allow_redirects=False, timeout=(3, 6))
    if r.status_code != 200 or len(r.content) > 4_000_000:
        raise ValueError(f"invalid response {r.status_code}")
    data = json.loads(r.content)
    if outcome is None:
        if not isinstance(data.get("outcomes"), list):
            raise ValueError("no outcomes")
    elif data.get("coin") != payload["coin"] or len(data.get("levels", [])) != 2:
        raise ValueError("wrong outcome book")
    return data


def select(data: dict, start: int) -> dict:
    targets = {}
    labels = {
        "BTC/USD (5-minute round; fixed early target)": 300,
        "BTC/USD (fixed early target)": 900,
    }
    for m in data["outcomes"]:
        if (
            m.get("venue") != "fox"
            or m["name"] != "template:binaryPriceExternal"
            or m["quoteToken"] != "USDC"
            or [x["name"] for x in m["sideSpecs"]] != ["template:Yes", "template:No"]
        ):
            continue
        tags = dict(k.split(":", 1) for k in m["description"].split("|"))
        length = labels.get(tags.get("priceDescription"))
        if (
            not length
            or tags.get("feed") != FEED
            or tags.get("seconds") != "60"
            or tags.get("instrument") != "BTC/USD"
            or not 0 < float(tags["threshold"]) < 1e8
            or type(m["outcome"]) is not int
            or not 0 < m["outcome"] < 1e8
        ):
            continue
        end = int(
            datetime.strptime(tags["time"], "%Y%m%d-%H%M")
            .replace(tzinfo=timezone.utc)
            .timestamp()
        )
        if start // length * length + length != end:
            continue
        if length in targets:
            raise ValueError("ambiguous data")
        targets[length] = dict(
            outcome=m["outcome"],
            description=m["description"],
            threshold=tags["threshold"],
            start=end - length,
            end=end,
            fee_scale=m.get("deployerFeeScale"),
        )
    return targets


def subscribe(ws, markets: dict) -> set:
    targets = set()
    for m in markets.values():
        for side in (0, 1):
            token = f"#{m['outcome'] * 10 + side}"
            targets.add(token)
            for kind in ("l2Book", "trades"):
                ws.send(
                    json.dumps(
                        {
                            "method": "subscribe",
                            "subscription": {"type": kind, "coin": token},
                        }
                    )
                )
    return targets


def extract(event: dict, targets: set) -> list:
    kind = event["channel"]
    if kind in ("pong", "subscriptionResponse"):
        return []
    if kind not in ("l2Book", "trades"):
        raise ValueError("unknown channel")

    def level(value: dict) -> list:
        px, sz = float(value["px"]), float(value["sz"])
        if not 0 < px < 1 or not 0 < sz <= 1e10:
            raise ValueError("invalid quote")
        return [px, sz]

    result = []
    for data in [event["data"]] if kind == "l2Book" else event["data"]:
        coin, ts = data["coin"], data["time"]
        if coin not in targets or type(ts) is not int or ts <= 0:
            raise ValueError("invalid instrument")
        if kind == "trades":
            if data["side"] not in ("A", "B"):
                raise ValueError("invalid direction")
            result.append([coin, ts, data["side"], *level(data)])
            continue
        bids, asks = ([level(v) for v in side[:8]] for side in data["levels"])
        prices = [p for p, _ in bids[::-1] + asks]
        if prices != sorted(set(prices)):
            raise ValueError("locked, crossed or unsorted")
        result.append([coin, ts, asks, bids])
    return result


def snapshot(post: Callable, outcome: int, ref: Anchor) -> list:
    sent = ref.ms()
    d = info(post, outcome)
    received = ref.ms()
    row = extract(dict(channel="l2Book", data=d), {f"#{outcome * 10}"})[0]
    return [sent, received, row]


def clock_probe(meta: dict) -> None:
    try:
        probe, _ = calibrate()
    except ValueError:
        return
    meta["probes"].append(dict(anchor=asdict(probe), available_ns=time.monotonic_ns()))


def collect(start: int, ref: Anchor, rest: bool = False) -> None:
    path = ROOT / (f"rest_{start}" if rest else f"fox_{start}")
    if path.with_suffix(".json").exists():
        return
    end = (start + 300) * 1000
    errors = []
    with requests.Session() as session:
        session.trust_env = False
        markets = {}
        for _ in range(9):
            if ref.ms() >= end:
                break
            try:
                source = info(session.post)
                markets = select(source, start)
                if len(markets) == 2:
                    break
            except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
                errors.append([ref.ms(), type(exc).__name__])
            time.sleep(2)
    meta = dict(
        start=start,
        anchor=asdict(ref),
        markets=markets,
        received_ms=ref.ms(),
        errors=errors,
        probes=[],
        rows=0,
        capped=False,
    )
    tape = path.with_suffix(".gz")
    with gzip.open(tape, "xb", compresslevel=1) as out, requests.Session() as session:
        session.trust_env = False
        epoch = 0
        probe_at = ref.ms() + 30000
        schedule = itertools.cycle(markets.values())
        while markets and ref.ms() < end and len(errors) < 18:
            try:
                with (
                    nullcontext()
                    if rest
                    else connect(WS, open_timeout=5, close_timeout=1, max_size=512000)
                ) as ws:
                    if ws:
                        targets = subscribe(ws, markets)
                    while ref.ms() < end:
                        if ref.ms() >= probe_at and ref.ms() + 5000 < end:
                            probe_at = ref.ms() + 30000
                            clock_probe(meta)
                        if rest:
                            begin = time.monotonic()
                            sent, now, row = snapshot(
                                session.post, next(schedule)["outcome"], ref
                            )
                            updates = [[now, epoch, row, sent]]
                        else:
                            try:
                                raw = ws.recv(timeout=1)
                            except TimeoutError:
                                continue
                            now = ref.ms()
                            updates = [
                                [now, epoch, row]
                                for row in extract(json.loads(raw), targets)
                            ]
                        if now >= end:
                            break
                        for item in updates:
                            out.write(
                                json.dumps(item, separators=(",", ":")).encode() + b"\n"
                            )
                            meta["rows"] += 1
                        if out.tell() > 6_000_000:
                            meta["capped"] = True
                            break
                        if rest:
                            time.sleep(max(0, 0.25 - time.monotonic() + begin))
                break
            except (
                OSError,
                WebSocketException,
                KeyError,
                ValueError,
                TypeError,
                IndexError,
            ) as exc:
                errors.append([ref.ms(), type(exc).__name__])
                epoch += 1
                time.sleep(1)
    meta["sha256"] = digest(tape)
    try:
        check, _ = calibrate()
        meta["end_minus_anchor_ms"] = check.ms() - ref.ms()
    except ValueError:
        meta["end_minus_anchor_ms"] = None
    path.with_suffix(".tmp").write_text(json.dumps(meta, allow_nan=False, indent=2))
    path.with_suffix(".tmp").replace(path.with_suffix(".json"))
    print(
        "done",
        start,
        len(markets),
        meta["rows"],
        meta["capped"],
        len(errors),
        flush=True,
    )


def record(rest: bool = False) -> None:
    ROOT.mkdir(exist_ok=True, parents=True)
    last = 0
    for _ in range(48):
        if shutil.disk_usage(ROOT).free < 2_000_000_000:
            raise OSError("low disk")
        try:
            ref, _ = calibrate()
        except ValueError:
            time.sleep(2)
            continue
        start = ref.ms() // 300000 * 300
        if start >= STOP:
            return
        if start <= last or ref.ms() > (start + 280) * 1000:
            time.sleep(max(0, (start + 301) - ref.ms() / 1000))
            continue
        last = start
        print("record", start, flush=True)
        collect(start, ref, rest)
        time.sleep(max(0, start + 301 - ref.ms() / 1000))


def settlement(post: Callable, m: dict) -> dict | None:
    outcome = m["outcome"]
    if type(outcome) is not int or not 0 < outcome < 1e8:
        raise ValueError("invalid outcome")
    r = post(
        INFO,
        json={"type": "settledOutcome", "outcome": outcome},
        allow_redirects=False,
        timeout=(3, 6),
    )
    if r.status_code != 200 or len(r.content) > 100000:
        raise ValueError("invalid settlement")
    d = json.loads(r.content)
    if d is None:
        return None
    spec = d["spec"]
    fraction = float(d["settleFraction"])
    if (
        spec["outcome"] != outcome
        or spec["description"] != m["description"]
        or [s["name"] for s in spec["sideSpecs"]] != ["template:Yes", "template:No"]
        or not 0 <= fraction <= 1
    ):
        raise ValueError("settlement mismatch")
    return dict(
        outcome=outcome,
        description=spec["description"],
        settle_fraction=fraction,
        winner={1: "Up", 0: "Down"}.get(fraction),
        sha256=sha256(r.content).hexdigest(),
    )


def settle_book() -> None:
    ref, _ = calibrate()
    folder = ROOT / "settled"
    folder.mkdir(exist_ok=True, parents=True)
    with requests.Session() as client:
        client.trust_env = False
        for path in sorted(ROOT.glob("rest_*.json")):
            for m in json.loads(path.read_bytes())["markets"].values():
                target = folder / f"{m['outcome']}.json"
                if target.exists() or (m["end"] + 20) * 1000 > ref.ms():
                    continue
                time.sleep(0.5)
                try:
                    value = settlement(client.post, m)
                except (
                    requests.RequestException,
                    ValueError,
                    KeyError,
                    TypeError,
                ) as exc:
                    print("unresolved", m["outcome"], type(exc).__name__)
                    continue
                if value is not None:
                    target.write_text(json.dumps(value, allow_nan=False))
                    print("settled", m["outcome"], flush=True)


@dataclass(frozen=True)
class Book:
    received: int
    sent: int
    stamp: int
    epoch: int
    up: list
    down: list

    def fresh(self, t: int) -> bool:
        return (
            0 <= self.received - self.sent <= 500
            and self.stamp <= self.received <= t <= self.stamp + 1000
        )

    def opposite(self, side: str) -> list:
        return self.up if side == "down" else self.down


def clock_check(d: dict) -> tuple[Callable, int | None]:
    convert = timeline(d["anchor"], d["probes"])
    end = (d["start"] + 300) * 1000
    correction = d["end_minus_anchor_ms"]
    residual = None if correction is None else correction - (convert(end) - end)
    return convert, residual


def read_fox(path: Path) -> tuple[list, dict, int | None]:
    d = json.loads(path.read_bytes())
    convert, residual = clock_check(d)
    tape = path.with_suffix(".gz")
    if d["sha256"] != digest(tape):
        raise ValueError("Outfox tape hash mismatch")
    markets = list(d["markets"].values())
    if d["capped"] or residual is None or abs(residual) > 10:
        return markets, {}, residual
    coins = {f"#{m['outcome'] * 10}": m["outcome"] for m in markets}
    books = defaultdict(list)
    count = 0
    last = d["received_ms"]
    with gzip.open(tape, "rb") as source:
        for count, line in enumerate(source, 1):
            received, epoch, (coin, stamp, asks, bids), sent = json.loads(line)
            if not last <= sent <= received or coin not in coins:
                raise ValueError("Outfox sequence or asset mismatch")
            last = received
            now = convert(received)
            if now < (d["start"] + 300) * 1000:
                down = [[round(1 - p, 8), q] for p, q in bids]
                books[coins[coin]].append(
                    Book(now, convert(sent), stamp, epoch, asks, down)
                )
    if count != d["rows"]:
        raise ValueError("Outfox row count mismatch")
    return markets, books, residual


def mirror_report() -> dict:
    """Verify YES/NO complements on simultaneous exchange-stamped socket updates."""
    counts = Counter()
    prints = set()
    for p in sorted(ROOT.glob("fox_*.json")):
        d = json.loads(p.read_bytes())
        tape = p.with_suffix(".gz")
        if digest(tape) != d["sha256"]:
            raise ValueError("Outfox WS hash")
        yes = {}
        no = {}
        convert, residual = clock_check(d)
        valid = residual is not None and abs(residual) <= 10
        begin = convert(d["received_ms"])
        end = (d["start"] + 300) * 1000
        count = 0
        with gzip.open(tape) as src:
            for count, line in enumerate(src, 1):
                received, epoch, row = json.loads(line)
                if len(row) != 4:
                    if (
                        valid
                        and row[0].endswith("0")
                        and begin <= row[1] <= convert(received) < end
                    ):
                        prints.add(tuple(row))
                    continue
                coin, stamp, asks, bids = row
                oid, side = divmod(int(coin[1:]), 10)
                key = epoch, oid, stamp
                if not side:
                    yes[key] = [
                        [[round(1 - p, 8), q] for p, q in levels]
                        for levels in (bids, asks)
                    ]
                else:
                    no[key] = [asks, bids]
        if count != d["rows"]:
            raise ValueError("Outfox WS count")
        counts["ws_blocks"] += 1
        counts["yes_updates"] += len(yes)
        counts["no_updates"] += len(no)
        for key in yes.keys() & no.keys():
            counts["synchronous"] += 1
            counts["mirrored"] += yes[key] == no[key]
    counts["unique_yes_prints"] = len(prints)
    counts["unique_yes_prints_ge_10"] = sum(r[4] >= 10 for r in prints)
    return counts
