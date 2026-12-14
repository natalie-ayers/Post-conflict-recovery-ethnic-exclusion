"""Control zones for the satellite extraction.

v1  "never affected": for every non-statewide GeoEPR group, the part of its territory never inside any disaster
    footprint (any hazard type) in the study period. Very small in practice (median ~1% of a group's territory).

v2  event-specific rings: for each disaster event e (a shock footprint, disaster x country), land in a ring around
    e's footprint that is outside every footprint of ANY hazard type within +/- WINDOW years of e. Controls aren't
    limited to e's country or group: the ring is split by country and by GeoEPR group (with each group's EPR status
    in e's year, plus a "no group" remainder), so excluded/included cells outside the footprint can be compared with
    those inside it.

    Ring geometry (distances from the footprint's edge):
      inner edge  = --gap-km (default 25 km), so spillovers right next to the footprint aren't used as controls
      outer edge  = set so the ring's area is about --area-mult (default 2) x the footprint's area, using the
                    footprint's equivalent-circle radius r = sqrt(area / pi):
                    outer = sqrt(area_mult * r^2 + (r + gap)^2) - r
                    then clipped to [--min-outer-km, --max-outer-km] (default 50-250 km) so tiny footprints still get
                    a usable ring and huge ones don't reach climatically different areas
    Exclusions use the footprints' years (window = event year - WINDOW .. event year + WINDOW). Footprint data
    cover 2003-2023 (2023 partly), so windows reaching outside that are flagged window_complete = False.

Inputs (data/derived/): footprints_all_hazards.gpkg (GDIS 2003-2018), footprints_all_hazards_gadm.gpkg (EM-DAT GADM
2019-2023), footprint_composition.csv + gadm_footprint_composition.csv (event dates), GADM 4.1 country files
(country outlines, used as the land mask), GeoEPR + EPR Core.

Outputs (data/derived/): sat_zones_control_<v>.geojson (EPSG:4326, for `ee_recovery_pilot.py upload`) and
control_zones_<v>.csv (attributes for linking).

Usage (from the project root)
  python code/make_control_zones.py v1
  python code/make_control_zones.py v2 [--gap-km 25 --area-mult 2 --min-outer-km 50 --max-outer-km 250 --window 2]
  python code/make_control_zones.py v2 --limit 200        # quick test on the first 200 events
"""
import argparse
import math
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parent))
import emdat_gadm as eg  # noqa: E402
import zone_overlay as zo  # noqa: E402
from rules import RULES  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DERIVED = ROOT / "data/derived"
GADM_DIR = ROOT / "data/admin-boundaries/GADM-4.1"
GEOEPR_PATH = ROOT / "data/ethnic-groups/GeoEPR-2023/GeoEPR-2023.shp"
EQUAL_AREA_CRS = zo.EQUAL_AREA_CRS
FOOTPRINT_FILES = [DERIVED / "footprints_all_hazards.gpkg", DERIVED / "footprints_all_hazards_gadm.gpkg"]
COMPOSITION_FILES = [DERIVED / "footprint_composition.csv", DERIVED / "gadm_footprint_composition.csv"]
SHOCKS = set(eg.HAZARDS.values())
DATA_YEARS = (2003, 2023)  # years covered by the footprint files
BUFFER_SIMPLIFY_M = 1000  # ring edges needn't be finer than this; keeps buffering fast
EXTRA_ISO_TO_GW = {"XKO": 347}  # GADM's Kosovo code
# GDIS codes some countries as 999 (no GW code); recode those that are in GeoEPR. Palestine is deliberately left out.
GDIS_999_TO_GW = {"Belize": 80}
# Predecessor states: country cells on the grid carry today's codes. Serbia and Montenegro (345, to 2006)
# = Serbia 340 + Montenegro 341 + Kosovo 347.
PREDECESSOR_GW = {345: (340, 341, 347)}


def country_codes(gwno):
    """Grid country codes that count as `gwno`'s own territory."""
    return PREDECESSOR_GW.get(gwno, (gwno,))


def polygon_parts(geom, min_part_km2):
    """Polygon parts of a geometry, dropping parts smaller than min_part_km2 (slivers along footprint edges)."""
    if geom is None or geom.is_empty:
        return None
    parts = shapely.get_parts(shapely.get_parts(geom))  # unpack collections, then multipolygons
    parts = [p for p in parts if p.geom_type == "Polygon" and p.area / 1e6 >= min_part_km2]
    return shapely.MultiPolygon(parts) if parts else None


def load_footprints(files):
    fps = pd.concat([gpd.read_file(f).to_crs(EQUAL_AREA_CRS) for f in files], ignore_index=True)
    fps["gwno"] = fps["gwno"].astype(int)
    fix = (fps["gwno"] == 999) & fps["country"].isin(GDIS_999_TO_GW)
    fps.loc[fix, "gwno"] = fps.loc[fix, "country"].map(GDIS_999_TO_GW)
    return gpd.GeoDataFrame(fps, crs=EQUAL_AREA_CRS)


def write_outputs(zones_attrs, geoms, version, out_dir):
    zones = gpd.GeoDataFrame(zones_attrs.reset_index(drop=True), geometry=list(geoms), crs=EQUAL_AREA_CRS).to_crs("EPSG:4326")
    geo_path, csv_path = Path(out_dir) / f"sat_zones_control_{version}.geojson", Path(out_dir) / f"control_zones_{version}.csv"
    zones.to_file(geo_path, driver="GeoJSON", COORDINATE_PRECISION=5)  # ~1 m
    zones.drop(columns="geometry").to_csv(csv_path, index=False)
    print(f"\nWrote {geo_path} ({geo_path.stat().st_size / 1e6:.1f} MB) and {csv_path}")


# ================================================================================================ v1
def run_v1(args):
    fps = load_footprints(args.footprints)
    fps = fps[fps["year"] >= args.first_year]
    print(f"{len(fps):,} footprints ({fps['year'].min()}–{fps['year'].max()}, "
          f"{fps['disastertype'].nunique()} hazard types) from {len(args.footprints)} file(s)")
    affected = {gw: shapely.union_all(shapely.make_valid(g.geometry.values)) for gw, g in fps.groupby("gwno")}

    epr = gpd.read_file(GEOEPR_PATH)
    epr = epr[epr.geometry.notna() & (epr["type"] != "Statewide") & (epr["to"] >= args.first_year)].copy()
    epr = zo.prep_geoms(epr)
    print(f"{len(epr):,} non-statewide group polygons valid in {args.first_year}+, {epr['gwid'].nunique()} countries")

    controls = []
    for r in epr.itertuples():
        hit = affected.get(r.gwid)
        controls.append(polygon_parts(r.geometry if hit is None else shapely.difference(r.geometry, hit), args.min_part_km2))
    epr["control_geom"] = controls
    epr["group_km2"] = epr.area / 1e6
    epr["control_km2"] = pd.Series(shapely.area(np.array(controls, dtype=object)) / 1e6, index=epr.index).fillna(0)
    epr["control_share"] = epr["control_km2"] / epr["group_km2"]
    epr["country_has_footprints"] = epr["gwid"].isin(affected)

    keep = epr["control_km2"] >= args.min_zone_km2
    print(f"\nControl area share of group territory: median {epr['control_share'].median():.0%}; "
          f"{(epr['control_share'] == 0).sum()} polygons fully disaster-affected")
    print(f"Kept {keep.sum():,} control zones with ≥ {args.min_zone_km2} km² (dropped {(~keep).sum()})")

    out = epr[keep].copy()
    out["zone_id"] = "control_v1_" + out["gwgroupid"].astype(str) + "_" + out["from"].astype(str)
    out = out.assign(zone_type="control", source="control", control_version="v1")
    out = out.rename(columns={"from": "geoepr_from", "to": "geoepr_to", "type": "group_type"})
    cols = ["zone_id", "zone_type", "source", "control_version", "gwid", "statename", "gwgroupid", "group",
            "group_type", "geoepr_from", "geoepr_to", "group_km2", "control_km2", "control_share", "country_has_footprints"]
    write_outputs(out[cols], out["control_geom"].values, "v1", args.out_dir)


# ================================================================================================ v2
def load_countries(cache):
    """Country outlines from the GADM 4.1 files (ADM_ADM_0), equal-area, simplified to 1 km; cached."""
    if cache.exists():
        return gpd.read_parquet(cache)
    frames = []
    for f in sorted(GADM_DIR.glob("gadm41_*.gpkg")):
        if "ADM_ADM_0" in {n for n, _ in pyogrio.list_layers(f)}:
            frames.append(pyogrio.read_dataframe(f, layer="ADM_ADM_0", columns=["GID_0", "COUNTRY"]))
    c = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs=frames[0].crs).to_crs(EQUAL_AREA_CRS)
    c["geometry"] = shapely.make_valid(shapely.simplify(c.geometry.values, BUFFER_SIMPLIFY_M, preserve_topology=True))
    c.to_parquet(cache)
    return c


def outer_distance_km(area_km2, gap_km, area_mult, min_km, max_km):
    r = math.sqrt(area_km2 / math.pi)
    return min(max(math.sqrt(area_mult * r * r + (r + gap_km) ** 2) - r, min_km), max_km)


G = {}  # shared read-only data for worker processes (inherited via fork)


def ring_for_event(i):
    """Control pieces (one per country x group, plus no-group remainders) for event i."""
    a = G["args"]
    ev = G["events"].iloc[i]
    g, year = G["ev_geom"][i], int(ev["year"])
    outer_km = outer_distance_km(ev["footprint_km2"], a.gap_km, a.area_mult, a.min_outer_km, a.max_outer_km)
    outer = shapely.buffer(g, outer_km * 1000, quad_segs=4)
    ring = shapely.difference(outer, shapely.buffer(g, a.gap_km * 1000, quad_segs=4))

    # Remove every footprint (any hazard) within the time window
    idx = G["fp_tree"].query(outer, predicate="intersects")
    idx = idx[np.abs(G["fp_year"][idx] - year) <= a.window]
    if len(idx):
        excl = shapely.union_all(G["fp_geom"][idx])
        if a.excl_gap_km > 0:
            excl = shapely.buffer(excl, a.excl_gap_km * 1000, quad_segs=4)
        ring = shapely.difference(ring, excl)
    ring = polygon_parts(shapely.make_valid(ring), a.min_piece_km2)
    if ring is None:
        return []

    rows = []
    base = {"event_zone_id": ev["zone_id"], "disasterno": ev["disasterno"], "event_year": year,
            "event_start_date": ev["start_date"], "event_disastertype": ev["disastertype"],
            "event_source": ev["source"], "event_footprint_km2": ev["footprint_km2"],
            "ring_inner_km": a.gap_km, "ring_outer_km": round(outer_km, 1), "n_window_footprints": len(idx),
            "window_complete": DATA_YEARS[0] <= year - a.window and year + a.window <= DATA_YEARS[1]}
    pieces = []
    for c in G["c_tree"].query(ring, predicate="intersects"):  # split by country (also clips to land)
        piece = polygon_parts(shapely.make_valid(shapely.intersection(ring, G["c_geom"][c])), a.min_piece_km2)
        if piece is None:
            continue
        gw = G["c_gw"][c]
        cinfo = {"gwno": gw, "iso3": G["c_iso"][c], "control_country": G["c_name"][c]}
        groups = [j for j in G["e_tree"].query(piece, predicate="intersects")
                  if G["e_gwid"][j] == gw and G["e_from"][j] <= year <= G["e_to"][j]]
        for j in groups:
            gp = polygon_parts(shapely.make_valid(shapely.intersection(piece, G["e_geom"][j])), a.min_piece_km2)
            if gp is not None:
                status, inclusion = G["status"].get((G["e_gid"][j], year), (None, None))
                pieces.append(({**cinfo, "gwgroupid": G["e_gid"][j], "group": G["e_group"][j],
                                "group_type": G["e_type"][j], "status": status, "inclusion": inclusion}, gp))
        rest = piece if not groups else shapely.difference(piece, shapely.union_all(G["e_geom"][groups]))
        rest = polygon_parts(shapely.make_valid(rest), a.min_piece_km2)
        if rest is not None:
            pieces.append(({**cinfo, "gwgroupid": None, "group": None, "group_type": None,
                            "status": None, "inclusion": "no group"}, rest))
    ring_km2 = sum(shapely.area(p) for _, p in pieces) / 1e6  # land area, group pieces can overlap
    for info, geom in pieces:
        rows.append({**base, **info, "piece_km2": geom.area / 1e6, "ring_land_km2": ring_km2, "geometry": geom})
    return rows


def run_v2(args):
    fps = load_footprints(args.footprints)
    fps["zone_id"] = fps["disasterno"] + "_" + fps["gwno"].astype(str)
    fps["geom_s"] = shapely.make_valid(shapely.simplify(fps.geometry.values, BUFFER_SIMPLIFY_M, preserve_topology=True))
    comp = pd.concat([pd.read_csv(f, usecols=["zone_id", "start_date"]) for f in COMPOSITION_FILES if f.exists()])
    events = fps[fps["disastertype"].isin(SHOCKS)].merge(comp.drop_duplicates("zone_id"), on="zone_id", how="left")
    if args.sample:
        events = events.sample(n=min(args.sample, len(events)), random_state=args.seed)
    if args.limit:
        events = events.iloc[: args.limit]
    events = events.reset_index(drop=True)
    print(f"{len(fps):,} footprints of all hazard types ({fps['year'].min()}–{fps['year'].max()}); "
          f"{len(events):,} shock events get control rings")

    countries = load_countries(DERIVED / "gadm_countries_simplified1km.parquet")
    iso_gw = {**eg.iso_to_gw(), **EXTRA_ISO_TO_GW}
    epr = zo.load_geoepr(DATA_YEARS[0], GEOEPR_PATH)
    core = zo.epr_core_years(range(DATA_YEARS[0] - args.window, DATA_YEARS[1] + 1))
    G.update(
        args=args, events=events, ev_geom=events["geom_s"].values,
        fp_geom=fps["geom_s"].values, fp_year=fps["year"].to_numpy(), fp_tree=shapely.STRtree(fps["geom_s"].values),
        c_geom=countries.geometry.values, c_tree=shapely.STRtree(countries.geometry.values),
        c_gw=[iso_gw.get(i) for i in countries["GID_0"]], c_iso=countries["GID_0"].tolist(),
        c_name=countries["COUNTRY"].tolist(),
        e_geom=epr.geometry.values, e_tree=shapely.STRtree(epr.geometry.values), e_gwid=epr["gwid"].to_numpy(),
        e_from=epr["from"].to_numpy(), e_to=epr["to"].to_numpy(), e_gid=epr["gwgroupid"].to_numpy(),
        e_group=epr["group"].tolist(), e_type=epr["type"].tolist(),
        status={(r.gwgroupid, r.year): (r.status, r.inclusion) for r in core.itertuples()},
    )
    t0 = time.time()
    if args.workers <= 1:
        rows = []
        for i in range(len(events)):
            rows += ring_for_event(i)
            if (i + 1) % 100 == 0:
                print(f"  {i + 1:,}/{len(events):,} events, {time.time() - t0:.0f}s", flush=True)
    else:
        with Pool(args.workers) as pool:
            rows = [r for rs in pool.imap(ring_for_event, range(len(events)), chunksize=4) for r in rs]
    print(f"Rings built in {time.time() - t0:.0f}s")
    out = pd.DataFrame(rows)
    if out.empty:
        raise SystemExit("No control pieces produced.")

    gid = out["gwgroupid"].astype("Int64").astype(str).replace("<NA>", "nogroup")
    cc = out["gwno"].astype("Int64").astype(str).where(out["gwno"].notna(), out["iso3"])
    out["zone_id"] = "c2_" + out["event_zone_id"] + "_" + cc + "_" + gid
    dup = out.groupby("zone_id").cumcount()
    out.loc[dup > 0, "zone_id"] += "_" + dup[dup > 0].astype(str)
    out = out.assign(zone_type="control", source="control", control_version="v2")
    out["ring_area_ratio"] = out["ring_land_km2"] / out["event_footprint_km2"]

    ev_summary = out.drop_duplicates("event_zone_id")
    print(f"\n{len(out):,} control pieces for {ev_summary['event_zone_id'].nunique():,} of {len(events):,} events "
          f"(events with no control land left: {len(events) - ev_summary['event_zone_id'].nunique()})")
    print(f"Ring outer edge (km): {ev_summary['ring_outer_km'].describe()[['min', '25%', '50%', '75%', 'max']].round(0).to_dict()}")
    print(f"Control land / footprint area: {ev_summary['ring_area_ratio'].describe()[['25%', '50%', '75%']].round(2).to_dict()}")
    print(f"Window footprints removed per event: median {ev_summary['n_window_footprints'].median():.0f}; "
          f"window_complete for {ev_summary['window_complete'].mean():.0%} of events")
    print(f"Pieces by inclusion: {out['inclusion'].value_counts(dropna=False).to_dict()}")
    print(f"Pieces outside the event's country: {(out['gwno'] != out['event_zone_id'].str.split('_').str[1].astype(float)).mean():.0%}")

    cols = [c for c in out.columns if c != "geometry"]
    first = ["zone_id", "zone_type", "source", "control_version", "disasterno", "event_zone_id"]
    write_outputs(out[first + [c for c in cols if c not in first]], out["geometry"].values, "v2", args.out_dir)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="version", required=True)
    for v, fn in [("v1", run_v1), ("v2", run_v2)]:
        s = sub.add_parser(v)
        s.add_argument("--footprints", nargs="+", default=FOOTPRINT_FILES, help="all-hazard footprint files")
        s.add_argument("--out-dir", default=DERIVED)
        s.set_defaults(fn=fn)
    v1 = sub.choices["v1"]
    v1.add_argument("--first-year", type=int, default=2003)
    v1.add_argument("--min-part-km2", type=float, default=5)
    v1.add_argument("--min-zone-km2", type=float, default=25)
    v2 = sub.choices["v2"]
    v2.add_argument("--gap-km", type=float, default=RULES["control_ring"]["gap_km"], help="inner edge of the ring, km from the footprint")
    v2.add_argument("--area-mult", type=float, default=RULES["control_ring"]["area_mult"], help="target ring area as a multiple of footprint area")
    v2.add_argument("--min-outer-km", type=float, default=RULES["control_ring"]["min_outer_km"])
    v2.add_argument("--max-outer-km", type=float, default=RULES["control_ring"]["max_outer_km"])
    v2.add_argument("--window", type=int, default=2, help="exclude footprints within +/- this many years")
    v2.add_argument("--excl-gap-km", type=float, default=0, help="also keep this far from other window footprints")
    v2.add_argument("--min-piece-km2", type=float, default=25, help="drop control pieces smaller than this")
    v2.add_argument("--limit", type=int, help="only the first N events (for testing)")
    v2.add_argument("--sample", type=int, help="a random sample of N events (for checking the ring logic)")
    v2.add_argument("--seed", type=int, default=1)
    v2.add_argument("--workers", type=int, default=16)
    a = p.parse_args()
    a.fn(a)
