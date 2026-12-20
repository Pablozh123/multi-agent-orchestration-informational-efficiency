"""Construct a single ex-ante contract per city and day. Archive retrieval only on explicit flag."""

import csv
import json
import math
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import pandas as pd
from archive import CACHE, CITIES, DAYS, OLD, PAC, ROOT, at, event, get

START = date(2026, 11, 24)


def temp(raw: str, hf: bool = False) -> int | None:
    if raw.strip().startswith("SPECI") or ("MADISHF" in raw and not hf):
        return None
    body, _, rmk = raw.partition(" RMK ")
    m = re.search(r"(?:^|\s)T([01])(\d{3})\d{4}(?=\s|$)", rmk)
    if m:
        c = int(m[2]) * (-1 if m[1] == "1" else 1)
    else:
        m = re.search(r"(?:^|\s)(M?)(\d\d)/(?:M?\d\d|//)?(?=\s|$)", body)
        if not m:
            return None
        c = int(m[2]) * (-10 if m[1] else 10)
    return 32 + (9 * c + 25) // 50


def bounds(label: str) -> tuple:
    if m := re.fullmatch(r"(\d+)-(\d+)°F", label):
        return int(m[1]), int(m[2])
    if m := re.fullmatch(r"(\d+)°F or (below|higher)", label):
        return (-999, int(m[1])) if m[2] == "below" else (int(m[1]), 999)
    raise ValueError(label)


def prices(series: list, d: date) -> tuple:
    t = int(at(d).timestamp())
    assert len(series) <= 40
    p = {}
    for q in series:
        if q["resolution_seconds"] != 300:
            continue
        assert 0 <= q["price"] <= 1 and q["timestamp"] not in p
        p[q["timestamp"]] = q["price"]
    return tuple(p.get(t + k) for k in (-300, 300, 900))


def iem(s: str) -> dict:
    out = {d: [] for d in DAYS}
    with ((OLD if s == "LAX" else CACHE) / f"{s}.csv").open() as f:
        for r in csv.DictReader(f):
            dt = datetime.fromisoformat(r["valid"])
            if dt.date() not in out:
                continue
            assert r["station"] == s
            raw = r["metar"]
            if (v := temp(raw, True)) is not None:
                out[dt.date()].append((dt.hour * 60 + dt.minute, v, raw, r))
    return out


def inputs(s: str, d: date, obs: list) -> dict:
    reports = [(m, v, raw, None) for m, v, raw, _ in obs if "MADISHF" not in raw]
    path = CACHE / f"awc_{s}_{d}.json"
    awc = path.exists()
    if d >= START and not awc:
        return dict(skip="AWC missing")
    if awc:
        reports = []
        data = json.loads(path.read_bytes())
        # One bounded 24h file can include dozens of additional SPECI (excluded below).
        assert len(data) <= 200
        for a in data:
            dt = datetime.fromtimestamp(a["obsTime"], PAC)
            assert a["icaoId"] == "K" + s
            raw = a["rawOb"]
            v = temp(raw)
            if dt.date() == d and v is not None:
                reports.append(
                    (
                        dt.hour * 60 + dt.minute,
                        v,
                        raw,
                        datetime.fromisoformat(a["receiptTime"]),
                    )
                )
    early = sorted(x for x in reports if x[0] <= 660)
    later = sorted(x for x in reports if x[0] > 685)
    if len(early) < 2 or early[-1][0] < 600 or not later:
        return dict(skip="no fresh reports")
    if any(660 < x[0] <= 685 for x in reports):
        return dict(skip="intervening report")
    if len({x[0] for x in early}) != len(early) or any(
        "COR" in x[2].split() for x in early
    ):
        return dict(skip="COR/duplicate")
    if any(x[3] and x[3] >= at(d) for x in early):
        return dict(skip="late receipt")
    high = max(x[1] for x in early)
    last = early[-1]
    # Use the most recent eligible wind/temp observation, never one from a later record.
    hf = [x for x in obs if 665 <= x[0] <= 675 and "MADISHF" in x[2]]
    recent = hf or [
        x for x in obs if x[0] == last[0] and "MADISHF" not in x[2] and x[1] == last[1]
    ]
    good = [
        x
        for x in recent
        if x[3]["sknt"] != "M"
        and (x[3]["drct"] != "M" or float(x[3]["sknt"]) == 0)
        and "COR" not in x[2].split()
    ]
    if not good:
        return dict(skip="wind missing")
    minute, f, raw, r = good[-1]
    direction = math.radians(float(r["drct"]) if r["drct"] != "M" else 0)
    speed = float(r["sknt"])
    e = event(s, d)
    markets = e["markets"]

    def match(n: int) -> dict:
        (a,) = [
            m
            for m in markets
            if bounds(m["groupItemTitle"])[0] <= n <= bounds(m["groupItemTitle"])[1]
        ]
        return a

    m = match(high)
    assert (
        datetime.fromisoformat(m["acceptingOrdersTimestamp"])
        < at(d)
        < datetime.fromisoformat(m["closedTime"])
    )
    if d < START:
        assert datetime.fromisoformat(m["closedTime"]) < at(START)
    desc = m["description"]
    if not all(
        x in desc
        for x in ("temperature remark", "SPECI", "K" + s, "whole degrees Fahrenheit")
    ):
        return dict(skip="rule")
    assert e["closed"] and all(
        a["closed"] and json.loads(a["outcomes"]) == ["Yes", "No"] for a in markets
    )
    assert all(
        json.loads(a["outcomePrices"]) in (["1", "0"], ["0", "1"]) for a in markets
    )
    (winner,) = [a for a in markets if json.loads(a["outcomePrices"])[0] == "1"]
    label = m["groupItemTitle"]
    y = int(m == winner)
    upper = bounds(label)[1]
    yes, no = json.loads(m["clobTokenIds"])
    fee = m["feeSchedule"]
    assert fee["exponent"] == 1 and 0 <= fee["rate"] <= 0.1
    return dict(
        skip="",
        high=high,
        last=last[1],
        gap=min(20, upper - high),
        delta=f - high,
        trend=last[1] - early[-2][1],
        u=-speed * math.sin(direction),
        v=-speed * math.cos(direction),
        over=int(r["skyc1"] in ("OVC", "BKN")),
        SFO=int(s == "SFO"),
        SEA=int(s == "SEA"),
        hf_min=minute,
        awc=int(awc),
        early_n=len(early),
        last_min=last[0],
        missing_hours=" ".join(
            str(h) for h in range(24) if not any(x[0] // 60 == h for x in reports)
        ),
        min_size=m["orderMinSize"],
        closed=m["closedTime"],
        margin_s=(at(d) - max(x[3] for x in early)).total_seconds() if awc else None,
        bracket=label,
        condition=m["conditionId"],
        yes=yes,
        no=no,
        fee=fee["rate"],
        y=y,
        true_class=winner["groupItemTitle"],
        check=int(match(max(x[1] for x in reports)) == winner),
        next_f=later[0][1],
        next_min=later[0][0],
        breach=int(later[0][1] > upper),
        next_receipt=(later[0][3] - at(d)).total_seconds() if awc else None,
        next_cor=int("COR" in later[0][2].split()),
        url="https://polymarket.com/event/" + e["slug"],
    )


def price(row: dict, online: bool) -> dict:
    if row["skip"]:
        return row
    d = date.fromisoformat(row["day"])
    name = f"price_{row['s']}_{d}.json"
    p = CACHE / name
    t = int(at(d).timestamp())
    if online and not p.exists():
        try:
            get(
                name,
                "https://data-api.polymarket.com/v2/prices-history",
                token_id=row["yes"],
                start=t - 900,
                end=t + 1200,
                bucket_seconds=300,
                limit=40,
            )
        except Exception as err:
            print(name, str(err)[:70], flush=True)
    if p.exists():
        row["price"], row["later"], row["late15"] = prices(
            json.loads(p.read_bytes())["data"], d
        )
    return row


def compile_data(online: bool = False) -> pd.DataFrame:
    rows = []
    for s in CITIES:
        data = iem(s)
        for d in DAYS:
            row = inputs(s, d, data[d])
            rows.append(
                dict(
                    day=str(d),
                    s=s,
                    group="train" if d < START else "repeat" if s == "LAX" else "test",
                    **row,
                )
            )
    with ThreadPoolExecutor(3) as pool:
        frame = pd.DataFrame(pool.map(lambda row: price(row, online), rows))
    return frame


if __name__ == "__main__":
    df = compile_data("--download" in sys.argv)
    print(df.groupby(["group", "skip"]).size())
    if "price" in df:
        print(df.groupby("group").price.count())
    df.to_csv(ROOT / "observations.csv", index=False)
    df[(df.group == "test") & (df.skip == "")][
        ["day", "s", "condition", "yes", "no", "fee", "y"]
    ].to_csv(ROOT / "targets.csv", index=False)
