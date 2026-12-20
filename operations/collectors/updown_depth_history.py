"""Pinned August 8 to 13 archive. Keep inconsistent resolutions outside the replay."""

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import pyarrow.parquet as pq

from operations.collectors import updown_offset_history as archive
from operations.collectors import updown_offset_contracts as gamma
from operations.collectors import updown_size_history as sizing

ROOT = Path("data/live/btc_depth_history")
SOURCE = gamma.SOURCE30
DAYS = range(8, 14)
BEGIN = int(datetime(2026, 8, DAYS.start, tzinfo=timezone.utc).timestamp())
STARTS = tuple(s for s in range(BEGIN, BEGIN + len(DAYS) * 86400, 300) if s % 900)
FILES = {
    archive.MARKETS: archive.FILES[archive.MARKETS],
    "l2/date=2026-08-08/part-0.parquet": (
        253414702,
        "1c7f209ee792c8cfbb85e1876c88f4ded871e15a02b58ed9cc41e460fbc8a320",
    ),
    "l2/date=2026-08-09/part-0.parquet": (
        254061538,
        "e248685661834d3788c53f108c746c22c4a5b49e6f88e3ab1652eb61bde3f0a7",
    ),
    "l2/date=2026-08-10/part-0.parquet": (
        381452495,
        "27111ad8c5d20dca7bf6ca80ce2eff49759d2d27ac6a902112436aaeb4884630",
    ),
    "l2/date=2026-08-11/part-0.parquet": (
        347687237,
        "a9e989619ab6f4e434e60be150640fd46ca3ab0c89914d3ef7a6806036f9f60f",
    ),
    "l2/date=2026-08-12/part-0.parquet": (
        342730638,
        "1ad2f2a94db3903aa074e3086e1f8dfb1d09aa392e5d1c4ec91bc006a5a628a9",
    ),
    "l2/date=2026-08-13/part-0.parquet": (
        319768769,
        "8412972e8d12b8aebc5f5be19d4709c2742a235672555e8e1d9007727de441fc",
    ),
    "trades/date=2026-08-08/part-0.parquet": (
        4601919,
        "cee0b7c1cf15e7ab05c7310becef489636c7bf883d347427629793827827ba72",
    ),
    "trades/date=2026-08-09/part-0.parquet": (
        4605184,
        "1e69b3899c2e6e1bb6cf8fc39cf03bc3918d81b19f00a8697961670af58cfd92",
    ),
    "trades/date=2026-08-10/part-0.parquet": (
        5615396,
        "aaae769c3b299f67b73fd6be0b976284a01214718a42f524fff8b524b9392b63",
    ),
    "trades/date=2026-08-11/part-0.parquet": (
        5250985,
        "a16638b46994d7dcba71670871e5fe7d878b720ad1ba31612715765a88860cae",
    ),
    "trades/date=2026-08-12/part-0.parquet": (
        4938503,
        "4ab754082d6a39a53ea8c3daf5952b9449f95678244f69876cde898f6139039f",
    ),
    "trades/date=2026-08-13/part-0.parquet": (
        4502952,
        "c1dfeea9e1c5c527e9ae6f7ff0443cc6d9e7491ebe15d91d3c261a43acc3b9f0",
    ),
}


def download() -> None:
    archive.download_to(ROOT, DAYS, FILES)


def market(s: int, *, root: Path = ROOT) -> dict:
    if (root / "issues30" / f"{s}.json").exists():
        raise ValueError("Excluded historical contract")
    c = sizing.read_market(s, root / "contracts30", STARTS, SOURCE)
    gamma.control_rules(s, c["source"], c["rules"])
    return c


def check(s: int, archive_winner: str | None, root: Path = ROOT) -> str:
    if (root / "issues30" / f"{s}.json").exists():
        return "excluded"
    c = market(s, root=root)
    if (
        archive_winner is not None
        and archive_winner != {"Up": "yes", "Down": "no"}[c["winner"]]
    ):
        return gamma.exclude(
            root / "issues30", s, "Archive outcome conflicts with Gamma", c["sha256"]
        )
    return "verified"


def contracts() -> None:
    gamma.capture(
        ROOT / "contracts30", STARTS, issues=ROOT / "issues30", control30=True
    )
    roster = pq.read_table(
        ROOT / archive.MARKETS, columns=["start_time", "winning_outcome"]
    )
    labels = {
        int(r["start_time"].timestamp()): r["winning_outcome"]
        for r in roster.to_pylist()
    }
    print(dict(Counter(check(s, labels[s]) for s in STARTS)))


if __name__ == "__main__":
    download()
    contracts()
