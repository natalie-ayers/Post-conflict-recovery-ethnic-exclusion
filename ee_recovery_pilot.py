"""Pilot: monthly recovery curves by zone around one disaster, via Google Earth Engine.

UNTESTED against live Earth Engine (written without GEE access). Run `check` first: it prints the
real band names and date ranges of every dataset, so nothing is assumed.

Inputs
  zones.geojson : FeatureCollection of polygons, one per "zone" (e.g. group x hazard-intensity bin).
                  Required property: zone_id. Optional: group, status, intensity (kept in output).
Outputs
  tidy CSV, one row per zone x month: evi_all, evi_crop, viirs_rad, months_since_event
  `postprocess` adds same-calendar-month anomalies relative to the pre-event period.

Usage (Colab or local, after `earthengine authenticate`)
  python ee_recovery_pilot.py check --project YOUR_GCP_PROJECT
  python ee_recovery_pilot.py extract --project YOUR_GCP_PROJECT --zones zones.geojson \
      --event-date 2015-04-25 --pre-years 3 --post-years 6 --out nepal2015_raw.csv
  python ee_recovery_pilot.py postprocess --in nepal2015_raw.csv --out nepal2015_anom.csv
"""
import argparse
import json
from datetime import date

import pandas as pd

# Dataset IDs below are from memory of the GEE catalog. `check` verifies them at run time.
MODIS = "MODIS/061/MOD13Q1"                      # 250 m, 16-day; EVI scale factor 0.0001
WORLDCOVER = "ESA/WorldCover/v200"               # 10 m, static 2021 land cover; class 40 = cropland
VIIRS = "NOAA/VIIRS/DNB/MONTHLY_V1/VCMSLCFG"     # monthly radiance, band avg_rad
EVI_SCALE = 0.0001
CROP_CLASS = 40
CROP_FRAC_MIN = 0.5   # a MODIS pixel counts as cropland if >50% of its area is cropland


def init(project):
    import ee
    ee.Initialize(project=project)
    return ee


def month_starts(event, pre_years, post_years):
    y, m = event.year - pre_years, event.month
    start = date(y, m, 1)
    end = date(event.year + post_years, event.month, 1)
    out, cur = [], start
    while cur < end:
        out.append(cur.isoformat())
        cur = date(cur.year + (cur.month // 12), cur.month % 12 + 1, 1)
    return out


def check(args):
    ee = init(args.project)
    for name, cid in [("MODIS", MODIS), ("VIIRS", VIIRS)]:
        col = ee.ImageCollection(cid)
        first = ee.Date(col.aggregate_min("system:time_start")).format("YYYY-MM-dd").getInfo()
        last = ee.Date(col.aggregate_max("system:time_start")).format("YYYY-MM-dd").getInfo()
        bands = col.first().bandNames().getInfo()
        print(f"{name} {cid}\n  dates {first} to {last}\n  bands {bands}")
    wc = ee.ImageCollection(WORLDCOVER).first()
    print(f"WorldCover {WORLDCOVER}\n  bands {wc.bandNames().getInfo()}")


def extract(args):
    ee = init(args.project)
    with open(args.zones) as f:
        gj = json.load(f)
    for ft in gj["features"]:
        if "zone_id" not in ft.get("properties", {}):
            raise SystemExit("every feature needs a zone_id property")
    zones = ee.FeatureCollection(gj)
    event = date.fromisoformat(args.event_date)
    months = month_starts(event, args.pre_years, args.post_years)

    modis = ee.ImageCollection(MODIS).select("EVI")
    proj = modis.first().projection()
    crop_frac = (ee.ImageCollection(WORLDCOVER).first().select("Map").eq(CROP_CLASS)
                 .reduceResolution(ee.Reducer.mean(), maxPixels=1024).reproject(proj))
    crop_mask = crop_frac.gt(CROP_FRAC_MIN)

    def modis_month(m):
        start = ee.Date(m)
        evi = modis.filterDate(start, start.advance(1, "month")).mean().multiply(EVI_SCALE)
        img = evi.rename("evi_all").addBands(evi.updateMask(crop_mask).rename("evi_crop"))
        fc = img.reduceRegions(collection=zones, reducer=ee.Reducer.mean(), scale=250)
        return fc.map(lambda f: f.set("month", m))

    viirs = ee.ImageCollection(VIIRS).select("avg_rad")
    viirs_first = ee.Date(viirs.aggregate_min("system:time_start")).format("YYYY-MM-dd").getInfo()
    v_months = [m for m in months if m >= viirs_first]
    if len(v_months) < len(months):
        print(f"WARNING: VIIRS starts {viirs_first}; {len(months) - len(v_months)} early months have no nightlights.")

    def viirs_month(m):
        start = ee.Date(m)
        img = viirs.filterDate(start, start.advance(1, "month")).mean().rename("viirs_rad")
        fc = img.reduceRegions(collection=zones, reducer=ee.Reducer.mean(), scale=500)
        return fc.map(lambda f: f.set("month", m))

    def pull(fn, ms):
        fc = ee.FeatureCollection(ee.List(ms).map(fn)).flatten()
        return pd.DataFrame([ft["properties"] for ft in fc.getInfo()["features"]])

    d1 = pull(modis_month, months)
    d2 = pull(viirs_month, v_months) if v_months else None
    keys = [c for c in d1.columns if c not in ("evi_all", "evi_crop")]
    df = d1 if d2 is None else d1.merge(d2, on=[c for c in keys if c in d2.columns], how="left")
    df["months_since_event"] = [
        (int(m[:4]) - event.year) * 12 + int(m[5:7]) - event.month for m in df["month"]]
    df.to_csv(args.out, index=False)
    print(f"wrote {len(df)} rows to {args.out}")


def postprocess(args):
    df = pd.read_csv(args.inp)
    df["cal_month"] = df["month"].str[5:7].astype(int)
    pre = df[df["months_since_event"] < 0]
    for v in [c for c in ("evi_all", "evi_crop", "viirs_rad") if c in df.columns]:
        clim = pre.groupby(["zone_id", "cal_month"])[v].mean().rename(f"{v}_pre_clim")
        df = df.merge(clim, on=["zone_id", "cal_month"], how="left")
        df[f"{v}_anom"] = df[v] - df[f"{v}_pre_clim"]
    df.to_csv(args.out, index=False)
    print(f"wrote {len(df)} rows to {args.out}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check"); c.add_argument("--project", required=True); c.set_defaults(fn=check)
    e = sub.add_parser("extract"); e.add_argument("--project", required=True)
    e.add_argument("--zones", required=True); e.add_argument("--event-date", required=True)
    e.add_argument("--pre-years", type=int, default=3); e.add_argument("--post-years", type=int, default=5)
    e.add_argument("--out", required=True); e.set_defaults(fn=extract)
    q = sub.add_parser("postprocess"); q.add_argument("--in", dest="inp", required=True)
    q.add_argument("--out", required=True); q.set_defaults(fn=postprocess)
    a = p.parse_args(); a.fn(a)