"""Reprice frozen BTC lead/lag paper fills without changing execution or selection.

The original replay summed q*r*p*(1-p) across all consumed levels and rounded
once per leg. Scaling those archived fees keeps the depth curve, unlike applying
the formula to VWAP. Per leg the discrepancy to recomputing and rounding to
five decimals is bounded by (1 + 5/7) * 0.000005 USD in this model.
"""

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from hashlib import sha256
import json
from math import isclose
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT.parent / "prediction-market-terminal/outputs/chainlink_twap_paper"
INDEX = {
    "20261014": ("aggregate.json", "43a0157bca6c66a4b5c4c1dd455ffb3e1902a7d6878750a0f598231ae8a74fd1"),
    "20261020": ("comparison.json", "33faa93fc45a57cf1fb89300ff2ed1b08cb15d6ef4dac70b37ead6fe2a454e97"),
}
BANDS = (30, 60, 120, 300, 900)
SCALE = 5 / 7


def checked_json(path: Path, digest: str) -> dict:
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"SHA-256 mismatch: {path.name}")
    return json.loads(data)


def expiry_band(seconds: float) -> int:
    """Inclusive upper endpoint in seconds at the signal, before the entry lag."""
    if not 0 < seconds <= 900:
        raise ValueError("Invalid time to expiry")
    return next(bound for bound in BANDS if seconds <= bound)


def intervals(reports: list[dict]) -> dict[str, str]:
    """Market labels only. Resolve shared expiries conservatively across signals."""
    possible = defaultdict(lambda: {300, 900})
    for report in reports:
        slugs = report["metadata"]["manifest"]["markets"]
        for s in report["arms"]["baseline"]["signals"]:
            seconds = s["features"]["seconds_to_close"]
            end = seconds + s["wall_ns"] / 1e9
            start = report["references"][s["signal_id"]].get("start_observed_ms")
            possible[s["market_id"]] &= {
                dt for dt in (300, 900)
                if 0 < seconds <= dt and end == int(end)
                and f"btc-updown-{dt // 60}m-{int(end) - dt}" in slugs
                and (start is None or start == (end - dt) * 1000)
            }
    if not all(possible.values()):
        raise ValueError("Inconsistent market interval")
    return {mid: f"{min(values) // 60}m" if len(values) == 1 else "unknown"
            for mid, values in possible.items()}


def validate_trade(signal: dict, trade: dict, delay_ms: int) -> None:
    if (signal["fee_rate"] != 0.07 or trade["shares"] != 10
            or trade["market_id"] != signal["market_id"]
            or trade["entry_t_ns"] - signal["t_ns"] != delay_ms * 1_000_000
            or not isclose(trade["entry_gross"], 10 * trade["entry_vwap"])):
        raise ValueError("Unexpected entry")
    if trade["status"] == "closed":
        pnl = 10 * trade["exit_vwap"] - trade["entry_gross"] - trade["entry_fee"] - trade["exit_fee"]
        if (trade["exit_t_ns"] - trade["entry_t_ns"] != (5000 + delay_ms) * 1_000_000
                or not isclose(pnl, trade["net_pnl"], abs_tol=1e-9)):
            raise ValueError("Unexpected exit")
    elif (trade["status"] not in {"open", "open_missing_exit_book"}
          or any(trade[k] is not None for k in ("exit_fee", "exit_vwap", "exit_t_ns", "net_pnl"))):
        raise ValueError("Unexpected open trade")


def summarize(trades: list[dict]) -> dict:
    blocks = defaultdict(float)
    closed = 0
    historical = fees = open_fees = open_gross = 0.0
    for t in trades:
        if t["net_pnl"] is None:
            open_fees += t["entry_fee"]
            open_gross += t["entry_gross"]
            blocks[t["block"]] -= t["entry_gross"] + SCALE * t["entry_fee"]
        else:
            closed += 1
            historical += t["net_pnl"]
            cost = t["entry_fee"] + t["exit_fee"]
            fees += cost
            blocks[t["block"]] += t["net_pnl"] + (1 - SCALE) * cost
    legs = len(trades) + closed
    floor = sum(blocks.values())
    results = {
        "closed": closed, "open": len(trades) - closed,
        "historical_net_closed": historical, "historical_fees_closed": fees,
        "historical_floor": historical - open_gross - open_fees,
        "fees_5pct_closed": fees * SCALE, "net_5pct_closed": historical + (1 - SCALE) * fees,
        "open_cost_5pct": open_gross + SCALE * open_fees, "floor_5pct": floor,
        "active_blocks": len(blocks), "positive_floor_blocks": sum(p > 0 for p in blocks.values()),
        "floor_without_best_active_block": floor - max(blocks.values(), default=0),
        "floor_extra_half_cent_per_share_per_leg": floor - legs * 10 * 0.005,
        "fee_rounding_error_bound_usd": legs * 0.000009,
    }
    return {k: round(v, 6) for k, v in results.items()}


def check_baseline(result: dict, archive: dict) -> None:
    """Reconcile with separately archived totals, including fees on open positions."""
    for key, original in (
        ("closed", "closed_trades"), ("open", "open_positions"),
        ("historical_net_closed", "realized_pnl"), ("historical_floor", "floor_pnl"),
    ):
        if not isclose(result[key], archive[original], abs_tol=1e-6):
            raise ValueError(f"Baseline mismatch: {original}")
    expected = archive["floor_pnl"] + (1 - SCALE) * archive["fees_paid"]
    if not isclose(result["floor_5pct"], expected, abs_tol=1e-6):
        raise ValueError("Baseline mismatch: fees_paid")


def analyze(stamp: str) -> dict:
    directory = ARCHIVE / f"analysis_{stamp}"
    name, digest = INDEX[stamp]
    index = checked_json(directory / name, digest)
    reports = []
    end = None
    for block, report_hash in sorted(index["report_sha256"].items()):
        report = checked_json(directory / block / "report.json", report_hash)
        manifest = report["metadata"]["manifest"]
        if manifest["status"] == "interrupted":
            continue
        start = datetime.fromisoformat(manifest["started_utc"])
        if (manifest["status"] != "complete" or manifest["data_loss"]
                or manifest["capture_duration_s"] < 899 or end and start < end):
            raise ValueError(f"Invalid capture: {block}")
        end = start + timedelta(seconds=manifest["capture_duration_s"])
        reports.append(report)
    labels = intervals(reports)
    config = reports[0]["arms"]["baseline"]["config"]
    trades, signals, skips = [], [], Counter()
    for block, report in enumerate(reports):
        baseline = report["arms"]["baseline"]
        if baseline["config"] != config or baseline["latency_ms"] != 500:
            raise ValueError("Different baseline rules")
        skips.update(baseline["skips"])
        lookup = {s["signal_id"]: s for s in baseline["signals"]}
        for s in baseline["signals"]:
            signals.append((block, s["t_ns"], expiry_band(s["features"]["seconds_to_close"])))
        for t in baseline["trades"]:
            s = lookup[t["signal_id"]]
            validate_trade(s, t, 500)
            trades.append(dict(t, block=block, interval=labels[t["market_id"]],
                               band=expiry_band(s["features"]["seconds_to_close"])))
    result = summarize(trades)
    key = "complete_blocks_only" if stamp == "20261014" else "new_complete"
    check_baseline(result, index[key]["arms"]["baseline"])
    return {
        "index_sha256": digest, "reports_checked": len(index["report_sha256"]),
        "complete_blocks": len(reports), "config": config,
        "start_utc": reports[0]["metadata"]["manifest"]["started_utc"],
        "end_utc": end.isoformat(), "signals": len(signals),
        "distinct_signal_times": len({(b, ts) for b, ts, _ in signals}), "skips": skips,
        "all": result,
        "by_signal_seconds_to_expiry_upper_inclusive": {
            str(b): {"signals": sum(band == b for _, _, band in signals),
                     **summarize([t for t in trades if t["band"] == b])} for b in BANDS
        },
        "by_interval": {label: summarize([t for t in trades if t["interval"] == label])
                        for label in sorted({t["interval"] for t in trades})},
    }


def latency_stress(config: dict) -> dict:
    """Separate, already explored 11 October recordings. No pooling delay arms."""
    folder = ARCHIVE.parent / "cex_regimes/execution_latency_2026-10-11"
    digest = "b4f4f6b7ed14dae9c8a113b11f97ea8c5fc9f2dcc11505ab2e8162faef4e54da"
    index = checked_json(folder / "aggregation.json", digest)
    raw = [p.read_bytes() for p in sorted(folder.glob("*/report.json"))]
    batch = sha256(b"".join(sha256(data).digest() for data in raw)).hexdigest()
    if batch != "770e08a339da27dbeda3ef7f2f9065059c89ef5385e5818baa93813053c0ebeb":
        raise ValueError("SHA-256 mismatch: latency reports")
    reports = [json.loads(data) for data in raw]
    results = {}
    for original in index["totals"]:
        if original["variant"] != "baseline":
            continue
        ms = original["entry_ms"]
        trades = []
        for block, report in enumerate(reports):
            arm, = [x for x in report["arms"] if x["variant"] == "baseline"
                    and x["entry_ms"] == x["exit_ms"] == ms]
            if arm["config"] != config:
                raise ValueError("Inconsistent latency baseline")
            signals = {s["signal_id"]: s for s in arm["signals"]}
            for t in arm["trades"]:
                validate_trade(signals[t["signal_id"]], t, ms)
                trades.append(dict(t, block=block))
        result = summarize(trades)
        check_baseline(result, original)
        results[str(ms)] = result
    return {"index_sha256": digest, "reports_digest": batch, "hour_blocks": len(reports),
            "by_delay_ms_each_side": results}


if __name__ == "__main__":
    samples = {stamp: analyze(stamp) for stamp in INDEX}
    result = {
        "scope": "BTC baseline. Frozen paper fills at 500 ms each side in both samples. Separate latency stress. USD sums across reset blocks.",
        "fees": "Scale archived level-based fees from r=0.07 to r=0.05. Rounding uncertainty per leg <= 0.000009 USD.",
        "floor": "Open shares valued at zero. Extra cost scenario charges USD 0.005 per share per filled leg.",
        "limits": "Descriptive subgroups. No new depth replay, latency measurement, fills or independent validation.",
        "samples": samples,
        "latency_stress_20261011": latency_stress(samples["20261014"]["config"]),
    }
    (ROOT / "data/results/updown_archive.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
