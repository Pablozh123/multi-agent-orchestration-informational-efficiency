"""Only validated NOAA classifications are used. Local east/north grid in km."""

from datetime import datetime

import h5py
import numpy as np
import pandas as pd
from archive import DAYS, ROOT, at, scene
from pyproj import Geod, Proj

# Reported AWC locations (station, not terminal or city centre).
LOCATION = dict(
    LAX=(-118.3866, 33.9382), SFO=(-122.3656, 37.6196), SEA=(-122.3144, 47.4447)
)
STEP = 2500
C = 30
Y, X = np.mgrid[-C : C + 1, -C : C + 1]
GRID = {}
for s, (lon, lat) in LOCATION.items():
    GRID[s] = Geod(ellps="WGS84").fwd(
        np.full(X.shape, lon),
        np.full(X.shape, lat),
        np.degrees(np.arctan2(X, -Y)),
        STEP * np.hypot(X, Y),
    )[:2]


def cutout(h: h5py.File, s: str) -> np.ndarray:
    a = h["goes_imager_projection"].attrs
    z = a["perspective_point_height"].item()
    proj = Proj(
        proj="geos",
        h=z,
        lon_0=a["longitude_of_projection_origin"].item(),
        a=a["semi_major_axis"].item(),
        b=a["semi_minor_axis"].item(),
        sweep="x",
    )
    xx, yy = proj(*GRID[s])

    def axis(k: str, p: np.ndarray) -> np.ndarray:
        v = h[k]
        line = z * (
            v[:].astype(float) * v.attrs["scale_factor"] + v.attrs["add_offset"]
        )
        ij = np.rint((p - line[0]) / (line[1] - line[0])).astype(int)
        assert (
            ij.min() >= 0 and ij.max() < len(line) and np.max(abs(p - line[ij])) < 1100
        )
        return ij

    i, j = axis("y", yy), axis("x", xx)
    cut = np.s_[i.min() : i.max() + 1, j.min() : j.max() + 1]
    b = h["BCM"][cut].astype(float)
    b[(h["DQF"][cut] != 0) | (b > 1)] = np.nan
    return b[i - i.min(), j - j.min()]


def block(a: np.ndarray, dy: int = 0, dx: int = 0, r: int = 2) -> np.ndarray:
    return a[C + dy - r : C + dy + r + 1, C + dx - r : C + dx + r + 1]


def mean(a: np.ndarray) -> float:
    return float(np.nanmean(a)) if np.isfinite(a).mean() >= 0.8 else np.nan


def displacement(frames: list) -> tuple:
    # Match the central 21x21 cells to the preceding masks under one translation per 10 min.
    candidates = []
    for y in range(-6, 7):
        for x in range(-6, 7):
            diff = [
                np.abs(block(b, r=10) - block(a, -y, -x, 10))
                for a, b in zip(frames, frames[1:])
            ]
            error = mean(np.stack(diff))
            if np.isfinite(error):
                candidates.append((error, y * y + x * x, y, x))
    if not candidates:
        return 0, 0, 0.0
    candidates.sort()
    baseline = next((e for e, r, _, _ in candidates if not r), 0.0)
    best, _, y, x = candidates[0]
    if baseline <= best or (len(candidates) > 1 and candidates[1][0] == best):
        return 0, 0, 0.0
    return y, x, baseline - best


def motion(frames: list) -> dict:
    assert len(frames) == 3
    old, mid, a = frames
    y, x, gain = displacement(frames)
    here = mean(block(a))
    trend = here - mean(block(old))
    future = mean(block(a, -4 * y, -4 * x))
    reverse = mean(block(a, 4 * y, 4 * x))
    return dict(
        here=here,
        west=mean(block(a, 0, -6, 4)),
        east=mean(block(a, 0, 6, 4)),
        north=mean(block(a, -6, 0, 4)),
        south=mean(block(a, 6, 0, 4)),
        change=trend,
        incoming=future - here,
        back=reverse - here,
        east_cells=x,
        north_cells=-y,
        gain=gain,
        advected=future,
        reversed_cover=reverse,
        kmh=np.hypot(x, y) * STEP * 6 / 1000,
        bearing=np.degrees(np.arctan2(x, -y)) % 360 if x or y else None,
        mid=mean(block(mid)),
        initial=mean(block(old)),
    )


def load(d, minute: int) -> tuple:
    path, key, ts, size = scene(d, minute)
    assert path.stat().st_size == size
    with h5py.File(path) as h:
        start, end, created = (
            datetime.fromisoformat(h.attrs[k].decode())
            for k in ("time_coverage_start", "time_coverage_end", "date_created")
        )
        assert start < end <= created and abs((ts - created).total_seconds()) < 300
        if minute != 51:
            assert (
                end < at(d, 11, 20) and created < at(d, 11, 20) and ts < at(d, 11, 20)
            )
        else:
            assert start > at(d)
        row = dict(
            day=str(d),
            minute=minute,
            key=key,
            start=start,
            end=end,
            created=created,
            modified=ts,
            lead_s=(at(d) - ts).total_seconds(),
        )
        return row, {s: cutout(h, s) for s in LOCATION}


def build() -> None:
    inputs = []
    metadata = []
    masks = {}
    verify = []
    for d in DAYS:
        stack = []
        for minute in [-9, 1, 11]:
            row, m = load(d, minute)
            stack.append(m)
            metadata.append(row)
        for s in LOCATION:
            frames = [obj[s] for obj in stack]
            inputs.append(dict(day=str(d), s=s, **motion(frames)))
            masks[f"{d}_{s}"] = np.stack(frames)
    pd.DataFrame(inputs).to_csv(ROOT / "clouds.csv", index=False)
    np.savez_compressed(ROOT / "masks.npz", **masks)
    # Outcome only, never part of estimation.
    for d in DAYS[-23:]:
        row, m = load(d, 51)
        metadata.append(row)
        for s in ("SEA", "SFO"):
            verify.append(dict(day=str(d), s=s, observed=mean(block(m[s]))))
    pd.DataFrame(verify).to_csv(ROOT / "cloud_check.csv", index=False)
    pd.DataFrame(metadata).to_csv(ROOT / "scans.csv", index=False)


if __name__ == "__main__":
    build()
