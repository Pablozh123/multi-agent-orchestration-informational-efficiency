"""Prospective read-only Polymarket samples for 576 fixed BTC starts. No credentials."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import time

from operations.analysis.updown_settlement import fetch, resolution
from operations.collectors import updown_feed as feed
from operations.collectors.updown_clock import Anchor, consensus, probe

BASE = Path(__file__).resolve().parents[2] / "data/live/btc500_20261220"
FIRST = 1797789000


def slots() -> list[int]:
    return [s for s in range(FIRST, FIRST + 72 * 3600, 300) if s % 900]


def calibrate(previous: Anchor) -> tuple[Anchor, dict]:
    """Keep the last good monotonic anchor when the system clock jumps."""
    origin = time.monotonic_ns()
    current = Anchor(origin, previous.utc_ms + (origin - previous.origin_ns) / 1e6)
    names = ("deribit", "coinbase", "binance")
    with ThreadPoolExecutor(3) as workers:
        shifts = dict(
            zip(
                names,
                workers.map(lambda name: probe(name, current), names),
                strict=True,
            )
        )
    correction = consensus({k: v for k, v in shifts.items() if v is not None})
    return Anchor(origin, current.utc_ms + correction), shifts


def sleep_to(target: int, ref: Anchor) -> None:
    while (left := target - ref.ms() / 1000) > 0:
        time.sleep(min(left, 30))


def publish(path: Path, value: dict) -> None:
    temp = path.with_suffix(".part")
    temp.write_text(
        json.dumps(value, allow_nan=False, sort_keys=True) + "\n", encoding="utf8"
    )
    temp.replace(path)


def collect(base: Path, start: int, ref: Anchor) -> Anchor:
    if start not in slots() or ref.ms() >= (start + 56) * 1000:
        raise ValueError("Late or unplanned observation")
    folder = base / str(start)
    folder.mkdir()
    ref, initial = calibrate(ref)
    contract = feed.market("btc", 300, start, ref=ref)
    sleep_to(start + 48, ref)
    began = ref.ms()
    if began >= (start + 58) * 1000:
        raise ValueError("Too late for a complete window")
    report = feed.capture(
        folder / "btc.pm.gz", "btc", start + 70, {contract["up"], contract["down"]}, ref
    )
    after, last = calibrate(ref)
    residual = after.ms() - ref.ms()
    publish(
        folder / "btc.json",
        dict(
            start=start,
            markets=[contract],
            pm=report,
            began_ms=began,
            initial=initial,
            last=last,
            residual_ms=residual,
        ),
    )
    print("recorded", start, report["rows"], "residual", residual, flush=True)
    return after


def settle(folder: Path) -> None:
    start = int(folder.name)
    if start not in slots():
        raise ValueError("Unexpected start")
    dest = folder / "outcome.json"
    if dest.exists() or not (folder / "btc.json").exists():
        return
    slug = f"btc-updown-5m-{start}"
    market = fetch(slug)
    if resolution(market, slug):
        publish(dest, market)


def audit(base: Path, ref: Anchor, limit: int) -> None:
    attempted = 0
    for start in reversed(slots()):
        folder = base / str(start)
        if (
            (start + 410) * 1000 > ref.ms()
            or not (folder / "btc.json").exists()
            or (folder / "outcome.json").exists()
        ):
            continue
        try:
            settle(folder)
        except Exception as exc:
            print("audit", start, type(exc).__name__, flush=True)
        attempted += 1
        if attempted >= limit:
            break
        time.sleep(0.35)


def run(base: Path) -> None:
    ref = Anchor(time.monotonic_ns(), time.time_ns() / 1e6)
    for start in slots():
        if ref.ms() >= (start + 56) * 1000 or (base / str(start) / "btc.json").exists():
            continue
        sleep_to(start + 28, ref)
        if shutil.disk_usage(base).free < 3_000_000_000:
            raise OSError("Insufficient disk capacity")
        try:
            ref = collect(base, start, ref)
        except Exception as exc:
            print("capture", start, type(exc).__name__, flush=True)
        audit(base, ref, 3)
    for delay in (450, 650, 1000):
        sleep_to(slots()[-1] + delay, ref)
        audit(base, ref, 30)
        if all((base / str(t) / "outcome.json").is_file() for t in slots()):
            break
    print("finished", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--capture", action="store_true")
    group.add_argument("--audit", action="store_true")
    args = parser.parse_args()
    BASE.mkdir(parents=True, exist_ok=True)
    if args.audit:
        audit(BASE, Anchor(time.monotonic_ns(), time.time_ns() / 1e6), 50)
    else:
        run(BASE)


if __name__ == "__main__":
    main()
