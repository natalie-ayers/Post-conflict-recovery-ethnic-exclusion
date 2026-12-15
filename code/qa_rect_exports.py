"""QA for rectangle exports (grid-extract --rect-plan): one report over every downloaded rectangle of a task.

    python code/qa_rect_exports.py grid_modis_terra_2014_comb [--kenya grid_modis_terra_2014_comb_kenya_w_nondvi]

Reads data/derived/satellite_grid/raw/<year>/<task>_rNNN.tif + band_index/<task>_rNNN.json. Checks, per rectangle:
  A structure   CRS, transform = grid origin + export rows/cols, shape, band count, dtype, one file per rectangle
  B coverage    land cells with EVI on some date; ocean cells with data (should be ~0); land never clear all year
  C no-data     exact zeros in evi / evi_cropw (should be ~0); evi missing where good_pct == 0
  D ranges      evi and evi_cropw in [-0.2, 1]; good_pct 0-100; doy inside the composite's 16-day window (after the
                year-wrap fix, early-January days in the last composite are 366-368);
                cropw_sum 0-466; exact zeros are real values if about as common as raw -1 and +1
  E cropland    shift check (weights vs the 5 km cropland map); no cropland weight where crop_max_5km == 0; clearest-date cropw_sum / 466 vs the 5 km cropland share
                of that GLAD epoch; c2011 vs c2015 evi_cropw
  F tiling      EVI jumps across the 64-cell compute-piece boundaries vs elsewhere (ratio ~1 = no seams inside)
  G season      mean EVI by month over clear land cells (should follow the hemisphere's growing season)
And across rectangles:
  H seams       continuity across edges shared by two downloaded rectangles
  I overlap     cells shared with an earlier independent export (the Kenya test) should match exactly
"""
import argparse
import json
import re
from pathlib import Path

import numpy as np
import rasterio

from stage_log import append_log, files_version

ROOT = Path(__file__).resolve().parent.parent
GRID_DIR = ROOT / "data/derived/satellite_grid"
RAW = GRID_DIR / "raw"
QA_DIR = GRID_DIR / "qa"  # full reports <task>_qa_rect.txt and the stage log.md


def raw_dir(task):
    """Rectangle files live in raw/<year>/ (e.g. raw/2014/); older and test files may sit directly in raw/."""
    m = re.search(r"_(\d{4})_", task)
    d = RAW / m.group(1) if m else RAW
    return d if d.is_dir() and any(d.glob(f"{task}*.tif")) else RAW
CROP = ROOT / "data/cropland/GLAD-modis250"
PX = (5000 / 231.656358264) ** 2  # MODIS pixels per 5 km cell (~466)
SHARD = 64


def load(task):
    idx = json.loads((GRID_DIR / "band_index" / f"{task}.json").read_text())
    files = sorted(raw_dir(task).glob(f"{task}*.tif"))
    with rasterio.open(files[0]) as s:
        a = s.read()
        meta = dict(crs=s.crs.to_epsg(), transform=s.transform, shape=s.shape, count=s.count, dtype=s.dtypes[0],
                    nodata=s.nodata)
    return idx, files, a, meta


def window(path, rows, cols):
    with rasterio.open(path) as s:
        w = rasterio.windows.Window(cols[0], rows[0], cols[1] - cols[0] + 1, rows[1] - rows[0] + 1)
        x = s.read(1, window=w).astype("float32")
        if s.nodata is not None:
            x[x == s.nodata] = np.nan
    return x


class Rect:
    def __init__(self, task):
        self.task = task
        self.idx, self.files, raw, self.meta = load(task)
        self.raw = raw
        self.bands = self.idx["bands"]
        self.rows, self.cols = self.idx["export_rows"], self.idx["export_cols"]
        self.dates = sorted({b[:10] for b in self.bands})
        self.vars = list(dict.fromkeys(b[11:] for b in self.bands))
        self.nd = self.idx["nodata"]

    def raw_series(self, var):
        return np.stack([self.raw[self.bands.index(f"{d}_{var}")] for d in self.dates]).astype("float32")

    def series(self, var):
        x = self.raw_series(var)
        x[x == self.nd] = np.nan
        if var.endswith(("evi", "evi_cropw")):
            x *= 1e-4
        elif var.endswith("cropw_sum"):
            x *= 0.1
        return x


def pct(n, d):
    return f"{100 * n / d:.2f}%" if d else "n/a"


def best_shift(a, b, R=6, C=3):
    """Shift (rows, cols) of a against b with the highest correlation. Found the Dec 2026 asset-datum bug (cropland
    weights 2-4 rows north/south of their place away from the equator)."""
    H, W = a.shape
    best = (-2.0, 0, 0)
    for dr in range(-R, R + 1):
        for dc in range(-C, C + 1):
            x = a[max(0, dr):H + min(0, dr), max(0, dc):W + min(0, dc)]
            y = b[max(0, -dr):H + min(0, -dr), max(0, -dc):W + min(0, -dc)]
            m = np.isfinite(x) & np.isfinite(y)
            if m.sum() > 50 and x[m].std() > 0 and y[m].std() > 0:
                c = np.corrcoef(x[m], y[m])[0, 1]
                if c > best[0]:
                    best = (c, dr, dc)
    return best[1], best[2], best[0]


def check(r, land, cmax, shares, out):
    p = lambda *a: out.append(" ".join(str(x) for x in a))
    g = r.idx["grid"]
    flags = []
    # A structure
    t = r.meta["transform"]
    h, w = r.rows[1] - r.rows[0] + 1, r.cols[1] - r.cols[0] + 1
    want_x, want_y = g["x0"] + r.cols[0] * g["cell"], g["y0"] - r.rows[0] * g["cell"]
    ok = dict(
        crs=r.meta["crs"] == 6933, cell=(abs(t.a - g["cell"]) < 1e-6 and abs(t.e + g["cell"]) < 1e-6),
        origin=(abs(t.c - want_x) < 1 and abs(t.f - want_y) < 1), shape=r.meta["shape"] == (h, w),
        bands=r.meta["count"] == len(r.bands), dtype=r.meta["dtype"] == "int16", one_file=len(r.files) == 1)
    bad = [k for k, v in ok.items() if not v]
    p(f"  A structure: {'OK' if not bad else 'FAIL ' + str(bad)}  ({w}x{h} cells, {r.meta['count']} bands, "
      f"{len(r.dates)} dates, {sum(f.stat().st_size for f in r.files) / 1e6:.1f} MB)")
    if bad:
        flags.append(f"structure {bad}")
        if not (ok["shape"] and ok["bands"]):
            return flags
    lnd = land > 0
    evi, gp, doy = r.series("evi"), r.series("good_pct"), r.series("doy")
    # B coverage
    any_evi = np.isfinite(evi).any(0)
    any_data = np.stack([np.isfinite(r.series(v)).any(0) for v in r.vars]).any(0)
    n_land = lnd.sum()
    ocean_data = (any_data & ~lnd).sum()
    never = (lnd & ~any_evi).sum()
    p(f"  B coverage: land cells {n_land:,} ({pct(n_land, lnd.size)} of rect); land with EVI on some date "
      f"{pct((lnd & any_evi).sum(), n_land)}; land never clear {never:,}; ocean cells with any data {ocean_data:,} "
      f"(of {(~lnd).sum():,}); mean clear dates per land cell {np.isfinite(evi)[:, lnd].sum(0).mean():.1f}/{len(r.dates)}")
    if lnd.any():
        gpl = gp[:, lnd]
        p(f"    good_pct missing on land (water/no MODIS data): {pct(np.isnan(gpl).all(0).sum(), n_land)} of land cells")
    # C no-data
    z_evi = (r.raw_series("evi") == 0).sum()
    none_good = gp == 0
    p(f"  C no-data: evi exact zeros {z_evi:,} of {np.isfinite(evi).sum():,} valid; evi missing where good_pct==0: "
      f"{pct(np.isnan(evi[none_good]).sum(), none_good.sum())} of {none_good.sum():,}")
    # D ranges
    def rng(x):
        return f"[{np.nanmin(x):.3g}, {np.nanmax(x):.3g}]" if np.isfinite(x).any() else "[all missing]"
    out_evi = ((evi < -0.2) | (evi > 1)).sum()
    out_gp = ((gp < 0) | (gp > 100)).sum()
    doy_lo = np.array([int(np.datetime64(d.replace("_", "-")).astype("datetime64[D]").item().timetuple().tm_yday)
                       for d in r.dates], "float32")[:, None, None]
    off = doy - doy_lo  # days after the composite start; 0-15 inside the window (Dec composite may wrap to Jan)
    off = np.where(off < -300, off + 365, off)
    out_doy = ((off < -0.5) | (off > 16.5)).sum()
    p(f"  D ranges: evi {rng(evi)} (outside [-0.2,1]: {out_evi}); good_pct {rng(gp)} (bad {out_gp}); "
      f"doy offset from composite start {rng(off)} (outside 0-16: {out_doy})")
    for k, v in dict(evi=out_evi, good_pct=out_gp, doy=out_doy).items():
        if v:
            flags.append(f"{k} out of range in {v} cells")
    if z_evi > 0.001 * max(np.isfinite(evi).sum(), 1):
        flags.append(f"evi exact zeros {z_evi}")
    # E cropland
    epochs = sorted({v.split("_")[0][1:] for v in r.vars if v.endswith("_evi_cropw")})
    ew = {}
    for e in epochs:
        ew[e] = r.series(f"c{e}_evi_cropw")
        cw = r.series(f"c{e}_cropw_sum")
        zc = (r.raw_series(f"c{e}_evi_cropw") == 0).sum()
        no_crop = cmax == 0
        # crop_max is whole percent, so a 0 cell can hold up to ~0.5% cropland (~2.3 px): flag only > 1% of the cell
        leak_w = int(np.nansum(cw[:, no_crop] > 0.01 * PX))
        leak_e = int(np.nansum(cw[:, no_crop] > 0))
        clear = np.nanmax(cw, 0) / PX * 100  # clearest date: effective cropland % of the cell
        sh = shares[e]
        m = np.isfinite(clear) & np.isfinite(sh) & (sh > 0)
        cor = np.corrcoef(clear[m], sh[m])[0, 1] if m.sum() > 2 else np.nan
        diff = clear[m] - sh[m]
        bad_e = ((ew[e] < -0.2) | (ew[e] > 1)).sum()
        p(f"  E c{e}: evi_cropw {rng(ew[e])} (outside: {bad_e}), exact zeros {zc}; cropw_sum {rng(cw)}; "
          f"crop_max=0 cell-dates with weight > 1% of cell: {leak_w} (any weight, expected from rounding: {leak_e})")
        if m.any():
            p(f"    clearest-date cropw_sum/466 vs cropshare_5km_{e}: r={cor:.3f}, median diff {np.median(diff):+.2f} pp, "
              f"cells above share by >2 pp: {pct((diff > 2).sum(), m.sum())} (n={m.sum():,})")
        if m.sum() > 50:  # misplacement check: does a shift of the weights match the cropland map better?
            sh_r, sh_c, sh_best = best_shift(clear, sh)
            p(f"    shift check: best match at rows {sh_r:+d}, cols {sh_c:+d} (r={sh_best:.3f}; no shift r={cor:.3f})")
            if (sh_r, sh_c) != (0, 0) and sh_best - cor > 0.02:
                flags.append(f"c{e} cropland weights shifted {sh_r:+d} rows {sh_c:+d} cols")
        crop_cells = (sh > 1) & lnd
        if crop_cells.any():
            p(f"    cropland cells (>1%) with evi_cropw on some date: {pct(np.isfinite(ew[e][:, crop_cells]).any(0).sum(), crop_cells.sum())}")
        if bad_e or leak_w or zc > 0.001 * max(np.isfinite(ew[e]).sum(), 1):
            flags.append(f"c{e} cropland check (out of range {bad_e}, weight without cropland {leak_w}, zeros {zc})")
        if m.sum() > 50 and cor < 0.8:
            flags.append(f"c{e} cropw_sum vs share r={cor:.2f}")
    if len(epochs) == 2:
        a, b = ew[epochs[0]], ew[epochs[1]]
        m = np.isfinite(a) & np.isfinite(b)
        if m.sum() > 2:
            p(f"    c{epochs[0]} vs c{epochs[1]} evi_cropw: r={np.corrcoef(a[m], b[m])[0, 1]:.3f}, "
              f"median |diff| {np.median(np.abs(a[m] - b[m])):.4f} (n={m.sum():,})")
    # F tiling: annual mean EVI, adjacent-cell jumps on piece boundaries vs elsewhere
    with np.errstate(all="ignore"):
        mean = np.nanmean(evi, 0)
    dx = np.abs(np.diff(mean, axis=1))  # jump between col j and j+1
    dy = np.abs(np.diff(mean, axis=0))
    bcol = np.zeros(dx.shape[1], bool); bcol[SHARD - 1::SHARD] = True
    brow = np.zeros(dy.shape[0], bool); brow[SHARD - 1::SHARD] = True
    parts = []
    for name, d, b, ax in (("cols", dx, bcol, 1), ("rows", dy, brow, 0)):
        on = d[:, b] if ax == 1 else d[b, :]
        offb = d[:, ~b] if ax == 1 else d[~b, :]
        if np.isfinite(on).sum() > 20:
            ratio = np.nanmedian(on) / np.nanmedian(offb)
            parts.append(f"{name} {ratio:.2f} (n={np.isfinite(on).sum():,})")
            if ratio > 1.5:
                flags.append(f"tile seam in {name}: jump ratio {ratio:.2f}")
        else:
            parts.append(f"{name} n/a")
    p(f"  F tiling: median EVI jump on 64-cell piece boundaries / elsewhere: {'; '.join(parts)}")
    # G season
    months = np.array([int(d[5:7]) for d in r.dates])
    with np.errstate(all="ignore"):
        lm = np.array([np.nanmean(evi[months == m][:, lnd]) if lnd.any() else np.nan for m in range(1, 13)])
    p("  G season (mean land EVI by month): " + " ".join(f"{x:.2f}" if np.isfinite(x) else " -- " for x in lm))
    return flags


def seams(rects, out):
    """Edges shared by two downloaded rectangles: jump across the shared edge vs the jump one cell inside."""
    p = lambda *a: out.append(" ".join(str(x) for x in a))
    found = 0
    for a in rects:
        for b in rects:
            if a is b:
                continue
            # b directly right of a, or directly below a
            for kind in ("right", "below"):
                if kind == "right" and b.cols[0] == a.cols[1] + 1:
                    r0, r1 = max(a.rows[0], b.rows[0]), min(a.rows[1], b.rows[1])
                    if r0 > r1:
                        continue
                    ea = np.nanmean(a.series("evi")[:, r0 - a.rows[0]:r1 - a.rows[0] + 1], 0)
                    eb = np.nanmean(b.series("evi")[:, r0 - b.rows[0]:r1 - b.rows[0] + 1], 0)
                    if ea.shape[1] < 2:  # one-cell-wide rectangle: no jump inside to compare with
                        continue
                    edge, inner = np.abs(eb[:, 0] - ea[:, -1]), np.abs(ea[:, -1] - ea[:, -2])
                elif kind == "below" and b.rows[0] == a.rows[1] + 1:
                    c0, c1 = max(a.cols[0], b.cols[0]), min(a.cols[1], b.cols[1])
                    if c0 > c1:
                        continue
                    ea = np.nanmean(a.series("evi")[:, :, c0 - a.cols[0]:c1 - a.cols[0] + 1], 0)
                    eb = np.nanmean(b.series("evi")[:, :, c0 - b.cols[0]:c1 - b.cols[0] + 1], 0)
                    if ea.shape[0] < 2:
                        continue
                    edge, inner = np.abs(eb[0] - ea[-1]), np.abs(ea[-1] - ea[-2])
                else:
                    continue
                found += 1
                p(f"  {a.task[-4:]} | {b.task[-4:]} ({kind}): median jump across edge {np.nanmedian(edge):.4f} vs "
                  f"inside {np.nanmedian(inner):.4f} (n={np.isfinite(edge).sum():,})")
    if not found:
        p("  no two downloaded rectangles share an edge (run again after the full year is downloaded)")


def overlap(rects, other_task, out):
    """Cells shared with an independent export must have identical values (same code, same inputs)."""
    p = lambda *a: out.append(" ".join(str(x) for x in a))
    try:
        o = Rect(other_task)
    except (FileNotFoundError, IndexError):
        p(f"  {other_task}: not downloaded, skipped")
        return []
    flags = []
    for r in rects:
        r0, r1 = max(r.rows[0], o.rows[0]), min(r.rows[1], o.rows[1])
        c0, c1 = max(r.cols[0], o.cols[0]), min(r.cols[1], o.cols[1])
        if r0 > r1 or c0 > c1:
            continue
        sr = (slice(None), slice(r0 - r.rows[0], r1 - r.rows[0] + 1), slice(c0 - r.cols[0], c1 - r.cols[0] + 1))
        so = (slice(None), slice(r0 - o.rows[0], r1 - o.rows[0] + 1), slice(c0 - o.cols[0], c1 - o.cols[0] + 1))
        p(f"  {r.task[-4:]} vs {other_task}: {r1 - r0 + 1}x{c1 - c0 + 1} shared cells")
        for v in [v for v in r.vars if v in o.vars]:
            x, y = r.raw_series(v)[sr], o.raw_series(v)[so]
            # the Kenya test predates the no-data fix: its blank cells are 0, so compare where it is non-zero
            both = (x != r.nd) & (y != o.nd) & (y != 0)
            same = (x[both] == y[both]).mean() if both.any() else np.nan
            md = np.abs(x[both].astype(int) - y[both]).max() if both.any() else 0
            blank_new = ((y == 0) & (x != r.nd) & (x != 0)).sum()
            p(f"    {v:16s} identical {same:.4%} of {both.sum():,}; max raw diff {md}; "
              f"cells 0 in the old file but valid here: {blank_new:,}")
            if both.any() and same < 0.999:
                flags.append(f"{r.task[-4:]} vs Kenya {v}: identical only {same:.2%}")
    return flags


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("task")
    ap.add_argument("--kenya", default="grid_modis_terra_2014_comb_kenya_w_nondvi")
    ap.add_argument("--rects", help="comma list, default every downloaded rectangle")
    a = ap.parse_args()
    ids = sorted({re.search(r"_(r\d{3})", f.name).group(1) for f in raw_dir(f"{a.task}_r").glob(f"{a.task}_r[0-9][0-9][0-9]*.tif")})
    if a.rects:
        ids = [i for i in ids if i in a.rects.split(",")]
    out, flags, rects = [], {}, []
    for i in ids:
        r = Rect(f"{a.task}_{i}")
        rects.append(r)
        rows, cols = r.rows, r.cols
        land = window(GRID_DIR / "land_5km.tif", rows, cols)
        cmax = window(CROP / "crop_max_5km.tif", rows, cols)
        epochs = sorted({v.split("_")[0][1:] for v in r.vars if v.endswith("_evi_cropw")})
        shares = {e: window(CROP / f"grid5km/cropshare_5km_{e}.tif", rows, cols) for e in epochs}
        out.append(f"\n{i}  rows {rows} cols {cols}")
        flags[i] = check(r, np.nan_to_num(land), np.nan_to_num(cmax), shares, out)
    out.append("\nH seams between downloaded rectangles")
    seams(rects, out)
    out.append(f"\nI overlap with an independent export ({a.kenya})")
    ov = overlap(rects, a.kenya, out)
    summary = ["SUMMARY"] + [f"  {i}: {'OK' if not f else '; '.join(f)}" for i, f in flags.items()]
    summary += [f"  overlap: {f}" for f in ov]
    print("\n".join(out))
    print("\n" + "\n".join(summary))
    # full report + stage log (CLAUDE.md rule 5); a --rects run is a partial check and is named as such
    subject = a.task + (f" (rects {a.rects})" if a.rects else "")
    QA_DIR.mkdir(parents=True, exist_ok=True)
    report = QA_DIR / (f"{a.task}_qa_rect.txt" if not a.rects else f"{a.task}_qa_rect_subset.txt")
    report.write_text("\n".join(out) + "\n\n" + "\n".join(summary) + "\n", encoding="utf-8")
    warn = [f"{i}: {'; '.join(f)}" for i, f in flags.items() if f] + [f"overlap: {f}" for f in ov]
    files = sorted(raw_dir(f"{a.task}_r").glob(f"{a.task}_r[0-9][0-9][0-9]*.tif"))
    files = [f for f in files if re.search(r"_(r\d{3})", f.name).group(1) in ids]
    idx = [GRID_DIR / "band_index" / f"{a.task}_{i}.json" for i in ids]
    append_log(QA_DIR, "QA per rectangle (A-I)", subject,
               counts=[f"rectangles checked: {len(ids)}; pass: {sum(not f for f in flags.values())}; "
                       f"flagged: {sum(bool(f) for f in flags.values())}",
                       f"overlap check (I) flags: {len(ov)}",
                       f"full report: {report.relative_to(ROOT).as_posix()}"],
               warnings=warn,
               inputs=[files_version("rectangle exports", files), files_version("band index", idx),
                       files_version("land mask", [GRID_DIR / "land_5km.tif"]),
                       files_version("crop_max", [CROP / "crop_max_5km.tif"]),
                       files_version("cropland shares", sorted((CROP / "grid5km").glob("cropshare_5km_*.tif")))],
               status="FLAGS" if warn else "OK")


if __name__ == "__main__":
    main()
