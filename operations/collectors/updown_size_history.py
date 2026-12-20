"""Earlier BTC 5m sample with pinned files and only non-quarter-hour contracts."""

import json
from datetime import datetime, timezone
from pathlib import Path

from operations.collectors import updown_offset_history as archive
from operations.collectors import updown_offset_contracts as gamma

ROOT = Path("data/live/btc_size_history")
DAYS = range(14, 18)
BEGIN = int(datetime(2026, 8, DAYS.start, tzinfo=timezone.utc).timestamp())
STARTS = tuple(s for s in range(BEGIN, BEGIN + len(DAYS) * 86400, 300) if s % 900)
FILES = {
    archive.MARKETS: archive.FILES[archive.MARKETS],
    "l2/date=2026-08-14/part-0.parquet": (
        351917144,
        "cb957b7c171f85ffbedcb07a5dd450be50796a43ace4bd3256bb9a17c7ebb57f",
    ),
    "l2/date=2026-08-15/part-0.parquet": (
        262305263,
        "8d2b4caf38edead148c7c3c2e2ba2834bbfed962ea37215ae6e6d48062a23861",
    ),
    "l2/date=2026-08-16/part-0.parquet": (
        289783319,
        "cb5027f401cdb08867386c7aa6a54f943ed916a77b910123dbb1db8fc92cfdfc",
    ),
    "l2/date=2026-08-17/part-0.parquet": (
        365358252,
        "2b51f5d3d4ac6cbf0f626c5c266ed9c605a0dd20961ba952e037dadbec87229e",
    ),
    "trades/date=2026-08-14/part-0.parquet": (
        4810653,
        "e0dd72fa8b147a1643fec2a68ebfb2e4df9e52fb4238f53715f00081f77e5511",
    ),
    "trades/date=2026-08-15/part-0.parquet": (
        4155340,
        "9799e312aaa203abc000cbebe0020eafeefe09595241dc313b9511a279bf6af9",
    ),
    "trades/date=2026-08-16/part-0.parquet": (
        4300402,
        "59650b9622f7762a7aac0d4b8ccece30d7d4636ed63da5d58217f3927e649093",
    ),
    "trades/date=2026-08-17/part-0.parquet": (
        5135040,
        "c49534cb036e3ec249b4bafc2a0ae90ec6e2b9e6bbc71468c48f3bfe87d1d8a0",
    ),
}


def market(s: int, *, root: Path = ROOT) -> dict:
    return read_market(s, root / "contracts", STARTS, gamma.SOURCE)


def read_market(s: int, folder: Path, starts: tuple[int, ...], source: str) -> dict:
    if type(s) is not int or s not in starts:
        raise ValueError("Outside fixed size study")
    c = json.loads((folder / f"{s}.json").read_bytes())
    if (
        c["slug"] != f"btc-updown-5m-{s}"
        or c["start"] != s
        or c["end"] != s + 300
        or c["up"] == c["down"]
        or c["minimum"] != 5
        or c["source"] != source
        or not 0 < c["rate"] < 1
        or c["fee_schedule"]["exponent"] != 1
        or c["resolution"] != "resolved"
        or not c["fees_enabled"]
    ):
        raise ValueError("Unverified historical contract")
    return c


def download() -> None:
    archive.download_to(ROOT, DAYS, FILES)


def contracts() -> None:
    gamma.capture(ROOT / "contracts", STARTS)
    for s in STARTS:
        market(s)


if __name__ == "__main__":
    download()
    contracts()
