"""Exhaustive check of a stitched GeoTIFF, independent of the VRT (stitch_grid_year.py reads back only through the VRT).
  (1) every value of every source rectangle in raw/<year>/ equals the tif; rectangle footprints equal the _inplan mask
  (2) every tif block reads (all bands), and every outside-plan cell is nodata in every band
Appends an entry to stitched/log.md (CLAUDE.md rule 5); exits 1 if any check fails.
Usage: python code/verify_stitched_tif.py grid_modis_terra_2015_comb_fix 2015"""
import sys
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window

sys.path.insert(0, str(Path(__file__).parent))
from stage_log import append_log, files_version  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
GRID_DIR = ROOT / "data/derived/satellite_grid"
OUT = GRID_DIR / "stitched"


def main():
    task, year = sys.argv[1], sys.argv[2]
    st = OUT / task
    srcs = sorted((GRID_DIR / "raw" / year).glob(f"{task}_r[0-9][0-9][0-9]*.tif"))
    tif, inplan = st.with_suffix(".tif"), OUT / f"{task}_inplan.tif"
    problems = []
    with rasterio.open(tif) as t, rasterio.open(inplan) as m:
        nd = t.nodata
        print("tif", t.count, "bands", t.width, "x", t.height, "nodata", nd, "sources", len(srcs), flush=True)
        tot = bad = 0
        covered = np.zeros((t.height, t.width), bool)
        for f in srcs:
            with rasterio.open(f) as s:
                if s.count != t.count or s.transform.a != t.transform.a:
                    problems.append(f"{f.name}: band count or cell size differs from the tif")
                    continue
                r0, c0 = t.index(s.transform.c + s.transform.a / 2, s.transform.f + s.transform.e / 2)
                a = s.read()
                b = t.read(window=Window(c0, r0, s.width, s.height))
                if a.shape != b.shape:
                    problems.append(f"{f.name}: shape {a.shape} vs tif window {b.shape}")
                    continue
                nb = int((a != b).sum()); bad += nb; tot += a.size
                covered[r0:r0 + s.height, c0:c0 + s.width] = True
                if nb:
                    print("  MISMATCH", f, nb, flush=True)
                    problems.append(f"{f.name}: {nb:,} values differ")
        print(f"(1) source vs tif: differing {bad:,} of {tot:,} values in {len(srcs)} rectangles", flush=True)
        mask = m.read(1).astype(bool)
        same = np.array_equal(mask, covered)
        print(f"    rectangle footprint == inplan mask: {same} ({covered.sum():,} cells)", flush=True)
        if not same:
            problems.append("rectangle footprints differ from the _inplan mask")
        nblk = notnd = 0
        for _, w in t.block_windows(1):
            a = t.read(window=w)  # raises if a block cannot be read/decompressed
            out = ~mask[w.row_off:w.row_off + w.height, w.col_off:w.col_off + w.width]
            notnd += int((a[:, out] != nd).sum()); nblk += 1
        print(f"(2) read all {nblk:,} blocks x {t.count} bands OK; outside-plan values not nodata: {notnd:,}", flush=True)
        if notnd:
            problems.append(f"{notnd:,} outside-plan values are not no-data")
        counts = [f"tif: {t.count} bands, {t.width} x {t.height}, nodata {nd}; source rectangles: {len(srcs)}",
                  f"(1) source vs tif: {bad:,} differing of {tot:,} values; footprint == in-plan mask: {same} "
                  f"({covered.sum():,} cells)",
                  f"(2) blocks read: {nblk:,} x {t.count} bands; outside-plan values not no-data: {notnd:,}"]
    if not srcs:
        problems.append(f"no source rectangles in raw/{year}")
    append_log(OUT, "verify stitched GeoTIFF", task, counts=counts, warnings=problems,
               inputs=[files_version("rectangle exports", srcs), files_version("GeoTIFF", [tif]),
                       files_version("in-plan mask", [inplan])],
               status="FAILED" if problems else "OK")
    if problems:
        sys.exit(1)


if __name__ == "__main__":
    main()
