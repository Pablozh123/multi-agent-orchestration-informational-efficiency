"""Anonymous, pinned BTC 5m archive for four UTC dates. No trading or outcome analysis."""

import json
import re
import shutil
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import requests

from operations.analysis.updown_reclock import digest

ROOT = Path("data/live/btc500_history")
SOURCE = "https://huggingface.co/datasets/mileswangs/polymarket-btc-updown-5m-orderbook-tick-data"
REVISION = "f846bf0a142e3697b463b28f327542d315ea0d7f"
MAX_BYTES = 2_800_000_000
MARKETS = "markets.parquet"
DAYS = range(18, 22)
FILES = {
    MARKETS: (
        121296,
        "e34be93ea420100cb350918863524127c5e16ab37578655e04c929a4a2e431d1",
    ),
    "l2/date=2026-08-18/part-0.parquet": (
        347595492,
        "39f60c8c0c2df9197d9064605e900debc8d656ea0f8d2ee3086be3c43be66987",
    ),
    "l2/date=2026-08-19/part-0.parquet": (
        368146245,
        "a3da9b9594117c996181c5e3703b02b4fcb3db2cde154c3e355bb5f14aeec79e",
    ),
    "l2/date=2026-08-20/part-0.parquet": (
        480091091,
        "0733f0b2d5e3cae2df74e64dda06b4c709c5be061a16dbc617c40e4b9b0196c5",
    ),
    "l2/date=2026-08-21/part-0.parquet": (
        532112351,
        "4b8100508cb3ce07543170c0945e9679b725684c07b45108159791407006b359",
    ),
    "trades/date=2026-08-18/part-0.parquet": (
        5332709,
        "fda4423f06cdca8c600c1f8ebea4a3a8e8aa9c6dc1ab09d1976bdc55d36d7119",
    ),
    "trades/date=2026-08-19/part-0.parquet": (
        6026816,
        "66efcbe9378301cfed374c2fa2a21ee4cb3836b6cc3e67970bec76f3f0687243",
    ),
    "trades/date=2026-08-20/part-0.parquet": (
        6817251,
        "7776fe884d984d9e259fe0e805c5d4ba96f0a79941b2230d6e099238d7adc19f",
    ),
    "trades/date=2026-08-21/part-0.parquet": (
        7341662,
        "a684d2846a42f12286a45466e5bf7770b4651c456d89e5630871cf7cc171ce9c",
    ),
}
COMMON = {"market_slug", "event_type", "timestamp", "local_timestamp"}
REQUIRED = COMMON | {
    "ask_prices",
    "ask_sizes",
    "bid_prices",
    "bid_sizes",
    "best_bid",
    "best_ask",
    "pc_price",
    "pc_size",
    "pc_side",
    "new_tick_size",
    "winning_outcome",
}
TRADE_COLUMNS = COMMON | {"outcome", "price", "size", "side"}


def _request(client: requests.Session, name: str, part: Path, size: int) -> None:
    start = part.stat().st_size if part.exists() else 0
    if start >= size:
        return
    options = dict(
        headers={"Range": f"bytes={start}-{size - 1}", "Accept-Encoding": "identity"},
        timeout=(8, 45),
        allow_redirects=False,
        stream=True,
    )
    with client.get(f"{SOURCE}/resolve/main/{name}", **options) as r:
        if (
            r.status_code != 302
            or r.headers.get("X-Repo-Commit") != REVISION
            or r.headers.get("X-Linked-Size") != str(size)
        ):
            raise ValueError(
                f"Unexpected archive revision or size: HTTP {r.status_code}"
            )
        url = r.headers.get("Location", "")
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc != "us.aws.cdn.hf.co":
            raise ValueError("Unapproved download host")
    with client.get(url, **options) as r:
        if r.status_code == 206:
            if r.headers.get("Content-Range") != f"bytes {start}-{size - 1}/{size}":
                raise ValueError("Inconsistent byte range")
        elif r.status_code != 200 or start:
            raise ValueError(f"Download failed: HTTP {r.status_code}")
        if int(r.headers.get("Content-Length", size - start)) != size - start:
            raise ValueError("Unexpected content length")
        with part.open("ab") as dest:
            for chunk in r.iter_content(1024 * 1024):
                if dest.tell() + len(chunk) > size:
                    raise ValueError("Download exceeds its limit")
                dest.write(chunk)


def fetch(client: requests.Session, name: str, root: Path, files: dict = FILES) -> Path:
    if name not in files or (
        name != MARKETS
        and not re.fullmatch(
            r"(?:l2|trades)/date=2026-08-(?:0[89]|1[0-9]|2[01])/part-0\.parquet", name
        )
    ):
        raise ValueError("Unexpected archive path")
    size, expected = files[name]
    path = root / name
    part = path.with_suffix(".partial")
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        for _ in range(3):
            try:
                _request(client, name, part, size)
            except requests.RequestException:
                continue
            if part.stat().st_size >= size:
                break
    candidate = path if path.exists() else part
    if (
        not candidate.exists()
        or candidate.stat().st_size != size
        or digest(candidate) != expected
    ):
        raise ValueError(f"Missing or corrupt file: {name}")
    if candidate == part:
        part.replace(path)
    return path


def select_markets(table: pa.Table, days: range = DAYS) -> pa.Table:
    start = datetime(2026, 8, days.start, tzinfo=timezone.utc)
    expected = {start + timedelta(minutes=5 * i) for i in range(288 * len(days))}
    indices = []
    columns = table.select(
        ["market_slug", "start_time", "end_time", "l2_rows"]
    ).to_pylist()
    for i, row in enumerate(columns):
        t = row["start_time"]
        if not start <= t < start + timedelta(days=len(days)):
            continue
        if (
            t not in expected
            or row["market_slug"] != f"btc-updown-5m-{int(t.timestamp())}"
            or row["end_time"] != t + timedelta(minutes=5)
            or row["l2_rows"] < 0
        ):
            raise ValueError("Inconsistent five-minute metadata")
        expected.remove(t)
        indices.append(i)
    if expected:
        raise ValueError("Incomplete UTC market roster")
    return table.take(indices)


def validate_day(path: Path, expected: dict[str, int], trades: bool = False) -> int:
    """Check public schema and row counts by slug. Read no prices or resolutions."""
    with pq.ParquetFile(path) as file:
        schema = file.schema_arrow
        required = TRADE_COLUMNS if trades else REQUIRED
        if not required.issubset(schema.names) or any(
            schema.field(k).type != pa.timestamp("us")
            for k in ("timestamp", "local_timestamp")
        ):
            raise ValueError("Inconsistent market event schema")
        counts = Counter()
        for batch in file.iter_batches(columns=["market_slug"], batch_size=200000):
            for item in pc.value_counts(batch.column(0)).to_pylist():
                counts[item["values"]] += item["counts"]
        if (
            not counts
            or counts.keys() - expected.keys()
            or (not trades and counts != Counter(expected))
        ):
            raise ValueError("Unexpected daily market roster or row counts")
        return counts.total()


def download() -> None:
    download_to(ROOT, DAYS, FILES)


def download_to(root: Path, days: range, files: dict) -> None:
    root.mkdir(parents=True, exist_ok=True)
    total = sum(size for size, _ in files.values())
    if total > MAX_BYTES or shutil.disk_usage(root).free < total + 500_000_000:
        raise OSError("Insufficient disk or download budget")
    with requests.Session() as client:
        client.trust_env = False
        with TemporaryDirectory(dir=root) as tmp:
            raw = fetch(client, MARKETS, Path(tmp), files)
            subset = select_markets(pq.read_table(raw), days)
            dest = root / MARKETS
            pq.write_table(subset, dest.with_suffix(".partial"), compression="zstd")
            dest.with_suffix(".partial").replace(dest)
        manifest = dict(
            source=SOURCE,
            revision=REVISION,
            source_bytes=total,
            market_rows=subset.num_rows,
            source_markets_sha256=files[MARKETS][1],
            markets_sha256=digest(dest),
            files={},
        )
        roster = subset.select(["start_time", "market_slug", "l2_rows"]).to_pylist()
        for day in days:
            expected = {
                row["market_slug"]: row["l2_rows"]
                for row in roster
                if row["start_time"].day == day
            }
            for kind in ("l2", "trades"):
                name = f"{kind}/date=2026-08-{day:02}/part-0.parquet"
                path = fetch(client, name, root, files)
                rows = validate_day(path, expected, kind == "trades")
                manifest["files"][name] = dict(
                    rows=rows, bytes=files[name][0], sha256=files[name][1]
                )
                print("verified", name, rows, flush=True)
    path = root / "manifest.json"
    path.with_suffix(".tmp").write_text(json.dumps(manifest, indent=2, allow_nan=False))
    path.with_suffix(".tmp").replace(path)


if __name__ == "__main__":
    download()
