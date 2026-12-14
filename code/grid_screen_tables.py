"""Sample-count tables from grid_event_screen.py, for one or two cropland sources side by side.

    python code/grid_screen_tables.py [share5km [glad3km]]

Counts are events (countries). Inside: >= M_IN clean cells (100 km2) per status. Controls: >= 10 or 40 same-country
cropland cells (250 / 1,000 km2) per status. The cap drops events whose footprint covers more than that share of the
country's land cells (the design's provisional cap is 75%). All thresholds come from config/sample_rules.yaml.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from rules import PIPELINE, RULES

ROOT = Path(__file__).resolve().parent.parent
DIR = ROOT / "data/derived/grid_screen"
M_IN = RULES["screen_min_inside_cells"]
CTRL_MIN = RULES["screen_min_control_cells"]
CAPS = RULES["footprint_cap_share"]
REPORT_Y0, REPORT_Y1 = RULES["screen_report_event_years"]
WN = {"pm2": "±2 years", "m1p2": "1 before / 2 after"}


def country_cells():
    path = DIR / "country_cells.csv"
    if path.exists():
        return pd.read_csv(path)
    import geopandas as gpd
    import rasterio.features
    from rasterio.transform import from_origin
    import make_control_zones as mc
    x0, y0, c = PIPELINE["grid"]["x0"], PIPELINE["grid"]["y0"], PIPELINE["grid"]["cell_km"] * 1000
    nx, ny = int(2 * -x0 // c) + 1, int(2 * y0 // c) + 1
    countries = gpd.read_parquet(ROOT / "data/derived/gadm_countries_simplified1km.parquet")
    iso_gw = {**mc.eg.iso_to_gw(), **mc.EXTRA_ISO_TO_GW}
    cid = rasterio.features.rasterize([(g, k + 1) for k, g in enumerate(countries.geometry.values)],
                                      out_shape=(ny, nx), transform=from_origin(x0, y0, c, c), dtype="int16")
    cid_gw = np.array([-1] + [iso_gw.get(i) or -1 for i in countries["GID_0"]], dtype=np.int32)
    gw, n = np.unique(cid_gw[cid[cid > 0]], return_counts=True)
    out = pd.DataFrame({"gwno": gw, "country_cells": n})
    out.to_csv(path, index=False)
    return out


def n(df):
    return f"{len(df):,} ({df['gwno'].nunique()})"


def table(d, w):
    rows = {}
    rows["all shock events"] = n(d)
    rows["clean inside cells, both statuses"] = n(d[(d[f"{w}_in_excl"] >= M_IN) & (d[f"{w}_in_incl"] >= M_IN)])
    one = d[d[f"{w}_in_crop_any"] >= M_IN]
    both = d[(d[f"{w}_in_crop_excl"] >= M_IN) & (d[f"{w}_in_crop_incl"] >= M_IN)]
    rows["inside cropland, >= one status"] = n(one)
    rows["inside cropland, both statuses"] = n(both)
    for base_name, base in (("one", one), ("both", both)):
        for N in CTRL_MIN:
            a = base[base[f"{w}_ctrl_crop_any"] >= N]
            b = base[(base[f"{w}_ctrl_crop_excl"] >= N) & (base[f"{w}_ctrl_crop_incl"] >= N)]
            rows[f"inside {base_name} + ctrl any status >= {N}"] = n(a)
            rows[f"inside {base_name} + ctrl both statuses >= {N}"] = n(b)
            if N == CTRL_MIN[0]:
                rows[f"inside {base_name} + ctrl both >= {N}, {REPORT_Y0}-{REPORT_Y1 % 100:02d} events"] = \
                    f"{int(b['year'].between(REPORT_Y0, REPORT_Y1).sum()):,}"
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sources", nargs="*", default=["share5km", "glad3km"])
    a = ap.parse_args()
    data = {}
    cc = country_cells()
    for s in a.sources:
        d = pd.read_csv(DIR / f"grid_screen_windows_{s}.csv").merge(cc, on="gwno", how="left")
        d["cov"] = d["fp_cells"] / d["country_cells"]
        data[s] = d
    for cap in [None] + CAPS:
        for w, wname in WN.items():
            cols = {}
            for s, d in data.items():
                dd = d if cap is None else d[d["cov"] <= cap]
                cols[s] = table(dd, w)
            print(f"\n=== Window {wname} | {'no footprint cap' if cap is None else f'footprint <= {cap:.0%} of country'}"
                  f" | events (countries) ===")
            print(pd.DataFrame(cols).to_string())
    if len(data) == 2:
        s1, s2 = list(data)
        m = data[s1].merge(data[s2], on="event_zone_id", suffixes=("_1", "_2"))
        print(f"\nPer-event agreement ({s1} vs {s2}, {len(m):,} events):")
        for w in WN:
            for k in ("in_crop_excl", "in_crop_incl", "ctrl_crop_excl", "ctrl_crop_incl"):
                x, y = m[f"{w}_{k}_1"], m[f"{w}_{k}_2"]
                print(f"  {w} {k:15s}: total cells {x.sum():>9,} vs {y.sum():>9,} ({x.sum() / max(y.sum(), 1) - 1:+.1%}); "
                      f"r = {np.corrcoef(x, y)[0, 1]:.3f}")


if __name__ == "__main__":
    main()
