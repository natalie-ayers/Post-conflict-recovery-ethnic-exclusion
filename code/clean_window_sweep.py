import time

import numpy as np
import pandas as pd
import shapely

LAST_GDIS_YEAR = 2018
SIMPLIFY_M = 2000


def pair_overlaps(footprints, target_ids, max_pre=5, max_post=5, simplify_m=SIMPLIFY_M, verbose=True):
    """Expensive step, run once: every same-country pair (target, other disaster) whose dates fall inside the widest
    window and whose outlines overlap, with the overlapping geometry. Narrower windows are applied afterwards."""
    t0 = time.time()
    fp = footprints[["fp_id", "gwno", "disastertype", "start_date", "end_date", "geometry"]].reset_index(drop=True)
    fp["end_date"] = fp["end_date"].fillna(fp["start_date"])
    geoms = fp.geometry.to_numpy()
    if simplify_m:
        geoms = shapely.make_valid(shapely.simplify(geoms, simplify_m, preserve_topology=True))
    bounds = shapely.bounds(geoms)
    pos = pd.Series(fp.index.values, index=fp["fp_id"].values)
    tgt = fp[fp["fp_id"].isin(target_ids)]

    others = fp[["fp_id", "gwno", "disastertype", "start_date", "end_date"]].rename(
        columns={"fp_id": "o_fp_id", "disastertype": "o_type", "start_date": "o_start", "end_date": "o_end"})
    cand = tgt[["fp_id", "gwno", "start_date"]].merge(others, on="gwno")
    cand = cand[cand["fp_id"] != cand["o_fp_id"]]
    cand = cand[(cand["o_start"] <= cand["start_date"] + pd.DateOffset(years=max_post))
                & (cand["o_end"] >= cand["start_date"] - pd.DateOffset(years=max_pre))]
    i, j = pos[cand["fp_id"]].to_numpy(), pos[cand["o_fp_id"]].to_numpy()
    keep = ((bounds[i, 0] <= bounds[j, 2]) & (bounds[j, 0] <= bounds[i, 2])
            & (bounds[i, 1] <= bounds[j, 3]) & (bounds[j, 1] <= bounds[i, 3]))
    cand, i, j = cand[keep], i[keep], j[keep]
    if verbose:
        print(f"{len(cand):,} candidate pairs ({time.time() - t0:.0f}s); intersecting...")
    inter = shapely.intersection(geoms[i], geoms[j])
    nonempty = shapely.area(inter) > 0
    pairs = cand[nonempty].assign(inter=inter[nonempty]).reset_index(drop=True)
    if verbose:
        print(f"{len(pairs):,} overlapping pairs ({time.time() - t0:.0f}s)")
    targets = tgt[["fp_id", "start_date"]].assign(area_km2=shapely.area(geoms[tgt.index.to_numpy()]) / 1e6)
    return pairs, targets


def flags_from_pairs(pairs, targets, first_year, pre_years=3, post_years=3, max_overlap=0.05,
                     exclude_types=(), last_year=LAST_GDIS_YEAR):
    """Cheap step: apply one window / tolerance / contaminant rule to the stored pairs."""
    p = pairs[~pairs["o_type"].isin(exclude_types)]
    p = p[(p["o_start"] <= p["start_date"] + pd.DateOffset(years=post_years))
          & (p["o_end"] >= p["start_date"] - pd.DateOffset(years=pre_years))]
    hit = p.groupby("fp_id")["inter"].apply(lambda g: shapely.area(shapely.union_all(g.to_numpy())) / 1e6)
    out = targets.copy()
    out["overlap_share"] = (out["fp_id"].map(hit).fillna(0) / out["area_km2"]).clip(upper=1)
    out["n_overlapping_events"] = out["fp_id"].map(p.groupby("fp_id").size()).fillna(0).astype(int)
    out["clean"] = out["overlap_share"] <= max_overlap
    out["window_observed"] = ((out["start_date"] - pd.DateOffset(years=pre_years) >= pd.Timestamp(f"{first_year}-01-01"))
                              & (out["start_date"] + pd.DateOffset(years=post_years) <= pd.Timestamp(f"{last_year}-12-31")))
    return out.drop(columns=["start_date", "area_km2"])


_UNION_CACHE = {}


def _union_km2_cached(fp_id, idx, geoms):
    key = (fp_id, tuple(idx))
    if key not in _UNION_CACHE:
        try:
            u = shapely.union_all(geoms)
        except shapely.errors.GEOSException:
            u = shapely.union_all(geoms, grid_size=1.0)
        _UNION_CACHE[key] = shapely.area(u) / 1e6
    return _UNION_CACHE[key]


def flags_from_pairs_fast(pairs, targets, first_year, pre_years=3, post_years=3, max_overlap=0.05,
                          exclude_types=(), last_year=LAST_GDIS_YEAR):
    """Same `clean` / `window_observed` as flags_from_pairs, but unions only when bounds can't decide, and caches unions.
    overlap_share is exact only for undecided footprints (NaN otherwise); use flags_from_pairs when you need all of it."""
    p = pairs[~pairs["o_type"].isin(exclude_types)]
    p = p[(p["o_start"] <= p["start_date"] + pd.DateOffset(years=post_years))
          & (p["o_end"] >= p["start_date"] - pd.DateOffset(years=pre_years))].copy()
    if "inter_km2" not in p.columns:
        p["inter_km2"] = shapely.area(p["inter"].to_numpy()) / 1e6
    area = targets.set_index("fp_id")["area_km2"]
    g = p.groupby("fp_id")["inter_km2"]
    lower = (g.max() / area.reindex(g.max().index))
    upper = (g.sum() / area.reindex(g.sum().index))
    out = targets.copy()
    lo = out["fp_id"].map(lower).fillna(0)
    up = out["fp_id"].map(upper).fillna(0)
    lo, up = lo.to_numpy(), up.to_numpy()
    clean = np.full(len(out), -1)                 # -1 undecided, 1 clean, 0 not clean
    clean[up <= max_overlap] = 1
    clean[lo > max_overlap] = 0
    share = np.full(len(out), np.nan)
    pg = {k: v for k, v in p.groupby("fp_id")}
    fids, areas = out["fp_id"].to_numpy(), out["area_km2"].to_numpy()
    for k in np.flatnonzero(clean == -1):
        sub = pg[fids[k]]
        km2 = _union_km2_cached(fids[k], sub.index.to_numpy(), sub["inter"].to_numpy())
        share[k] = min(km2 / areas[k], 1)
        clean[k] = int(share[k] <= max_overlap)
    out["overlap_share"] = share
    out["n_overlapping_events"] = out["fp_id"].map(p.groupby("fp_id").size()).fillna(0).astype(int)
    out["clean"] = clean == 1
    out["window_observed"] = ((out["start_date"] - pd.DateOffset(years=pre_years) >= pd.Timestamp(f"{first_year}-01-01"))
                              & (out["start_date"] + pd.DateOffset(years=post_years) <= pd.Timestamp(f"{last_year}-12-31")))
    return out.drop(columns=["start_date", "area_km2"])
