"""Shared logic for overlaying disaster footprints with GeoEPR groups and writing satellite zone files.

Same rules as explore_epr_disaster_overlap.ipynb (which keeps its own inline copy), packaged so other footprint
sources -- the EM-DAT GADM extension -- produce identical zones and tables:
- a group matches a footprint only in the same country and if its GeoEPR polygon was valid in the disaster year
- group status comes from EPR Core for the disaster year
- shares are area shares in an equal-area projection; overlaps under MIN_SHARE of a footprint are dropped
"""
from pathlib import Path

import geopandas as gpd
import pandas as pd
import shapely

ROOT = Path(__file__).resolve().parent.parent
GEOEPR_PATH = ROOT / "data/ethnic-groups/GeoEPR-2023/GeoEPR-2023.shp"
EPR_CORE_PATH = ROOT / "data/ethnic-groups/EPR-2023.csv"

EQUAL_AREA_CRS = "EPSG:6933"
SIMPLIFY_M = 250
MIN_SHARE = 0.01

STATUS_ORDER = ["MONOPOLY", "DOMINANT", "SENIOR PARTNER", "JUNIOR PARTNER", "POWERLESS", "DISCRIMINATED",
                "SELF-EXCLUSION", "IRRELEVANT", "STATE COLLAPSE"]
STATUS_GROUP = {
    "MONOPOLY": "included", "DOMINANT": "included", "SENIOR PARTNER": "included", "JUNIOR PARTNER": "included",
    "POWERLESS": "excluded", "DISCRIMINATED": "excluded", "SELF-EXCLUSION": "excluded",
    "IRRELEVANT": "other", "STATE COLLAPSE": "other",
}


def prep_geoms(gdf, simplify_m=SIMPLIFY_M):
    """Project to equal-area, simplify, and repair invalid shapes."""
    gdf = gdf.to_crs(EQUAL_AREA_CRS)
    gdf["geometry"] = shapely.make_valid(shapely.simplify(gdf.geometry.values, simplify_m, preserve_topology=True))
    return gdf


def polygonal(geoms):
    """Keep only polygon parts. Intersections and repairs can leave stray lines/points that Earth Engine rejects."""
    parts, idx = shapely.get_parts(geoms, return_index=True)
    parts, idx2 = shapely.get_parts(parts, return_index=True)  # second pass unpacks multipolygons inside collections
    idx = idx[idx2]
    keep = shapely.get_type_id(parts) == 3  # Polygon
    out = shapely.multipolygons(parts[keep], indices=idx[keep])
    result = pd.Series([None] * len(geoms), dtype=object)
    result.iloc[pd.unique(idx[keep])] = list(out)
    return result.to_numpy()


def load_geoepr(first_year, path=GEOEPR_PATH):
    """GeoEPR group polygons valid in or after first_year, projected and simplified; positional index."""
    epr = gpd.read_file(path)
    epr = epr[epr.geometry.notna() & (epr["to"] >= first_year)].copy()
    return prep_geoms(epr).reset_index(drop=True)


def epr_core_years(years, path=EPR_CORE_PATH):
    """EPR Core expanded to one row per group x year: status, inclusion, national population share, regional autonomy."""
    core = pd.read_csv(path)
    core["inclusion"] = core["status"].map(STATUS_GROUP)
    cy = pd.DataFrame(
        [(r.gwgroupid, y, r.status, r.inclusion, r.size, r.reg_aut)
         for r in core.rename(columns={"from": "start", "to": "end"}).itertuples()
         for y in years if r.start <= y <= r.end],
        columns=["gwgroupid", "year", "status", "inclusion", "pop_share", "reg_aut"],
    )
    cy["status"] = pd.Categorical(cy["status"], categories=STATUS_ORDER, ordered=True)
    return cy


def overlay_groups(footprints, epr, core_years, min_share=MIN_SHARE):
    """One row per footprint x group: overlap area, share of footprint, group attributes and status in that year.

    footprints needs fp_id (= positional index), gwno, year, footprint_km2, total_affected and geometry, all in
    EQUAL_AREA_CRS; epr comes from load_geoepr. Keeps the overlap geometry in `overlap_geom`.
    """
    assert (footprints["fp_id"].to_numpy() == range(len(footprints))).all(), "fp_id must be the positional index"
    pairs = gpd.sjoin(footprints[["fp_id", "gwno", "year", "geometry"]], epr[["gwid", "from", "to", "geometry"]],
                      predicate="intersects")
    pairs = pairs[(pairs["gwno"] == pairs["gwid"]) & pairs["year"].between(pairs["from"], pairs["to"])]
    overlap = shapely.intersection(footprints.geometry.values[pairs["fp_id"].to_numpy()],
                                   epr.geometry.values[pairs["index_right"].to_numpy()])
    pairs["overlap_km2"] = shapely.area(overlap) / 1e6
    pairs["overlap_geom"] = overlap

    fp_groups = (
        pairs[["fp_id", "index_right", "overlap_km2", "overlap_geom"]]
        .merge(footprints.drop(columns="geometry"), on="fp_id")
        .merge(epr.drop(columns=["geometry", "gwid", "from", "to", "sqkm"]).rename(columns={"type": "group_type"}),
               left_on="index_right", right_index=True)
        .drop(columns="index_right")
    )
    fp_groups["share_of_footprint"] = fp_groups["overlap_km2"] / fp_groups["footprint_km2"]
    fp_groups = fp_groups[fp_groups["share_of_footprint"] >= min_share]
    fp_groups = fp_groups.merge(core_years, on=["gwgroupid", "year"], how="left")
    fp_groups["statewide"] = fp_groups["group_type"] == "Statewide"
    fp_groups["affected_apportioned"] = fp_groups["total_affected"] * fp_groups["share_of_footprint"].clip(upper=1)
    return fp_groups.sort_values(["disasterno", "country", "share_of_footprint"], ascending=[True, True, False])


def summarize_footprints(footprints, fp_groups):
    """Add group make-up per footprint: n_groups, largest group and status, excluded groups and excluded area share."""
    def union_share(d):
        return shapely.area(shapely.union_all(d["overlap_geom"].to_numpy())) / 1e6 / d["footprint_km2"].iloc[0]

    excl_share = (fp_groups[fp_groups["inclusion"] == "excluded"].groupby("fp_id")
                  .apply(union_share).rename("excluded_area_share"))
    summary = (
        fp_groups.groupby("fp_id")
        .agg(n_groups=("group", "nunique"), largest_group=("group", "first"),
             largest_group_status=("status", "first"), largest_share=("share_of_footprint", "first"),
             n_excluded_groups=("inclusion", lambda s: (s == "excluded").sum()),
             groups=("group", lambda g: "; ".join(g)), has_statewide=("statewide", "any"))
        .join(excl_share)
        .reset_index()
    )
    out = footprints.drop(columns=summary.columns.drop("fp_id"), errors="ignore").merge(summary, on="fp_id", how="left")
    out["n_groups"] = out["n_groups"].fillna(0).astype(int)
    out["n_excluded_groups"] = out["n_excluded_groups"].fillna(0).astype(int)
    out["excluded_area_share"] = out["excluded_area_share"].fillna(0)
    return out


def write_zone_geojson(attrs, geoms, path):
    """Polygon-only zones in EPSG:4326 (as Earth Engine expects), dates as ISO strings, ~1 m coordinate precision."""
    gdf = gpd.GeoDataFrame(attrs.reset_index(drop=True), geometry=polygonal(geoms), crs=EQUAL_AREA_CRS)
    gdf = gdf[gdf.geometry.notna()].to_crs("EPSG:4326")
    for c in gdf.columns:
        if pd.api.types.is_datetime64_any_dtype(gdf[c]):
            gdf[c] = gdf[c].dt.strftime("%Y-%m-%d")
        elif isinstance(gdf[c].dtype, pd.CategoricalDtype):
            gdf[c] = gdf[c].astype(str)
    gdf.to_file(path, driver="GeoJSON", COORDINATE_PRECISION=5)
    return gdf
