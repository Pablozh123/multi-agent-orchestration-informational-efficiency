"""Public player metadata and published preview tiles. No login or video stream extraction."""

from study import markets, cases, sec
from pathlib import Path
import json
import requests
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit
from PIL import Image
from io import BytesIO


def save(p: Path, data: bytes) -> None:
    with p.open("xb") as fp:
        fp.write(data)


def preview(k: str) -> None:
    p = Path(k + ".html")
    if not p.exists():
        a = requests.get("https://www.youtube.com/watch?v=" + k, timeout=14)
        a.raise_for_status()
        save(p, a.content)
    s = p.read_text(encoding="utf8")
    a = json.JSONDecoder().raw_decode(s.split("ytInitialPlayerResponse = ", 1)[1])[0]
    d = a["videoDetails"]
    v = a["microformat"]["playerMicroformatRenderer"]
    t = v["publishDate"]
    print(k, d["title"], t, d["lengthSeconds"], flush=True)
    out = Path(k + ".meta.json")
    if not out.exists():
        save(
            out,
            json.dumps(
                dict(
                    id=d["videoId"],
                    published=t,
                    uploaded=v["uploadDate"],
                    seconds=d["lengthSeconds"],
                    author=d["author"],
                    title=d["title"],
                    description=d["shortDescription"],
                )
            ).encode(),
        )
    vals = a["storyboards"]["playerStoryboardSpecRenderer"]["spec"].split("|")
    level = len(vals) - 2
    w, h, n, c, r, ms, pattern, sig = vals[-1].split("#")
    cells = int(c) * int(r)
    pages = range((int(n) + cells - 1) // cells)
    if k == "JZxNbgWyJUk":
        pages = sorted(
            {
                s * 1000 // int(ms) // cells
                for s in [
                    846,
                    1320,
                    1385,
                    1565,
                    2085,
                    2110,
                    2866,
                    3160,
                    3660,
                    3690,
                    3710,
                    3920,
                ]
            }
        )
    for page in pages:
        dest = Path(f"{k}_{ms}_{page}.jpg")
        if dest.exists():
            continue
        url = (
            vals[0]
            .replace("$L", str(level))
            .replace("$N", pattern.replace("$M", str(page)))
            + "&sigh="
            + sig
        )
        assert urlsplit(url).hostname == "i.ytimg.com" and url.startswith("https://")
        resp = requests.get(url, timeout=12)
        resp.raise_for_status()
        im = Image.open(BytesIO(resp.content))
        assert im.width <= int(c) * int(w) and im.height <= int(r) * int(h)
        save(dest, resp.content)


def prices(k: str) -> None:
    m = markets(2026)[k]
    dest = Path("p" + m["id"] + ".json")
    if dest.exists():
        return
    t = sec(cases[k])
    params = {
        "token_id": json.loads(m["clobTokenIds"])[0],
        "start": t - 86400,
        "end": t + 86400 * 3,
        "limit": 50,
        "bucket_seconds": 10800,
    }
    r = requests.get(
        "https://data-api.polymarket.com/v2/prices-history", params=params, timeout=15
    )
    r.raise_for_status()
    data = r.json()["data"]
    assert len(data) <= 50 and all(
        0 <= v["price"] <= 1 and params["start"] <= v["timestamp"] <= params["end"]
        for v in data
    )
    print(k, len(data), set(v["resolution_seconds"] for v in data), flush=True)
    if data:
        save(dest, json.dumps(data).encode())


if __name__ == "__main__":

    def job(k: str) -> None:
        try:
            (prices if k in cases else preview)(k)
        except Exception as e:
            print(k, type(e).__name__, str(e)[:55])

    with ThreadPoolExecutor(4) as ex:
        list(
            ex.map(
                job,
                [
                    "GlBnuKPbTO0",
                    "ox__f7ZdFyM",
                    "JZxNbgWyJUk",
                    "7vKCq52wWUY",
                    "google",
                    "JbsF1-IYL_c",
                    "kQRu7DdTTVA",
                    "OheUzrXsKrY",
                    "1fYEOVwlgpU",
                    "bHCRn9NZtPA",
                    "xRe4X6Q4O78",
                    "ha92_hfK9Po",
                    "SFKLTYwS9Fg",
                    *cases,
                ],
            )
        )
