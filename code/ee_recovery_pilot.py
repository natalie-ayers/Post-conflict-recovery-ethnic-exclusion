"""Full satellite time series for every disaster zone, via Google Earth Engine.

Zones come from explore_epr_disaster_overlap.ipynb (data/derived/):
  sat_zones_footprints.geojson        one polygon per disaster x country footprint   (zone_type = "footprint")
  sat_zones_footprint_groups.geojson  each footprint split by ethnic group            (zone_type = "group")

For every zone this pulls each dataset at its native time step over its whole record. Windowing around disaster dates,
seasonal aggregation and anomalies all happen afterwards (step 3), so Earth Engine never needs re-running for those.

Datasets (one row per zone x image):
  modis_terra   MOD13Q1, 16-day composites from 2000      EVI/NDVI over all land (no land-cover mask yet)
  modis_aqua    MYD13Q1, 16-day composites from 2002      same; offset 8 days from Terra, so together ~8-day
  viirs_vcm     VIIRS DNB monthly, from 2012              nightlight radiance (no stray-light correction)
  viirs_vcmsl   VIIRS DNB monthly stray-light corrected   better at high latitudes in summer; starts later

Output columns (per dataset):
  MODIS: evi_mean, evi_count, ndvi_mean, obs_doy_mean, px_count
         Pixels flagged snow/ice or cloudy (SummaryQA > 1) are masked; evi_count = usable pixels, px_count = all pixels
         in the zone, so evi_count / px_count is the cloud-free share. obs_doy = actual day of year observed.
  VIIRS: avg_rad_mean/_count (radiance where cf_cvg > 0), cf_cvg_mean (cloud-free observations per pixel), px_count

Steps (run from the project root, after `earthengine authenticate`)
  1. python code/ee_recovery_pilot.py check   --project recovery-ethnic-exclusion
  2. python code/ee_recovery_pilot.py upload  --project recovery-ethnic-exclusion [--dry-run]
     python code/ee_recovery_pilot.py tasks   --project recovery-ethnic-exclusion   # wait until uploads COMPLETED
  3. python code/ee_recovery_pilot.py extract --project recovery-ethnic-exclusion --disasters 2015-0123 --years 2014-2016
     (pilot on one disaster first -- tagged "_pilot" automatically -- check the CSVs, then run everything:)
     python code/ee_recovery_pilot.py extract --project recovery-ethnic-exclusion
     python code/ee_recovery_pilot.py tasks   --project recovery-ethnic-exclusion
  4. Download the Drive folder (default "ee_recovery_exports") to data/derived/satellite_raw/, then
     python code/ee_recovery_pilot.py combine

UNTESTED against live Earth Engine. `check` verifies the dataset IDs, bands and date ranges first.
"""
import argparse
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DERIVED = ROOT / "data/derived"

DATASETS = {
    "modis_terra": {"collection": "MODIS/061/MOD13Q1", "kind": "modis"},
    "modis_aqua": {"collection": "MODIS/061/MYD13Q1", "kind": "modis"},
    "viirs_vcm": {"collection": "NOAA/VIIRS/DNB/MONTHLY_V1/VCMCFG", "kind": "viirs"},
    "viirs_vcmsl": {"collection": "NOAA/VIIRS/DNB/MONTHLY_V1/VCMSLCFG", "kind": "viirs"},
}
SCALE = {"modis": 231.656358264, "viirs": 463.312716528}  # native nominal pixel sizes (m)
OUTPUT_BANDS = {
    "modis": ["evi_mean", "evi_count", "ndvi_mean", "obs_doy_mean", "px_count"],
    "viirs": ["avg_rad_mean", "avg_rad_count", "cf_cvg_mean", "px_count"],
}
VI_SCALE = 0.0001
TILE_SCALE = 4  # trades speed for memory; raise to 8-16 if tasks fail with "User memory limit exceeded"
ZONE_PROPS = ["zone_id", "zone_type", "disasterno"]


def init(project):
    import ee
    ee.Initialize(project=project)
    return ee


def asset_folder(args):
    return args.asset_folder or f"projects/{args.project}/assets/zones"


def list_zone_assets(ee, folder):
    ids, token = [], None
    while True:
        params = {"parent": folder, "pageSize": 1000}
        if token:
            params["pageToken"] = token
        res = ee.data.listAssets(params)
        ids += [a.get("id") or a["name"] for a in res.get("assets", []) if a.get("type") == "TABLE"]
        token = res.get("nextPageToken")
        if not token:
            return sorted(ids)


def task_states(ee):
    """Latest state for each task description, so finished work can be skipped on re-runs."""
    states = {}
    for t in reversed(ee.batch.Task.list()):  # list is newest first; iterate oldest first so newest wins
        s = t.status()
        states[s.get("description")] = s.get("state")
    return states


# ---------------------------------------------------------------- check
def check(args):
    ee = init(args.project)
    for name, d in DATASETS.items():
        col = ee.ImageCollection(d["collection"])
        first = ee.Date(col.aggregate_min("system:time_start")).format("YYYY-MM-dd").getInfo()
        last = ee.Date(col.aggregate_max("system:time_start")).format("YYYY-MM-dd").getInfo()
        print(f"{name:12s} {d['collection']}\n  {col.size().getInfo()} images, {first} to {last}\n"
              f"  bands {col.first().bandNames().getInfo()}")
    folder = asset_folder(args)
    try:
        print(f"Zone assets in {folder}: {len(list_zone_assets(ee, folder))}")
    except Exception:
        print(f"Zone asset folder {folder} doesn't exist yet (run `upload`).")


# ---------------------------------------------------------------- upload
def load_zones(args):
    import geopandas as gpd
    fp = gpd.read_file(args.footprints)
    fp = fp.assign(zone_type="footprint")[ZONE_PROPS + ["geometry"]]
    gr = gpd.read_file(args.groups)
    gr = gr.assign(zone_type="group").drop(columns="zone_id").rename(columns={"group_zone_id": "zone_id"})[ZONE_PROPS + ["geometry"]]
    zones = gpd.GeoDataFrame(pd_concat([fp, gr]), crs=fp.crs)
    if zones.crs.to_epsg() != 4326:
        raise SystemExit(f"zones must be EPSG:4326, got {zones.crs}")
    if not zones["zone_id"].is_unique:
        raise SystemExit("zone_id values are not unique")
    return zones


def pd_concat(frames):
    import pandas as pd
    return pd.concat(frames, ignore_index=True)


def chunk_features(zones, max_bytes):
    """Split zones into chunks whose GeoJSON stays under max_bytes (Earth Engine caps request size at ~10 MB)."""
    chunks, cur, cur_size = [], [], 0
    for row in zones.itertuples(index=False):
        geom = json.loads(json.dumps(row.geometry.__geo_interface__))
        size = len(json.dumps(geom))
        if cur and cur_size + size > max_bytes:
            chunks.append(cur)
            cur, cur_size = [], 0
        cur.append(({p: getattr(row, p) for p in ZONE_PROPS}, geom))
        cur_size += size
    if cur:
        chunks.append(cur)
    return chunks


def upload(args):
    zones = load_zones(args)
    chunks = chunk_features(zones, int(args.max_mb * 1e6))
    sizes = [sum(len(json.dumps(g)) for _, g in c) / 1e6 for c in chunks]
    print(f"{len(zones):,} zones ({zones['zone_type'].value_counts().to_dict()}) in {len(chunks)} chunks; "
          f"largest chunk {max(sizes):.1f} MB")
    if args.dry_run:
        return

    ee = init(args.project)
    folder = asset_folder(args)
    try:
        ee.data.createAsset({"type": "FOLDER"}, folder)
    except Exception as e:
        if "exist" not in str(e).lower():
            raise
    existing = set(list_zone_assets(ee, folder))
    states = task_states(ee)
    started = 0
    for i, chunk in enumerate(chunks):
        asset_id, desc = f"{folder}/zones_{i:03d}", f"upload_zones_{i:03d}"
        if asset_id in existing or states.get(desc) in ("READY", "RUNNING"):
            continue
        fc = ee.FeatureCollection([ee.Feature(ee.Geometry(g, "EPSG:4326", False), props) for props, g in chunk])
        ee.batch.Export.table.toAsset(collection=fc, description=desc, assetId=asset_id).start()
        started += 1
    print(f"Started {started} upload tasks into {folder} ({len(chunks) - started} already done or running). "
          "Check progress with `tasks`.")


# ---------------------------------------------------------------- extract
def parse_years(s):
    if "-" in s:
        a, b = s.split("-")
        return list(range(int(a), int(b) + 1))
    return [int(y) for y in s.split(",")]


def extract(args):
    ee = init(args.project)
    folder = asset_folder(args)
    assets = list_zone_assets(ee, folder)
    if not assets:
        raise SystemExit(f"No zone tables in {folder}; run `upload` and wait for the tasks to finish.")
    zones = ee.FeatureCollection([ee.FeatureCollection(a) for a in assets]).flatten()
    if args.zone_type != "all":
        zones = zones.filter(ee.Filter.eq("zone_type", args.zone_type))
    if args.disasters:
        zones = zones.filter(ee.Filter.inList("disasterno", args.disasters.split(",")))
    zones = zones.select(ZONE_PROPS)

    px = ee.Image.constant(1).rename("px")

    def prep_modis(img):
        good = img.select("SummaryQA").lte(1)  # 0 = good, 1 = marginal; 2 = snow/ice, 3 = cloudy
        return ee.Image.cat(
            img.select("EVI").multiply(VI_SCALE).updateMask(good).rename("evi"),
            img.select("NDVI").multiply(VI_SCALE).updateMask(good).rename("ndvi"),
            img.select("DayOfYear").updateMask(good).rename("obs_doy"), px,
        ).copyProperties(img, ["system:time_start"])

    def prep_viirs(img):
        cvg = img.select("cf_cvg")
        return ee.Image.cat(
            img.select("avg_rad").updateMask(cvg.gt(0)), cvg, px
        ).copyProperties(img, ["system:time_start"])

    reducer = ee.Reducer.mean().combine(ee.Reducer.count(), sharedInputs=True)
    states = task_states(ee) if not args.force else {}
    names = list(DATASETS) if args.datasets == "all" else args.datasets.split(",")
    years = parse_years(args.years)
    # Pilot runs get their own task names so they don't count as "done" for the full run
    tag = args.tag or ("pilot" if args.disasters else None)
    suffix = f"_{tag}" if tag else ""
    started = skipped = empty = 0

    for name in names:
        d = DATASETS[name]
        kind = d["kind"]
        prep = prep_modis if kind == "modis" else prep_viirs
        col = ee.ImageCollection(d["collection"])

        def reduce_image(img, name=name, kind=kind):
            stats = img.reduceRegions(collection=zones, reducer=reducer, scale=SCALE[kind], tileScale=TILE_SCALE)
            date_str = img.date().format("YYYY-MM-dd")
            # Drop geometry so the export only carries the table
            return stats.map(lambda f: ee.Feature(None, f.toDictionary()).set({"date": date_str, "dataset": name}))

        for year in years:
            desc = f"{name}_{args.zone_type}_{year}{suffix}"
            if states.get(desc) in ("COMPLETED", "READY", "RUNNING"):
                skipped += 1
                continue
            year_col = col.filterDate(f"{year}-01-01", f"{year + 1}-01-01")
            if year_col.size().getInfo() == 0:
                empty += 1
                continue
            fc = year_col.map(prep).map(reduce_image).flatten()
            ee.batch.Export.table.toDrive(
                collection=fc, description=desc, folder=args.drive_folder, fileNamePrefix=desc,
                fileFormat="CSV", selectors=ZONE_PROPS + ["dataset", "date"] + OUTPUT_BANDS[kind],
            ).start()
            started += 1
            print(f"  started {desc}")
    print(f"Started {started} export tasks to Drive folder '{args.drive_folder}'; "
          f"skipped {skipped} already done/queued, {empty} dataset-years with no images.")


# ---------------------------------------------------------------- tasks
def tasks(args):
    ee = init(args.project)
    statuses = [t.status() for t in ee.batch.Task.list()]
    if args.filter:
        statuses = [s for s in statuses if args.filter in s.get("description", "")]
    latest = {}
    for s in reversed(statuses):
        latest[s.get("description")] = s
    print(Counter(s.get("state") for s in latest.values()))
    for s in latest.values():
        if s.get("state") == "FAILED":
            print(f"  FAILED {s.get('description')}: {s.get('error_message')}")


# ---------------------------------------------------------------- combine
def combine(args):
    """Stack downloaded CSVs into one parquet file per dataset, adding an observation date for MODIS."""
    import pandas as pd
    src, out = Path(args.inp), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, d in DATASETS.items():
        # exact dataset name (so viirs_vcm doesn't also pick up viirs_vcmsl files)
        files = sorted(f for f in src.rglob("*.csv") if re.match(rf"{name}_(all|footprint|group)_\d{{4}}", f.name))
        if not files:
            continue
        df = pd.concat([pd.read_csv(f, dtype={"zone_id": str, "disasterno": str}) for f in files], ignore_index=True)
        df = df.drop_duplicates(["zone_id", "date"], keep="last")  # in case a year was exported twice
        df["date"] = pd.to_datetime(df["date"])
        if d["kind"] == "modis":
            # obs_doy is the mean day of year actually observed within the composite. Late-December composites
            # can include early-January days of the next year (small DOY), so roll those forward.
            doy = df["obs_doy_mean"].round()
            obs_year = df["date"].dt.year + (doy < df["date"].dt.day_of_year - 30).astype(int)
            df["obs_date"] = pd.to_datetime(obs_year.astype(str), format="%Y") + pd.to_timedelta(doy - 1, unit="D")
        df = df.sort_values(["zone_type", "zone_id", "date"])
        path = out / f"{name}.parquet"
        df.to_parquet(path, index=False)
        print(f"{name:12s} {len(files):3d} files -> {len(df):,} rows, {df['zone_id'].nunique():,} zones -> {path}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def ee_parser(name, fn):
        s = sub.add_parser(name)
        s.add_argument("--project", required=True, help="Google Cloud project registered for Earth Engine")
        s.add_argument("--asset-folder", help="default: projects/<project>/assets/zones")
        s.set_defaults(fn=fn)
        return s

    ee_parser("check", check)

    u = ee_parser("upload", upload)
    u.add_argument("--footprints", default=DERIVED / "sat_zones_footprints.geojson")
    u.add_argument("--groups", default=DERIVED / "sat_zones_footprint_groups.geojson")
    u.add_argument("--max-mb", type=float, default=4.0, help="max GeoJSON size per upload chunk")
    u.add_argument("--dry-run", action="store_true", help="report chunking without contacting Earth Engine")

    e = ee_parser("extract", extract)
    e.add_argument("--datasets", default="all", help=f"comma-separated from {list(DATASETS)}, or all")
    e.add_argument("--years", default=f"2000-{date.today().year}", help="e.g. 2000-2026 or 2014,2015")
    e.add_argument("--zone-type", choices=["all", "footprint", "group"], default="all")
    e.add_argument("--disasters", help="comma-separated disasterno values, for a pilot run")
    e.add_argument("--tag", help="suffix for task/file names, e.g. 'pilot', so pilot runs don't block full runs")
    e.add_argument("--drive-folder", default="ee_recovery_exports")
    e.add_argument("--force", action="store_true", help="re-export even if a task with the same name completed")

    t = ee_parser("tasks", tasks)
    t.add_argument("--filter", help="only tasks whose description contains this text")

    c = sub.add_parser("combine")
    c.add_argument("--in", dest="inp", default=DERIVED / "satellite_raw", help="folder of downloaded CSVs")
    c.add_argument("--out", default=DERIVED / "satellite")
    c.set_defaults(fn=combine)

    a = p.parse_args()
    a.fn(a)
