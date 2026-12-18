"""Fixed one-second grid for displayed ask depth remaining at the initial limit."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path

from operations.analysis.updown_pairs import SIZES, delayed, depth, read_block

ROOT = Path("data/live")


def timing(meta: dict) -> dict:
    if meta["until"] != meta["start"] // 300 * 300 + 300:
        raise ValueError("Inconsistent UTC boundaries")
    end = meta["end_minus_anchor_ms"]
    return dict(valid=end is not None and abs(end) <= 10, correction_end_ms=end,
                wall_change_ms=meta["wall_minus_anchor_end_ms"] - meta["wall_minus_anchor_start_ms"],
                start=meta["start"], offsets=meta["offsets"])


def retention(tape: dict, markets: dict, size: int, out: dict) -> None:
    """Conditional on a visible size. Unobserved or disconnected books stay missing."""
    for tick, quotes in tape.items():
        if tick % 1000:
            continue
        for token, first in quotes.items():
            m = markets[token]
            if first[0] is None or tick + 2000 >= m["end"] * 1000:
                continue
            venue = m["venue"]
            delay = 200 if venue == "pm" else m["delay_ms"] + 50
            _, quote = delayed(tape, tick, token, delay)
            qty = min(depth(quote[5], first[1]), size) / size if quote else None
            key = f"{venue}_{(m['end'] - m['start']) // 60}m_{size}"
            out[key].append(qty)


def summarize(values: list) -> dict:
    observed = [v for v in values if v is not None]
    full = observed.count(1)
    n = len(observed)
    return dict(starts=len(values), known=n, full=full,
                partial=sum(0 < v < 1 for v in observed), unknown=len(values)-n,
                full_pct_known=round(100 * full / n, 2) if n else None,
                pct_quantity_known=round(100 * sum(observed) / n, 2) if n else None,
                pct_quantity_all=round(100 * sum(observed) / len(values), 2) if values else None)


def block(path: Path) -> tuple[dict, dict]:
    raw = path.read_bytes()
    info = timing(json.loads(raw))
    if str(info["start"]) != path.stem:
        raise ValueError("Timing metadata from a different block")
    info.update(sha256=sha256(raw).hexdigest(), observations={}, sources={})
    if not info["valid"]:
        return info, {}
    tape, markets = {q: defaultdict(dict) for q in SIZES}, {}
    stats = defaultdict(list)
    for subdir, venue in [("updown", "pm"), ("updown_limitless/rest", "limitless")]:
        file = ROOT / subdir / path.stem / "btc.json"
        read_block(file, venue, markets, tape, info["sources"], 0)
    for q in SIZES:
        retention(tape[q], markets, q, stats)
    info["observations"] = {k: summarize(v) for k, v in stats.items()}
    return info, stats


def main() -> None:
    combined = defaultdict(list)
    records = []
    for stamp in sorted((ROOT / "updown_timing").glob("*.json")):
        info, observations = block(stamp)
        records.append(info)
        for k, v in observations.items():
            combined[k].extend(v)
        print(stamp.stem, info["valid"], info["correction_end_ms"], flush=True)
    result = dict(blocks=records, summary={k: summarize(v) for k,v in combined.items()})
    Path("data/results/updown_retention.json").write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")


if __name__ == "__main__":
    main()
