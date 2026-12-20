"""Offline, one row per source, delayed taker-BUY and static book scenarios."""

from study import read, markets, depth, first, sec, iso
import csv
import json
import re
import hashlib
from pathlib import Path
from datetime import datetime


def video(k: str) -> int:
    return int(datetime.fromisoformat(read(k + ".meta.json")["published"]).timestamp())


anchors = {
    "THR": ("Apple", sec("02-06T13:00")),
    "9to5Mac": ("Apple", sec("02-06T18:37:30")),
    "Cadillac": ("Apple", video("GlBnuKPbTO0")),
    "Ring text": ("Amazon", sec("02-02T13:00")),
    "Ring": ("Amazon", video("OheUzrXsKrY")),
    "Ring Adweek": ("Amazon", sec("02-02T14:00")),
    "Alexa+": ("Amazon", video("ha92_hfK9Po")),
    "MrBeast": ("Salesforce", video("JbsF1-IYL_c")),
    "Claude": ("Anthropic", video("kQRu7DdTTVA")),
    "WSJ snapshot": ("Anthropic", sec("02-04T12:30")),
    "Verge": ("Anthropic", sec("02-04T13:04")),
    "Verge rival": ("OpenAI", sec("02-04T13:04")),
    "Google text": ("Google", sec("02-05T14:30")),
    "Google": ("Google", video("google")),
    "Namesake": ("Gemini", video("google")),
    "Pepsi LBB": (
        "Coca Cola",
        int(datetime.fromisoformat(read("pepsi.source.json")[2][0]).timestamp()),
    ),
    "Pepsi PR": ("Coca Cola", sec("01-29T15:00")),
    "Pepsi 30": ("Coca Cola", video("7vKCq52wWUY")),
    "Verizon": ("Verizon/Visible", video("1fYEOVwlgpU")),
    "ai.com": ("Crypto.com", sec("02-06T14:00")),
    "Grok": ("X / xAI", sec("02-05T12:37:08")),
    "Toyota": ("Toyota", sec("02-06T15:04")),
    "Live blog": ("Coinbase", sec("02-09T01:00")),
    "Ticker": ("Coinbase", sec("02-09T01:01")),
    "Coinbase": ("Coinbase", video("ox__f7ZdFyM")),
}


def output(path: str, records: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf8") as f:
        w = csv.DictWriter(f, fieldnames=list(records[0]))
        w.writeheader()
        w.writerows(records)


def tape(k: str) -> list:
    a = read(markets(2026)[k]["id"] + ".json")
    assert a["name"] == k
    return sorted((t, p, q) for t, p, q, y in a["rows"] if y == "Yes")


def history(label: str) -> tuple:
    k, t = anchors[label]
    m = markets(2026)[k]
    assert (
        m["feesEnabled"] is False
        and m["closed"]
        and json.loads(m["outcomes"]) == ["Yes", "No"]
    )
    win = int(json.loads(m["outcomePrices"])[0])
    r = read(m["id"] + ".json")
    assert r["exhausted"] or r["rows"][-1][0] < t
    buys = tape(k)
    pre = first([(-s, p, q) for s, p, q in buys], -t)
    prices = read("p" + m["id"] + ".json")
    prior = max(
        (
            (v["timestamp"], v["price"])
            for v in prices
            if v["resolution_seconds"] > 0 and v["timestamp"] < t
        ),
        default=(None, None),
    )
    before = pre[2] if pre else None
    crossing = None
    if before is not None and win and before < 1:
        crossing = next(
            (s - t for s, p, q in buys if s > t and p >= before + 0.8 * (1 - before)),
            None,
        )
    base = dict(
        source=label,
        company=k,
        source_utc=iso(t),
        yes=win,
        previous_price_utc=iso(prior[0]) if prior[0] else None,
        previous_price=prior[1],
        prior_buy_utc=iso(-pre[0]) if pre else None,
        prior_high=before,
        same_second=sum(s == t for s, p, q in buys),
        to_80pct_of_gap_s=crossing,
        detected_utc=None,
        historical_ask=None,
        historical_quantity=None,
    )
    rows = []
    for delay in (0, 60, 300, 1800, 86400):
        hit = first(buys, t + delay)
        s, low, high, size = hit or (None,) * 4
        stress = round(win - min(1, high + 0.03), 7) if hit else None
        rows.append(
            dict(
                **base,
                delay=delay,
                buy_utc=iso(s) if s else None,
                after_source_s=s - t if s else None,
                low=low,
                high=high,
                reported_total=size,
                one_share_stress=stress,
            )
        )
    return rows[0], rows


def snapshot() -> list:
    result = []
    for name, m in markets(2027).items():
        obj = read("book" + m["id"] + ".json")
        b = obj["book"]
        assert (
            b["market"] == m["conditionId"]
            and b["asset_id"] == json.loads(m["clobTokenIds"])[0]
        )
        assert (
            m["feesEnabled"]
            and m["feeSchedule"]["exponent"] == 1
            and m["feeSchedule"]["takerOnly"]
        )
        rate = m["feeSchedule"]["rate"]
        asks = sorted((float(r["price"]), float(r["size"])) for r in b["asks"])
        bid = max(float(r["price"]) for r in b["bids"])
        assert bid < asks[0][0] and float(b["min_order_size"]) <= 100
        cost, fee, be = depth(asks, 100, rate) or (None,) * 3
        result.append(
            dict(
                company=name,
                book_utc=iso(int(b["timestamp"]) / 1000),
                received=obj["received"],
                bid=bid,
                ask=asks[0][0],
                qty=asks[0][1],
                rate=rate,
                cost100=cost,
                fee100=fee,
                break_even=be,
                max_gain100=round(100 - 100 * be, 6) if be else None,
            )
        )
    return result


def ocr() -> list:
    with open("ocr.csv", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    targets = {
        "cadillac": "apple",
        "coinbase": "coinbase",
        "salesforce": "salesforce",
        "JbsF1-IYL_c": "salesforce",
        "claude": "claude",
        "ring": "ring",
        "gemini": "gemini",
        "pepsi": "pepsi",
        "7vKCq52wWUY": "pepsi",
        "ai": "ai.com",
        "tmobile": "netflix",
        "oakley": "meta",
        "bHCRn9NZtPA": "music",
    }
    out = []
    for film, key in targets.items():
        matches = [r for r in rows if r["frame"][:-3] == film]
        assert matches

        def find(tolerance: int) -> str | None:
            return next(
                (
                    r["frame"][-3:]
                    for r in matches
                    if any(
                        len(token) == len(key)
                        and sum(a != b for a, b in zip(token, key)) <= tolerance
                        for token in re.findall(r"\w+(?:\.\w+)*", r["words"].lower())
                    )
                ),
                None,
            )

        out.append(
            dict(
                film=film,
                key=key,
                images=len(matches),
                exact=find(0),
                one_substitution=find(1),
            )
        )
    return out


def main() -> None:
    summary, paper = [], []
    for label in anchors:
        a, b = history(label)
        summary.append(a)
        paper.extend(b)
    current = snapshot()
    labels = ocr()
    output("labels.csv", labels)
    output("comparison.csv", summary)
    output("paper.csv", paper)
    output("depth.csv", current)
    keys = set(k for k, t in anchors.values())
    tape_rows = [
        row for k in keys for row in read(markets(2026)[k]["id"] + ".json")["rows"]
    ]
    counts = {}
    for y in (2025, 2026, 2027):
        ms = read("prev.html" if y == 2025 else str(y) + ".json")["markets"]
        assert len(set(v["description"] for v in ms)) == 1
        counts[y] = dict(
            n=len(ms),
            yes=sum(json.loads(v["outcomePrices"])[0] == "1" for v in ms)
            if y < 2027
            else None,
            apple=next(
                v["outcomePrices"] for v in ms if v["groupItemTitle"] == "Apple"
            ),
        )
    groups = {
        "additional": [
            "THR",
            "Ring text",
            "MrBeast",
            "Claude",
            "Google text",
            "Toyota",
        ],
        "controls": ["Namesake", "Pepsi 30", "Verizon", "ai.com", "Grok"],
        "text_comparison": ["THR", "Ring text", "WSJ snapshot", "Google text"],
        "video_comparison": ["Cadillac", "Ring", "Claude", "Google"],
    }
    groups["combined"] = groups["additional"] + groups["controls"]
    sensitivity = []
    for group, names in groups.items():
        for delay in [0, 60, 300, 1800, 86400]:
            subset = [
                r
                for r in paper
                if r["source"] in names
                and r["delay"] == delay
                and r["after_source_s"] is not None
            ]
            recent = [r for r in subset if r["after_source_s"] - delay <= 1800]
            day = [r for r in subset if r["after_source_s"] - delay <= 86400]
            sensitivity.append(
                dict(
                    group=group,
                    delay=delay,
                    observations=len(subset),
                    stress=round(sum(r["one_share_stress"] for r in subset), 6),
                    within_day=len(day),
                    raw_day=round(sum(r["yes"] - r["high"] for r in day), 6),
                    stress_day=round(sum(r["one_share_stress"] for r in day), 6),
                    within_30m=len(recent),
                    stress_30m=round(sum(r["one_share_stress"] for r in recent), 6),
                )
            )
    thresholds = {}
    for k in ["THR", "Ring", "Cadillac", "Live blog"]:
        market, t = anchors[k]
        thresholds[k] = {
            str(limit): next(
                (iso(s) for s, p, q in tape(market) if s > t and p >= limit), None
            )
            for limit in (0.5, 0.8, 0.95, 0.99)
        }
    info = dict(
        thresholds=thresholds,
        contracts=counts,
        trade_markets=len(keys),
        buys=len(tape_rows),
        yes_buys=sum(r[3] == "Yes" for r in tape_rows),
        sources=len(anchors),
        ocr_images=sum(item["images"] for item in labels),
        ocr_exact=sum(item["exact"] is not None for item in labels),
        ocr_one=sum(item["one_substitution"] is not None for item in labels),
        asks100=sum(r["qty"] >= 100 for r in current),
        text_deltas={
            k: anchors[k][1] - anchors[v][1]
            for k, v in [
                ("Ring", "Ring text"),
                ("Google", "Google text"),
                ("Cadillac", "THR"),
                ("Claude", "WSJ snapshot"),
                ("Coinbase", "Ticker"),
            ]
        },
        sensitivity=sensitivity,
    )
    Path("evidence.json").write_text(json.dumps(info, indent=2))
    print(json.dumps(info))
    with open("checksums.txt", "w", encoding="utf8") as f:
        for p in sorted(Path(".").iterdir()):
            if p.suffix in (
                ".json",
                ".mp4",
                ".html",
                ".jpg",
                ".csv",
                ".py",
                ".ps1",
                ".md",
            ):
                with p.open("rb") as raw:
                    print(
                        hashlib.file_digest(raw, "sha256").hexdigest(), p.name, file=f
                    )


if __name__ == "__main__":
    main()
