"""Plan grid exports as rectangles of cropland pieces, and check every piece's input size first (no Earth Engine).

Background (global Terra 2014 run, Dec 2026). Earth Engine computes an export in square pieces of `shardSize` grid
cells, aligned to the export region's top-left corner. For each piece, reduceResolution reads the MODIS input inside
the piece's bounding box *in MODIS's sinusoidal projection*. Near the poles and far from 0 deg longitude that box is
badly sheared, so a small piece can need a huge input; Earth Engine fails with "Reprojection output too large (W x H
pixels)". footprint() below reproduces all three observed errors to within 3 px. EECU cost ~ the summed input boxes
of every piece in the region, masked or not: masks, clip() and irregular (MultiPolygon) regions do NOT skip pieces
(skip test: two squares in one task cost 98 EECU-s vs 14 as separate tasks). Hence: export only rectangles made of
pieces that contain cropland, one task each, and refuse any piece above MAX_PIECE_PX.

  python code/grid_pieces.py plan [--shard 64] [--min-pct 1] [--max-gap 0]   # writes the rectangle plan (JSON)
"""
import argparse
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CROP_MAX = ROOT / "data/cropland/GLAD-modis250/crop_max_5km.tif"
PLANS = ROOT / "data/derived/satellite_grid/plans"

# Must match ee_recovery_pilot.GRID / EXPORT_ROWS / EXPORT_COLS (imported lazily there to avoid an ee import here)
CELL, X0, Y0 = 5000, -17367530.45, 7342230.14
EXPORT_ROWS, EXPORT_COLS = (5, 2738), (0, 6946)
MODIS_R, MODIS_PX = 6371007.181, 231.656358264
# Largest piece input known to succeed: Sahel A test (6,318 x 5,114 = 32.3M px). Smallest failure: 72.4M px.
MAX_PIECE_PX = 32.3e6
# Cost calibration: Kenya 2014 Terra combined weighted, no NDVI = 1,418 EECU-s for one 18.41M px piece; x1.13 tile
# overhead (fits the failed global run's projected 625 EECU-h). Scale by quantities if the band set changes.
EECU_S_PER_PX, OVERHEAD = 1418 / 18.414e6, 625 / 551


def _transformer():
    import pyproj
    sinu = pyproj.CRS.from_proj4(f"+proj=sinu +R={MODIS_R} +lon_0=0 +units=m")
    return pyproj.Transformer.from_crs(pyproj.CRS.from_epsg(6933), sinu, always_xy=True)


def pieces(rows, cols, shard):
    """(r0, c0, r1, c1) of each piece (end-exclusive), aligned to the window's top-left like Earth Engine."""
    return [(r, c, min(r + shard, rows[1] + 1), min(c + shard, cols[1] + 1))
            for r in range(rows[0], rows[1] + 1, shard) for c in range(cols[0], cols[1] + 1, shard)]


def footprint(ps, n=33, t=None):
    """MODIS input bounding box (width, height in 250 m px) of each piece. Edges are pulled 1 m inside, as in
    ee_recovery_pilot.grid_region, so points on the 180th meridian don't wrap to the other side."""
    t = t or _transformer()
    out = np.empty((len(ps), 2))
    for i, (r0, c0, r1, c1) in enumerate(ps):
        xs = np.linspace(X0 + c0 * CELL + 1, X0 + c1 * CELL - 1, n)
        ys = np.linspace(Y0 - r0 * CELL - 1, Y0 - r1 * CELL + 1, n)
        bx = np.concatenate([xs, xs, np.full(n, xs[0]), np.full(n, xs[-1])])
        by = np.concatenate([np.full(n, ys[0]), np.full(n, ys[-1]), ys, ys])
        sx, sy = t.transform(bx, by)
        out[i] = (np.ptp(sx) / MODIS_PX, np.ptp(sy) / MODIS_PX)
    return out


def check_window(rows, cols, shard, label=""):
    """Raise before launch if any piece of this export window would exceed MAX_PIECE_PX. Returns (max px, est EECU-h)."""
    ps = pieces(rows, cols, shard)
    fp = footprint(ps)
    px = fp[:, 0] * fp[:, 1]
    k = int(px.argmax())
    if px[k] > MAX_PIECE_PX:
        r0, c0, r1, c1 = ps[k]
        raise SystemExit(f"{label}: piece rows {r0}-{r1 - 1}, cols {c0}-{c1 - 1} needs {fp[k, 0]:.0f} x {fp[k, 1]:.0f} = "
                         f"{px[k] / 1e6:.1f}M MODIS px (> {MAX_PIECE_PX / 1e6:.1f}M known to work): Earth Engine would "
                         f"fail with 'Reprojection output too large'. Use smaller --shard-cells or a smaller region.")
    return px[k], px.sum() * EECU_S_PER_PX * OVERHEAD / 3600


def piece_grid(shard, min_pct):
    """Boolean [piece row, piece col]: piece holds a cell with >= min_pct % cropland in any GLAD map year."""
    import rasterio
    with rasterio.open(CROP_MAX) as f:
        assert abs(f.transform.c - X0) < 1 and abs(f.transform.f - Y0) < 1 and f.transform.a == CELL, f.transform
        crop = f.read(1)
    win = crop[EXPORT_ROWS[0]:EXPORT_ROWS[1] + 1, EXPORT_COLS[0]:EXPORT_COLS[1] + 1] >= min_pct
    nr, nc = -(-win.shape[0] // shard), -(-win.shape[1] // shard)
    pad = np.zeros((nr * shard, nc * shard), bool)
    pad[:win.shape[0], :win.shape[1]] = win
    return pad.reshape(nr, shard, nc, shard).any(axis=(1, 3))


def rectangles(sel, max_gap=0):
    """Cover the selected pieces with rectangles (in piece units, end-exclusive): runs along each piece row, with
    gaps of <= max_gap empty pieces filled, then identical runs in consecutive rows merged."""
    runs_by_row = []
    for r in range(sel.shape[0]):
        idx = np.flatnonzero(sel[r])
        runs = []
        for c in idx:
            if runs and c - runs[-1][1] <= max_gap:
                runs[-1][1] = c + 1
            else:
                runs.append([c, c + 1])
        runs_by_row.append([tuple(x) for x in runs])
    open_, done = {}, []
    for r, runs in enumerate(runs_by_row):
        nxt = {}
        for run in runs:
            nxt[run] = open_.pop(run, r)
        done += [(r0, run[0], r, run[1]) for run, r0 in open_.items()]
        open_ = nxt
    done += [(r0, run[0], len(runs_by_row), run[1]) for run, r0 in open_.items()]
    return sorted(done)


def plan(args):
    s = args.shard
    sel = piece_grid(s, args.min_pct)
    rects = rectangles(sel, args.max_gap)
    out, total_px, max_px, n_pieces = [], 0.0, 0.0, 0
    t = _transformer()
    for i, (pr0, pc0, pr1, pc1) in enumerate((int(a), int(b), int(c), int(d)) for a, b, c, d in rects):
        rows = (EXPORT_ROWS[0] + pr0 * s, min(EXPORT_ROWS[0] + pr1 * s - 1, EXPORT_ROWS[1]))
        cols = (EXPORT_COLS[0] + pc0 * s, min(EXPORT_COLS[0] + pc1 * s - 1, EXPORT_COLS[1]))
        ps = pieces(rows, cols, s)
        fp = footprint(ps, t=t)
        px = fp[:, 0] * fp[:, 1]
        if px.max() > MAX_PIECE_PX:
            raise SystemExit(f"rectangle {i} rows {rows} cols {cols}: a piece needs {px.max() / 1e6:.1f}M px")
        total_px += px.sum()
        max_px = max(max_px, px.max())
        n_pieces += len(ps)
        out.append({"id": f"r{i:03d}", "rows": list(rows), "cols": list(cols), "pieces": len(ps),
                    "max_piece_mpx": round(float(px.max()) / 1e6, 2), "est_eecu_h": round(float(px.sum()) * EECU_S_PER_PX *
                                                                               OVERHEAD / 3600, 2)})
    est = total_px * EECU_S_PER_PX * OVERHEAD / 3600
    print(f"shard {s}, cropland >= {args.min_pct}%, max gap {args.max_gap}: {sel.sum()} cropland pieces -> "
          f"{len(rects)} rectangles, {n_pieces} pieces exported ({n_pieces - sel.sum()} empty filled in); "
          f"largest piece {max_px / 1e6:.1f}M px (limit {MAX_PIECE_PX / 1e6:.1f}M); "
          f"est. {est:.0f} EECU-h per Terra year (combined, weighted, no NDVI)")
    if args.dry_run:
        return
    PLANS.mkdir(parents=True, exist_ok=True)
    path = PLANS / f"modis_crop{args.min_pct:g}_shard{s}_gap{args.max_gap}.json"
    path.write_text(json.dumps({"shard_cells": s, "min_crop_pct": args.min_pct, "max_gap": args.max_gap,
                                "crop_max": str(CROP_MAX.relative_to(ROOT)), "max_piece_px": MAX_PIECE_PX,
                                "est_eecu_h_per_terra_year": round(float(est), 1), "rectangles": out}, indent=1))
    print(f"-> {path.relative_to(ROOT)}")


def patch(args):
    """Append rectangles for cells with >= the plan's cropland % (current CROP_MAX) that no plan rectangle covers.
    Used once (Dec 2026): the plan was built from a crop_max_5km with misplaced cropland at high shear; the corrected
    layer had 19 such cells. Existing rectangles keep their ids and extents (tasks already ran on them); each new one
    is the bounding box of an 8-connected cluster of uncovered cells, so it is tiny and its pieces are small."""
    import rasterio
    from scipy import ndimage
    path = Path(args.plan)
    p = json.loads(path.read_text())
    with rasterio.open(CROP_MAX) as f:
        crop = f.read(1)
    cov = np.zeros(crop.shape, bool)
    for r in p["rectangles"]:
        cov[r["rows"][0]:r["rows"][1] + 1, r["cols"][0]:r["cols"][1] + 1] = True
    win = np.zeros(crop.shape, bool)
    win[EXPORT_ROWS[0]:EXPORT_ROWS[1] + 1, EXPORT_COLS[0]:EXPORT_COLS[1] + 1] = True
    miss = (crop >= p["min_crop_pct"]) & ~cov
    print(f"{int(miss.sum())} cells >= {p['min_crop_pct']}% outside the plan; {int((miss & ~win).sum())} of them outside "
          f"the export window (rows {EXPORT_ROWS}, cols {EXPORT_COLS}), which no export covers")
    miss &= win
    lab, n = ndimage.label(miss, structure=np.ones((3, 3)))
    t = _transformer()
    nxt = max(int(r["id"][1:]) for r in p["rectangles"]) + 1
    new = []
    for k, sl in enumerate(ndimage.find_objects(lab)):
        rows, cols = (sl[0].start, sl[0].stop - 1), (sl[1].start, sl[1].stop - 1)
        ps = pieces(rows, cols, p["shard_cells"])
        px = np.prod(footprint(ps, t=t), axis=1)
        new.append({"id": f"r{nxt + k:03d}", "rows": list(rows), "cols": list(cols), "pieces": len(ps),
                    "max_piece_mpx": round(float(px.max()) / 1e6, 3),
                    "est_eecu_h": round(float(px.sum()) * EECU_S_PER_PX * OVERHEAD / 3600, 4),
                    "patch": CROP_MAX.name})
    est = sum(r["est_eecu_h"] for r in new)
    print(f"{n} clusters -> {len(new)} patch rectangles {new[0]['id'] if new else ''}..{new[-1]['id'] if new else ''}, "
          f"est. {est:.3f} EECU-h per Terra year")
    if args.dry_run or not new:
        return
    p["rectangles"] += new
    p["est_eecu_h_per_terra_year"] = round(p["est_eecu_h_per_terra_year"] + est, 1)
    p.setdefault("patches", []).append({"crop_max": str(CROP_MAX.relative_to(ROOT)), "rectangles": [r["id"] for r in new]})
    path.write_text(json.dumps(p, indent=1))
    print(f"-> {path}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    pa = sub.add_parser("patch", help="append rectangles for uncovered cropland cells to an existing plan")
    pa.add_argument("plan")
    pa.add_argument("--dry-run", action="store_true")
    pa.set_defaults(fn=patch)
    pl = sub.add_parser("plan")
    pl.add_argument("--shard", type=int, default=64)
    pl.add_argument("--min-pct", type=float, default=1)
    pl.add_argument("--max-gap", type=int, default=0, help="fill gaps of up to N empty pieces within a row")
    pl.add_argument("--dry-run", action="store_true", help="print the summary only")
    pl.set_defaults(fn=plan)
    a = p.parse_args()
    a.fn(a)
