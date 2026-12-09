"""GLAD 30 m cropland -> cropland share of every MODIS 250 m pixel, computed locally (no Earth Engine quota).

Replaces the Earth Engine `grid-cropmask` step: the output is uploaded as the assets
projects/<project>/assets/glad_modis250/cropfrac_<epoch> that ee_recovery_pilot.py reads.

Input  (download from https://glad.umd.edu/dataset/croplands, 4 quadrants per epoch, ~3.7 GB per epoch):
    <src>/Global_cropland_{NE,NW,SE,SW}_<epoch>.tif     0/1 uint8, EPSG:4326, 0.00025 deg
Output (per epoch):
    <out>/tiles/<epoch>/h<HH>v<VV>.tif     one MODIS tile (4800 x 4800), resumable
    <out>/cropfrac_<epoch>.tif             mosaic on the MODIS sinusoidal grid, uint8 % (0-100) cropland per
                                           MODIS pixel; rows cover MODIS tile rows v00-v14 (90N-60S)

The output grid is exactly the MOD13Q1 grid (sinusoidal sphere R = 6371007.181, 4800 px per 10-degree tile), so in
Earth Engine each value sits on exactly one MODIS pixel. Shares are area-weighted averages of the 30 m 0/1 map
(GDAL "average" resampling to float, then x100 and rounded).

Usage (Linux side for speed; copy the finished mosaics to the Windows drive afterwards):
    python code/glad_to_modis250.py --src ~/data/glad30m --out ~/data/glad_modis250 --epochs 2011 --tiles h21v08
    python code/glad_to_modis250.py --src ~/data/glad30m --out ~/data/glad_modis250            # all epochs
"""
import argparse
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np

EPOCHS = (2003, 2007, 2011, 2015, 2019)
QUADRANTS = ("NE", "NW", "SE", "SW")
SINU = "+proj=sinu +lon_0=0 +x_0=0 +y_0=0 +R=6371007.181 +units=m +no_defs"
TILE_M = 1111950.5197665233  # MODIS tile size (m)
TILE_PX = 4800
PX = TILE_M / TILE_PX  # 231.656358... m
X_MIN, Y_MAX = -20015109.354, 10007554.677  # MODIS grid upper-left corner
V_MAX = 14  # tile rows v00-v14 = 90N to 60S (the export window stops at ~60S)
ROOT = Path(__file__).resolve().parent.parent


def tile_transform(h, v):
    from rasterio.transform import from_origin
    return from_origin(X_MIN + h * TILE_M, Y_MAX - v * TILE_M, PX, PX)


def land_tiles():
    """MODIS tiles (h, v), v <= V_MAX, that intersect a country polygon."""
    import geopandas as gpd
    import shapely
    countries = gpd.read_parquet(ROOT / "data/derived/gadm_countries_simplified1km.parquet")
    geoms = shapely.make_valid(countries.to_crs(SINU).geometry.values)
    tree = shapely.STRtree(geoms)
    out = []
    for v in range(V_MAX + 1):
        for h in range(36):
            x0, y1 = X_MIN + h * TILE_M, Y_MAX - v * TILE_M
            box = shapely.box(x0, y1 - TILE_M, x0 + TILE_M, y1)
            if len(tree.query(box, predicate="intersects")):
                out.append((h, v))
    return out


def build_vrt(src, epoch, out):
    files = [Path(src) / f"Global_cropland_{q}_{epoch}.tif" for q in QUADRANTS]
    missing = [f.name for f in files if not f.exists()]
    if missing:
        raise SystemExit(f"Missing GLAD files for {epoch}: {missing}")
    vrt = Path(out) / f"glad30m_{epoch}.vrt"
    vrt.parent.mkdir(parents=True, exist_ok=True)
    if not vrt.exists():
        subprocess.run(["gdalbuildvrt", "-q", str(vrt), *map(str, files)], check=True)
    return vrt


def do_tile(vrt, h, v, path, threads):
    import os
    os.environ.setdefault("GDAL_CACHEMAX", "256")  # MB per worker; GDAL's default cache made each worker ~3 GB
    import rasterio
    from rasterio.crs import CRS
    from rasterio.warp import Resampling, reproject
    if path.exists():
        return path, 0.0, None
    t0 = time.time()
    dst = np.zeros((TILE_PX, TILE_PX), dtype=np.float32)
    with rasterio.open(vrt) as src:
        reproject(rasterio.band(src, 1), dst, dst_transform=tile_transform(h, v), dst_crs=CRS.from_proj4(SINU),
                  resampling=Resampling.average, num_threads=threads, warp_mem_limit=512, src_nodata=None,
                  dst_nodata=None)
    pct = np.clip(np.rint(dst * 100), 0, 100).astype(np.uint8)
    tmp = path.with_suffix(".tmp.tif")
    with rasterio.open(tmp, "w", driver="GTiff", width=TILE_PX, height=TILE_PX, count=1, dtype="uint8",
                       crs=CRS.from_proj4(SINU), transform=tile_transform(h, v), compress="deflate",
                       tiled=True, blockxsize=512, blockysize=512) as out:
        out.write(pct, 1)
    tmp.rename(path)  # only complete tiles count as done
    return path, time.time() - t0, float((pct > 0).mean())


def mosaic(tiles_dir, out_path):
    """All tiles of an epoch -> one GeoTIFF covering tile rows v00-v14, ready to upload."""
    vrt = tiles_dir / "mosaic.vrt"
    tifs = sorted(str(p) for p in tiles_dir.glob("h*v*.tif") if ".tmp" not in p.name)
    # Fix the extent to the full MODIS width and rows v00-v14 so every epoch's file has the same grid
    te = [X_MIN, Y_MAX - (V_MAX + 1) * TILE_M, X_MIN + 36 * TILE_M, Y_MAX]
    subprocess.run(["gdalbuildvrt", "-q", "-te", *map(str, te), "-tr", str(PX), str(PX), "-tap", str(vrt), *tifs],
                   check=True)
    subprocess.run(["gdal_translate", "-q", "-of", "COG", "-co", "COMPRESS=DEFLATE", "-co", "NUM_THREADS=ALL_CPUS",
                    "-co", "BIGTIFF=YES", "-a_nodata", "none", str(vrt), str(out_path)], check=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--src", default=str(Path.home() / "data/glad30m"))
    p.add_argument("--out", default=str(Path.home() / "data/glad_modis250"))
    p.add_argument("--epochs", default=",".join(map(str, EPOCHS)))
    p.add_argument("--tiles", help="only these tiles, e.g. h21v08,h21v09 (testing); no mosaic is written")
    p.add_argument("--workers", type=int, default=6, help="parallel tiles (~1 GB memory each)")
    p.add_argument("--threads", type=int, default=2, help="GDAL threads per worker")
    a = p.parse_args()
    out = Path(a.out).expanduser()
    tiles = [(int(t[1:3]), int(t[4:6])) for t in a.tiles.split(",")] if a.tiles else land_tiles()
    print(f"{len(tiles)} MODIS tiles per epoch")
    for epoch in [int(e) for e in a.epochs.split(",")]:
        vrt = build_vrt(Path(a.src).expanduser(), epoch, out)
        tdir = out / "tiles" / str(epoch)
        tdir.mkdir(parents=True, exist_ok=True)
        t0, done = time.time(), 0
        with ProcessPoolExecutor(a.workers) as ex:
            futs = [ex.submit(do_tile, vrt, h, v, tdir / f"h{h:02d}v{v:02d}.tif", a.threads) for h, v in tiles]
            for f in as_completed(futs):
                path, secs, crop = f.result()
                done += 1
                if secs:
                    print(f"  {epoch} {path.stem}: {secs:.0f}s, {crop:.1%} of pixels with any cropland  "
                          f"[{done}/{len(tiles)}, {time.time() - t0:.0f}s]", flush=True)
        if not a.tiles:
            mos = out / f"cropfrac_{epoch}.tif"
            mosaic(tdir, mos)
            print(f"{epoch}: wrote {mos} ({mos.stat().st_size / 1e9:.2f} GB)  [{time.time() - t0:.0f}s]")


if __name__ == "__main__":
    main()
