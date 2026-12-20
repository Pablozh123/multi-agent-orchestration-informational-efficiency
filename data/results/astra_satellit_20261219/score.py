"""Offline paired comparison using the fixed study design. No fitted feature transforms on holdout."""

import numpy as np
import pandas as pd
from archive import ROOT
from scipy.optimize import minimize
from scipy.special import expit, logit

STATION = ["high", "gap", "delta", "trend", "u", "v", "over", "SFO", "SEA"]
IMAGE = STATION + ["here", "west", "east", "north", "south"]
FEATURES = {
    "station": STATION,
    "single": IMAGE,
    "move": IMAGE + ["change", "incoming"],
    "reverse": IMAGE + ["change", "back"],
    "change_only": IMAGE + ["change"],
}


def fit_predict(
    a: pd.DataFrame, b: pd.DataFrame, cols: list, target: str, offset: bool
) -> np.ndarray:
    train = a[cols].to_numpy()
    scale = np.std(train, axis=0)

    def design(df):
        return np.column_stack(
            (
                np.ones(len(df)),
                (df[cols].to_numpy() - train.mean(axis=0))
                / np.where(scale == 0, 1, scale),
            )
        )

    def prior(df):
        return logit(df.price.clip(0.0001, 0.9999).to_numpy()) if offset else 0.0

    x, y = design(a), a[target].to_numpy()
    p = prior(a)

    def obj(w):
        z = x @ w + p
        pen = 10 * w
        pen[0] = 0
        return np.logaddexp(0, z).sum() - y @ z + pen @ w / 2, x.T @ (
            expit(z) - y
        ) + pen

    fit = minimize(
        obj,
        np.zeros(x.shape[1]),
        jac=True,
        method="L-BFGS-B",
        options=dict(ftol=1.0e-12, gtol=1.0e-8),
    )
    assert fit.success
    return expit(design(b) @ fit.x + prior(b))


def intervals(t: pd.DataFrame) -> np.ndarray:
    days, ix = np.unique(t.day, return_inverse=True)
    n = len(days)
    assert n > 2
    start = np.random.default_rng(19).integers(0, n, (10000, (n + 2) // 3))
    sample = ((start[:, :, None] + np.arange(3)) % n).reshape(10000, -1)[:, :n]
    count = (sample[:, :, None] == np.arange(n)).sum(axis=1)[:, ix]
    return count / count.sum(axis=1, keepdims=True)


def forecasts(df: pd.DataFrame) -> pd.DataFrame:
    a = df[df.group == "train"]
    b = df[df.group != "train"].copy()
    assert (
        len(a.price.dropna()) >= 25
        and a.day.max() < b.day.min()
        and not df.duplicated(["day", "s"]).any()
    )
    b["log_price"] = logit(b.price.clip(0.0001, 0.9999))
    a = a.assign(log_price=logit(a.price.clip(0.0001, 0.9999)))
    b["next_price_raw"] = 1 - b.price
    b["next_price"] = fit_predict(a, b, ["log_price"], "breach", False)
    for tag, cols in FEATURES.items():
        b[tag] = fit_predict(a, b, cols, "y", False)
        b["p_" + tag] = fit_predict(a, b, cols, "y", True)
        b["next_" + tag] = fit_predict(a, b, cols, "breach", False)
        b["next_p_" + tag] = fit_predict(a, b, ["log_price"] + cols, "breach", False)
    return b


def stats(df: pd.DataFrame) -> None:
    t = df[df.group == "test"]
    w = intervals(t)
    rows = []
    contrasts = []
    for y, prefix in [("y", ""), ("breach", "next_")]:
        cols = ["price"] + list(FEATURES) + ["p_" + k for k in FEATURES]
        if prefix:
            cols += ["price_raw"]
        err = {k: (t[prefix + k] - t[y]) ** 2 for k in cols}
        for k, e in err.items():
            rows.append(
                dict(
                    target=y,
                    model=k,
                    brier=e.mean(),
                    SFO=e[t.s == "SFO"].mean(),
                    SEA=e[t.s == "SEA"].mean(),
                    correct=((t[prefix + k] >= 0.5) == t[y]).sum(),
                )
            )
        for m, base in [
            ("move", "single"),
            ("move", "station"),
            ("move", "reverse"),
            ("p_move", "p_single"),
            ("p_move", "price"),
            ("p_move", "p_station"),
            ("move", "price"),
            ("p_move", "p_reverse"),
            ("p_move", "p_change_only"),
        ]:
            delta = err[m] - err[base]
            lo, hi = np.quantile(w @ delta, [0.025, 0.975])
            contrasts.append(
                dict(
                    target=y,
                    a=m,
                    b=base,
                    diff=delta.mean(),
                    lo=lo,
                    hi=hi,
                    better=(delta < 0).sum(),
                )
            )
    for name, table in [("scores", rows), ("differences", contrasts)]:
        x = pd.DataFrame(table)
        print(x.round(6).to_string(index=False))
        x.to_csv(ROOT / (name + ".csv"), index=False)


def paper(t: pd.DataFrame) -> None:
    records = []
    signals = []
    for m in [
        "station",
        "single",
        "move",
        "p_station",
        "p_single",
        "p_move",
        "p_reverse",
        "p_change_only",
    ]:
        sel = t[abs(t[m] - t.price) >= 0.05].copy()
        yes = sel[m] > sel.price
        sel["side"] = np.where(yes, "YES", "NO")
        sel["pay"] = sel.y.where(yes, 1 - sel.y)
        sel["model"] = m
        sel["fair"] = sel[m].where(yes, 1 - sel[m])
        signals.append(
            sel[["day", "s", "condition", "model", "side", "price", "pay", "fair"]]
        )
        for k in ["price", "later", "late15"]:
            entry = sel[k].where(yes, 1 - sel[k]) + 0.03
            pnl = (sel.pay - entry - (sel.fee * entry * (1 - entry)).round(5))[
                entry < 1
            ]
            records.append(
                dict(
                    model=m,
                    reference=k,
                    signals=len(sel),
                    n=len(pnl),
                    sum=pnl.sum(),
                    wins=(pnl > 0).sum(),
                )
            )
    paper = pd.DataFrame(records)
    print(
        paper.pivot(
            index="model", columns="reference", values=["signals", "n", "sum"]
        ).round(5)
    )
    paper.to_csv(ROOT / "paper.csv", index=False)
    orders = pd.concat(signals, ignore_index=True)
    depth = pd.read_csv(
        ROOT / "depth_replay.csv",
        dtype={"anchor": str},
        keep_default_na=False,
        na_values=[""],
    )
    assert not depth.duplicated(["condition", "side", "anchor"]).any()
    book = orders.merge(depth, on=["day", "s", "side", "condition"], how="left")
    assert len(book) == len(orders) * 6
    book["net"] = 10 * (book.pay - book.vwap10) - book.fee10
    book["gap_price"] = book.vwap10 + book.fee10 / 10 - book.fair
    book.to_csv(ROOT / "orders.csv", index=False)
    results = book.groupby(["model", "anchor"]).agg(
        signals=("s", "size"),
        visible=("net", "count"),
        net=("net", lambda x: x.sum(min_count=1)),
        wins=("net", lambda x: (x > 0).sum()),
        buys=("buy_delay_s", "count"),
    )
    print(results.loc[["move", "single", "p_move", "p_single", "p_station"]])
    results.to_csv(ROOT / "book_results.csv")


def main() -> None:
    raw = pd.read_csv(ROOT / "observations.csv").merge(
        pd.read_csv(ROOT / "clouds.csv"), on=["day", "s"], validate="one_to_one"
    )
    data = raw.dropna(
        subset=IMAGE + ["change", "incoming", "back", "price", "breach", "y"]
    )
    print(
        data.groupby(["group", "s"]).agg(
            n=("day", "size"),
            days=("day", "nunique"),
            win=("y", "sum"),
            moved=("gain", lambda x: (x > 0).sum()),
        )
    )
    df = forecasts(data)
    stats(df)
    t = df[df.group == "test"].merge(
        pd.read_csv(ROOT / "cloud_check.csv"), on=["day", "s"], validate="one_to_one"
    )
    assert len(t) == (df.group == "test").sum()
    t.to_csv(ROOT / "results.csv", index=False)
    df[df.group == "repeat"].to_csv(ROOT / "repeat.csv", index=False)
    print(
        "MAE cloud",
        t[["here", "advected", "reversed_cover"]].sub(t.observed, axis=0).abs().mean(),
    )
    print(
        t.loc[
            t.gain > 0,
            [
                "day",
                "s",
                "east_cells",
                "north_cells",
                "gain",
                "initial",
                "mid",
                "here",
                "advected",
                "reversed_cover",
                "observed",
                "breach",
                "price",
                "p_single",
                "p_move",
                "y",
            ],
        ]
        .round(4)
        .to_string(index=False)
    )
    paper(t)


if __name__ == "__main__":
    main()
