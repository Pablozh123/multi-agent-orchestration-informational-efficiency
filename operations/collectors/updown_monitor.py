"""Bounded BTC public collector. Both books share an independently anchored clock."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
from pathlib import Path
import shutil
import time

from operations.collectors import updown_feed as pm
from operations.collectors import updown_limitless as lm
from operations.collectors.updown_clock import Anchor, calibrate


def bounds(now: int) -> tuple[int, int]:
    start = now // 300 * 300
    if now >= start + 255:
        start += 300
    return max(now, start + 8), start + 300


def collect(start: int, until: int, ref: Anchor) -> None:
    pm_path = pm.ROOT / str(start)
    dex_path = lm.ROOT / "rest" / str(start)
    for path in (pm_path, dex_path):
        path.mkdir(parents=True)
    with ThreadPoolExecutor(2) as pool:
        left = pool.submit(pm.record, "btc", pm_path, until - 300, until, ref)
        right = pool.submit(lm.record, "btc", dex_path, until - 300, until, True, ref)
        left.result()
        right.result()


def trace(samples: int) -> None:
    """Bounded independent time probes. Publish completion time, never backdate."""
    directory = Path("data/live/updown_timing/live")
    directory.mkdir(parents=True, exist_ok=True)
    for i in range(samples):
        start = time.monotonic()
        try:
            ref, offsets = calibrate()
        except ValueError:
            print("Skipped clock probe", i, flush=True)
        else:
            stamp = time.monotonic_ns()
            data = dict(anchor=asdict(ref), offsets=offsets, available_ns=stamp)
            path = directory / f"{stamp}.json"
            path.with_suffix(".tmp").write_text(json.dumps(data, allow_nan=False))
            path.with_suffix(".tmp").rename(path)
        if i + 1 < samples:
            time.sleep(max(0, start + 30 - time.monotonic()))


def reserve(blocks: int) -> None:
    """A separate PM stream for the last 128 seconds in case the first hits its byte cap."""
    ref, _ = calibrate()
    _, first_end = bounds(ref.ms() // 1000)
    for end in range(first_end, first_end + 300 * blocks, 300):
        time.sleep(max(0, end - 128 - ref.ms() / 1000))
        ref, offsets = calibrate()
        if ref.ms() >= (end - 30) * 1000:
            continue
        path = Path("data/live/reserve") / str(end - 300)
        path.mkdir(parents=True)
        pm.record("btc", path, end - 300, end, ref)
        last, end_offsets = calibrate()
        meta = dict(
            anchor=asdict(ref),
            offsets=offsets,
            end_offsets=end_offsets,
            end_minus_anchor_ms=last.ms() - ref.ms(),
            until=end,
        )
        (path / "timing.json").write_text(json.dumps(meta, allow_nan=False))
        ref = last


def main(blocks: int) -> None:
    root = Path("data/live/updown_timing")
    root.mkdir(parents=True, exist_ok=True)
    previous = 0
    for _ in range(blocks):
        if shutil.disk_usage(root).free < 3_000_000_000:
            raise OSError("Insufficient space for next block")
        ref, offsets = calibrate()
        start, until = bounds(max(previous, ref.ms() // 1000))
        previous = until
        time.sleep(max(0, start - ref.ms() / 1000))
        timing = dict(
            anchor=asdict(ref),
            offsets=offsets,
            start=start,
            until=until,
            wall_minus_anchor_start_ms=time.time_ns() // 10**6 - ref.ms(),
        )
        print("UTC", start, offsets, flush=True)
        collect(start, until, ref)
        timing["wall_minus_anchor_end_ms"] = time.time_ns() // 10**6 - ref.ms()
        try:
            end_ref, timing["end_offsets"] = calibrate()
            timing["end_minus_anchor_ms"] = end_ref.ms() - ref.ms()
        except ValueError:
            timing["end_minus_anchor_ms"] = None
        pending = root / f"{start}.tmp"
        with pending.open("x", encoding="utf-8") as f:
            json.dump(timing, f, indent=2, allow_nan=False)
        pending.rename(root / f"{start}.json")
        print("complete", start, timing["end_minus_anchor_ms"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blocks", type=int, choices=range(1, 25), metavar="BLOCKS")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--trace", action="store_true", help="Only record UTC checks every 30 seconds"
    )
    mode.add_argument(
        "--reserve", action="store_true", help="Record additional PM closing books only"
    )
    args = parser.parse_args()
    if args.trace:
        trace(args.blocks * 10)
    elif args.reserve:
        reserve(args.blocks)
    else:
        main(args.blocks)
