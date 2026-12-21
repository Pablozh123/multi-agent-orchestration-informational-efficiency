import sys
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import io
import json
import threading
import time

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import requests

from detail import ROOT, fair

API = "https://dl.pendulumflow.com/v3.1"
DATE = sys.argv[1] if __name__ == "__main__" else "2026-12-18"
COLUMNS = "market asset_id timestamp event_type best_bid best_ask bids asks price size side mirror_dropped recv_lag_ms row_ordinal fee_rate_bps transaction_hash old_tick_size new_tick_size".split()
MARKETS = {
    bytes.fromhex(m["conditionId"][2:]): m["slug"] for m in fair if m["volumeNum"]
}
TARGETS = pa.array(list(MARKETS), type=pa.binary())
LIMITER = threading.Lock()
LAST_REQUEST = 0.0


def get(url, headers=None, expected=200):
    global LAST_REQUEST
    for attempt in range(4):
        with LIMITER:
            time.sleep(max(0, 0.38 - (time.monotonic() - LAST_REQUEST)))
            LAST_REQUEST = time.monotonic()
        try:
            response = requests.get(url, headers=headers, timeout=(12, 60))
            if response.status_code == expected:
                return response.content
            if response.status_code not in (429, 500, 502, 503, 504):
                raise ValueError(
                    f"{response.status_code} for {url}, expected {expected}"
                )
        except requests.RequestException:
            if attempt == 3:
                raise
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"Retry limit for {url}")


class RangeFile(io.RawIOBase):
    def __init__(self, url, length):
        self.url, self.length = url, length
        self.position, self.cache_start = 0, 0
        self.cache = b""
        self.ranges = []

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=0):
        self.position = (0, self.position, self.length)[whence] + offset
        return self.position

    def fetch(self, start, end):
        raw = get(self.url, {"Range": f"bytes={start}-{end}"}, expected=206)
        if len(raw) != end - start + 1:
            raise ValueError(f"Incomplete byte range from {self.url}")
        self.ranges.append([start, end])
        return raw

    def read(self, size=-1):
        start = self.position
        end = self.length if size < 0 else min(self.length, start + size)
        if end <= start:
            return b""
        self.position = end
        if self.cache_start <= start and end <= self.cache_start + len(self.cache):
            return self.cache[start - self.cache_start : end - self.cache_start]
        return self.fetch(start, end - 1)

    def prefetch_group(self, group, columns):
        chunks = [group.column(i) for i in range(group.num_columns)]
        chunks = [c for c in chunks if c.path_in_schema.split(".")[0] in columns]
        starts = [
            min(
                x
                for x in (c.dictionary_page_offset, c.data_page_offset)
                if x is not None and x >= 0
            )
            for c in chunks
        ]
        self.cache_start = min(starts)
        self.cache = self.fetch(
            self.cache_start,
            max(s + c.total_compressed_size for s, c in zip(starts, chunks)) - 1,
        )


def encode(value):
    if isinstance(value, bytes):
        return "0x" + value.hex()
    if isinstance(value, datetime):
        return value.isoformat(timespec="milliseconds")
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(type(value).__name__)


def save(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=encode)
        + "\n",
        encoding="utf-8",
    )


def candidates(parquet, field, lower, upper):
    idx = next(
        i
        for i in range(parquet.metadata.num_columns)
        if parquet.metadata.schema.column(i).path == field
    )
    for i in range(parquet.num_row_groups):
        stats = parquet.metadata.row_group(i).column(idx).statistics
        if (
            not stats
            or not stats.has_min_max
            or stats.min <= upper
            and lower <= stats.max
        ):
            yield i


def records(base, file, prov, markets):
    source = RangeFile(base + file["file"], file["size"])
    parquet = pq.ParquetFile(source)
    rows = []
    targets = pa.array(markets, type=pa.binary())
    for group in candidates(parquet, "market", min(markets), max(markets)):

        def filter_by_market(tab):
            return pc.is_in(tab["market"], value_set=targets)

        ids = parquet.read_row_group(group, columns=["market"], use_threads=False)
        if not pc.any(filter_by_market(ids)).as_py():
            continue
        source.prefetch_group(parquet.metadata.row_group(group), COLUMNS)
        table = parquet.read_row_group(group, columns=COLUMNS, use_threads=False)
        rows.extend(table.filter(filter_by_market(table)).to_pylist())
    ranges = {file["file"]: source.ranges}
    if not rows:
        return rows, ranges
    wanted_ordinals = {r["row_ordinal"] for r in rows}
    wanted = pa.array(sorted(wanted_ordinals), type=pa.int64())
    source = RangeFile(base + prov["file"], prov["size"])
    parquet = pq.ParquetFile(source)
    print(base, file["file"], len(rows), "lean rows", flush=True)
    columns = ["row_ordinal", "sequence", "twin_seq_delta", "twin_recv_delta_ns"]
    if any(column not in parquet.schema_arrow.names for column in columns):
        raise ValueError(f"Unexpected provenance schema: {parquet.schema_arrow.names}")
    sequences = {}
    for group in candidates(
        parquet, "row_ordinal", min(wanted_ordinals), max(wanted_ordinals)
    ):
        stats = parquet.metadata.row_group(group).column(0).statistics
        if (
            parquet.metadata.schema.column(0).path == "row_ordinal"
            and stats
            and stats.has_min_max
        ):
            if not any(
                stats.min <= ordinal <= stats.max for ordinal in wanted_ordinals
            ):
                continue
        source.prefetch_group(parquet.metadata.row_group(group), columns)
        table = parquet.read_row_group(group, columns=columns, use_threads=False)
        sequences.update(
            (r.pop("row_ordinal"), r)
            for r in table.filter(
                pc.is_in(table["row_ordinal"], value_set=wanted)
            ).to_pylist()
        )
    if sequences.keys() != wanted_ordinals:
        raise ValueError("Missing provenance sequence")
    for row in rows:
        row.update(sequences[row["row_ordinal"]])
    ranges[prov["file"]] = source.ranges
    return rows, ranges


def read_hour(hour):
    stamp = f"{DATE}T{hour:02d}"
    local = ROOT / "archive" / stamp
    local.mkdir(parents=True, exist_ok=True)
    destination = local / "rows.json"
    if destination.exists():
        return
    base = f"{API}/{DATE}/{hour:02d}/"
    manifest_name = stamp + ".manifest.json"
    raw = get(base + manifest_name)
    (local / manifest_name).write_bytes(raw)
    manifest = json.loads(raw)
    index_name = f"{stamp}.x_market_index.{manifest['generation'][:8]}.parquet"
    index_data = get(base + index_name)
    index = pq.read_table(io.BytesIO(index_data))
    if json.loads(index.schema.metadata[b"manifest_sha256"]) != sha256(raw).hexdigest():
        raise ValueError("Market index does not match manifest")
    listings = index.filter(pc.is_in(index["market"], value_set=TARGETS)).to_pylist()
    rows, ranges = [], {}
    files = {item["file"]: item for item in manifest["files"]}
    for name in sorted({name for record in listings for name in record["files"]}):
        markets = [record["market"] for record in listings if name in record["files"]]
        part, slices = records(
            base,
            files[name],
            files[name.removesuffix(".parquet") + ".provenance.parquet"],
            markets,
        )
        rows.extend(part)
        ranges.update(slices)
    expected = Counter({r["market"]: r["rows"] for r in listings})
    if Counter(r["market"] for r in rows) != expected:
        raise ValueError(f"Collected counts differ from market index in {stamp}")
    save(
        destination,
        {
            "hour": stamp,
            "base": base,
            "fetched_utc": datetime.now(timezone.utc),
            "manifest_sha256": sha256(raw).hexdigest(),
            "index_name": index_name,
            "index_sha256": sha256(index_data).hexdigest(),
            "index_rows": listings,
            "ranges": ranges,
            "rows": rows,
        },
    )
    print(
        stamp,
        len(rows),
        {MARKETS[condition]: count for condition, count in expected.items()},
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("hours", type=int, nargs="+")
    args = parser.parse_args(sys.argv[2:])
    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(read_hour, args.hours))
