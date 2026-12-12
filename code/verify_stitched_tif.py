"""Exhaustive check of a stitched GeoTIFF, independent of the VRT (stitch_grid_year.py reads back only through the VRT).
  (1) every value of every source rectangle in raw/<year>/ equals the tif; rectangle footprints equal the _inplan mask
  (2) every tif block reads (all bands), and every outside-plan cell is nodata in every band
Usage: python code/verify_stitched_tif.py grid_modis_terra_2015_comb_fix 2015"""
import sys, glob, numpy as np, rasterio
from rasterio.windows import Window
task, year = sys.argv[1], sys.argv[2]
st = f"data/derived/satellite_grid/stitched/{task}"
srcs = sorted(glob.glob(f"data/derived/satellite_grid/raw/{year}/{task}_r[0-9][0-9][0-9]*.tif"))
with rasterio.open(st + ".tif") as t, rasterio.open(st + "_inplan.tif") as m:
    nd = t.nodata
    print("tif", t.count, "bands", t.width, "x", t.height, "nodata", nd, "sources", len(srcs), flush=True)
    tot = bad = 0
    covered = np.zeros((t.height, t.width), bool)
    for f in srcs:
        with rasterio.open(f) as s:
            assert s.count == t.count and s.transform.a == t.transform.a
            r0, c0 = t.index(s.transform.c + s.transform.a / 2, s.transform.f + s.transform.e / 2)
            a = s.read()
            b = t.read(window=Window(c0, r0, s.width, s.height))
            assert a.shape == b.shape, (f, a.shape, b.shape)
            nb = int((a != b).sum()); bad += nb; tot += a.size
            covered[r0:r0 + s.height, c0:c0 + s.width] = True
            if nb: print("  MISMATCH", f, nb, flush=True)
    print(f"(1) source vs tif: differing {bad:,} of {tot:,} values in {len(srcs)} rectangles", flush=True)
    mask = m.read(1).astype(bool)
    print(f"    rectangle footprint == inplan mask: {np.array_equal(mask, covered)} ({covered.sum():,} cells)", flush=True)
    nblk = notnd = 0
    for _, w in t.block_windows(1):
        a = t.read(window=w)  # raises if a block cannot be read/decompressed
        out = ~mask[w.row_off:w.row_off + w.height, w.col_off:w.col_off + w.width]
        notnd += int((a[:, out] != nd).sum()); nblk += 1
    print(f"(2) read all {nblk:,} blocks x {t.count} bands OK; outside-plan values not nodata: {notnd:,}", flush=True)
