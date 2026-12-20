"""Read-only comparison of two parallel public book feeds on a shared local clock."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import time

import numpy as np

from operations.analysis.updown_impulse import rows
from operations.collectors import updown_feed as feed
from operations.collectors.updown_clock import Anchor
from operations.collectors.updown_offset_capture import publish

ROOT = Path("data/live/btc_dual_20261220")
OUT = Path("data/results/updown_dual_20261220.json")


def unique(frames) -> dict:
    times = {}
    for t, _, changes in frames:
        for token, stamp, asks, bids in changes:
            key = (token, stamp, tuple(map(tuple, asks)), tuple(map(tuple, bids)))
            times[key] = None if key in times else t
    return {k: v for k, v in times.items() if v is not None}


def pair(a, b) -> list[int]:
    x, y = unique(a), unique(b)
    return [x[k] - y[k] for k in x.keys() & y.keys()]


def summarize(diffs: list[int]) -> dict:
    if not diffs:
        return dict(matched=0)
    x = np.array(diffs)
    a, b = np.maximum(x, 0), np.maximum(-x, 0)
    return dict(
        matched=len(diffs),
        ties=int((x == 0).sum()),
        mean_saved_vs_a_ms=round(float(a.mean()), 3),
        mean_saved_vs_b_ms=round(float(b.mean()), 3),
        gap_ms_p50_p95_p99=np.quantile(abs(x), [0.5, 0.95, 0.99]).round(3).tolist(),
        over_10ms=int((abs(x) > 10).sum()),
    )


def collect(path: Path, ref: Anchor) -> None:
    start = int(ref.ms() / 1000) // 300 * 300
    if ref.ms() > (start + 270) * 1000:
        raise ValueError("Too close to expiry")
    m = feed.market("btc", 300, start, ref=ref)
    path.mkdir(parents=True)
    end = ref.ms() / 1000 + 18
    with ThreadPoolExecutor(2) as pool:
        jobs = {
            label: pool.submit(
                feed.capture,
                path / f"{label}.gz",
                "btc",
                end,
                {m["up"], m["down"]},
                ref,
            )
            for label in ("a", "b")
        }
        records = {k: j.result() for k, j in jobs.items()}
    publish(path / "capture.json", dict(slug=m["slug"], end=end, records=records))


def analyse(path: Path) -> dict:
    all_diffs = []
    rounds = []
    for manifest in sorted(path.glob("*/capture.json")):
        block = json.loads(manifest.read_bytes())
        frames = []
        for label in ("a", "b"):
            info = block["records"][label]
            if info["capped"] or not info["rows"] or info["errors"]:
                raise ValueError("Incomplete dual feed")
            frames.append(rows(manifest.parent / f"{label}.gz", info))
        diffs = pair(*frames)
        all_diffs.extend(diffs)
        rounds.append(dict(block, comparison=summarize(diffs)))
    return dict(records=rounds, total=summarize(all_diffs))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true")
    if parser.parse_args().capture:
        ref = Anchor(time.monotonic_ns(), time.time_ns() / 1e6)
        for _ in range(3):
            position = ref.ms() / 1000 % 300
            if position > 265:
                time.sleep(308 - position)
            collect(ROOT / str(ref.ms()), ref)
    result = analyse(ROOT)
    if result["total"]["matched"] < 1:
        raise ValueError("Missing comparable snapshots")
    publish(OUT, result)
    print(result["total"])
