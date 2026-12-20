"""Two bounded public BTC book windows for the existing prospective offset sample."""

import argparse
from bisect import bisect_right
from hashlib import sha256
import json
import math
from pathlib import Path
import shutil
import time

from operations.analysis.updown_impulse import rows
from operations.collectors import updown_feed as feed
from operations.collectors import updown_offset_capture as offset
from operations.collectors.updown_clock import Anchor, consensus

BASE = offset.BASE.with_name("btc_exit_20261220")
STARTS = [s for s in offset.slots() if s >= 1797793500]  # 2026-12-20 19:05 UTC
SECONDS = (90, 240)
DELAYS = (0, 200, 350, 500)
LIMIT = 3_000_000_000
RESERVE = 500_000_000  # Allow for one maximum-size feed.capture plus auxiliary files.


def reference(start: int) -> tuple[dict, str]:
    raw = (offset.BASE / str(start) / "btc.json").read_bytes()
    source = json.loads(raw)
    (market,) = source["markets"]
    if (
        source["start"] != start
        or not abs(source["residual_ms"]) <= 10
        or market["start"] != start
        or market["end"] != start + 300
        or market["slug"] != f"btc-updown-5m-{start}"
        or market["up"] == market["down"]
        or not all(
            market[k].isdecimal() and len(market[k]) <= 80 for k in ("up", "down")
        )
    ):
        raise ValueError("Invalid BTC reference")
    return market, sha256(raw).hexdigest()


def collect(base: Path, start: int, second: int, ref: Anchor) -> Anchor:
    target = start + second
    if start not in STARTS or second not in SECONDS or ref.ms() >= (target - 1) * 1000:
        raise ValueError("Late or unplanned exit")
    used = sum(p.stat().st_size for p in base.glob("*/*") if p.is_file())
    if used + RESERVE > LIMIT or shutil.disk_usage(base).free < LIMIT + RESERVE:
        raise OSError("Exit capture storage limit")
    folder = base / str(start)
    folder.mkdir(exist_ok=True)
    path = folder / f"{second}.pm.gz"
    if path.exists() or (folder / f"{second}.json").exists():
        raise FileExistsError(path)
    ref, initial = offset.retry(lambda: offset.calibrate(ref), ref, target - 8)
    offset.sleep_to(target - 8, ref)
    market, source_hash = reference(start)
    began = ref.ms()
    if not (target - 8) * 1000 <= began < (target - 1) * 1000:
        raise ValueError("Late exit capture")
    report = feed.capture(path, "btc", target + 2, {market["up"], market["down"]}, ref)
    after, last = offset.retry(lambda: offset.calibrate(ref), ref, target + 20)
    residual = after.ms() - ref.ms()
    offset.publish(
        folder / f"{second}.json",
        dict(
            start=start,
            second=second,
            began_ms=began,
            initial=initial,
            last=last,
            residual_ms=residual,
            reference_sha256=source_hash,
            markets=[market],
            pm=report,
        ),
    )
    print("exit", start, second, report["rows"], "residual", residual, flush=True)
    return after


def valid_levels(levels: list, reverse: bool) -> bool:
    prices = [p for p, _ in levels]
    return (
        len(levels) <= 8
        and prices == sorted(set(prices), reverse=reverse)
        and all(0 < p < 1 and 0 < q and math.isfinite(q) for p, q in levels)
    )


def read_exit(base: Path, start: int, second: int) -> dict[int, dict[str, dict]]:
    """Latest receipt at or before each target, with exchange age at most 100 ms."""
    if start not in STARTS or second not in SECONDS:
        return {}
    path = base / str(start) / f"{second}.json"
    tape = path.with_suffix(".pm.gz")
    if not path.is_file() or not tape.is_file():
        return {}
    meta = json.loads(path.read_bytes())
    try:
        market, source_hash = reference(start)
    except FileNotFoundError:
        return {}
    target = (start + second) * 1000
    if (
        meta["reference_sha256"] != source_hash
        or meta["markets"] != [market]
        or (meta["start"], meta["second"]) != (start, second)
        or not target - 8000 <= meta["began_ms"] < target - 1000
    ):
        raise ValueError("Exit reference or time mismatch")
    report = meta["pm"]
    if report["capped"] or not report["rows"] or not abs(meta["residual_ms"]) <= 10:
        return {}
    for key in ("initial", "last"):
        consensus({k: v for k, v in meta[key].items() if v is not None})

    labels = {market[k]: k for k in ("up", "down")}
    errors = [e[0] for e in report["errors"]]
    books = {d: {} for d in DELAYS}
    last = 0
    for now, session, updates in rows(tape, report, (target - 100, target + 1999)):
        last = now
        if now > target + DELAYS[-1]:
            continue
        for token, stamp, asks, bids in updates:
            label = labels[token]
            valid = (
                stamp <= now
                and valid_levels(asks, False)
                and valid_levels(bids, True)
                and not (asks and bids and asks[0][0] <= bids[0][0])
            )
            for delay, bucket in books.items():
                at = target + delay
                if now > at:
                    continue
                bucket.pop(label, None)
                if valid and at - stamp <= 100 and bisect_right(errors, at) == session:
                    bucket[label] = dict(bids=bids, asks=asks, epoch=target + session)
    return {d: b for d, b in books.items() if b and target + d <= last}


def run(base: Path) -> None:
    base.mkdir(parents=True, exist_ok=True)
    ref = Anchor(time.monotonic_ns(), time.time_ns() / 1e6)
    for start in STARTS:
        for second in SECONDS:
            target = start + second
            if (
                ref.ms() >= (target - 1) * 1000
                or (base / str(start) / f"{second}.pm.gz").exists()
            ):
                continue
            offset.sleep_to(target - 15, ref)
            try:
                ref = collect(base, start, second, ref)
            except FileNotFoundError:
                print("missing reference", start, second, flush=True)
            except OSError:
                raise
            except Exception as exc:
                print("exit skipped", start, second, type(exc).__name__, flush=True)
    print("finished", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true", required=True)
    parser.parse_args()
    run(BASE)
