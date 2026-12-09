"""Blank ocean cells in downloaded VIIRS grid exports (ee_recovery_pilot.py grid-extract), locally instead of in Earth Engine.

Land = 5 km grid cells whose centre falls inside a GADM country polygon (data/derived/gadm_countries_simplified1km.parquet,
already in EPSG:6933). The land layer is built once and cached as land_5km.tif (uint8, 1 = land) on the full grid; each
input file is matched to its window of the grid through its own geotransform, so Drive's split tiles work as they are.
Outputs keep the input's name, bands and nodata (-32768), with ocean cells set to nodata, LZW-compressed.

    python code/mask_viirs_land.py data/derived/satellite_grid/raw/grid_viirs_vcmsl_2014*.tif
    python code/mask_viirs_land.py ~/data/viirs_raw/*.tif --out ~/data/viirs_land   # large files: work on the Linux side
"""
import argparse
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.windows import Window

ROOT = Path(__file__).resolve().parent.parent
GRID = {"cell": 5000, "x0": -17367530.45, "y0": 7342230.14, "nx": 6948, "ny": 2937}  # as in ee_recovery_pilot.py
COUNTRIES = ROOT / "data/derived/gadm_countries_simplified1km.parquet"
LAND = ROOT / "data/derived/satellite_grid/land_5km.tif"
NODATA = -32768
ROWS_PER_BLOCK = 256


def grid_transform():
    return from_origin(GRID["x0"], GRID["y0"], GRID["cell"], GRID["cell"])


def land_layer(path=LAND, rebuild=False):
    """Full-grid land mask (1 = land), built from GADM once and cached."""
    if path.exists() and not rebuild:
        with rasterio.open(path) as s:
            return s.read(1)
    g = gpd.read_parquet(COUNTRIES)
    if g.crs.to_epsg() != 6933:
        g = g.to_crs(6933)
    land = rasterize(((geom, 1) for geom in g.geometry if geom is not None), out_shape=(GRID["ny"], GRID["nx"]),
                     transform=grid_transform(), fill=0, all_touched=False, dtype="uint8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(path, "w", driver="GTiff", height=GRID["ny"], width=GRID["nx"], count=1, dtype="uint8",
                       crs="EPSG:6933", transform=grid_transform(), compress="lzw") as d:
        d.write(land, 1)
    print(f"built {path}: {int(land.sum()):,} land cells of {land.size:,}")
    return land


def grid_offset(t):
    """(row, col) of a file's top-left cell in the full grid; refuses files not aligned to it."""
    col, row = (t.c - GRID["x0"]) / GRID["cell"], (GRID["y0"] - t.f) / GRID["cell"]
    if abs(t.a - GRID["cell"]) > 1e-6 or abs(t.e + GRID["cell"]) > 1e-6 or \
            abs(col - round(col)) > 1e-3 or abs(row - round(row)) > 1e-3:
        raise SystemExit(f"not on the 5 km grid: transform {t}")
    return int(round(row)), int(round(col))


def mask_file(src_path, out_dir, land):
    out = Path(out_dir) / Path(src_path).name
    if out.resolve() == Path(src_path).resolve():
        raise SystemExit("--out must differ from the input folder")
    with rasterio.open(src_path) as s:
        r0, c0 = grid_offset(s.transform)
        prof = s.profile | {"compress": "lzw", "nodata": s.nodata if s.nodata is not None else NODATA,
                            "BIGTIFF": "IF_SAFER"}
        nd = prof["nodata"]
        ocean = 0
        with rasterio.open(out, "w", **prof) as d:
            for top in range(0, s.height, ROWS_PER_BLOCK):
                h = min(ROWS_PER_BLOCK, s.height - top)
                win = Window(0, top, s.width, h)
                a = s.read(window=win)
                sea = land[r0 + top:r0 + top + h, c0:c0 + s.width] == 0
                a[:, sea] = nd
                ocean += int(sea.sum())
                d.write(a, window=win)
    print(f"{out}: {ocean:,} of {s.width * s.height:,} cells blanked as ocean")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="+", help="downloaded VIIRS GeoTIFFs (Drive tiles are fine)")
    p.add_argument("--out", default=ROOT / "data/derived/satellite_grid/viirs_land", help="output folder")
    p.add_argument("--rebuild-land", action="store_true", help="rebuild land_5km.tif from GADM")
    a = p.parse_args()
    land = land_layer(rebuild=a.rebuild_land)
    Path(a.out).mkdir(parents=True, exist_ok=True)
    for f in a.files:
        mask_file(f, a.out, land)


if __name__ == "__main__":
    main()
