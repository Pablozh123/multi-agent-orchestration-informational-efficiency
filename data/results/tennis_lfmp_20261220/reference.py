"""Public time anchors. Save only market-level metadata and anonymous prints."""

import time
import requests
from collect import ROOT, save


def reference():
    r = requests.get(
        "https://results.tennisdata.com/en/results/055d7df1-4bf8-41a4-bd8c-01594526b535",
        timeout=15,
    )
    r.raise_for_status()
    (ROOT / "tdi-ribeiro.html").write_bytes(r.content)
    page = requests.get(
        "https://api.elections.kalshi.com/trade-api/v2/markets",
        params={"event_ticker": "KXITFMATCH-26DEC18POPNOC"},
        timeout=12,
    )
    page.raise_for_status()
    fields = "ticker close_time settlement_ts result expiration_time volume_fp open_time settlement_value_dollars".split()
    markets = [{k: m.get(k) for k in fields} for m in page.json()["markets"]]
    assert {m["ticker"] for m in markets} == {
        "KXITFMATCH-26DEC18POPNOC-POP",
        "KXITFMATCH-26DEC18POPNOC-NOC",
    }
    save("kalshi.json", markets)
    for m in markets:
        kalshi(m)


def kalshi(x):
    d = []
    p = {"limit": 50, "ticker": x["ticker"]}
    for n in range(60):
        r = requests.get(
            "https://api.elections.kalshi.com/trade-api/v2/markets/trades",
            params=p,
            timeout=10,
        )
        r.raise_for_status()
        page = r.json()
        for t in page["trades"]:
            assert t["ticker"] == x["ticker"]
            d.append(
                {
                    k: t.get(k)
                    for k in [
                        "created_time",
                        "yes_price_dollars",
                        "count_fp",
                        "taker_side",
                    ]
                }
            )
        if not page.get("cursor"):
            break
        p["cursor"] = page["cursor"]
        time.sleep(0.15)
    else:
        raise ValueError("cap")
    save(x["ticker"] + ".json", d)


if __name__ == "__main__":
    reference()
