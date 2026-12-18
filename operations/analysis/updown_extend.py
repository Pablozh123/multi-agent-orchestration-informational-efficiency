"""Separate closing-window check. Preserve both inputs and force a new feed epoch."""

from bisect import bisect_right
import gzip
from hashlib import sha256
import json
from pathlib import Path
import shutil

from operations.analysis.updown_reclock import digest, write

SOURCE = Path("forward/data/live")
RESERVE = Path("data/live/reserve")
DEST = Path("extended/data/live")


def checked(root: Path) -> tuple[dict, list]:
    data = json.loads((root / "btc.json").read_bytes())
    meta = data["pm"]
    raw = (root / "btc.pm.prints").read_bytes()
    if (
        meta["prints_capped"]
        or meta["sha256"] != digest(root / "btc.pm.gz")
        or meta["prints_sha256"] != sha256(raw).hexdigest()
    ):
        raise ValueError("Incomplete raw feed")
    return data, json.loads(raw)


def append_tail(out: Path, tail: Path) -> dict:
    orig, prints = checked(out)
    extra, trades = checked(tail)

    def ids(d: dict) -> set:
        return {
            (m["slug"], m["up"], m["down"], m["source"], m["rate"])
            for m in d["markets"]
        }

    if ids(orig) != ids(extra):
        raise ValueError("Different contracts")
    book = out / "btc.pm.gz"
    meta, new = orig["pm"], extra["pm"]
    with gzip.open(book) as stream:
        cut = max((int(line.partition(b",")[0][1:]) for line in stream), default=0)
    cut = max(
        cut,
        prints[-1][0] if prints else 0,
        meta["errors"][-1][0] if meta["errors"] else 0,
    )
    errors = meta["errors"] + [[cut + 1, "Coverage", "Switched to independent reserve"]]
    errors.extend(x for x in new["errors"] if x[0] > cut)
    boundaries = [e[0] for e in errors]
    count, first = 0, None
    with (
        gzip.open(tail / "btc.pm.gz") as source,
        book.open("ab") as dest,
        gzip.GzipFile(
            filename="", fileobj=dest, mode="wb", mtime=0, compresslevel=1
        ) as target,
    ):
        for line in source:
            prefix, _, payload = line.split(b",", 2)
            t = int(prefix[1:])
            if t <= cut:
                continue
            first = t if first is None else first
            epoch = bisect_right(boundaries, t)
            target.write(prefix + b"," + str(epoch).encode() + b"," + payload)
            count += 1
    added = [[t, bisect_right(boundaries, t), e] for t, _, e in trades if t > cut]
    raw = json.dumps(prints + added, separators=(",", ":"), allow_nan=False).encode()
    (out / "btc.pm.prints").write_bytes(raw)
    meta.update(
        rows=meta["rows"] + count,
        errors=errors,
        capped=new["capped"] if count else meta["capped"],
        prints=len(prints) + len(added),
        sha256=digest(book),
        prints_sha256=sha256(raw).hexdigest(),
    )
    write(out / "btc.json", orig)
    return dict(
        cut_ms=cut,
        first_ms=first,
        extra_rows=count,
        extra_prints=len(added),
        tail_manifest=digest(tail / "btc.json"),
    )


def main() -> None:
    (DEST.parent / "results").mkdir(parents=True, exist_ok=True)
    for stamp in sorted((SOURCE / "updown_timing").glob("*.json")):
        target = DEST / "updown_timing" / stamp.name
        if target.exists():
            continue
        info = json.loads(stamp.read_bytes())
        for name in ("updown", "updown_limitless/rest"):
            src = SOURCE / name / stamp.stem
            shutil.copytree(src, DEST / name / stamp.stem, dirs_exist_ok=True)
        out = DEST / "updown" / stamp.stem
        tail = RESERVE / str(info["until"] - 300)
        probe = tail / "timing.json"
        if (
            probe.exists()
            and json.loads((out / "btc.json").read_bytes())["pm"]["capped"]
        ):
            clock = json.loads(probe.read_bytes())
            if (
                clock["until"] == info["until"]
                and abs(clock["end_minus_anchor_ms"]) <= 10
            ):
                info["reserve"] = dict(append_tail(out, tail), clock=clock)
                print(stamp.stem, info["reserve"]["extra_rows"], flush=True)
        write(target, info)
    for audit in (SOURCE / "updown_limitless").glob("*.audit.json"):
        shutil.copyfile(audit, DEST / "updown_limitless" / audit.name)


if __name__ == "__main__":
    main()
