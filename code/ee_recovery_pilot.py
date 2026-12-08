"""Full satellite time series for every disaster and control zone, via Google Earth Engine.

Zones are uploaded in named **zone sets**, so new sets can be added later without touching earlier ones:
  gdis        sat_zones_footprints.geojson + sat_zones_footprint_groups.geojson  (explore_epr_disaster_overlap.ipynb)
              zone_type "footprint" (disaster x country) and "group" (footprint split by ethnic group)
  gadm_ext    sat_zones_gadm_footprints.geojson + sat_zones_gadm_groups.geojson  (extend_footprints_gadm.ipynb)
              2019-2023 footprints and group pieces built from EM-DAT's GADM admin units
  control_v1  sat_zones_control_v1.geojson (make_control_zones.py): zone_type "control"
  (later: more control versions)
Every zone carries zone_id, zone_type, zone_set, source ("GDIS", "EM-DAT GADM", "control") and disasterno.

For every zone this pulls each dataset at its native time step over its whole record. Windowing around disaster dates,
seasonal aggregation and anomalies all happen afterwards (step 3), so Earth Engine never needs re-running for those.

Datasets (one row per zone x image; the `dataset` column and the output file name say which):
  modis_terra   MOD13Q1 (Terra), 16-day composites from 2000   EVI/NDVI
  modis_aqua    MYD13Q1 (Aqua), 16-day composites from 2002    same; offset 8 days from Terra, so together ~8-day.
                For a Terra-only robustness check (e.g. alongside 2003-2004 disasters), use modis_terra alone.
  viirs_vcm     VIIRS DNB monthly, from 2012                   nightlight radiance (no stray-light correction)
  viirs_vcmsl   VIIRS DNB monthly stray-light corrected        better at high latitudes in summer; starts later

Masks (--mask, MODIS only; each mask is a separate pull with its own files):
  none      all land in the zone
  cropland  only cropland pixels, from the GLAD cropland map of the most recent map year *before* the MODIS year
            (maps: 2003, 2007, 2011, 2015, 2019; e.g. 2015 -> 2011 map, 2016 -> 2015 map; 2000-2003 use 2003)

Output columns:
  all:   zone_id, zone_type, zone_set, source, disasterno, dataset, mask, date
  MODIS: evi_mean, evi_count, ndvi_mean, obs_doy_mean, px_count
         + for cropland: mask_year (GLAD map used), cropfrac_mean (cropland share of the zone); px_count = cropland px
         Pixels flagged snow/ice or cloudy (SummaryQA > 1) are masked; evi_count = usable pixels, px_count = all pixels
         in the zone, so evi_count / px_count is the cloud-free share. obs_doy = actual day of year observed.
  VIIRS: avg_rad_mean/_count (radiance where cf_cvg > 0), cf_cvg_mean (cloud-free observations per pixel), px_count

Steps (run from the project root, after `earthengine authenticate`)
  1. python code/ee_recovery_pilot.py check   --project recovery-ethnic-exclusion
  2. python code/ee_recovery_pilot.py upload  --project recovery-ethnic-exclusion --zone-set gdis [--dry-run]
     python code/ee_recovery_pilot.py upload  --project recovery-ethnic-exclusion --zone-set gadm_ext
     python code/ee_recovery_pilot.py upload  --project recovery-ethnic-exclusion --zone-set control_v1
     python code/ee_recovery_pilot.py tasks   --project recovery-ethnic-exclusion   # wait until uploads COMPLETED
  3. Pilot on one disaster first (tagged "_pilot" automatically), check the CSVs, then run everything:
     python code/ee_recovery_pilot.py extract --project recovery-ethnic-exclusion --zone-set gdis \
         --disasters 2015-0144 --years 2014-2016
     python code/ee_recovery_pilot.py extract --project recovery-ethnic-exclusion --zone-set gdis
     python code/ee_recovery_pilot.py extract --project recovery-ethnic-exclusion --zone-set gadm_ext
     python code/ee_recovery_pilot.py extract --project recovery-ethnic-exclusion --zone-set control_v1
     Cropland-masked pull (repeat per zone set):
     python code/ee_recovery_pilot.py extract --project recovery-ethnic-exclusion --zone-set gdis \
         --mask cropland --datasets modis_terra,modis_aqua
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

# Zone sets and their default input files
ZONE_SETS = {
    "gdis": [DERIVED / "sat_zones_footprints.geojson", DERIVED / "sat_zones_footprint_groups.geojson"],
    "gadm_ext": [DERIVED / "sat_zones_gadm_footprints.geojson", DERIVED / "sat_zones_gadm_groups.geojson"],
    "control_v1": [DERIVED / "sat_zones_control_v1.geojson"],
    "control_v2": [DERIVED / "sat_zones_control_v2.geojson"],
}
ZONE_PROPS = ["zone_id", "zone_type", "zone_set", "source", "disasterno"]

# Time-varying cropland mask: GLAD global cropland extent (Potapov et al. 2021, Nature Food), 30 m, cropland = 1.
# Maps exist for 2003, 2007, 2011, 2015 and 2019, each covering the 4-year epoch ending that year. Each MODIS year Y is
# masked with the most recent map from a year *before* Y (2016 -> 2015 map, 2015 -> 2011 map), so the mask never
# reflects land use after the observation. Years with no earlier map (2000-2003) use the 2003 map; mask_year records
# which map was used for every row.
CROPLAND = {
    "assets": {y: f"users/potapovpeter/Global_cropland_{y}" for y in (2003, 2007, 2011, 2015, 2019)},
    "frac_min": 0.5,  # a MODIS 250 m pixel counts as cropland if > this share of its 30 m pixels are cropland
}


def cropland_map_year(year):
    """Most recent GLAD cropland map year strictly before `year` (earliest map if none is earlier)."""
    years = sorted(CROPLAND["assets"])
    earlier = [y for y in years if y < year]
    return earlier[-1] if earlier else years[0]


def init(project):
    import ee
    ee.Initialize(project=project)
    return ee


def asset_folder(args):
    return args.asset_folder or f"projects/{args.project}/assets/zones"


def list_zone_assets(ee, folder, zone_set=None):
    """Table assets in the folder, optionally only those of one zone set (named <zone_set>_NNN)."""
    ids, token = [], None
    while True:
        params = {"parent": folder, "pageSize": 1000}
        if token:
            params["pageToken"] = token
        res = ee.data.listAssets(params)
        ids += [a.get("id") or a["name"] for a in res.get("assets", []) if a.get("type") == "TABLE"]
        token = res.get("nextPageToken")
        if not token:
            break
    if zone_set:
        ids = [i for i in ids if re.fullmatch(rf"{re.escape(zone_set)}_\d{{3}}", i.rsplit("/", 1)[-1])]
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
    for y, asset in CROPLAND["assets"].items():
        try:
            info = ee.data.getAsset(asset)
            print(f"Cropland {y}: {asset} ({info['type']}), bands {load_cropland(ee, y).bandNames().getInfo()}")
        except Exception as e:
            print(f"Cropland {y}: {asset} NOT ACCESSIBLE ({e})")
    print("Cropland map used for each MODIS year: "
          + ", ".join(f"{y}->{cropland_map_year(y)}" for y in range(2000, date.today().year + 1)))
    folder = asset_folder(args)
    try:
        assets = list_zone_assets(ee, folder)
        sets = Counter(a.rsplit("/", 1)[-1].rsplit("_", 1)[0] for a in assets)
        print(f"Zone assets in {folder}: {dict(sets)}")
    except Exception:
        print(f"Zone asset folder {folder} doesn't exist yet (run `upload`).")


# ---------------------------------------------------------------- upload
def load_zones(files, zone_set):
    import geopandas as gpd
    import pandas as pd
    frames = []
    for f in files:
        g = gpd.read_file(f)
        missing = {"zone_id", "zone_type", "source"} - set(g.columns)
        if missing:
            raise SystemExit(f"{f} is missing columns {missing}")
        if "disasterno" not in g.columns:
            g["disasterno"] = ""  # control zones aren't tied to a disaster
        g["disasterno"] = g["disasterno"].fillna("")
        g["zone_set"] = zone_set
        if g.crs.to_epsg() != 4326:
            raise SystemExit(f"{f} must be EPSG:4326, got {g.crs}")
        frames.append(g[ZONE_PROPS + ["geometry"]])
    zones = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs="EPSG:4326")
    if not zones["zone_id"].is_unique:
        raise SystemExit("zone_id values are not unique within this zone set")
    return zones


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
    files = args.files or ZONE_SETS.get(args.zone_set)
    if not files:
        raise SystemExit(f"Unknown zone set '{args.zone_set}': pass --files")
    zones = load_zones(files, args.zone_set)
    chunks = chunk_features(zones, int(args.max_mb * 1e6))
    sizes = [sum(len(json.dumps(g)) for _, g in c) / 1e6 for c in chunks]
    print(f"Zone set '{args.zone_set}': {len(zones):,} zones ({zones['zone_type'].value_counts().to_dict()}) "
          f"in {len(chunks)} chunks; largest chunk {max(sizes):.1f} MB")
    if args.dry_run:
        return

    ee = init(args.project)
    folder = asset_folder(args)
    try:
        ee.data.createAsset({"type": "FOLDER"}, folder)
    except Exception as e:
        if "exist" not in str(e).lower():
            raise
    existing = set(list_zone_assets(ee, folder, args.zone_set))
    states = task_states(ee)
    started = 0
    for i, chunk in enumerate(chunks):
        asset_id, desc = f"{folder}/{args.zone_set}_{i:03d}", f"upload_{args.zone_set}_{i:03d}"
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


def load_cropland(ee, map_year):
    """GLAD cropland map for map_year as one image (the asset may be an Image or a tiled ImageCollection)."""
    asset = CROPLAND["assets"][map_year]
    if ee.data.getAsset(asset)["type"] == "IMAGE_COLLECTION":
        return ee.ImageCollection(asset).mosaic().select(0)
    return ee.Image(asset).select(0)


def crop_mask_for_year(ee, year, target_proj):
    """Cropland mask on the MODIS grid for MODIS year `year`; returns (mask, cropland share, map year used)."""
    map_year = cropland_map_year(year)
    crop = load_cropland(ee, map_year).eq(1).unmask(0)  # 0 = no cropland or no data in GLAD
    # Share of each MODIS pixel's 30 m cells that are cropland
    frac = crop.reduceResolution(ee.Reducer.mean(), maxPixels=1024).reproject(target_proj)
    return frac.gt(CROPLAND["frac_min"]), frac.rename("cropfrac"), map_year


def extract(args):
    ee = init(args.project)
    folder = asset_folder(args)
    assets = list_zone_assets(ee, folder, args.zone_set)
    if not assets:
        raise SystemExit(f"No '{args.zone_set}' zone tables in {folder}; run `upload --zone-set {args.zone_set}` "
                         "and wait for the tasks to finish.")
    zones = ee.FeatureCollection([ee.FeatureCollection(a) for a in assets]).flatten()
    if args.zone_type != "all":
        zones = zones.filter(ee.Filter.eq("zone_type", args.zone_type))
    if args.disasters:
        zones = zones.filter(ee.Filter.inList("disasterno", args.disasters.split(",")))
    zones = zones.select(ZONE_PROPS)

    px = ee.Image.constant(1).rename("px")
    modis_proj = ee.ImageCollection(DATASETS["modis_terra"]["collection"]).first().projection()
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
        if args.mask != "none" and kind != "modis":
            print(f"  skipping {name}: --mask {args.mask} only applies to MODIS")
            continue
        col = ee.ImageCollection(d["collection"])
        selectors = ZONE_PROPS + ["dataset", "mask", "date"] + OUTPUT_BANDS[kind]
        if args.mask == "cropland":
            selectors += ["mask_year", "cropfrac_mean"]

        for year in years:
            desc = f"{name}_{args.mask}_{args.zone_set}_{args.zone_type}_{year}{suffix}"
            if states.get(desc) in ("COMPLETED", "READY", "RUNNING"):
                skipped += 1
                continue
            year_col = col.filterDate(f"{year}-01-01", f"{year + 1}-01-01")
            if year_col.size().getInfo() == 0:
                empty += 1
                continue

            extra = {"dataset": name, "mask": args.mask}
            if args.mask == "cropland":
                mask, cropfrac, mask_year = crop_mask_for_year(ee, year, modis_proj)
                extra["mask_year"] = mask_year
            else:
                mask = cropfrac = None

            def prep(img, kind=kind, mask=mask, cropfrac=cropfrac):
                if kind == "modis":
                    good = img.select("SummaryQA").lte(1)  # 0 = good, 1 = marginal; 2 = snow/ice, 3 = cloudy
                    if mask is not None:
                        good = good.And(mask)
                    out = ee.Image.cat(
                        img.select("EVI").multiply(VI_SCALE).updateMask(good).rename("evi"),
                        img.select("NDVI").multiply(VI_SCALE).updateMask(good).rename("ndvi"),
                        img.select("DayOfYear").updateMask(good).rename("obs_doy"),
                        px if mask is None else px.updateMask(mask),  # px_count = cropland pixels when masked
                    )
                    if cropfrac is not None:
                        out = out.addBands(cropfrac)  # cropfrac_mean = cropland share of the whole zone
                else:
                    cvg = img.select("cf_cvg")
                    out = ee.Image.cat(img.select("avg_rad").updateMask(cvg.gt(0)), cvg, px)
                return out.copyProperties(img, ["system:time_start"])

            def reduce_image(img, kind=kind, extra=extra):
                stats = img.reduceRegions(collection=zones, reducer=reducer, scale=SCALE[kind], tileScale=TILE_SCALE)
                props = dict(extra, date=img.date().format("YYYY-MM-dd"))
                # Drop geometry so the export only carries the table
                return stats.map(lambda f: ee.Feature(None, f.toDictionary()).set(props))

            fc = year_col.map(prep).map(reduce_image).flatten()
            ee.batch.Export.table.toDrive(
                collection=fc, description=desc, folder=args.drive_folder, fileNamePrefix=desc,
                fileFormat="CSV", selectors=selectors,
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
    """Stack downloaded CSVs into one parquet file per dataset x mask, adding an observation date for MODIS."""
    import pandas as pd
    src, out = Path(args.inp), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, d in DATASETS.items():
        for mask in ["none", "cropland"]:
            # exact dataset + mask prefix (so viirs_vcm doesn't also pick up viirs_vcmsl files)
            files = sorted(f for f in src.rglob("*.csv") if f.name.startswith(f"{name}_{mask}_"))
            if not files:
                continue
            df = pd.concat([pd.read_csv(f, dtype={"zone_id": str, "disasterno": str}) for f in files], ignore_index=True)
            df = df.drop_duplicates(["zone_set", "zone_id", "date"], keep="last")  # e.g. pilot + full run overlap
            df["date"] = pd.to_datetime(df["date"])
            if d["kind"] == "modis":
                # obs_doy is the mean day of year actually observed within the composite. Late-December composites
                # can include early-January days of the next year (small DOY), so roll those forward.
                doy = df["obs_doy_mean"].round()
                obs_year = df["date"].dt.year + (doy < df["date"].dt.day_of_year - 30).astype(int)
                df["obs_date"] = pd.to_datetime(obs_year.astype("Int64").astype(str), format="%Y", errors="coerce") \
                    + pd.to_timedelta(doy - 1, unit="D")
            df = df.sort_values(["zone_set", "zone_type", "zone_id", "date"])
            path = out / f"{name}_{mask}.parquet"
            df.to_parquet(path, index=False)
            print(f"{name:12s} {mask:9s} {len(files):3d} files -> {len(df):,} rows, "
                  f"{df['zone_id'].nunique():,} zones -> {path}")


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
    u.add_argument("--zone-set", required=True, help=f"name for this set of zones; defaults exist for {list(ZONE_SETS)}")
    u.add_argument("--files", nargs="+", help="GeoJSON files for the set (default: the set's files in ZONE_SETS)")
    u.add_argument("--max-mb", type=float, default=4.0, help="max GeoJSON size per upload chunk")
    u.add_argument("--dry-run", action="store_true", help="report chunking without contacting Earth Engine")

    e = ee_parser("extract", extract)
    e.add_argument("--zone-set", required=True, help="which uploaded zone set to extract")
    e.add_argument("--datasets", default="all", help=f"comma-separated from {list(DATASETS)}, or all")
    e.add_argument("--mask", choices=["none", "cropland"], default="none")
    e.add_argument("--years", default=f"2000-{date.today().year}", help="e.g. 2000-2026 or 2014,2015")
    e.add_argument("--zone-type", default="all", help="all, or one zone_type (footprint, group, control)")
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
