"""Convert the single PMData YES book into the two executable asks of a binary CLOB."""

from collections import Counter
from collections.abc import Iterator
from itertools import groupby
from operator import itemgetter

from operations.analysis.updown_pairs import ask, snapshots


def replace(side: dict, price: float, size: float) -> None:
    if not 0 < price < 1 or not 0 <= size < 1e12:
        raise ValueError("Invalid price level")
    if size:
        side[price] = size
    else:
        side.pop(price, None)


def levels(prices: list, sizes: list) -> dict:
    side = {}
    for p, q in zip(prices, sizes, strict=True):
        replace(side, p, q)
    if len(side) != len(prices):
        raise ValueError("Zero or duplicate book entry")
    return side


def archive_frames(rows: list, counts: Counter) -> Iterator:
    """One update per receipt/source timestamp, retaining the Parquet tie order."""
    bids, asks = {}, {}
    synced = False
    epoch = 0
    last = -1
    for (receipt, stamp), group in groupby(rows, itemgetter(0, 1)):
        if receipt < last:
            raise ValueError("Out of receipt order")
        last = receipt
        check = None
        for _, _, kind, ap, aq, bp, bq, p, q, side, ba, bb in group:
            if kind == "book":
                bids, asks = levels(bp, bq), levels(ap, aq)
                synced = True
                check = None
                counts["snapshots"] += 1
            elif kind == "price_change" and synced:
                if side not in ("BUY", "SELL"):
                    raise ValueError("Unknown book side")
                replace(bids if side == "BUY" else asks, p, q)
                check = (bb, ba)
                counts["deltas"] += 1
        if not synced:
            continue
        # A complete snapshot is needed to resume after an inconsistent update.
        best = (max(bids, default=0), min(asks, default=1))
        now = (receipt + 999) // 1000
        if (check is not None and check != best) or best[0] >= best[1]:
            synced = False
            epoch += 1
            counts["mismatches"] += 1
            yield now, epoch, [[token, 0, [], []] for token in ("up", "down")]
            continue
        a = [[k, asks[k]] for k in sorted(asks)[:8]]
        b = [[k, bids[k]] for k in sorted(bids, reverse=True)[:8]]
        ts = stamp // 1000
        yield (
            now,
            epoch,
            [
                ["up", ts, a, b],
                [
                    "down",
                    ts,
                    [[round(1 - p, 6), q] for p, q in b],
                    [[round(1 - p, 6), q] for p, q in a],
                ],
            ],
        )


def reconstruct(rows: list, start: int, counts: Counter) -> dict:
    """Timestamps in input rows are microseconds since the Unix epoch."""
    # Do not require data beyond a valid decision. snapshots stops at EOF.
    ticks = snapshots(archive_frames(rows, counts), counts, offset=0)
    return {
        t: quotes for t, quotes in ticks if 60000 <= t - start * 1000 < 63000 and quotes
    }


def priced(grid: dict, market: dict) -> dict:
    tape = {}
    for t, quotes in grid.items():
        tape[t] = {}
        for token, (now, offers, session, _, _, bid) in quotes.items():
            cost, limit = ask(market, offers, 10) or (None, None)
            tape[t][market[token]] = (cost, limit, session, None, now, offers, bid)
    return tape
