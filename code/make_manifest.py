"""Write data/manifest.csv: one row per data file, with its columns (or bands) and row counts (CLAUDE.md rule 6).

    python code/make_manifest.py

Reads file headers only (raster metadata, table schemas, row counts); it doesn't change any data file.
Columns of the manifest:
  path        relative to data/
  kind        table | vector | raster
  n_rows      table/vector: rows (features); raster: grid rows (height)
  n_cols      table/vector: columns; raster: grid columns (width)
  n_bands     raster bands (empty for tables)
  columns     table/vector: column names; raster: band names, or the band-index file that lists them
  dtype       raster data type
  nodata      raster no-data value
  size_mb     file size
  modified    file modification time (UTC)
Raw per-rectangle exports (satellite_grid/raw/<year>/, 189 files a year) are summarised as one row per year.
"""
import datetime as dt
import json
from pathlib import Path

import pandas as pd
import pyogrio
import rasterio

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = DATA / "manifest.csv"

PATTERNS = [
    "ethnic-groups/EPR-2023.csv",
    "ethnic-groups/GeoEPR-2023/GeoEPR-2023.shp",
    "disasters/EM-DAT-Archive/260430_emdat_archive.xlsx",
    "disasters/EM-DAT-Archive/260430_emdat_columns.csv",
    "disasters/Geocoded-Disasters-GDIS/pend-gdis-1960-2018-disasterlocations-gpkg/*.gpkg",
    "cropland/GLAD-3km/*.tif",
    "cropland/GLAD-modis250/*.tif",
    "cropland/GLAD-modis250/grid5km/*.tif",
    "derived/*.csv",
    "derived/*.gpkg",
    "derived/*.parquet",
    "derived/*.geojson",
    "derived/grid_screen/*.csv",
    "derived/satellite_grid/*.tif",
    "derived/satellite_grid/stitched/*.tif",
]


def mtime(p):
    return dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc).strftime("%Y-%m-%d %H:%M")


def base(p, kind):
    return {"path": p.relative_to(DATA).as_posix(), "kind": kind, "size_mb": round(p.stat().st_size / 2**20, 1),
            "modified": mtime(p)}


def raster_row(p):
    with rasterio.open(p) as s:
        names = [d for d in s.descriptions if d]
        index = p.with_suffix(".json")
        if index.exists():
            names = json.loads(index.read_text())["bands"]
            cols = f"see {index.relative_to(DATA).as_posix()}" if len(names) > 12 else ";".join(names)
        else:
            cols = ";".join(names) if len(names) == s.count else ""
        return {**base(p, "raster"), "n_rows": s.height, "n_cols": s.width, "n_bands": s.count, "columns": cols,
                "dtype": s.dtypes[0], "nodata": s.nodata}


def table_row(p):
    if p.suffix == ".csv":
        df = pd.read_csv(p, low_memory=False)
    elif p.suffix == ".parquet":
        df = pd.read_parquet(p)
    elif p.suffix == ".xlsx":
        df = pd.read_excel(p)
    else:
        raise ValueError(p)
    return {**base(p, "table"), "n_rows": len(df), "n_cols": df.shape[1], "columns": ";".join(map(str, df.columns))}


def vector_row(p):
    info = pyogrio.read_info(p, force_feature_count=True)
    fields = list(info["fields"]) + ["geometry"]
    return {**base(p, "vector"), "n_rows": info["features"], "n_cols": len(fields), "columns": ";".join(fields)}


def raw_year_rows():
    rows = []
    for d in sorted((DATA / "derived/satellite_grid/raw").glob("[0-9][0-9][0-9][0-9]")):
        tifs = sorted(d.glob("*.tif"))
        if not tifs:
            continue
        rows.append({"path": d.relative_to(DATA).as_posix() + "/*.tif", "kind": "raster",
                     "n_rows": None, "n_cols": None, "n_bands": None,
                     "columns": f"{len(tifs)} rectangle files; band lists in derived/satellite_grid/band_index/",
                     "size_mb": round(sum(t.stat().st_size for t in tifs) / 2**20, 1),
                     "modified": max(mtime(t) for t in tifs)})
    return rows


def main():
    rows = []
    for pat in PATTERNS:
        for p in sorted(DATA.glob(pat)):
            if p.suffix == ".tif":
                rows.append(raster_row(p))
            elif p.suffix in (".csv", ".parquet", ".xlsx"):
                rows.append(table_row(p))
            elif p.suffix in (".shp", ".gpkg", ".geojson"):
                rows.append(vector_row(p))
            print(f"  {rows[-1]['path']}", flush=True)
    rows += raw_year_rows()
    cols = ["path", "kind", "n_rows", "n_cols", "n_bands", "columns", "dtype", "nodata", "size_mb", "modified"]
    df = pd.DataFrame(rows).reindex(columns=cols)
    for c in ("n_rows", "n_cols", "n_bands"):
        df[c] = df[c].astype("Int64")
    df.to_csv(OUT, index=False)
    print(f"wrote {OUT} ({len(rows)} rows)")


if __name__ == "__main__":
    main()
