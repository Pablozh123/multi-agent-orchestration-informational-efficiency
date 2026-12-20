"""Post-hoc challenges, for diagnosis only. Never choose model or sample on these."""

import csv
import hashlib
import json
from datetime import date

import numpy as np
import pandas as pd
from archive import CACHE, OLD, ROOT, at
from observations import bounds, temp
from score import forecasts


def legacy() -> None:
    archive = {}
    for line in (OLD.parent / "sources.jsonl").read_text().splitlines():
        f, url, _, sha = json.loads(line)
        archive[f] = sha
    verified = 0
    for name, sha in archive.items():
        if (OLD / name).is_file():
            assert hashlib.sha256((OLD / name).read_bytes()).hexdigest() == sha
            verified += 1
    print("old source hashes", verified, len(archive))
    for log in ("sources.jsonl", "depth_sources.jsonl"):
        sources = (ROOT / log).read_text().splitlines()
        for line in sources:
            name, url, _, sha = json.loads(line)
            p = CACHE / name
            replacement = CACHE / ("verified_" + name)
            if replacement.exists():
                print(
                    "revalidated",
                    name,
                    "byte differences",
                    sum(
                        a != b for a, b in zip(p.read_bytes(), replacement.read_bytes())
                    ),
                )
                p = replacement
            assert hashlib.sha256(p.read_bytes()).hexdigest() == sha
        print(log, len(sources))
    reports = {}
    with (OLD / "LAX.csv").open() as f:
        for r in csv.DictReader(f):
            day = r["valid"][:10]
            if (v := temp(r["metar"])) is not None:
                reports.setdefault(day, []).append(v)
    rows = []
    for p in sorted(OLD.glob("2026-??-??.json")):
        e = json.loads(p.read_bytes())
        (w,) = [m for m in e["markets"] if json.loads(m["outcomePrices"])[0] == "1"]
        desc = w["description"]
        rule = (
            "AWC"
            if "temperature remark" in desc
            else "NOAA"
            if "NOAA" in desc
            else "WU"
        )
        lo, hi = bounds(w["groupItemTitle"])
        v = max(reports[p.stem])
        rows.append(
            dict(
                day=p.stem,
                rule=rule,
                hourly="Show Hourly Data" in desc,
                high=v,
                winner=w["groupItemTitle"],
                agrees=lo <= v <= hi,
            )
        )
    regimes = pd.DataFrame(rows)
    print(
        regimes.groupby(["rule", "hourly"]).agg(
            {"day": ["min", "max", "count"], "agrees": "sum"}
        )
    )
    print(regimes[~regimes.agrees].head(10).to_string(index=False))
    regimes.to_csv(ROOT / "legacy.csv", index=False)
    old = pd.read_csv(OLD.parent / "test_days.csv")
    print(
        "known",
        len(old),
        old[["price", "station", "satellite"]].sub(old.y, axis=0).pow(2).mean(),
    )


def test_limits() -> None:
    df = pd.read_csv(ROOT / "orders.csv", dtype={"anchor": str})
    base = df[df.anchor == "0"]

    def keys(m):
        return set(map(tuple, base[base.model == m][["day", "s", "side"]].values))

    print(
        "added to p_single",
        keys("p_move") - keys("p_single"),
        "lost",
        keys("p_single") - keys("p_move"),
    )
    print("diff vs reverse", keys("p_move") ^ keys("p_reverse"))
    print("diff vs station", keys("p_single") ^ keys("p_station"))
    b = df[
        df.model.isin(["p_station", "p_single", "p_reverse", "p_move"])
        & (df.anchor != "buy")
    ]
    rows = []
    for (m, a), v in b.groupby(["model", "anchor"]):
        for limit in [None, 0, 0.05]:
            use = v[v.net.notna() & (True if limit is None else v.gap_price < -limit)]
            rows.append(
                dict(
                    model=m,
                    anchor=a,
                    limit="none" if limit is None else limit,
                    n=len(use),
                    wins=sum(use.net > 0),
                    net=use.net.sum(),
                    fee=use.fee10.sum(),
                    cost=(10 * use.vwap10 + use.fee10).sum(),
                )
            )
    tab = pd.DataFrame(rows)
    print(tab[tab.model == "p_move"].round(6).to_string(index=False))
    tab.to_csv(ROOT / "limits.csv", index=False)
    res = base.query("model=='p_move'")
    print(
        "spread",
        (res.ask - res.bid).median(),
        "buy delays",
        res.buy_delay_s.median(),
        "yes",
        sum(res.side == "YES"),
    )
    print("no buy", res[res.buy_price.isna()][["day", "s"]])
    print(
        "one side",
        res[
            [
                "day",
                "s",
                "fair",
                "gap_price",
                "net",
                "vwap10",
                "fee10",
                "mirror",
                "buy_recv_ms",
            ]
        ]
        .round(6)
        .to_string(index=False),
    )


def checks() -> None:
    t = pd.read_csv(ROOT / "results.csv")
    b = pd.read_csv(ROOT / "depth_replay.csv", dtype={"anchor": str})
    market = b[(b.anchor == "0") & (b.side == "YES")][["condition", "bid", "ask"]]
    v = t.merge(market, on="condition").dropna(subset=["bid", "ask"])
    price = (v.bid + v.ask) / 2
    print(
        "paired midpoint",
        len(v),
        ((price - v.y) ** 2).mean(),
        ((v.price - v.y) ** 2).mean(),
        ((v.p_move - v.y) ** 2).mean(),
    )
    book = (
        b[b.anchor == "0"]
        .dropna(subset=["vwap10"])
        .merge(t, on=["day", "s", "condition"])
    )
    cost = book.vwap10 + book.fee10 / 10
    pay = np.where(book.side == "YES", book.y, 1 - book.y)
    candidates = []
    for model in ["price", "p_station", "p_single", "p_move", "p_reverse"]:
        fair = np.where(book.side == "YES", book[model], 1 - book[model])
        for minedge in [0, 0.05]:
            mask = fair - cost > minedge
            assert not book[mask].condition.duplicated().any()
            candidates.append(
                dict(
                    model=model,
                    minedge=minedge,
                    visible_sides=len(book),
                    n=sum(mask),
                    pnl=10 * (pay - cost)[mask].sum(),
                )
            )
    print(pd.DataFrame(candidates).round(5).to_string(index=False))
    pd.DataFrame(candidates).to_csv(ROOT / "direct.csv", index=False)

    def summary(t, label):
        delta = (t.p_move - t.y) ** 2 - (t.p_single - t.y) ** 2
        return dict(
            name=label,
            n=len(t),
            price=((t.price - t.y) ** 2).mean(),
            station=((t.p_station - t.y) ** 2).mean(),
            single=((t.p_single - t.y) ** 2).mean(),
            move=((t.p_move - t.y) ** 2).mean(),
            difference=delta.mean(),
            next_station=((t.next_p_station - t.breach) ** 2).mean(),
            next_move=((t.next_p_move - t.breach) ** 2).mean(),
        )

    idx = t.gain.idxmax()
    stats = [
        summary(t, "all"),
        summary(t.drop(idx), "drop strongest case"),
        summary(t[t.day != t.loc[idx, "day"]], "drop whole date"),
        summary(t[t.gain == 0], "stationary"),
        summary(t[t.gain > 0], "vector"),
    ]
    dt = (t.p_move - t.y) ** 2 - (t.p_single - t.y) ** 2
    print(
        "strongest contribution",
        dt.loc[idx] / dt.sum(),
        "MAE",
        t[["here", "advected", "reversed_cover"]].sub(t.observed, axis=0).abs().mean(),
    )
    print(
        "nonzero",
        (t.incoming != 0).sum(),
        "diff reverse",
        (t.incoming != t.back).sum(),
        "gain vs still",
        ((t.advected - t.observed).abs() < (t.here - t.observed).abs()).sum(),
    )
    print(
        t.loc[
            idx,
            [
                "day",
                "s",
                "p_move",
                "price",
                "p_reverse",
                "p_single",
                "p_station",
                "next_p_move",
                "next_p_station",
                "high",
                "last",
                "hf_min",
                "delta",
                "next_f",
                "trend",
                "next_min",
                "next_receipt",
            ],
        ]
    )
    raw = (
        pd.read_csv(ROOT / "observations.csv")
        .dropna(subset=["price"])
        .merge(pd.read_csv(ROOT / "clouds.csv"), on=["s", "day"])
    )
    variants = {}
    # No high-frequency values. Retain only routine temperature features and station flags.
    variants["no HF"] = raw.assign(u=0.0, v=0.0, over=0.0, delta=raw["last"] - raw.high)
    variants["no COR outcome"] = raw[raw.next_cor == 0]

    def old_price(r):
        p = json.loads((CACHE / f"price_{r.s}_{r.day}.json").read_bytes())
        return next(
            (
                q["price"]
                for q in p["data"]
                if q["timestamp"]
                == int(at(date.fromisoformat(r.day)).timestamp()) - 600
                and q["resolution_seconds"] == 300
            ),
            np.nan,
        )

    variants["older bucket"] = raw.assign(price=raw.apply(old_price, axis=1)).dropna(
        subset=["price"]
    )
    for k, x in variants.items():
        predicted = forecasts(x)
        stats.append(summary(predicted[predicted.group == "test"], k))
        if k == "older bucket":
            print(
                "prior interval only",
                predicted.query("s=='SEA' and day=='2026-12-02'")[
                    ["price", "p_station", "p_single", "p_move", "p_reverse"]
                ].to_string(index=False),
            )
            predicted[predicted.group == "test"][
                [
                    "day",
                    "s",
                    "condition",
                    "price",
                    "p_move",
                    "p_single",
                    "p_station",
                    "p_reverse",
                    "y",
                ]
            ].to_csv(ROOT / "prior_price.csv", index=False)
    stat = pd.DataFrame(stats)
    print(stat.round(7).to_string(index=False))
    stat.to_csv(ROOT / "sensitivity.csv", index=False)
    print(
        "next forecast",
        t.groupby("s").agg(
            {
                "breach": "sum",
                "day": "count",
                "next_receipt": ["min", "max"],
                "next_min": ["min", "max"],
                "margin_s": ["min", "max"],
            }
        ),
    )
    print("breach win table", pd.crosstab(t.breach, t.y))


if __name__ == "__main__":
    legacy()
    test_limits()
    checks()
