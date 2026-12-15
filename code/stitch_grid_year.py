"""Stitch the rectangle exports of one sensor-year (grid-extract --rect-plan) into one file on the full 5 km grid.

    python code/stitch_grid_year.py grid_modis_terra_2014_comb_fix [--plan <json>] [--tif] [--allow-missing] [--check-only]

Inputs:  data/derived/satellite_grid/raw/<year>/<task>_rNNN.tif and band_index/<task>_rNNN.json, one per plan rectangle.
Outputs (data/derived/satellite_grid/stitched/):
  <task>.vrt            all rectangles as one raster covering the whole grid (GRID: row 0, col 0 = the grid origin), so
                        pixel (row, col) is grid cell (row, col) as in every local layer. Cells outside every
                        rectangle are no data (-32768), like masked cells.
  <task>.json           band index (band names, nodata, scales) for the stitched file
  <task>_inplan.tif     uint8: 1 = the cell is inside a plan rectangle (was computed), 0 = never exported. Use this to
                        tell "outside the plan" (0) from "inside but no clear observation all year" (1 + all missing).
  <task>.tif            (--tif) the VRT written out as one compressed GeoTIFF
Checks (exit 1 on failure): every plan rectangle present once (unless --allow-missing), identical band lists, each file
exactly on the grid at its plan rows/cols, rectangles don't overlap, and values read back through the VRT equal the
source files at random cells.
--check-only: write nothing; run every check above on the outputs already on disk (the VRT and _inplan.tif must exist;
_inplan.tif must equal the plan footprint). Used to log stitches made before the stage log existed.
Every run appends an entry to stitched/log.md (CLAUDE.md rule 5), also when it stops on a failed check.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window

sys.path.insert(0, str(Path(__file__).parent))
from ee_recovery_pilot import GRID, GRID_NODATA  # noqa: E402
from stage_log import append_log, files_version  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
GRID_DIR = ROOT / "data/derived/satellite_grid"
RAW = GRID_DIR / "raw"


def raw_dir(task):
    """Rectangle files live in raw/<year>/ (e.g. raw/2014/); older and test files may sit directly in raw/."""
    m = re.search(r"_(\d{4})_", task)
    d = RAW / m.group(1) if m else RAW
    return d if d.is_dir() and any(d.glob(f"{task}*.tif")) else RAW
OUT = GRID_DIR / "stitched"
DEFAULT_PLAN = GRID_DIR / "plans/modis_crop1_shard64_gap0.json"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("task")
    ap.add_argument("--plan", default=DEFAULT_PLAN)
    ap.add_argument("--tif", action="store_true", help="also write one compressed GeoTIFF")
    ap.add_argument("--allow-missing", action="store_true", help="stitch what is downloaded (test runs)")
    ap.add_argument("--check-only", action="store_true", help="write nothing; check the existing outputs and log")
    a = ap.parse_args()
    stage = "stitch (check of existing outputs)" if a.check_only else "stitch"
    plan = json.loads(Path(a.plan).read_text())
    rects = {r["id"]: r for r in plan["rectangles"]}
    files = {re.search(r"_(r\d{3})\.tif$", f.name).group(1): f for f in sorted(raw_dir(a.task).glob(f"{a.task}_r[0-9][0-9][0-9].tif"))}
    problems = []
    missing = sorted(set(rects) - set(files))
    extra = sorted(set(files) - set(rects))
    if extra:
        problems.append(f"files not in the plan: {extra}")
    if missing:
        msg = f"{len(missing)} of {len(rects)} plan rectangles not downloaded: {missing[:10]}{' ...' if len(missing) > 10 else ''}"
        (print if a.allow_missing else problems.append)(msg)

    c = GRID["cell"]
    bands, nodata = None, None
    inplan = np.zeros((GRID["ny"], GRID["nx"]), "uint8")
    for rid, f in files.items():
        idx = json.loads((GRID_DIR / "band_index" / f"{a.task}_{rid}.json").read_text())
        rows, cols = idx["export_rows"], idx["export_cols"]
        if [rows, cols] != [rects[rid]["rows"], rects[rid]["cols"]]:
            problems.append(f"{rid}: band index rows/cols {rows} {cols} != plan {rects[rid]['rows']} {rects[rid]['cols']}")
        if bands is None:
            bands, nodata, first = idx["bands"], idx["nodata"], idx
        elif idx["bands"] != bands:
            problems.append(f"{rid}: band list differs from the first rectangle")
        with rasterio.open(f) as s:
            t = s.transform
            ok = (abs(t.a - c) < 1e-6 and abs(t.e + c) < 1e-6 and abs(t.c - (GRID["x0"] + cols[0] * c)) < 1
                  and abs(t.f - (GRID["y0"] - rows[0] * c)) < 1
                  and (s.height, s.width) == (rows[1] - rows[0] + 1, cols[1] - cols[0] + 1) and s.count == len(bands))
            if not ok:
                problems.append(f"{rid}: file is not on the grid at its plan position / band count")
        blk = inplan[rows[0]:rows[1] + 1, cols[0]:cols[1] + 1]
        if blk.any():
            problems.append(f"{rid}: overlaps another rectangle")
        blk[:] = 1
    vrt = OUT / f"{a.task}.vrt"
    inplan_tif = OUT / f"{a.task}_inplan.tif"
    if a.check_only:
        if not (vrt.exists() and inplan_tif.exists()):
            problems.append("--check-only: VRT or _inplan.tif not found")
        else:
            with rasterio.open(inplan_tif) as m:
                if not np.array_equal(m.read(1), inplan):
                    problems.append("_inplan.tif on disk differs from the plan footprint of the downloaded rectangles")
    inputs = [files_version("rectangle exports", list(files.values())),
              files_version("band index", [GRID_DIR / "band_index" / f"{a.task}_{k}.json" for k in files]),
              files_version("plan", [Path(a.plan)])]
    if problems:
        print("STOP:\n  " + "\n  ".join(problems))
        append_log(OUT, stage, a.task, counts=[f"rectangle files: {len(files)} of {len(rects)} in plan"],
                   warnings=problems, inputs=inputs, status="FAILED")
        sys.exit(1)

    OUT.mkdir(parents=True, exist_ok=True)
    te = [GRID["x0"], GRID["y0"] - GRID["ny"] * c, GRID["x0"] + GRID["nx"] * c, GRID["y0"]]
    lst = OUT / f"{a.task}_files.txt"
    if not a.check_only:
        build(a, files, first, nodata, te, lst, vrt, c, inplan, inplan_tif)
    with rasterio.open(vrt) as v:
        if (v.height, v.width, v.count) != (GRID["ny"], GRID["nx"], len(bands)):
            problems.append(f"VRT shape {(v.height, v.width, v.count)} != grid {(GRID['ny'], GRID['nx'], len(bands))}")

    # read-back: random cells inside each rectangle (all bands) must equal the source; cells outside must be nodata
    rng = np.random.default_rng(0)
    nbad = ncell = 0
    with rasterio.open(vrt) as v:
        for rid, f in files.items():
            r = rects[rid]
            with rasterio.open(f) as s:
                h, w = min(8, s.height), min(8, s.width)  # patch rectangles can be a single cell
                for _ in range(5):
                    i = rng.integers(0, s.height - h + 1)
                    j = rng.integers(0, s.width - w + 1)
                    src = s.read(window=Window(j, i, w, h))
                    got = v.read(window=Window(r["cols"][0] + j, r["rows"][0] + i, w, h))
                    nbad += int((src != got).sum())
                    ncell += src.size
        out_r, out_c = np.where(inplan == 0)
        pick = rng.choice(len(out_r), min(2000, len(out_r)), replace=False)
        outside = [v.read(1, window=Window(int(out_c[k]), int(out_r[k]), 1, 1))[0, 0] for k in pick[:300]]
    n_out_bad = int(sum(x != nodata for x in outside))
    counts = [f"rectangles: {len(files)} of {len(rects)} in plan; bands: {len(bands)}",
              f"cells in plan: {int(inplan.sum()):,} of {inplan.size:,} grid cells",
              f"read-back through VRT: {nbad} differing values of {ncell:,} checked; "
              f"outside-plan cells not no-data: {n_out_bad} of {len(outside)}"]
    print(f"{'checked' if a.check_only else 'stitched'} {len(files)} rectangles -> {vrt}")
    print("\n".join("  " + x for x in counts[1:]))
    if nbad or n_out_bad:
        problems.append("read-back mismatch")
    tif = OUT / f"{a.task}.tif"
    if a.tif and not a.check_only and not problems:
        subprocess.run(["gdal_translate", "-q", "-co", "COMPRESS=DEFLATE", "-co", "PREDICTOR=2", "-co", "TILED=YES",
                        "-co", "BIGTIFF=IF_SAFER", "-co", "NUM_THREADS=ALL_CPUS", str(vrt), str(tif)], check=True)
        print(f"  wrote {tif} ({tif.stat().st_size / 1e9:.2f} GB)")
    outputs = [files_version(n, [p]) for n, p in (("VRT", vrt), ("in-plan mask", inplan_tif), ("GeoTIFF", tif))
               if p.exists()]
    append_log(OUT, stage, a.task, counts=counts, warnings=problems, inputs=inputs, outputs=outputs,
               status="FAILED" if problems else "OK")
    if problems:
        sys.exit(1)


def build(a, files, first, nodata, te, lst, vrt, c, inplan, inplan_tif):
    """Write the VRT, its band index json and the in-plan mask."""
    lst.write_text("\n".join(str(files[k]) for k in sorted(files)) + "\n")
    subprocess.run(["gdalbuildvrt", "-q", "-overwrite", "-te", *map(str, te), "-tr", str(c), str(c), "-srcnodata",
                    str(nodata), "-vrtnodata", str(nodata), "-input_file_list", str(lst), str(vrt)], check=True)
    meta = {k: v for k, v in first.items() if k not in ("export_rows", "export_cols")}
    meta.update(export_rows=[0, GRID["ny"] - 1], export_cols=[0, GRID["nx"] - 1], rectangles=sorted(files),
                plan=str(Path(a.plan).name), inplan=f"{a.task}_inplan.tif")
    (OUT / f"{a.task}.json").write_text(json.dumps(meta, indent=1))
    prof = dict(driver="GTiff", width=GRID["nx"], height=GRID["ny"], count=1, dtype="uint8", compress="deflate",
                transform=rasterio.transform.from_origin(GRID["x0"], GRID["y0"], c, c))
    with rasterio.open(vrt) as v:
        prof["crs"] = v.crs  # the VRT shape is checked against the grid in main()
    with rasterio.open(inplan_tif, "w", **prof) as d:
        d.write(inplan, 1)


if __name__ == "__main__":
    main()
