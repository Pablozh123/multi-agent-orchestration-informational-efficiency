"""One Weather shard per test date, 19 UTC only, capped at 55 MB each."""

import time

from archive import (
    CACHE,
    DAYS,
    ROOT,
    UTC,
    date,
    datetime,
    hashlib,
    json,
    manifest,
    requests,
)


def download(d: date) -> None:
    name = f"{d}T19.weather.parquet"
    p = CACHE / name
    if p.exists():
        return
    meta = manifest(d)
    (item,) = [x for x in meta["files"] if x["file"] == name and x["role"] == "lean"]
    assert 0 < item["size"] < 55_000_000
    url = f"https://dl.pendulumflow.com/v3.1/{d}/19/{name}"
    with requests.Session() as client:
        client.trust_env = False
        r = client.get(url, timeout=90, allow_redirects=False)
        r.raise_for_status()
        digest = hashlib.sha256(r.content).hexdigest()
        if digest != item["sha256"] or len(r.content) != item["size"]:
            raise ValueError(name)
        with p.open("xb") as f:
            f.write(r.content)
        with (ROOT / "depth_sources.jsonl").open("a", encoding="utf8") as f:
            print(
                json.dumps([name, url, datetime.now(UTC).isoformat(), digest]), file=f
            )
        print(name, item["size"], flush=True)


if __name__ == "__main__":
    for d in reversed(DAYS[-23:]):
        try:
            download(d)
        except Exception as err:
            print(d, str(err)[:125], flush=True)
        time.sleep(1)
