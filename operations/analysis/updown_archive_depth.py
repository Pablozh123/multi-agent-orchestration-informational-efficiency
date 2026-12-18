"""Independent November BTC 15m control, outside the December capture window.

Kalshi Eye records every Limitless message as a complete snapshot, in native units.
https://kalshieye.com/docs/datasets/#limitless_l2
https://github.com/limitless-labs-group/limitless-exchange-ts-sdk/blob/main/docs/markets/README.md
Offline unless --fetch. Only the pinned public sample and its Limitless market.
"""

from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from collections.abc import Callable
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import time

import duckdb
import requests

from operations.analysis.updown_history import LM, SOURCE, events
from operations.analysis.updown_pairs import SIZES
from operations.analysis.updown_prints import Book, Print, amount, bracket, public_prints, summary, sweep
from operations.analysis.updown_retention import summarize
from operations.collectors.updown_audit import fetch

ROOT = Path("data/live/btc_archive")
SAMPLE = "https://kalshieye.com/api/v1/samples/limitless_l2.parquet"
SAMPLE_HASH = "c1d4d9d9cf7c8d606f20b0656e8618f99ff1469a2b04717450598ffbd595fe4b"
START = 1795014000000
END = START + 900_000
SLUG = f"btc-up-or-down-15-min-{START // 1000}"
DELAY = 550


def download(get: Callable) -> bytes:
    response = get(SAMPLE, stream=True, allow_redirects=False, timeout=(5, 15))
    data = bytearray()
    try:
        if response.status_code != 200:
            raise ValueError("Sample unavailable")
        for block in response.iter_content(65536):
            data.extend(block)
            if len(data) > 200_000:
                raise ValueError("Oversize sample")
    finally:
        response.close()
    if sha256(data).hexdigest() != SAMPLE_HASH:
        raise ValueError("Kalshi Eye sample changed")
    return bytes(data)


def capture(root: Path, get: Callable) -> None:
    root.mkdir(parents=True, exist_ok=True)
    path = root / "limitless_l2.parquet"
    if not path.exists():
        path.write_bytes(download(get))
    yes, _, _ = books(path)
    sources = []
    url = LM + SLUG

    def public(endpoint: str) -> dict:
        if sources:
            time.sleep(0.52)
        return fetch(endpoint, get, sources, lambda: time.time_ns() // 1_000_000)

    market = public(url)
    if (
        market["slug"] != SLUG
        or market["tradeType"] != "clob"
        or market["status"] != "RESOLVED"
        or market["tokens"]["yes"] != yes
        or market["expirationTimestamp"] != END
        or market["metadata"]["chainlinkDataStream"]["streamUrl"] != SOURCE
    ):
        raise ValueError("Limitless market and sample do not match")
    prints = events(url, market, public)
    audit = dict(
        slug=SLUG,
        sample_sha256=SAMPLE_HASH,
        verified_yes=True,
        reference_btc_twap60=True,
        total=len(prints),
        trades=prints,
        sources=sources,
    )
    (root / "sample_prints.json").write_text(json.dumps(audit, indent=2, allow_nan=False), encoding="utf8")


def levels(rows: list | None) -> list:
    result = []
    for p, n in rows or []:
        if not 0 < n <= 1e15 or n != int(n) or p != round(p, 3):
            raise ValueError("Invalid native quantity or price")
        result.append((amount(p, price=True), amount(n / 1e6)))
    if len({p for p, _ in result}) != len(result):
        raise ValueError("Duplicate level in snapshot")
    return result[:8]


def books(path: Path) -> tuple[str, list[Book], dict]:
    """Use venue time as earliest bound and Kalshi Eye receipt as latest bound.

    The shared Book.request field is the lower bound here, never a local REST poll.
    Round the bounds outwards, conservatively, to comparison milliseconds.
    """
    if sha256(path.read_bytes()).hexdigest() != SAMPLE_HASH:
        raise ValueError("Sample checksum mismatch")
    eligible, lags = [], []
    unpaired = empty = 0
    previous_venue = previous_receipt = 0
    with duckdb.connect() as db:
        db.read_parquet(str(path)).create_view("raw")
        rows, token, count, valid = db.execute(
            """
            SELECT count(*),min(token_id),count(distinct token_id),
                   countif((ticker=? AND series=? AND token_id IS NOT NULL AND is_snapshot
                            AND ts_recv >= ts_venue
                            AND ((side IN ('ask','bid') AND price IS NOT NULL AND size IS NOT NULL)
                             OR (side IS NULL AND price IS NULL AND size IS NULL))) IS TRUE)
            FROM raw LIMIT 1""",
            [SLUG, SLUG],
        ).fetchone()
        if rows != valid or count != 1 or not token.isdecimal():
            raise ValueError("Unexpected Kalshi Eye contract, clock or snapshot")
        cursor = db.execute("""
            SELECT epoch_us(min(ts_venue)), epoch_us(ts_recv), count(distinct ts_venue),countif(side IS NULL),
                   list([price,size] ORDER BY price) FILTER (WHERE side='ask'),
                   list([price,size] ORDER BY price DESC) FILTER (WHERE side='bid')
            FROM raw GROUP BY ts_recv ORDER BY ts_recv""")
        while batch := cursor.fetchmany(50):
            for venue, receipt, n, markers, asks, bids in batch:
                start, end = venue // 1000, (receipt + 999) // 1000
                if n != 1 or start <= previous_venue or end <= previous_receipt:
                    raise ValueError("Ambiguous message sequence")
                previous_venue, previous_receipt = start, end
                a, b = levels(asks), levels(bids)
                if markers and (a or b or markers != 1):
                    raise ValueError("Ambiguous empty record")
                if a and b and a[0][0] <= b[0][0]:
                    raise ValueError("Crossed sample")
                empty += markers
                unpaired += int(bool(a) != bool(b))
                lags.append((receipt - venue) / 1000)
                if START <= start <= end < END:
                    eligible.append(Book(start, end, SLUG, a, b))
    if not eligible:
        raise ValueError("No archived books within the contract")
    coverage = dict(
        level_rows=rows - empty,
        snapshots=len(lags),
        one_sided=unpaired,
        empty_books=empty,
        eligible_books=len(eligible),
        first_recorder_ms=eligible[0].receipt,
        last_recorder_ms=eligible[-1].receipt,
        median_venue_to_recorder_ms=median(lags),
        max_venue_to_recorder_ms=max(lags),
        max_receipt_gap_ms=max(
            (b.receipt - a.receipt for a, b in zip(eligible, eligible[1:])), default=None
        ),
    )
    return token, eligible, coverage


def available_at(book: Book, side: str, limit: Decimal) -> Decimal:
    """Down purchases at 1-p consume YES bids at p or higher."""
    return sum(
        (q for p, q in getattr(book, side) if (p <= limit if side == "asks" else p >= limit)), Decimal(0)
    )


def retention(books: list[Book]) -> dict:
    """Both purchase directions pooled. No carry across missing delayed messages."""
    venue = [b.request for b in books]
    received = [b.receipt for b in books]
    stats = {str(q): [] for q in SIZES}
    for t in range(START, END - 2000, 1000):
        i = bisect_right(received, t) - 1
        if i < 0 or t - venue[i] > 500 or not (books[i].asks and books[i].bids):
            continue
        due = t + DELAY
        j = bisect_left(venue, due)
        observed = (
            j < len(books)
            and received[j] <= due + 1000
            and all(x.asks and x.bids for x in books[i + 1 : j + 1])
        )
        for side in ("asks", "bids"):
            before = getattr(books[i], side)
            for q in SIZES:
                price, used = sweep(before, Decimal(q))
                if price is None:
                    continue
                limit = used[-1][0]
                remaining = None
                if observed:
                    available = available_at(books[j], side, limit)
                    remaining = float(min(available, q) / q)
                stats[str(q)].append(remaining)
    return {k: summarize(v) for k, v in stats.items()}


def robust(books: list[Book], primary: list[dict], alternate: list[dict]) -> dict:
    """Sensitivity for the very same isolated single-level fills under both clocks."""

    def matched(groups: list[dict]) -> set:
        confirmed = set()
        for g in groups:
            if g["status"] != "exact" or len(g["prints"]) != 1 or len(g["levels"]) != 1:
                continue
            p = g["prints"][0]
            event = Print(
                p["created_ms"],
                p["outcome"],
                p["direction"],
                amount(p["price"], price=True),
                amount(p["shares"]),
            )
            confirmed.add((event, amount(g["levels"][0]["yes_price"], price=True)))
        return confirmed

    both = matched(primary) & matched(alternate)
    known = same = available = 0
    received = [b.receipt for b in books]
    for event, price in both:
        target = event.at - DELAY
        i = bisect_right(received, target) - 1
        if i < 0 or target - books[i].request > 500 or not (books[i].asks and books[i].bids):
            continue
        known += 1
        depth = getattr(books[i], event.side)
        same += int(depth[0][0] == price and depth[0][1] >= event.shares)
        available += int(available_at(books[i], event.side, price) >= event.shares)
    return dict(
        same_trade_both_clocks=len(both),
        shares_both_clocks=float(sum(event.shares for event, _ in both)),
        known_before_delay=known,
        same_price_before_delay=same,
        at_limit_or_better_before_delay=available,
    )


def analyse(root: Path) -> dict:
    _, archive, coverage = books(root / "limitless_l2.parquet")
    raw = (root / "sample_prints.json").read_bytes()
    audit = json.loads(raw)
    if (
        audit["slug"] != SLUG
        or audit["sample_sha256"] != SAMPLE_HASH
        or audit["verified_yes"] is not True
        or audit["reference_btc_twap60"] is not True
    ):
        raise ValueError("Unverified trade source")
    prints = public_prints(audit)
    venue_only = [b._replace(receipt=b.request + 1) for b in archive]
    primary = bracket(SLUG, prints, archive, [], 0)
    alternate = bracket(SLUG, prints, venue_only, [], 0)
    return dict(
        slug=SLUG,
        sample_url=SAMPLE,
        events_url=LM + SLUG + "/events",
        sample_sha256=SAMPLE_HASH,
        print_audit_sha256=sha256(raw).hexdigest(),
        credit="Kalshi Eye free sample. Personal non-commercial research only.",
        scope="One November BTC 15m market outside the December run, no cross-venue execution test.",
        method="Primary uses Kalshi Eye receipt before createdAt and Limitless timestamp after it, "
        "within 1s. Venue-only ignores recorder latency. No sequence numbers in this sample.",
        retention_method="UTC seconds, both directions. Max starting age 500 ms, first venue update at or "
        "after delay, received no later than 1 s after due. Same limit, top eight only.",
        limitation="Displayed and replenished depth cannot establish personal fills or queue priority.",
        coverage=coverage,
        delay_ms=DELAY,
        retention=retention(archive),
        primary=summary(primary),
        venue_only=summary(alternate),
        robust_method="Same isolated single-level prints under both clocks. Check visible quantity "
        "at createdAt minus delay, using Kalshi Eye receipt and at most 500 ms venue age.",
        robust=robust(archive, primary, alternate),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    if parser.parse_args().fetch:
        with requests.Session() as s:
            s.trust_env = False
            capture(ROOT, s.get)
    result = analyse(ROOT)
    path = Path("data/results/updown_archive_depth.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, allow_nan=False, indent=2) + "\n", encoding="utf8")
    print(json.dumps(result["coverage"]))


if __name__ == "__main__":
    main()
