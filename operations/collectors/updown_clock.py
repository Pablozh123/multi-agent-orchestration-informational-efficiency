"""Public GET time probes. Warm connections measure RTT, never order latency."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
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
