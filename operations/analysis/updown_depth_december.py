"""Known December 60-second TWAP controls. Local recordings and settlements only."""

from bisect import bisect_right
from collections import Counter
import json
from pathlib import Path

from operations.analysis.updown_cex_hedge import control_case, settled
from operations.analysis.updown_depth_filter import check, select
from operations.analysis.updown_impulse import rows
from operations.analysis.updown_pairs import ask, depth, eligible_blocks, snapshots
from operations.analysis.updown_pm_prints import SOURCE, digest
from operations.analysis.updown_size_books import WAITS
from operations.analysis.updown_size_inputs import live_signal
from operations.analysis.updown_sizes import report
from operations.analysis.updown_ten_repeat import DATA, HISTORY, HOUR

OUT = Path("data/results/updown_depth_december_20261220.json")
PERIODS = {
    "known": ("btc10_20261219", 1797723900, 1797731100),
    "repeat": ("btc10_check_20261220", HOUR, HOUR + 3600),
    "earlier_19": ("btc10_20261219", 1797716700, 1797723900),
    "earlier_18": HISTORY["dec18"],
    "earlier_18_last": HISTORY["dec18_last"],
}
DELAYS = tuple(t for t in WAITS if t % 50 == 0)


def books(path: Path, meta: dict, m: dict) -> dict:
    """Restrict decoding to the only interval usable for the decision and arrivals."""
    lo = m["start"] * 1000 + 60000
    frames = rows(path, meta, (lo - 100, lo + 4000))
    errors = [e[0] for e in meta["errors"]]
    tape = {}
    for t, quotes in snapshots(frames, Counter(), offset=0):
        if not lo <= t < lo + 3000:
            continue
        for token in (m["up"], m["down"]):
            if token not in quotes:
                continue
            received, offers, epoch, request, _, bid = quotes[token]
            if bisect_right(errors, t) != epoch:
                continue
            cost, cap = ask(m, offers, 10) or (None, None)
            tape.setdefault(t, {})[token] = (
                cost,
                cap,
                epoch,
                request,
                received,
                offers,
                bid,
            )
    return tape


def sample(root: Path, begin: int, end: int) -> tuple[list, list]:
    blocks = {}
    for stamp in eligible_blocks(root) or set():
        s = stamp // 300 * 300
        if begin <= s < end and s % 900:
            if s in blocks:
                raise ValueError("Duplicate capture")
            blocks[s] = stamp
    events, proofs = [], []
    for s in range(begin, end, 300):
        if not s % 900:
            continue
        proof = dict(start=s, status="missing_or_bad_clock")
        proofs.append(proof)
        if s not in blocks:
            continue
        b = str(blocks[s])
        path = root / "updown" / b / "btc.json"
        timing = root / "updown_timing" / (b + ".json")
        if not path.exists():
            continue
        data = json.loads(path.read_bytes())
        pm = data["pm"]
        slug = f"btc-updown-5m-{s}"
        (m,) = [v for v in data["markets"] if v["slug"] == slug]
        if (
            m["start"] != s
            or m["end"] != s + 300
            or m["up"] == m["down"]
            or m["source"] != SOURCE
            or "60-second" not in m["rules"]
            or m["rate"] != 0.05
            or m["minimum"] != 5
        ):
            raise ValueError("Wrong contract or TWAP regime")
        proof.update(manifest=digest(path), clock=digest(timing), book=pm["sha256"])
        if pm["capped"] or not pm["rows"] or m["received_ms"] > s * 1000 + 60000:
            proof["status"] = "incomplete_capture"
            continue
        m = dict(m, venue="pm")
        tape = books(path.with_suffix(".pm.gz"), pm, m)
        decision = control_case(tape, m)
        settlement = settled(root / "updown_limitless", m)
        if not settlement:
            proof["status"] = "unsettled"
            continue
        proof.update(status=decision["status"], settlement=settlement)
        if "t" not in decision:
            continue
        sig = live_signal(dict(decision=decision), tape, m)
        proof.update(
            t=sig["t"],
            side=sig["side"],
            cap=sig["cap"],
            depth=depth(sig["offers"], sig["cap"]),
        )
        events.append(
            dict(
                start=s, winner=settlement["winner"].lower(), rate=m["rate"], signal=sig
            )
        )
    return events, proofs


def compare(events: list) -> dict:
    chosen = select(events, 500)
    return dict(
        signals=len(events),
        selected=len(chosen),
        plain=report(events, 10, 200),
        sizes={str(n): report(chosen, n, 200) for n in (10, 25, 50, 100, 250, 500)},
    )


def analyse() -> dict:
    periods = {}
    records = []
    seen = set()
    for key, (folder, begin, end) in PERIODS.items():
        events, proofs = sample(DATA / folder / "extended/data/live", begin, end)
        for p in proofs:
            if p["start"] in seen:
                raise ValueError("Repeated scheduled market")
            seen.add(p["start"])
        records.extend(events)
        periods[key] = dict(
            folder=folder,
            begin=begin,
            end=end,
            scheduled=len(proofs),
            statuses=Counter(p["status"] for p in proofs),
            evidence=proofs,
            comparison=compare(events),
        )
    return dict(
        scope="Previously inspected December 5m offset markets. BTC/USD 60s TWAP. Known controls only. No own executions.",
        scheduled=len(seen),
        periods=periods,
        analysis=check(records, DELAYS),
    )


if __name__ == "__main__":
    result = analyse()
    OUT.write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf8"
    )
    print(result["analysis"]["filtered"]["10"]["200"])
