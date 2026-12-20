"""Offline BTC 10-share study. No external requests or order access."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import isclose
from pathlib import Path
from statistics import median

from operations.analysis.updown_confirmed import NETWORK, scan
from operations.analysis.updown_ordered_ten import first_ordered
from operations.analysis.updown_pairs import read_block, eligible_blocks
from operations.analysis.updown_prints import analyse as public_trades
from operations.analysis.updown_retention import retention, summarize
from operations.analysis.updown_ten import (
    N,
    START,
    compare,
    inspect_case,
    nearby,
    prior_size,
    split,
)

REPO = Path(__file__).resolve().parents[2]
BASE = REPO / "data/live/btc10_20261219"


def load(path: Path) -> dict:
    return json.loads(path.read_bytes())


def recording_blocks(
    stamps: list[int], preview: bool, begin: int = START, count: int = 48
) -> list[int]:
    a, b = split(stamps, begin, count)
    if not stamps or (not preview and len(a + b) != count):
        raise ValueError("Incomplete recording. Use --preview for partial diagnostics.")
    return a + b


def prior_books(root: Path, valid: set[int], groups: list[dict]) -> None:
    """Replay just the relevant REST blocks. Never join observations across blocks."""
    events = defaultdict(list)
    for group in groups:
        for trade in group["prints"]:
            if trade["direction"] == "Buy":
                events[trade["created_ms"] // 300000].append((group["slug"], trade))
    for stamp in valid:
        due = events.get(stamp // 300)
        if not due:
            continue
        tape, markets = defaultdict(dict), {}
        read_block(
            root / "updown_limitless/rest" / str(stamp) / "btc.json",
            "limitless",
            markets,
            {N: tape},
            {},
            0,
            isolate=True,
        )
        by_slug = {m["slug"]: m for m in markets.values()}
        for slug, event in due:
            if slug in by_slug:
                event["depth_before_delay"] = prior_size(tape, by_slug[slug], event)


def trade_bands(groups: list[dict]) -> dict:
    buys = [
        p["shares"]
        for group in groups
        for p in group["prints"]
        if p["direction"] == "Buy"
    ]
    large = [p for p in buys if p >= N]
    single = [
        g["prints"][0]
        for g in groups
        if g["status"] == "exact" and len(g["prints"]) == 1
    ]
    sized = [
        p
        for g in groups
        for p in g["prints"]
        if p["direction"] == "Buy" and p.get("depth_before_delay") is not None
    ]
    return dict(
        known_before_delay=len(sized),
        displayed_ge10_before_delay=sum(p["depth_before_delay"] >= N for p in sized),
        observed_ge10_and_displayed=sum(
            min(p["shares"], p["depth_before_delay"]) >= N for p in sized
        ),
        buys=len(buys),
        buys_ge10=len(large),
        largest_buy=max(buys, default=None),
        exact_single_buys_ge10=sum(
            p["direction"] == "Buy" and p["shares"] >= N for p in single
        ),
    )


def attach(
    case: dict, audit: dict, groups: list[dict], pm_audit: dict | None = None
) -> dict:
    pm = audit if pm_audit is None else pm_audit
    pm_slug = pm["slug"].replace("up-or-down", "updown").replace("-min-", "m-")
    slug = audit["slug"].replace("up-or-down", "updown").replace("-min-", "m-")
    if (
        slug != case.get("lm_market", case["market"])
        or pm_slug != case["market"]
        or pm["exact_tokens_and_source"] is not True
        or pm["pm_closed"] is not True
        or pm["pm"] not in ("Up", "Down")
        or audit["exact_tokens_and_source"] is not True
        or audit["market_status"] != "RESOLVED"
        or audit["pm_closed"] is not True
        or audit["total"] != len(audit["trades"])
        or any(audit[k] not in ("Up", "Down") for k in ("pm", "lm"))
        or sum(len(g["prints"]) for g in groups) != audit["total"]
        or any(g["slug"] != audit["slug"] for g in groups)
    ):
        raise ValueError("Incomplete or inconsistent market history")
    alone = net = None
    if "pm_cost" in case:
        alone = round(N * (pm["pm"] == case["side"].title()) - case["pm_cost"], 6)
        if case["status"] in ("pair", "partial"):
            net = round(
                alone
                + case["quantity"] * (audit["lm"] == case["hedge_side"])
                - case["dex_cost"],
                6,
            )
        elif case["status"] == "pm_only":
            net = alone
    return dict(
        case,
        matched_outcome=pm["pm"] == audit["lm"],
        pm_winner=pm["pm"],
        lm_winner=audit["lm"],
        first_leg_alone_usd=alone,
        settled_if_filled_usd=net,
        events_in_market=audit["total"],
        prints=nearby(
            groups,
            case["hedge_side"],
            case["dex_limit"],
            case["t"] + case["release_ms"],
        ),
    )


def delay_stress(cases: list[dict]) -> dict:
    stress = {}
    for ms in NETWORK:
        outcomes = [c["network_ms"][str(ms)] for c in cases]
        stress[ms] = dict(
            statuses=Counter(r[0] for r in outcomes),
            stress_usd=round(sum(r[1] for r in outcomes), 6) if outcomes else None,
        )
    return stress


def statistics(cases: list[dict]) -> dict:
    ordered = [c for c in cases if c["ordered_strikes"]]
    times = {"first_60s": [], "middle": [], "last_60s": []}
    for case in ordered:
        if case["t"] - case["start"] * 1000 < 60000:
            times["first_60s"].append(case)
        elif case["remaining_s"] <= 60:
            times["last_60s"].append(case)
        else:
            times["middle"].append(case)
    return dict(
        all=compare(cases),
        ordered=compare(ordered),
        ordered_time={k: compare(v) for k, v in times.items()},
        network_ms=delay_stress(cases),
        ordered_network_ms=delay_stress(ordered),
        by_duration={
            k: compare([c for c in cases if f"-{k}-" in c["market"]])
            for k in ("5m", "15m")
        },
    )


def replay(
    root: Path, stamps: set[int], alternatives: list | None = None
) -> tuple[list[dict], dict, dict]:
    seen, sources, records, depth = set(), {}, [], defaultdict(list)
    other_seen = set()
    for stamp in sorted(stamps):
        tape, markets = defaultdict(dict), {}
        for folder, venue in (("updown", "pm"), ("updown_limitless/rest", "limitless")):
            f = root / folder / str(stamp) / "btc.json"
            read_block(
                f, venue, markets, {N: tape}, sources, 0, isolate=venue == "limitless"
            )
        retention(tape, markets, N, depth)
        if alternatives is not None:
            alternatives.extend(
                dict(c, block=stamp) for c in first_ordered(tape, markets, other_seen)
            )
        by_slug = {
            m["external_slug"]: m for m in markets.values() if m["venue"] == "limitless"
        }
        pm = {m["slug"]: m for m in markets.values() if m["venue"] == "pm"}
        for event in scan(tape, markets, N, seen):
            slug = event["market"]
            p, d = pm[slug], by_slug[slug]
            c = inspect_case(event, tape, p, d)
            c.update(
                block=stamp,
                pm_strike=p["strike"],
                lm_strike=d["strike_text"],
                pm_rate=p["rate"],
                lm_rate=d["rate"],
                lm_hold_ms=d["delay_ms"],
            )
            c["network_ms"] = {str(k): v for k, v in c["network_ms"].items()}
            records.append(c)
        print(stamp, len(records), flush=True)
    inputs = {
        Path(k).relative_to(root).as_posix(): dict(
            manifest=v["sha256"],
            tape=v["tape_sha256"],
            rows=v["audit"]["frames"],
            capped=v["capped"],
        )
        for k, v in sources.items()
    }
    sizes = {k: summarize(v) for k, v in depth.items()}
    for row in sizes.values():
        row["full_pct_all"] = round(100 * row["full"] / row["starts"], 2)
    return records, inputs, sizes


def study(base: Path, preview: bool, begin: int = START, count: int = 48) -> dict:
    root = base / "extended/data/live"
    clock = {int(p.stem): load(p) for p in (root / "updown_timing").glob("*.json")}
    stamps = recording_blocks(list(clock), preview, begin, count)
    valid = eligible_blocks(root)
    if not valid or not valid.issubset(stamps):
        raise ValueError("Missing clock checks")
    # Decisions and their prices are fixed before any settlement or print is loaded.
    alternatives = []
    records, inputs, depth = replay(root, valid, alternatives)
    folder = root / "updown_limitless"
    trades = public_trades(folder)
    prior_books(root, valid, trades["groups"])
    groups = defaultdict(list)
    for g in trades["groups"]:
        groups[g["slug"]].append(g)
    results, summary = {}, {}
    for slug, metadata in trades["markets"].items():
        if metadata["audit"] != "complete":
            if not preview:
                raise ValueError(f"Pending settlement {slug}")
            continue
        audit = load(folder / f"{slug}.audit.json")
        external = slug.replace("up-or-down", "updown").replace("-min-", "m-")
        results[external] = audit
        summary[external] = dict(
            events=audit["total"],
            during=metadata["during_capture"],
            same_outcome=audit["pm"] == audit["lm"],
            available=metadata["eligible"],
            rejected=metadata["rejected"],
            **trade_bands(groups[slug]),
        )
    final, extra = [], []
    for c in records + alternatives:
        lm_market = c.get("lm_market", c["market"])
        if c["market"] not in results or lm_market not in results:
            if not preview:
                raise ValueError("Unsettled candidate")
            continue
        pm, audit = results[c["market"]], results[lm_market]
        if c["lm_strike"] != audit["lm_strike"] or not isclose(
            c["pm_strike"], pm["pm_strike"], rel_tol=1e-12
        ):
            raise ValueError("Settlement threshold changed")
        dest = extra if "variant" in c else final
        dest.append(attach(c, audit, groups[audit["slug"]], pm))
    if len({c["market"] for c in final}) != len(final):
        raise ValueError("Repeated market")
    residual = [abs(clock[t]["end_minus_anchor_ms"]) for t in valid]
    report = dict(
        preview=preview,
        protocol="docs/project/BTC10_LIVE_2026-12-19.md",
        start=begin,
        size=N,
        blocks=stamps,
        eligible=len(valid),
        excluded=sorted(set(stamps) - valid),
        recalibrations=sum(len(clock[t]["applied_probes"]) for t in valid),
        reserve_blocks=sum("reserve" in clock[t] for t in valid),
        median_residual_ms=median(residual),
        max_residual_ms=max(residual),
        max_wall_jump_ms=max(
            abs(
                clock[t]["wall_minus_anchor_end_ms"]
                - clock[t]["wall_minus_anchor_start_ms"]
            )
            for t in valid
        ),
        inputs=inputs,
        contracts=summary,
        contract_counts=Counter(s.split("-")[2] for s in results),
        matching_outcomes=sum(s["same_outcome"] for s in summary.values()),
        depth=depth,
        public=trades,
        buy_check=trade_bands(trades["groups"]),
        public_events=sum(s["events"] for s in summary.values()),
        captured_events=sum(s["during"] for s in summary.values()),
        pending_signals=len(records) - len(final),
        cases=final,
        alternatives={
            mode: dict(
                cases=[r for r in extra if r["variant"] == mode],
                overall=compare([r for r in extra if r["variant"] == mode]),
                halves=[
                    compare(
                        [
                            r
                            for r in extra
                            if r["variant"] == mode and r["block"] in part
                        ]
                    )
                    for part in split(stamps, begin, count)
                ],
            )
            for mode in ("same", "cross")
        },
        overall=statistics(final),
        halves=[
            statistics([r for r in final if r["block"] in part])
            for part in split(stamps, begin, count)
        ],
    )
    report["public"]["input_digest"] = sha256(
        json.dumps(trades.pop("hashes"), sort_keys=True).encode()
    ).hexdigest()
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    report = study(BASE, args.preview)
    dest = (
        BASE / "data/results/preview.json"
        if args.preview
        else REPO / "data/results/updown_ten_20261219.json"
    )
    dest.write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print(report["contract_counts"], report["overall"]["all"], flush=True)


if __name__ == "__main__":
    main()
