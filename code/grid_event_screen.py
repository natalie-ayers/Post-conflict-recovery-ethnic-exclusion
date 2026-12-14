"""Grid (5 km) event screening: clean inside cells and same-country cropland control cells, by status, per window.

    python code/grid_event_screen.py [--crop-source share5km|glad3km] [--only-gw 345,80]

Windows: pm2 = 2 years before to 2 after; m1p2 = 1 before to 2 after. Only time-bounded shocks count as
contamination, for both inside cleaning and control exclusion. Cropland cell = cropland share >= CROP_SHARE% (map from
before the event year). All sample rules (windows, ring distances, cropland cutoff, shock types, status groups) come
from config/sample_rules.yaml; the grid and simplification settings from config/pipeline.yaml. Status = EPR inclusion of GeoEPR groups in the event year, own country only.
Cropland source: share5km (default) = data/cropland/GLAD-modis250/grid5km/cropshare_5km_<y>.tif, the 30 m GLAD maps
aggregated exactly onto this grid (the same layer the satellite analysis uses); glad3km = GLAD's own 3 km product
area-averaged onto the grid (the source of the first screens, Dec 2026).
Output: data/derived/grid_screen/grid_screen_windows_<source>.csv, one row per shock event (cell counts per window);
summarise with code/grid_screen_tables.py.
"""
import argparse
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import geopandas as gpd
import rasterio
import rasterio.features
import shapely
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject
from scipy.ndimage import distance_transform_edt

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data/derived/grid_screen"
sys.path.insert(0, str(ROOT / "code"))
import make_control_zones as mc  # noqa: E402
import zone_overlay as zo  # noqa: E402
from ee_recovery_pilot import cropland_map_year  # noqa: E402
from rules import PIPELINE, RULES  # noqa: E402

GRID = PIPELINE["grid"]
CELL_KM, X0, Y0 = GRID["cell_km"], GRID["x0"], GRID["y0"]
assert GRID["crs"] == zo.EQUAL_AREA_CRS
RING = RULES["control_ring"]
GAP, MULT, MIN_OUT, MAX_OUT = RING["gap_km"], RING["area_mult"], RING["min_outer_km"], RING["max_outer_km"]
WINDOWS = {w: (v["before"], v["after"]) for w, v in RULES["windows"].items()}
CROP_SHARE = RULES["cropland_cell_min_pct"]
FP_SIMPLIFY_M = PIPELINE["event_screen"]["footprint_simplify_m"]
EPR_SIMPLIFY_M = PIPELINE["event_screen"]["epr_simplify_m"]
NX, NY = int(2 * -X0 // (CELL_KM * 1000)) + 1, int(2 * Y0 // (CELL_KM * 1000)) + 1
T = from_origin(X0, Y0, CELL_KM * 1000, CELL_KM * 1000)
INV = ~T
t0 = time.time()


def log(msg):
    print(f"{msg}  [{time.time() - t0:.0f}s]", flush=True)


def burn(geoms, shape=(NY, NX), transform=T, values=None, dtype="uint8", all_touched=False):
    vals = values if values is not None else [1] * len(geoms)
    shapes = [(g, v) for g, v in zip(geoms, vals) if g is not None and not g.is_empty]
    if not shapes:
        return np.zeros(shape, dtype=dtype)
    return rasterio.features.rasterize(shapes, out_shape=shape, transform=transform, dtype=dtype, all_touched=all_touched)


ap = argparse.ArgumentParser()
ap.add_argument("--crop-source", choices=["share5km", "glad3km"], default="share5km")
ap.add_argument("--only-gw", help="rerun only events of these countries (comma list); writes a _patch file")
args = ap.parse_args()

crop = {}
for y in (2003, 2007, 2011, 2015, 2019):
    if args.crop_source == "glad3km":
        with rasterio.open(ROOT / f"data/cropland/GLAD-3km/Global_cropland_3km_{y}.tif") as src:
            dst = np.zeros((NY, NX), dtype=np.float32)
            reproject(src.read(1).astype(np.float32), dst, src_transform=src.transform, src_crs=src.crs,
                      dst_transform=T, dst_crs=zo.EQUAL_AREA_CRS, resampling=Resampling.average)
    else:
        with rasterio.open(ROOT / f"data/cropland/GLAD-modis250/grid5km/cropshare_5km_{y}.tif") as src:
            assert (src.height, src.width) == (NY, NX) and abs(src.transform.c - X0) < 1 and abs(src.transform.f - Y0) < 1
            dst = src.read(1)
    crop[y] = dst >= CROP_SHARE
log(f"cropland cells >= {CROP_SHARE}% from {args.crop_source}")

fps = mc.load_footprints(mc.FOOTPRINT_FILES)
fps["g"] = shapely.make_valid(shapely.simplify(fps.geometry.values, FP_SIMPLIFY_M, preserve_topology=True))
fps["zone_id"] = fps["disasterno"] + "_" + fps["gwno"].astype(str)
is_shock = fps["disastertype"].isin(mc.SHOCKS).to_numpy()
fyear = fps["year"].to_numpy()
fdisno = fps["disasterno"].to_numpy()

countries = gpd.read_parquet(ROOT / "data/derived/gadm_countries_simplified1km.parquet")
iso_gw = {**mc.eg.iso_to_gw(), **mc.EXTRA_ISO_TO_GW}
cid = burn(countries.geometry.values, values=list(range(1, len(countries) + 1)), dtype="int16")
cid_gw = np.array([-1] + [iso_gw.get(i) or -1 for i in countries["GID_0"]], dtype=np.int32)
cell_gw = cid_gw[cid]
land = cid > 0

years = sorted(fps["year"].unique())
shock_year = {y: burn(fps.loc[(fps["year"] == y) & is_shock, "g"].values, all_touched=True).astype(bool) for y in years}
shock_idx = np.where(is_shock)[0]
shock_tree = shapely.STRtree(fps["g"].values[shock_idx])
log("rasters built")

epr = zo.load_geoepr(2003)
epr["g"] = shapely.simplify(epr.geometry.values, EPR_SIMPLIFY_M)
e_tree = shapely.STRtree(epr["g"].values)
core = zo.epr_core_years(range(2003, 2024))
inclusion = {(r.gwgroupid, r.year): r.inclusion for r in core.itertuples()}

events = fps[is_shock].reset_index(drop=True)
ONLY_GW = [int(x) for x in args.only_gw.split(",")] if args.only_gw else []
if ONLY_GW:
    events = events[events["gwno"].isin(ONLY_GW)].reset_index(drop=True)
rows = []
for i, ev in enumerate(events.itertuples()):
    outer_km = mc.outer_distance_km(ev.footprint_km2, GAP, MULT, MIN_OUT, MAX_OUT)
    pad = outer_km * 1000 + 2 * CELL_KM * 1000
    minx, miny, maxx, maxy = ev.g.bounds
    c0, r0 = [int(v) for v in INV * (minx - pad, maxy + pad)]
    c1, r1 = [int(v) + 1 for v in INV * (maxx + pad, miny - pad)]
    c0, r0, c1, r1 = max(c0, 0), max(r0, 0), min(c1, NX), min(r1, NY)
    shape, wt, sl = (r1 - r0, c1 - c0), T * T.translation(c0, r0), (slice(r0, r1), slice(c0, c1))
    ev_gw = int(ev.gwno)
    same = np.isin(cell_gw[sl], mc.country_codes(ev_gw))

    fp_touch = burn([ev.g], shape, wt, all_touched=True).astype(bool)
    fp_cells = burn([ev.g], shape, wt).astype(bool) & same
    dist = distance_transform_edt(~fp_touch) * CELL_KM
    ring = (dist > GAP) & (dist <= outer_km) & land[sl] & same  # own country only
    cmap = crop[cropland_map_year(ev.year)][sl]

    excl_g = np.zeros(shape, dtype=bool)
    incl_g = np.zeros(shape, dtype=bool)
    x0, y1 = T * (c0, r0)
    x1, y0 = T * (c1, r1)
    for j in e_tree.query(shapely.box(x0, y0, x1, y1)):
        if epr["gwid"].iat[j] != ev_gw or not (epr["from"].iat[j] <= ev.year <= epr["to"].iat[j]):
            continue
        inc = inclusion.get((epr["gwgroupid"].iat[j], ev.year))
        if inc in ("excluded", "included"):
            m = burn([epr["g"].iat[j]], shape, wt).astype(bool)
            if inc == "excluded":
                excl_g |= m
            else:
                incl_g |= m
    any_g = excl_g | incl_g

    near = shock_idx[shock_tree.query(ev.g, predicate="intersects")]
    rec = {"event_zone_id": ev.zone_id, "gwno": ev_gw, "year": ev.year, "disastertype": ev.disastertype,
           "footprint_km2": ev.footprint_km2, "fp_cells": int(fp_cells.sum())}
    for w, (pre, post) in WINDOWS.items():
        # inside cleaning: drop cells inside another shock (not the same disaster) within the window
        cand = near[(fyear[near] >= ev.year - pre) & (fyear[near] <= ev.year + post) & (fdisno[near] != ev.disasterno)]
        other = burn(fps["g"].values[cand], shape, wt).astype(bool) if len(cand) else np.zeros(shape, dtype=bool)
        inside = fp_cells & ~other
        # controls: ring minus every shock footprint in the window
        window = np.zeros(shape, dtype=bool)
        for y in range(ev.year - pre, ev.year + post + 1):
            if y in shock_year:
                window |= shock_year[y][sl]
        ctrl = ring & ~window
        rec.update({
            f"{w}_in_clean": int(inside.sum()),
            f"{w}_in_excl": int((inside & excl_g).sum()), f"{w}_in_incl": int((inside & incl_g).sum()),
            f"{w}_in_crop_any": int((inside & cmap & any_g).sum()),
            f"{w}_in_crop_excl": int((inside & cmap & excl_g).sum()), f"{w}_in_crop_incl": int((inside & cmap & incl_g).sum()),
            f"{w}_ctrl": int(ctrl.sum()), f"{w}_ctrl_crop": int((ctrl & cmap).sum()),
            f"{w}_ctrl_crop_any": int((ctrl & cmap & any_g).sum()),
            f"{w}_ctrl_crop_excl": int((ctrl & cmap & excl_g).sum()), f"{w}_ctrl_crop_incl": int((ctrl & cmap & incl_g).sum()),
        })
    rows.append(rec)
    if (i + 1) % 1000 == 0:
        log(f"  {i + 1:,}/{len(events):,} events")

OUT.mkdir(parents=True, exist_ok=True)
name = f"grid_screen_windows_{args.crop_source}{'_patch' if ONLY_GW else ''}.csv"
pd.DataFrame(rows).to_csv(OUT / name, index=False)
log(f"wrote {OUT / name}")
log("done")
