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

GRID MODE (5 km equal-area cells; replaces zone tables for the main analysis)
  Every land cell of a fixed 5 km grid in EPSG:6933 (origin GRID["x0"], GRID["y0"]), the same grid as the local
  screening scripts. Exports cover grid rows 5-2738 (~85N-60S), columns 0-6946; pixel (row, col) of every export is
  the same cell everywhere. Treated/control cells, cleaning and cropland thresholds are all decided locally afterwards.
  Commands:
    grid-plan      (local) which years each GLAD epoch needs and how many tasks a run makes
    grid-cropmask  step 0, once: GLAD 30 m -> cropland share of each MODIS 250 m pixel, one EE asset per epoch
    grid-cropland  one GeoTIFF (uint8 %, nodata 255): land_pct (% of the cell that is MODIS land), and per GLAD
                   epoch Y: crop_share_Y (30 m cropland share of the cell) and crop_px_share_Y (share of the cell's
                   MODIS pixels counted as cropland, > frac_min). All cropland %s are of the whole cell, water = 0;
                   good_pct in the MODIS files is a % of land pixels (x land_pct/100 for the whole cell).
    grid-extract   GeoTIFFs, bands named <YYYY_MM_DD>_<band>; band lists also saved to
                   data/derived/satellite_grid/band_index/<task>.json (Drive GeoTIFFs don't keep band names)
  Cells: MODIS files by default only fill cells with >= 1% cropland in *any* GLAD map year (--min-crop-pct; 0 = all
  land). It is one fixed set of cells for every year, not a per-epoch mask. VIIRS files always cover all land cells.
  The cell layer is crop_max_5km (make_crop_cells.py), uploaded to projects/<project>/assets/glad_modis250/.
  Files (MODIS int16 x 10000 scale, VIIRS float32; nodata -32768):
    grid_<modis>_<year>_comb          default (--what combined): one file per sensor-year with the unmasked bands
                                      below plus the cropland bands for each GLAD epoch E that year can need,
                                      prefixed c<E>_ (e.g. 2014_01_01_c2011_evi_crop). MODIS is read once per task.
    grid_<modis>_<year>               2000-2025: evi, ndvi, good_pct (% good-QA pixels), doy (mean day observed)
    grid_<modis>_crop<E>_<year>       cropland bands with GLAD epoch E, only for the years events using E can need
                                      (events whose pre-event map is E, +/- EPOCH_PAD years). Each event uses one
                                      epoch for its whole window, so the cropland set never changes within it.
                                        evi_crop       mean over good pixels > frac_min cropland (thresholded mask)
                                        crop_good_pct  % of cell's pixels that are cropland (> frac_min) and good
                                        evi_cropw      cropland-weighted mean, w = pixel cropland share, good pixels
                                        cropw_sum      sum of w over good pixels (effective cropland pixels) x 10
                                        (ndvi_crop only with --ndvi-crop)
    grid_viirs_vcmsl_<year>           2014-2025 (VCMSL starts Jan 2014), unmasked: avg_rad, cf_cvg, good_pct. Exported
                                      with ocean cells; blank them locally with code/mask_viirs_land.py.
  MODIS unmasked bands are evi, good_pct, doy; --ndvi adds ndvi (kept for a later robustness run).
  If a task fails with a memory error, rerun it with --parts 2 (half-years) or more.
  Test one year first, then check file sizes in Drive and run time / EECU use:
     python code/ee_recovery_pilot.py grid-cropmask --project recovery-ethnic-exclusion
     python code/ee_recovery_pilot.py grid-cropland --project recovery-ethnic-exclusion
     python code/ee_recovery_pilot.py grid-extract  --project recovery-ethnic-exclusion --years 2014 --tag test
     python code/ee_recovery_pilot.py tasks --project recovery-ethnic-exclusion --filter grid_ --times

UNTESTED against live Earth Engine. `check` verifies the dataset IDs, bands and date ranges first.
"""
import argparse
import json
import re
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from grid_pieces import check_window  # local input-size check before any MODIS export (no ee import)
from rules import RULES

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
    """Most recent GLAD cropland map year strictly before `year` (earliest map if none is earlier).

    The rule is set in config/sample_rules.yaml (cropland_map_for_event); this is the only one implemented.
    """
    rule = RULES["cropland_map_for_event"]
    if rule != "latest_before_event_year":
        raise ValueError(f"cropland_map_for_event = {rule!r} is not implemented")
    years = sorted(CROPLAND["assets"])
    earlier = [y for y in years if y < year]
    return earlier[-1] if earlier else years[0]


def init(project):
    import ee
    try:
        ee.Initialize(project=project)
    except Exception as e:
        msg = str(e).lower()
        if "authenticat" in msg or "credential" in msg:
            raise SystemExit(
                "Earth Engine isn't authenticated on this machine. Run once in the terminal:\n"
                "  earthengine authenticate --auth_mode=notebook\n"
                "open the printed link, sign in with the account that has the project, and paste the code back.\n"
                f"(original error: {e})")
        raise
    return ee


def ensure_folder(ee, folder):
    """Create an asset folder unless it already exists (errors such as a missing asset root are raised)."""
    try:
        ee.data.getAsset(folder)
        return
    except Exception:
        pass
    ee.data.createAsset({"type": "FOLDER"}, folder)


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
    ensure_folder(ee, folder)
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
        col = ee.ImageCollection(asset)
        # a mosaic has no native projection; restore the tiles' 30 m projection so reduceResolution works
        return col.mosaic().select(0).setDefaultProjection(col.first().select(0).projection())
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


# ---------------------------------------------------------------- grid mode
# Must match the local grid (scratch grid scripts): EPSG:6933, 5 km cells, top-left corner (x0, y0).
GRID = {"crs": "EPSG:6933", "cell": 5000, "x0": -17367530.45, "y0": 7342230.14, "nx": 6948, "ny": 2937}
GRID_NODATA = -32768
# Earth Engine doesn't recognise the code EPSG:6933, so the projection is passed as WKT
GRID_WKT = ('PROJCS["WGS 84 / NSIDC EASE-Grid 2.0 Global",GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]],PROJECTION["Cylindrical_Equal_Area"],PARAMETER["standard_parallel_1",30],PARAMETER["central_meridian",0],PARAMETER["false_easting",0],PARAMETER["false_northing",0],UNIT["metre",1],AXIS["Easting",EAST],AXIS["Northing",NORTH]]')
GRID_OUT = DERIVED / "satellite_grid"


def grid_transform():
    return [GRID["cell"], 0, GRID["x0"], 0, -GRID["cell"], GRID["y0"]]


# Exported window of the grid: rows 5-2738 (~85.1N to ~60S) and columns 0-6946. Pixels at or beyond the poles and the
# 180th meridian can't be transformed (Earth Engine fails with "transformed to NaN"), and no events are there.
# Exported files therefore start at row EXPORT_ROWS[0] of the full grid; their GeoTIFF transform says so too.
EXPORT_ROWS = (5, 2738)
EXPORT_COLS = (0, 6946)


def bbox_window(bbox):
    """Grid rows/cols covering a lon/lat box "minlon,minlat,maxlon,maxlat" (for regional tests)."""
    import pyproj
    lon0, lat0, lon1, lat1 = [float(v) for v in bbox.split(",")]
    t = pyproj.Transformer.from_crs(4326, 6933, always_xy=True)
    (xa, ya), (xb, yb) = t.transform(lon0, lat0), t.transform(lon1, lat1)
    c = GRID["cell"]
    cols = (int((xa - GRID["x0"]) // c), int((xb - GRID["x0"]) // c))
    rows = (int((GRID["y0"] - yb) // c), int((GRID["y0"] - ya) // c))
    return (max(rows[0], EXPORT_ROWS[0]), min(rows[1], EXPORT_ROWS[1])), \
        (max(cols[0], EXPORT_COLS[0]), min(cols[1], EXPORT_COLS[1]))


def grid_region(ee, rows=EXPORT_ROWS, cols=EXPORT_COLS):
    c, x0, y0, m = GRID["cell"], GRID["x0"], GRID["y0"], 1.0  # 1 m inside the window so no extra row/column is touched
    return ee.Geometry.Rectangle(
        [x0 + cols[0] * c + m, y0 - (rows[1] + 1) * c + m,
         x0 + (cols[1] + 1) * c - m, y0 - rows[0] * c - m], ee.Projection(GRID_WKT), False)


def to_grid(img, max_pixels=1024):
    """Area-weighted mean of a native-resolution image onto the 5 km grid (masked input pixels are ignored)."""
    return img.reduceResolution(ee_mod().Reducer.mean(), maxPixels=max_pixels) \
        .reproject(crs=GRID_WKT, crsTransform=grid_transform())


def ee_mod():
    import ee
    return ee


def land_mask(ee):
    """Land cells on the grid (cell centre inside a country polygon), to drop ocean from VIIRS."""
    countries = ee.FeatureCollection("USDOS/LSIB_SIMPLE/2017")
    return ee.Image(0).byte().paint(countries, 1).reproject(crs=GRID_WKT, crsTransform=grid_transform()).eq(1)


def export_grid_image(ee, img, desc, folder, region=None, shard_size=None):
    """shard_size: side (in grid cells) of the tiles Earth Engine computes the export in (its default is 256)."""
    extra = {"shardSize": int(shard_size)} if shard_size else {}
    # Earth Engine does not apply formatOptions.noData to masked pixels: they are written as 0 (Kenya 2014 test: no
    # -32768 anywhere; evi_cropw = 0 in cells without cropland, evi = 0 in fully cloudy cells). Fill them explicitly.
    ee.batch.Export.image.toDrive(
        image=img.unmask(GRID_NODATA, False), description=desc, folder=folder, fileNamePrefix=desc, region=region or grid_region(ee),
        crs=GRID_WKT, crsTransform=grid_transform(), maxPixels=1e10, fileFormat="GeoTIFF",
        formatOptions={"noData": GRID_NODATA}, **extra,
    ).start()


def save_band_index(desc, bands, meta):
    path = GRID_OUT / "band_index" / f"{desc}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"task": desc, "grid": GRID, "export_rows": EXPORT_ROWS, "export_cols": EXPORT_COLS,
                                "nodata": GRID_NODATA, **meta, "bands": bands}, indent=1))  # meta may override rows/cols


# Cropland masks per event: every event uses the GLAD map from before its year for its *whole* window, so the cropland
# set never changes within an event's window. Cropland-masked values are therefore pulled separately per GLAD epoch,
# only for the years an event using that epoch can need: its event years plus the pre/post window.
EVENT_YEARS = (2003, 2023)  # first and last disaster year
EPOCH_PAD = (2, 2)  # years before / after the event year that an event can need
VI_YEARS = (2000, 2025)  # unmasked MODIS: full record needed by any event (Aqua starts mid-2002)
VIIRS_DEFAULT = "viirs_vcmsl"  # stray-light corrected; starts 2014-01


def epoch_event_years(epoch):
    return [y for y in range(EVENT_YEARS[0], EVENT_YEARS[1] + 1) if cropland_map_year(y) == epoch]


def epoch_data_years(epoch):
    ev = epoch_event_years(epoch)
    return list(range(ev[0] - EPOCH_PAD[0], ev[-1] + EPOCH_PAD[1] + 1)) if ev else []


CROPMASK_FOLDER = "glad_modis250"


def cropmask_asset(project, epoch, folder=None):
    return f"projects/{project}/assets/{folder or CROPMASK_FOLDER}/cropfrac_{epoch}"


def modis_projection(ee):
    return ee.ImageCollection(DATASETS["modis_terra"]["collection"]).first().select("EVI").projection()


def grid_cropmask(args):
    """Step 0: GLAD 30 m cropland -> share of each MODIS 250 m pixel (uint8 %), saved as one EE asset per epoch.

    Done once, so the MODIS pulls read a 250 m mask instead of re-aggregating 30 m GLAD in every task.
    """
    ee = init(args.project)
    proj = modis_projection(ee)
    folder = f"projects/{args.project}/assets/glad_modis250"
    ensure_folder(ee, folder)
    pinfo = proj.getInfo()
    states = task_states(ee)
    for epoch in sorted(CROPLAND["assets"]):
        desc = f"cropmask_{epoch}"
        if states.get(desc) in ("COMPLETED", "READY", "RUNNING"):
            print(f"  {desc}: {states[desc]}")
            continue
        crop = load_cropland(ee, epoch).eq(1).unmask(0)
        frac = crop.reduceResolution(ee.Reducer.mean(), maxPixels=1024).reproject(proj)
        ee.batch.Export.image.toAsset(
            image=frac.multiply(100).round().toUint8(), description=desc, assetId=cropmask_asset(args.project, epoch),
            region=ee.Geometry.Rectangle([-180, -60, 180, 85], "EPSG:4326", False),
            crs=pinfo["wkt"] if "wkt" in pinfo else pinfo["crs"], crsTransform=pinfo["transform"],
            maxPixels=1e13, pyramidingPolicy={".default": "mean"},
        ).start()
        print(f"  started {desc} -> {cropmask_asset(args.project, epoch)}")


def crop_cells_asset(project):
    return f"projects/{project}/assets/glad_modis250/crop_max_5km"


def load_crop_cells(ee, project, min_pct):
    """Grid cells whose cropland share reaches >= min_pct % in any GLAD map year (make_crop_cells.py, uploaded)."""
    asset = crop_cells_asset(project)
    try:
        ee.data.getAsset(asset)
    except Exception:
        raise SystemExit(f"{asset} not found: upload data/cropland/GLAD-modis250/crop_max_5km.tif there, "
                         f"or run with --min-crop-pct 0 for all land cells.")
    return ee.Image(asset).gte(min_pct)


def load_cropmask(ee, project, epoch, folder=None):
    """Cropland share (0-1) of each MODIS pixel for a GLAD epoch, from the step-0 asset (folder: test override)."""
    asset = cropmask_asset(project, epoch, folder)
    try:
        info = ee.data.getAsset(asset)
    except Exception:
        raise SystemExit(f"{asset} not found: run `grid-cropmask` first and wait for it to finish.")
    # The uploaded assets carry their own sinusoidal WKT, not MODIS's SR-ORG:6974. Every product of cropfrac with a
    # MODIS band must therefore put the MODIS image FIRST (good.multiply(cropfrac), not cropfrac.multiply(good)):
    # Earth Engine gives a product the first operand's grid. With cropfrac first, the cropland weights were averaged
    # onto the 5 km grid from the asset's grid and the MODIS bands from MODIS's, and cropland EVI came out wrong in
    # partly cloudy cells (Kenya 2014: mean error ~165 EVI units vs exact native values). An explicit
    # .reproject(MODIS) gave correct values but fails on global exports ("Reprojection output too large" at high
    # latitudes), so the operand order does the job instead (no size limit).
    # The asset's WKT is the MODIS sphere (R 6371007.181) with an "unknown" datum, and Earth Engine converts between
    # it and SR-ORG:6974 as if they were different datums: the cropland weights landed 18-25 km north/south of their
    # place at mid-latitudes (~0.5 km in Kenya; the grid itself is identical to MODIS's to 1e-8 m). changeProj
    # relabels the asset as SR-ORG:6974 without resampling, so each asset pixel sits on its own MODIS pixel (checked
    # by sampling in Hungary, Kansas, Brazil and Kenya: 100% of pixels equal the local file). Exports made before
    # this fix (all through Dec 10 2026) have misplaced cropland bands; their evi/good_pct/doy bands are unaffected.
    img = ee.Image(asset)
    return img.changeProj(img.projection(), modis_projection(ee)).divide(100)


def grid_cropland(args):
    """Cropland share of every grid cell per GLAD epoch (uint8 %, nodata 255), from the 250 m masks."""
    ee = init(args.project)
    # land_pct: % of the cell covered by MODIS land pixels (converts good_pct, a share of land pixels, to the cell)
    modis_land = ee.ImageCollection(DATASETS["modis_terra"]["collection"]).first().select("EVI") \
        .multiply(0).add(1).unmask(0)
    bands, imgs = ["land_pct"], [to_grid(modis_land).multiply(100).round().rename("land_pct")]
    for y in sorted(CROPLAND["assets"]):
        frac = load_cropmask(ee, args.project, y).unmask(0)
        imgs += [to_grid(frac).multiply(100).round().rename(f"crop_share_{y}"),
                 to_grid(frac.gt(CROPLAND["frac_min"])).multiply(100).round().rename(f"crop_px_share_{y}")]
        bands += [f"crop_share_{y}", f"crop_px_share_{y}"]
    img = ee.Image.cat(imgs).updateMask(land_mask(ee)).unmask(255, False).toUint8()  # masked -> 255 explicitly
    desc = f"grid_cropland{'_' + args.tag if args.tag else ''}"
    ee.batch.Export.image.toDrive(
        image=img, description=desc, folder=args.drive_folder, fileNamePrefix=desc, region=grid_region(ee),
        crs=GRID_WKT, crsTransform=grid_transform(), maxPixels=1e10, fileFormat="GeoTIFF",
        formatOptions={"noData": 255},
    ).start()
    save_band_index(desc, bands, {"nodata": 255, "units": "percent"})
    print(f"Started {desc} -> Drive folder '{args.drive_folder}'")


def vi_bands(ndvi):
    return ["evi", "ndvi"] if ndvi else ["evi"]


def modis_doy(ee, img):
    """Pixel observation day, continuous across the year end. The last composite of a year (starting ~Dec 19) holds
    days 353-366 and 1-3 of the next year; averaging those raw values gave meaningless mid-year days in 2014 (10
    test rectangles: up to ~34,000 cells per rectangle on 2014-12-19). Days before the composite's start day are
    counted into the next year instead (Jan 1 -> 366, or 367 after a leap year), so cell means stay in the window."""
    start = ee.Date(img.get("system:time_start"))
    start_doy = start.getRelative("day", "year").add(1)
    y = start.get("year")
    year_len = ee.Date.fromYMD(y.add(1), 1, 1).difference(ee.Date.fromYMD(y, 1, 1), "day")
    doy = img.select("DayOfYear")
    return doy.where(doy.lt(ee.Image.constant(start_doy)), doy.add(ee.Image.constant(year_len)))


def modis_vi(ee, img, ndvi=False):
    """Unmasked bands: evi (+ ndvi with --ndvi), good_pct, doy. NDVI is off by default: the main analysis uses EVI only."""
    qa = img.select("SummaryQA")
    good = qa.lte(1)  # 0 good, 1 marginal; 2 snow/ice, 3 cloudy. Masked where no data (ocean)
    vi = img.select(["EVI", "NDVI"] if ndvi else ["EVI"])
    return ee.Image.cat(
        to_grid(vi.updateMask(good)).rename(vi_bands(ndvi)),
        to_grid(good).multiply(100).rename("good_pct"),
        to_grid(modis_doy(ee, img).updateMask(good)).rename("doy"),
    ).round().toInt16()


MODIS_PX_PER_CELL = (GRID["cell"] / SCALE["modis"]) ** 2  # ~465.8 MODIS pixels per 5 km cell (both equal-area)


def modis_crop(ee, img, cropfrac, ndvi):
    """Cropland bands for one composite. cropfrac = cropland share (0-1) of each MODIS pixel for the event's epoch.

    evi_crop       mean EVI over good pixels with cropfrac > frac_min (thresholded mask)
    crop_good_pct  % of the whole cell's MODIS pixels that are cropland (> frac_min) and good (water counts as 0)
    evi_cropw      cropland-weighted mean: sum(w * EVI) / sum(w) over good pixels, w = cropfrac
    cropw_sum      sum(w) over good pixels = effective number of cropland pixels, stored x 10 (so 123 = 12.3 px);
                   varies by date with cloud screening. crop_good_pct and cropw_sum / MODIS_PX_PER_CELL are both
                   shares of the whole cell, so they can be compared directly (also in coastal cells).
    """
    good = img.select("SummaryQA").lte(1)
    crop_good = good.And(cropfrac.gt(CROPLAND["frac_min"]))
    vi = img.select(["EVI", "NDVI"] if ndvi else ["EVI"])
    w = good.multiply(cropfrac).updateMask(good)  # weights on good pixels only (MODIS first: see load_cropmask)
    w_mean = to_grid(w)  # mean weight over the cell's good pixels
    evi_w = to_grid(img.select("EVI").multiply(w)).divide(w_mean)  # = sum(w*EVI) / sum(w)
    # Sum of weights over the cell = area-weighted mean over *all* of the cell's MODIS pixels, with water, no-data and
    # bad-QA pixels counted as 0, times the pixels per cell. (reduceResolution with Reducer.sum() is not usable here:
    # Earth Engine returns ~0/1 values with area weighting.)
    w_sum = to_grid(good.multiply(cropfrac).unmask(0)).multiply(MODIS_PX_PER_CELL)
    return ee.Image.cat(
        to_grid(vi.updateMask(crop_good)).rename(["evi_crop", "ndvi_crop"] if ndvi else ["evi_crop"]),
        to_grid(crop_good.unmask(0)).multiply(100).rename("crop_good_pct"),  # % of the whole cell (water = 0)
        evi_w.updateMask(w_mean.gt(0)).rename("evi_cropw"),
        w_sum.multiply(10).rename("cropw_sum"),
    ).round().toInt16()


CROP_BANDS = {
    "weighted": ["evi_cropw", "cropw_sum"],
    "both": ["evi_crop", "crop_good_pct", "evi_cropw", "cropw_sum"],
}


def crop_band_names(which, ndvi):
    b = list(CROP_BANDS[which])
    if ndvi and which == "both":
        b.insert(1, "ndvi_crop")
    return b


def modis_cropw(ee, img, cropfrac):
    """Weighted cropland bands only (evi_cropw, cropw_sum), in two averaging steps instead of three.

    With wg = cropfrac on good pixels and 0 elsewhere (bad QA, water, no data), averaged over *all* of the cell's
    pixels: evi_cropw = mean(EVI * wg) / mean(wg) = sum(w * EVI) / sum(w) over good pixels, the same weighted mean as
    modis_crop (the pixel set and area weights cancel in the ratio). mean(wg) x MODIS_PX_PER_CELL is cropw_sum, so one
    average serves both bands.
    """
    good = img.select("SummaryQA").lte(1)
    wg = good.multiply(cropfrac).unmask(0)  # MODIS first, so wg is on the MODIS grid (see load_cropmask)
    ew = img.select("EVI").multiply(wg).unmask(0)
    w_all = to_grid(wg)
    return ee.Image.cat(
        to_grid(ew).divide(w_all).updateMask(w_all.gt(0)).rename("evi_cropw"),
        w_all.multiply(MODIS_PX_PER_CELL * 10).rename("cropw_sum"),
    ).round().toInt16()


def crop_fn(ee, img, cropfrac, which, ndvi):
    return modis_cropw(ee, img, cropfrac) if which == "weighted" else modis_crop(ee, img, cropfrac, ndvi)


def modis_combined(ee, img, masks, ndvi):
    """Combined file, one pass: every 250 m quantity is stacked into one image and averaged onto the grid together.

    Gives the same values as modis_vi + modis_crop for each epoch (each band keeps its own mask through the
    averaging), but reads and resamples each MODIS composite once instead of once per quantity.
    masks: {epoch: cropland share 0-1 per MODIS pixel}.
    """
    good = img.select("SummaryQA").lte(1)
    evi, ndvi_b = img.select("EVI"), img.select("NDVI")
    parts = [evi.updateMask(good).rename("evi"), ndvi_b.updateMask(good).rename("ndvi"), good.rename("good"),
             modis_doy(ee, img).updateMask(good).rename("doy")]
    for e, frac in masks.items():
        crop_good = good.And(frac.gt(CROPLAND["frac_min"]))
        w = good.multiply(frac).updateMask(good)  # MODIS first (see load_cropmask)
        parts += [evi.updateMask(crop_good).rename(f"c{e}_evi_crop")]
        if ndvi:
            parts += [ndvi_b.updateMask(crop_good).rename(f"c{e}_ndvi_crop")]
        parts += [crop_good.unmask(0).rename(f"c{e}_cg"), w.rename(f"c{e}_w"),
                  evi.multiply(w).rename(f"c{e}_ew"), good.multiply(frac).unmask(0).rename(f"c{e}_ws")]
    g = to_grid(ee.Image.cat(parts))  # keep native types: same values as the per-quantity version
    out = [g.select(["evi", "ndvi"]), g.select("good").multiply(100).rename("good_pct"), g.select("doy")]
    for e in masks:
        out += [g.select([f"c{e}_evi_crop"] + ([f"c{e}_ndvi_crop"] if ndvi else []))]
        out += [g.select(f"c{e}_cg").multiply(100).rename(f"c{e}_crop_good_pct"),
                g.select(f"c{e}_ew").divide(g.select(f"c{e}_w")).updateMask(g.select(f"c{e}_w").gt(0))
                 .rename(f"c{e}_evi_cropw"),
                g.select(f"c{e}_ws").multiply(MODIS_PX_PER_CELL * 10).rename(f"c{e}_cropw_sum")]
    return ee.Image.cat(out).round().toInt16()


def crop_blocks(rows, cols, block_cells, min_pct):
    """Blocks of block_cells x block_cells grid cells (aligned to the full grid) that contain any cell with >= min_pct
    cropland in any GLAD map year, within the export window; merged into polygons in grid metres (EPSG:6933)."""
    import numpy as np
    import rasterio
    import shapely
    path = ROOT / "data/cropland/GLAD-modis250/crop_max_5km.tif"
    with rasterio.open(path) as s:
        keep = s.read(1) >= min_pct
    b, c, x0, y0 = block_cells, GRID["cell"], GRID["x0"], GRID["y0"]
    boxes = []
    for i in range(rows[0] // b, rows[1] // b + 1):
        r_lo, r_hi = max(i * b, rows[0]), min((i + 1) * b, rows[1] + 1)
        for j in range(cols[0] // b, cols[1] // b + 1):
            c_lo, c_hi = max(j * b, cols[0]), min((j + 1) * b, cols[1] + 1)
            if keep[r_lo:r_hi, c_lo:c_hi].any():
                boxes.append(shapely.box(x0 + c_lo * c, y0 - r_hi * c, x0 + c_hi * c, y0 - r_lo * c))
    merged = shapely.union_all(boxes)
    polys = list(merged.geoms) if hasattr(merged, "geoms") else [merged]
    return polys, len(boxes)


def blocks_geometry(ee, polys):
    """Shapely polygons (grid metres) -> one ee MultiPolygon in the grid projection, shrunk 1 m so that no cell
    outside a block is touched."""
    coords = []
    for p in polys:
        p = p.buffer(-1, join_style="mitre")
        coords.append([list(map(list, p.exterior.coords))] + [list(map(list, r.coords)) for r in p.interiors])
    return ee.Geometry.MultiPolygon(coords, ee.Projection(GRID_WKT), False)


def viirs(ee, img):
    """No land mask in Earth Engine: ocean cells are blanked locally after download (code/mask_viirs_land.py)."""
    cvg = img.select("cf_cvg")
    good = cvg.gt(0)
    return ee.Image.cat(
        to_grid(img.select("avg_rad").updateMask(good)).rename("avg_rad"),
        to_grid(cvg.toFloat()).rename("cf_cvg"),
        to_grid(good).multiply(100).rename("good_pct"),
    ).toFloat()


def grid_jobs(args):
    """(task description, dataset, year, epoch) for everything requested.

    epoch: None = unmasked file, an int = cropland file for that GLAD epoch, a tuple = combined file (unmasked bands
    plus cropland bands for each epoch in the tuple: the one or two epochs whose events can need that year).
    """
    years = set(parse_years(args.years)) if args.years else None
    epochs = [int(e) for e in args.epochs.split(",")] if getattr(args, "epochs", None) else sorted(CROPLAND["assets"])
    jobs = []
    for name in args.datasets.split(","):
        kind = DATASETS[name]["kind"]
        if kind == "modis" and args.what == "combined":
            for y in range(VI_YEARS[0], VI_YEARS[1] + 1):
                if years is None or y in years:
                    jobs.append((f"grid_{name}_{y}_comb", name, y, tuple(e for e in epochs if y in epoch_data_years(e))))
            continue
        if kind == "viirs" or args.what in ("vi", "both"):
            for y in range(VI_YEARS[0], VI_YEARS[1] + 1):
                if years is None or y in years:
                    jobs.append((f"grid_{name}_{y}", name, y, None))
        if kind == "modis" and args.what in ("crop", "both"):
            for epoch in epochs:
                for y in epoch_data_years(epoch):
                    if years is None or y in years:
                        jobs.append((f"grid_{name}_crop{epoch}_{y}", name, y, epoch))
    return jobs


def grid_extract(args):
    ee = init(args.project)
    states = task_states(ee) if not args.force else {}
    suffix = f"_{args.tag}" if args.tag else ""
    region, window = None, {}
    rect_plan = None
    if args.rects and not args.rect_plan:
        raise SystemExit("--rects needs --rect-plan")
    if args.rect_plan:
        if args.bbox or args.block_km:
            raise SystemExit("--rect-plan can't be combined with --bbox or --block-km")
        rect_plan = json.loads(Path(args.rect_plan).read_text())
        if args.shard_cells and args.shard_cells != rect_plan["shard_cells"]:
            raise SystemExit(f"--shard-cells {args.shard_cells} differs from the plan's {rect_plan['shard_cells']}")
        args.shard_cells = rect_plan["shard_cells"]
        if args.rects:
            want = set(args.rects.split(","))
            missing = want - {r["id"] for r in rect_plan["rectangles"]}
            if missing:
                raise SystemExit(f"--rects: not in the plan: {sorted(missing)}")
            rect_plan["rectangles"] = [r for r in rect_plan["rectangles"] if r["id"] in want]
            print(f"--rects: only {len(want)} rectangles, est. "
                  f"{sum(r['est_eecu_h'] for r in rect_plan['rectangles']):.1f} EECU-h per Terra year")
        if args.min_crop_pct > 0:
            print("--rect-plan: rectangles already select cropland pieces; ignoring --min-crop-pct (all cells inside "
                  "the rectangles keep their values)")
            args.min_crop_pct = 0
        print(f"MODIS: {len(rect_plan['rectangles'])} rectangles from {args.rect_plan} (shard {args.shard_cells}, "
              f"est. {rect_plan['est_eecu_h_per_terra_year']} EECU-h per Terra year); one task each")
    if args.bbox:
        rows, cols = bbox_window(args.bbox)
        region, window = grid_region(ee, rows, cols), {"export_rows": rows, "export_cols": cols, "bbox": args.bbox}
        print(f"Region {args.bbox}: grid rows {rows}, cols {cols}")
    cells = load_crop_cells(ee, args.project, args.min_crop_pct) if args.min_crop_pct > 0 else None
    blocks = None
    if args.block_km:
        b = int(args.block_km * 1000 // GRID["cell"])
        polys, n = crop_blocks(window.get("export_rows", EXPORT_ROWS), window.get("export_cols", EXPORT_COLS), b,
                               args.block_min_pct)
        blocks = blocks_geometry(ee, polys)
        print(f"MODIS: only {n} blocks of {args.block_km:g} km containing a cell with >= {args.block_min_pct}% cropland "
              f"({len(polys)} merged polygons); every cell inside a kept block keeps its values")
    if cells is not None:
        print(f"MODIS: only cells with >= {args.min_crop_pct}% cropland in any GLAD map year "
              f"({crop_cells_asset(args.project)}), the same cells for every year; VIIRS: all land cells")
    started = skipped = empty = 0
    for base, name, year, epoch in grid_jobs(args):
        d = DATASETS[name]
        kind = d["kind"]
        year_col = ee.ImageCollection(d["collection"]).filterDate(f"{year}-01-01", f"{year + 1}-01-01") \
            .sort("system:time_start")
        all_dates = year_col.aggregate_array("system:time_start").getInfo()
        if not all_dates:
            empty += 1
            continue
        meta = {"dataset": name, "collection": d["collection"], "year": year}
        if kind == "viirs":
            per_date, fn = ["avg_rad", "cf_cvg", "good_pct"], (lambda img: viirs(ee, img))
            meta["units"] = {"avg_rad": "nW/cm2/sr"}
        elif epoch is None and args.evi_only:  # test only: a single averaged quantity
            per_date = ["evi"]
            fn = (lambda img: to_grid(img.select("EVI").updateMask(img.select("SummaryQA").lte(1)))
                  .rename("evi").round().toInt16())
            meta["scale"] = {"evi": VI_SCALE}
        elif epoch is None:
            per_date, fn = vi_bands(args.ndvi) + ["good_pct", "doy"], (lambda img: modis_vi(ee, img, args.ndvi))
            meta["scale"] = {b: VI_SCALE for b in vi_bands(args.ndvi)}
        elif isinstance(epoch, tuple):
            # Combined file: MODIS is read once per task and used for the unmasked and every cropland band set
            crop_b = crop_band_names(args.crop_bands, args.ndvi_crop)
            masks = {e: load_cropmask(ee, args.project, e, args.cropmask_folder) for e in epoch}
            per_date = vi_bands(args.ndvi) + ["good_pct", "doy"] + [f"c{e}_{b}" for e in epoch for b in crop_b]
            meta["crop_bands"] = args.crop_bands

            if not args.onepass:  # one averaging step per quantity: measured cheaper than --onepass (Kenya 2014)
                def fn(img, masks=masks, crop_b=crop_b):
                    return ee.Image.cat([modis_vi(ee, img, args.ndvi)] + [
                        crop_fn(ee, img, m, args.crop_bands, args.ndvi_crop).rename([f"c{e}_{b}" for b in crop_b])
                        for e, m in masks.items()])
            else:
                if args.crop_bands != "both" or not args.ndvi:
                    raise SystemExit("--onepass only supports --crop-bands both --ndvi")
                def fn(img, masks=masks):
                    return modis_combined(ee, img, masks, args.ndvi_crop)
            meta.update(cropland_epochs={str(e): epoch_event_years(e) for e in epoch},
                        scale={b: VI_SCALE for b in per_date if b.endswith(("evi", "ndvi", "evi_crop", "ndvi_crop",
                                                                             "evi_cropw"))})
        else:
            if args.cropmask_onthefly:  # test only: aggregate GLAD 30 m inside the task instead of reading the asset
                cropfrac = load_cropland(ee, epoch).eq(1).unmask(0) \
                    .reduceResolution(ee.Reducer.mean(), maxPixels=1024).reproject(modis_projection(ee))
            else:
                cropfrac = load_cropmask(ee, args.project, epoch, args.cropmask_folder)
            per_date = crop_band_names(args.crop_bands, args.ndvi_crop)
            fn = (lambda img, m=cropfrac: crop_fn(ee, img, m, args.crop_bands, args.ndvi_crop))
            meta.update(cropland_epoch=epoch, cropland_event_years=epoch_event_years(epoch), crop_bands=args.crop_bands,
                        scale={"evi_crop": VI_SCALE, "ndvi_crop": VI_SCALE})
        # Optional split of the year's dates into parts (if a task runs out of memory)
        n = max(1, args.parts)
        chunks = [all_dates[i * len(all_dates) // n:(i + 1) * len(all_dates) // n] for i in range(n)]
        for k, ts in enumerate(chunks):
            desc = base + (f"_p{k + 1}of{n}" if n > 1 else "") + suffix
            if states.get(desc) in ("COMPLETED", "READY", "RUNNING"):
                skipped += 1
                continue
            col = year_col.filter(ee.Filter.inList("system:time_start", ts))
            dates = [datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y_%m_%d") for t in ts]
            bands = [f"{dt}_{b}" for dt in dates for b in per_date]
            # toBands() names bands "<image id>_<band>" in collection order. Check that this order matches our date
            # labels (MODIS ids are YYYY_MM_DD, VIIRS ids YYYYMMDD), so a date can never be attached to the wrong image.
            raw = col.map(fn).toBands()
            ids = col.aggregate_array("system:index").getInfo()
            names = raw.bandNames().getInfo()
            ok = len(names) == len(ids) * len(per_date) and all(
                names[k * len(per_date)].startswith(i + "_") and i.replace("_", "") == dt.replace("_", "")
                for k, (i, dt) in enumerate(zip(ids, dates)))
            if not ok:
                raise SystemExit(f"{desc}: band order {names[:2]}... doesn't match dates {dates[:2]}...")
            stack = raw.rename(bands)
            if cells is not None and kind == "modis":  # VIIRS keeps every land cell (urban cores may lack cropland)
                stack = stack.updateMask(cells)
                meta["min_crop_pct"] = args.min_crop_pct
            if blocks is not None and kind == "modis":  # clip: Earth Engine skips work for blocks outside
                stack = stack.clip(blocks)
                meta.update(block_km=args.block_km, block_min_pct=args.block_min_pct)
            if args.shard_cells:
                meta["shard_cells"] = args.shard_cells
            if rect_plan is not None and kind == "modis":
                for rect in rect_plan["rectangles"]:
                    rdesc = f"{desc}_{rect['id']}"
                    if states.get(rdesc) in ("COMPLETED", "READY", "RUNNING"):
                        skipped += 1
                        continue
                    rows, cols = tuple(rect["rows"]), tuple(rect["cols"])
                    check_window(rows, cols, args.shard_cells, rdesc)  # refuses pieces too large for Earth Engine
                    export_grid_image(ee, stack, rdesc, args.drive_folder, grid_region(ee, rows, cols),
                                      args.shard_cells)
                    save_band_index(rdesc, bands, {**meta, "export_rows": list(rows), "export_cols": list(cols),
                                                   "rect_plan": Path(args.rect_plan).name, "rect": rect["id"]})
                    started += 1
                print(f"  started {desc}: {len(rect_plan['rectangles'])} rectangles, {len(dates)} dates x "
                      f"{len(per_date)} bands")
                continue
            if kind == "modis":  # refuse exports with a piece too large for Earth Engine (VIIRS: different input grid)
                _, est = check_window(window.get("export_rows", EXPORT_ROWS), window.get("export_cols", EXPORT_COLS),
                                      args.shard_cells or 256, desc)
                print(f"  {desc}: input-size check passed (est. {est:.1f} EECU-h if every piece is computed)")
            export_grid_image(ee, stack, desc, args.drive_folder, region, args.shard_cells)
            save_band_index(desc, bands, {**meta, **window})
            started += 1
            print(f"  started {desc}: {len(dates)} dates x {len(per_date)} bands")
    print(f"Started {started} grid export tasks to Drive folder '{args.drive_folder}'; "
          f"skipped {skipped} already done/queued, {empty} dataset-years with no images.")


def grid_plan(args):
    """Print which years each cropland epoch covers and how many tasks a full run needs (no Earth Engine calls)."""
    for e in sorted(CROPLAND["assets"]):
        ev, dy = epoch_event_years(e), epoch_data_years(e)
        print(f"GLAD {e}: events {ev[0]}-{ev[-1]} -> masked years {dy[0]}-{dy[-1]} ({len(dy)})")
    jobs = grid_jobs(args)
    print(f"{len(jobs)} dataset-year tasks for --datasets {args.datasets} --what {args.what}"
          + (f" --years {args.years}" if args.years else ""))
    print(Counter(j[0].rsplit("_", 1)[0].replace("grid_", "") for j in jobs))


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
        elif args.times:
            start, upd = s.get("start_timestamp_ms"), s.get("update_timestamp_ms")
            mins = f"{(upd - start) / 60000:6.1f} min" if start and upd else "     -    "
            eecu = s.get("batch_eecu_usage_seconds")
            print(f"  {s.get('state'):10s} {mins}  {f'{eecu / 3600:.1f} EECU-h' if eecu else '':>12s}  "
                  f"{s.get('description')}")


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
    t.add_argument("--times", action="store_true", help="list each task with its run time and EECU usage")

    gm = ee_parser("grid-cropmask", grid_cropmask)

    gc = ee_parser("grid-cropland", grid_cropland)
    gc.add_argument("--tag", help="suffix for the task/file name")
    gc.add_argument("--drive-folder", default="ee_grid_exports")

    def grid_job_args(g):
        g.add_argument("--datasets", default=f"modis_terra,modis_aqua,{VIIRS_DEFAULT}",
                       help=f"comma-separated from {list(DATASETS)}")
        g.add_argument("--what", choices=["combined", "vi", "crop", "both"], default="combined",
                       help="MODIS: one file per year with unmasked + cropland bands (combined, cheapest), or "
                            "separate unmasked (vi) / cropland-per-epoch (crop) files, or both separately")
        g.add_argument("--years", help="limit to these years, e.g. 2012 or 2003-2010 (default: everything needed)")

    ge = ee_parser("grid-extract", grid_extract)
    grid_job_args(ge)
    ge.add_argument("--crop-bands", choices=list(CROP_BANDS), default="weighted",
                    help="cropland quantities per epoch: weighted (evi_cropw, cropw_sum; 2 averaging steps) or both "
                         "(adds thresholded evi_crop, crop_good_pct; 3+2 steps)")
    ge.add_argument("--ndvi", action="store_true", help="MODIS: also the unmasked NDVI band (off: main analysis is EVI)")
    ge.add_argument("--ndvi-crop", action="store_true",
                    help="cropland files: also cropland-masked NDVI (off by default; only with --crop-bands both)")
    ge.add_argument("--parts", type=int, default=1, help="split each year's dates into N files (memory errors)")
    ge.add_argument("--bbox", help="test only: limit to a lon/lat box minlon,minlat,maxlon,maxlat")
    ge.add_argument("--cropmask-onthefly", action="store_true",
                    help="test only: compute the GLAD cropland share inside the task (no asset needed)")
    ge.add_argument("--epochs", help="comma-separated GLAD epochs for cropland files (default: all needed)")
    ge.add_argument("--min-crop-pct", type=float, default=1,
                    help="MODIS only: cells with >= this %% cropland in any GLAD map year (asset crop_max_5km), same cells "
                         "every year; 0 = all cells. VIIRS always keeps all land cells")
    ge.add_argument("--block-km", type=float, default=0,
                    help="MODIS only: export only blocks of this size (km, multiple of 5) that contain cropland; 0 = off")
    ge.add_argument("--block-min-pct", type=float, default=1,
                    help="a block is kept if any cell in it has >= this %% cropland in any GLAD map year")
    ge.add_argument("--shard-cells", type=int,
                    help="tile size (grid cells) Earth Engine computes the export in; default 256. Set it to the "
                         "block size (e.g. 20 for --block-km 100) so blocks outside the clip are skipped whole")
    ge.add_argument("--rect-plan",
                    help="MODIS: export only the rectangles of a plan from `python code/grid_pieces.py plan` (one task "
                         "each, named <task>_rNNN; uses the plan's shard size). Mosaic them locally with gdalbuildvrt")
    ge.add_argument("--rects", help="with --rect-plan: only these rectangle ids, comma-separated (e.g. r005,r098)")
    ge.add_argument("--evi-only", action="store_true", help="test only: unmasked files with just the EVI band")
    ge.add_argument("--cropmask-folder", help=f"test only: asset folder for cropfrac_<epoch> (default {CROPMASK_FOLDER})")
    ge.add_argument("--onepass", action="store_true",
                    help="combined files: average all quantities in one stacked step (same values; Kenya 2014 test: "
                         "8%% more EECU than the default, so off)")
    ge.add_argument("--tag", help="suffix for task/file names, e.g. 'test', so tests don't block full runs")
    ge.add_argument("--drive-folder", default="ee_grid_exports")
    ge.add_argument("--force", action="store_true", help="re-export even if a task with the same name completed")

    gp = sub.add_parser("grid-plan")
    grid_job_args(gp)
    gp.add_argument("--epochs", help="comma-separated GLAD epochs (default: all)")
    gp.set_defaults(fn=grid_plan)

    c = sub.add_parser("combine")
    c.add_argument("--in", dest="inp", default=DERIVED / "satellite_raw", help="folder of downloaded CSVs")
    c.add_argument("--out", default=DERIVED / "satellite")
    c.set_defaults(fn=combine)

    a = p.parse_args()
    a.fn(a)
