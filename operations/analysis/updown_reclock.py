"""Replay monotonic receipts using only UTC checks available at the time.

Keep original tapes immutable. Exchange timestamps remain unchanged.
"""

from bisect import bisect_right
import gzip
from hashlib import file_digest, sha256
import json
import math
from pathlib import Path
from typing import Callable

LIVE = Path("data/live")
OUT = Path("forward/data/live")


def timeline(anchor: dict, probes: list[dict]) -> Callable[[int], int]:
    starts, steps, floors = [0], [0], [0]
    for check in sorted(probes, key=lambda p: p["available_ns"]):
        ref = check["anchor"]
        if ref["origin_ns"] < anchor["origin_ns"]:
            continue
        if ref["origin_ns"] > check["available_ns"]:
            raise ValueError("Reference acquired after publication")
        at = math.ceil(
            anchor["utc_ms"] + (check["available_ns"] - anchor["origin_ns"]) / 1e6
        )
        shift = round(
            ref["utc_ms"]
            - anchor["utc_ms"]
            - (ref["origin_ns"] - anchor["origin_ns"]) / 1e6
        )
        floors.append(max(floors[-1], at - 1 + steps[-1]))
        steps.append(shift)
        starts.append(at)

    def convert(ms: int) -> int:
        i = bisect_right(starts, ms) - 1
        return max(floors[i], ms + steps[i])

    return convert


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def rewrite(
    path: Path, dest: Path, meta: dict, convert: Callable, end: int, rest: bool
) -> None:
    if digest(path) != meta["sha256"]:
        raise ValueError("Tape hash mismatch")
    count = total = last = 0
    # Gzip timestamps must not change the digest of the offline reconstruction.
    with (
        gzip.open(path) as stream,
        dest.open("wb") as target,
        gzip.GzipFile(
            filename="", fileobj=target, mode="wb", compresslevel=1, mtime=0
        ) as output,
    ):
        for total, line in enumerate(stream, 1):
            prefix, _, payload = line.partition(b",")
            t = convert(int(prefix[1:]))
            if t < last:
                raise ValueError("Nonmonotone receive clock")
            last = t
            if t >= end:
                continue
            if rest:
                row = json.loads(line)
                row[0] = t
                for quote in row[2]:
                    quote[4], quote[5] = convert(quote[4]), convert(quote[5])
                output.write(json.dumps(row, separators=(",", ":")).encode() + b"\n")
            else:
                output.write(b"[" + str(t).encode() + b"," + payload)
            count += 1
    if total != meta["rows"]:
        raise ValueError("Wrong number of records")
    meta.update(rows=count, sha256=digest(dest))
    for err in meta["errors"]:
        err[0] = convert(err[0])


def write(path: Path, data: dict) -> None:
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def materialize(path: Path, checks: list[dict]) -> None:
    dest = OUT / "updown_timing" / path.name
    if dest.exists():
        return
    info = json.loads(path.read_bytes())
    start, end = info["start"], info["until"] * 1000
    anchor = info["anchor"]
    upper = anchor["origin_ns"] + (end - anchor["utc_ms"]) * 1e6
    points = [c for c in checks if anchor["origin_ns"] <= c["available_ns"] < upper]
    convert = timeline(anchor, points)
    delta = convert(end) - end
    info.update(
        raw_check_ms=info["end_minus_anchor_ms"],
        applied_ms=delta,
        applied_probes=points,
        input_sha256=digest(path),
        inputs={},
    )
    if info["raw_check_ms"] is not None:
        info["end_minus_anchor_ms"] -= delta
    info["wall_minus_anchor_end_ms"] -= delta
    for folder, venue in (("updown", "pm"), ("updown_limitless/rest", "limitless")):
        rel = Path(folder) / str(start) / "btc.json"
        source, target = LIVE / rel, OUT / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        info["inputs"][venue] = digest(source)
        obj = json.loads(source.read_bytes())
        for m in obj["markets"]:
            for k in ("strike_at", "received_ms"):
                if k in m:
                    m[k] = convert(m[k])
        meta = obj[venue]
        ext = f".{venue}.gz"
        rewrite(
            source.with_suffix(ext),
            target.with_suffix(ext),
            meta,
            convert,
            end,
            venue == "limitless",
        )
        if venue == "pm":
            obj.pop("cex", None)
            raw = source.with_suffix(".pm.prints").read_bytes()
            if sha256(raw).hexdigest() != meta["prints_sha256"]:
                raise ValueError("Trade hash mismatch")
            prints = [
                [convert(t), epoch, e]
                for t, epoch, e in json.loads(raw)
                if convert(t) < end
            ]
            encoded = json.dumps(prints, separators=(",", ":")).encode()
            target.with_suffix(".pm.prints").write_bytes(encoded)
            meta.update(prints=len(prints), prints_sha256=sha256(encoded).hexdigest())
        write(target, obj)
    write(dest, info)
    print(
        start,
        len(points),
        info["raw_check_ms"],
        info["end_minus_anchor_ms"],
        flush=True,
    )


def main() -> None:
    (OUT.parent / "results").mkdir(parents=True, exist_ok=True)
    root = LIVE / "updown_timing"
    checks = [
        json.loads(p.read_bytes()) for p in sorted((root / "live").glob("*.json"))
    ]
    for path in sorted(root.glob("*.json")):
        materialize(path, checks)
    for path in (LIVE / "updown_limitless").glob("*.audit.json"):
        # Only settlement and public trades are used. The raw receipt bounds remain unchanged.
        (OUT / "updown_limitless" / path.name).write_bytes(path.read_bytes())


if __name__ == "__main__":
    main()
