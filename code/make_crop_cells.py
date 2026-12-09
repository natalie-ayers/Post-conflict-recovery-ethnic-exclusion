"""Which 5 km grid cells get satellite values: the highest cropland share each cell reaches across the GLAD map years.

Input:  cropfrac_<year>.tif from glad_to_modis250.py (cropland % of each MODIS 250 m pixel, MODIS sinusoidal grid).
Output: crop_max_5km.tif on the grid-mode 5 km EPSG:6933 grid (ee_recovery_pilot.GRID): uint8, the maximum over map
        years of each cell's cropland % (0-100). Upload it as the Earth Engine asset
        projects/<project>/assets/glad_modis250/crop_max_5km; grid-extract keeps cells >= --min-crop-pct (default 1).
        Storing the share rather than a yes/no flag lets the cut-off change without rebuilding the file.

    python code/make_crop_cells.py [--src ~/data/glad_modis250] [--out data/cropland/GLAD-modis250]
"""
import argparse
import subprocess
import sys
from pathlib import Path

import numpy as np
import rasterio

sys.path.insert(0, str(Path(__file__).parent))
from ee_recovery_pilot import GRID, GRID_WKT, CROPLAND  # noqa: E402

EPOCHS = sorted(CROPLAND["assets"])


def warp_to_grid(src, dst, wkt_file):
    """Area-average one cropfrac layer onto the 5 km grid (GDAL 'average' over the 250 m pixels in each cell)."""
    c = GRID["cell"]
    te = [GRID["x0"], GRID["y0"] - GRID["ny"] * c, GRID["x0"] + GRID["nx"] * c, GRID["y0"]]
    subprocess.run(["gdalwarp", "-overwrite", "-q", "-multi", "-wo", "NUM_THREADS=ALL_CPUS", "-wm", "2048",
                    "-t_srs", str(wkt_file), "-te", *map(str, te), "-tr", str(c), str(c), "-r", "average", "-ovr", "NONE",
                    "-ot", "Float32", "-dstnodata", "-1", "-co", "COMPRESS=DEFLATE", str(src), str(dst)], check=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--src", default=Path.home() / "data/glad_modis250")
    p.add_argument("--out", default=Path(__file__).resolve().parent.parent / "data/cropland/GLAD-modis250")
    a = p.parse_args()
    src, out = Path(a.src), Path(a.out)
    work = src / "grid5km"
    work.mkdir(exist_ok=True)
    wkt_file = work / "grid.wkt"
    wkt_file.write_text(GRID_WKT)

    shares = []
    for e in EPOCHS:
        dst = work / f"cropshare_5km_{e}.tif"
        if not dst.exists():
            print(f"warping {e} ...", flush=True)
            warp_to_grid(src / f"cropfrac_{e}.tif", dst, wkt_file)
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
