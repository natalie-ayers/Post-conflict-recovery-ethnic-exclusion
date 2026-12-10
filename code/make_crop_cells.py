"""Which 5 km grid cells get satellite values: the highest cropland share each cell reaches across the GLAD map years.

Input:  cropfrac_<year>.tif from glad_to_modis250.py (cropland % of each MODIS 250 m pixel, MODIS sinusoidal grid).
Output: crop_max_5km.tif on the grid-mode 5 km EPSG:6933 grid (ee_recovery_pilot.GRID): uint8, the maximum over map
        years of each cell's cropland % (0-100). Upload it as the Earth Engine asset
        projects/<project>/assets/glad_modis250/crop_max_5km; grid-extract keeps cells >= --min-crop-pct (default 1).
        Storing the share rather than a yes/no flag lets the cut-off change without rebuilding the file.

    python code/make_crop_cells.py [--src ~/data/glad_modis250] [--out data/cropland/GLAD-modis250]
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import rasterio
import rasterio.transform
from rasterio.warp import reproject, Resampling

sys.path.insert(0, str(Path(__file__).parent))
from ee_recovery_pilot import GRID, GRID_WKT, CROPLAND  # noqa: E402

EPOCHS = sorted(CROPLAND["assets"])


SUB = 40  # sample points per cell side (125 m)
TILE = (64, 256)  # cells per warp tile (rows, cols)


def _warp_tile(args):
    src, r0, c0, nr, nc = args
    c, k = GRID["cell"], SUB
    t = rasterio.transform.from_origin(GRID["x0"] + c0 * c, GRID["y0"] - r0 * c, c / k, c / k)
    fine = np.zeros((nr * k, nc * k), "uint8")
    with rasterio.open(src) as s:
        reproject(rasterio.band(s, 1), fine, dst_transform=t, dst_crs=GRID_WKT, resampling=Resampling.nearest)
    return r0, c0, fine.reshape(nr, k, nc, k).mean((1, 3), dtype="float64").astype("float32")


def warp_to_grid(src, dst, workers=24):
    """Area share of one cropfrac layer in each 5 km cell: sample the 250 m layer at 125 m points on the grid
    (nearest pixel), then average the 40 x 40 points of each cell. The grid is equal-area, so equal point weights are
    area weights. Exact to ~0.01 pp mean / <1 pp max against a 100 m supersample, and matches EE's own reduceResolution.
    Replaces gdalwarp -r average straight to 5 km, which used the bounding box of each sheared MODIS footprint and
    misplaced cropland by up to ~20 pp between neighbouring cells where the sinusoidal shear is large (|lon| x
    sin|lat| big: US Plains, Mexico, Canada, Siberia), found by the rectangle QA in Dec 2026."""
    from concurrent.futures import ProcessPoolExecutor
    ny, nx = GRID["ny"], GRID["nx"]
    out = np.zeros((ny, nx), "float32")
    jobs = [(str(src), r, c, min(TILE[0], ny - r), min(TILE[1], nx - c))
            for r in range(0, ny, TILE[0]) for c in range(0, nx, TILE[1])]
    with ProcessPoolExecutor(workers) as ex:
        for i, (r, c, a) in enumerate(ex.map(_warp_tile, jobs, chunksize=4)):
            out[r:r + a.shape[0], c:c + a.shape[1]] = a
            if i % 200 == 0:
                print(f"  tile {i}/{len(jobs)}", flush=True)
    profile = dict(driver="GTiff", width=nx, height=ny, count=1, dtype="float32", crs=GRID_WKT, nodata=-1,
                   transform=rasterio.transform.from_origin(GRID["x0"], GRID["y0"], GRID["cell"], GRID["cell"]),
                   compress="deflate", tiled=True, blockxsize=512, blockysize=512)
    with rasterio.open(dst, "w", **profile) as d:
        d.write(out, 1)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--src", default=Path.home() / "data/glad_modis250")
    p.add_argument("--out", default=Path(__file__).resolve().parent.parent / "data/cropland/GLAD-modis250")
    p.add_argument("--work", default="grid5km", help="subfolder of --src for the per-epoch 5 km shares")
    a = p.parse_args()
    src, out = Path(a.src), Path(a.out)
    work = src / a.work
    work.mkdir(exist_ok=True)

    shares = []
    for e in EPOCHS:
        dst = work / f"cropshare_5km_{e}.tif"
        if not dst.exists():
            print(f"warping {e} ...", flush=True)
            warp_to_grid(src / f"cropfrac_{e}.tif", dst)
        with rasterio.open(dst) as s:
            assert s.width == GRID["nx"] and s.height == GRID["ny"], (s.width, s.height)
            assert abs(s.transform.c - GRID["x0"]) < 1e-3 and abs(s.transform.f - GRID["y0"]) < 1e-3, s.transform
            a_ = s.read(1)
            shares.append(np.where(a_ < 0, 0, a_))
            profile = s.profile

    mx = np.rint(np.max(shares, axis=0)).clip(0, 100).astype(np.uint8)
    profile.update(dtype="uint8", nodata=None, compress="deflate", predictor=2, tiled=True, blockxsize=512,
                   blockysize=512)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "crop_max_5km.tif"
    with rasterio.open(path, "w", **profile) as d:
        d.write(mx, 1)
    land = mx  # summary only: share of cells with any cropland at each cut-off
    for t in (1, 5, 25):
        print(f"cells >= {t:2d}% cropland in any map year: {(land >= t).sum():,}")
    print(f"wrote {path} ({path.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
