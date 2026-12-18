"""Public GET time probes. Warm connections measure RTT, never order latency."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from statistics import median
import json
from pathlib import Path
import time
from typing import Callable

import numpy as np
import requests


ENDPOINTS = {
    "polymarket": "https://clob.polymarket.com/time",
    "binance": "https://api.binance.com/api/v3/time",
    "coinbase": "https://api.exchange.coinbase.com/time",
    "deribit": "https://www.deribit.com/api/v2/public/get_time",
}


@dataclass(frozen=True)
class Anchor:
    """Same monotonic origin in both collectors. Recalibrate only between blocks."""
    origin_ns: int
    utc_ms: float

    def ms(self) -> int:
        return int(self.utc_ms + (time.monotonic_ns() - self.origin_ns) / 1e6)


def now(ref: Anchor | None) -> float:
    return ref.ms() / 1000 if ref else time.time()


def ms(ref: Anchor | None) -> int:
    return ref.ms() if ref else time.time_ns() // 10**6


def consensus(values: dict[str, float]) -> float:
    # Discard isolated sources. Require at least two within a 20 ms range.
    center = median(values.values()) if values else 0
    valid = [v for v in values.values() if abs(v - center) <= 10]
    if len(valid) < 2:
        raise ValueError("No agreement between independent UTC sources")
    return median(valid)


def probe(name: str, ref: Anchor) -> float | None:
    warm = []
    with requests.Session() as session:
        for i in range(4):
            try:
                rtt, offset = sample(session, name, ref.ms)
                if i and rtt <= 500:
                    warm.append(offset)
            except (requests.RequestException, KeyError, TypeError, ValueError):
                return None
    return median(warm) if len(warm) >= 2 else None


def calibrate() -> tuple[Anchor, dict]:
    local = Anchor(time.monotonic_ns(), time.time_ns() / 1e6)
    sources = ("deribit", "coinbase", "binance")
    with ThreadPoolExecutor(3) as pool:
        offsets = dict(zip(sources, pool.map(lambda n: probe(n, local), sources), strict=True))
    correction = consensus({n: value for n, value in offsets.items() if value is not None})
    return Anchor(local.origin_ns, local.utc_ms + correction), offsets


def sample(session: requests.Session, name: str, clock: Callable) -> tuple:
    start = clock()
    response = session.get(ENDPOINTS[name], timeout=4)
    stop = clock()
    response.raise_for_status()
    data = response.json()
    if name == "polymarket":
        stamp = int(data) * 1000 + 500  # midpoint of the reported second
    elif name == "coinbase":
        stamp = data["epoch"] * 1000
    else:
        stamp = data["result" if name == "deribit" else "serverTime"]
    offset = stamp - (start + stop) / 2
    if not 0 <= stop - start <= 10000 or not abs(offset) < 5000:
        raise ValueError("invalid RTT or stale response")
    return round(stop - start, 3), round(offset, 3)


def measure(name: str) -> dict:
    samples = []
    errors = 0
    with requests.Session() as session:
        for _ in range(31):
            try:
                samples.append(sample(session, name, lambda: time.time_ns() / 1e6))
            except (requests.RequestException, KeyError, TypeError, ValueError):
                errors += 1
            time.sleep(.35)
    if len(samples) < 2:
        return {"errors": errors}
    rtt, offsets = zip(*samples[1:])
    return dict(errors=errors, first_ms=samples[0][0], warm_ms=rtt, offsets_ms=offsets,
                median_ms=round(float(np.median(rtt)), 3),
                p95_ms=round(float(np.percentile(rtt, 95)), 3),
                offset_median_ms=round(float(np.median(offsets)), 3))


if __name__ == "__main__":
    with ThreadPoolExecutor(4) as pool:
        data = dict(start_ms=time.time_ns() // 10**6,
                    probes=dict(zip(ENDPOINTS, pool.map(measure, ENDPOINTS))))
    Path("data/results/updown_clock.json").write_text(json.dumps(data, indent=2) + "\n")
