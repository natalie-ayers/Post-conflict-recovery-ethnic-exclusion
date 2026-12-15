"""Cross-band and large-area QA for rectangle exports, on top of qa_rect_exports.py (same inputs).

    python code/qa_grid_extra.py grid_modis_terra_2014_comb_fix

  J consistency   evi present exactly when good_pct > 0; evi_cropw present exactly when cropw_sum > 0;
                  cropw_sum <= good pixels (good_pct x 466) and <= the cell's cropland (cropshare x 466)
  K pure cropland cells >= 95% cropland on dates >= 95% clear: evi_cropw should be ~ evi
  L stuck dates   no two dates of a rectangle with identical evi (a repeated composite)
  M seams         every edge shared by two downloaded rectangles: jump across / jump one cell inside, pooled
  N clear sky     clear dates per land cell by latitude band (tropics lowest, dry subtropics highest)
"""
import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import pyproj

sys.path.insert(0, str(Path(__file__).parent))
import qa_rect_exports as q  # noqa: E402
from stage_log import Tee, append_log, files_version  # noqa: E402

TO_LL = pyproj.Transformer.from_crs(6933, 4326, always_xy=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("task")
    a = ap.parse_args()
    with Tee() as t:
        ids = run(a)
    # full report + stage log (CLAUDE.md rule 5)
    q.QA_DIR.mkdir(parents=True, exist_ok=True)
    report = q.QA_DIR / f"{a.task}_qa_extra.txt"
    report.write_text(t.text, encoding="utf-8")
    lines = t.text.splitlines()
    head = [ln.strip() for ln in lines if ln[:2] in ("J ", "K ", "L ", "M ")]
    j = [ln.strip() for ln in lines if ln.startswith("  ") and ("present" in ln or "cropw_sum >" in ln)]
    warn = [ln.strip() for ln in lines if "edge > 1.5" in ln]
    if any(ln.startswith("L stuck dates:") and not ln.startswith("L stuck dates: 0 ") for ln in lines):
        warn.append("L: stuck dates found (see report)")
    files = sorted(q.raw_dir(f"{a.task}_r").glob(f"{a.task}_r[0-9][0-9][0-9]*.tif"))
    append_log(q.QA_DIR, "QA cross-band and large-area (J-N)", a.task,
               counts=[f"rectangles: {len(ids)}"] + head + j +
                      [f"N clear sky by latitude band and full output: {report.relative_to(q.ROOT).as_posix()}"],
               warnings=warn,
               inputs=[files_version("rectangle exports", files),
                       files_version("cropland shares", sorted((q.CROP / "grid5km").glob("cropshare_5km_*.tif")))],
               status="FLAGS" if warn else "OK")


def run(a):
    ids = sorted({re.search(r"_(r\d{3})", f.name).group(1) for f in q.raw_dir(f"{a.task}_r").glob(f"{a.task}_r[0-9][0-9][0-9]*.tif")})
    tot = defaultdict(float)
    flags = []
    seam_ratio, seam_n, seam_high = [], 0, []
    lat_clear = defaultdict(list)
    rects = {}
    for i in ids:
        r = q.Rect(f"{a.task}_{i}")
        evi, gp = r.series("evi"), r.series("good_pct")
        # J consistency
        has_e, good = np.isfinite(evi), np.nan_to_num(gp) > 0
        tot["evi_without_good"] += (has_e & ~good).sum()
        tot["good_without_evi"] += (good & ~has_e).sum()
        tot["evi_values"] += has_e.sum()
        epochs = sorted({v.split("_")[0][1:] for v in r.vars if v.endswith("_evi_cropw")})
        for e in epochs:
            ew, cw = r.series(f"c{e}_evi_cropw"), r.series(f"c{e}_cropw_sum")
            sh = q.window(q.CROP / f"grid5km/cropshare_5km_{e}.tif", r.rows, r.cols)
            pos = np.nan_to_num(cw) > 0
            tot["cropw_without_weight"] += (np.isfinite(ew) & ~pos).sum()
            tot["weight_without_cropw"] += (pos & ~np.isfinite(ew)).sum()
            tot["cropw_values"] += np.isfinite(ew).sum()
            # weights only on good pixels; 1 px + rounding tolerance
            over_good = np.nan_to_num(cw) > np.nan_to_num(gp) / 100 * q.PX + 1.5
            over_crop = np.nan_to_num(cw) > np.nan_to_num(sh)[None] / 100 * q.PX * 1.02 + 2
            tot["cropw_over_good"] += over_good.sum()
            tot["cropw_over_cropland"] += over_crop.sum()
            tot["cropw_pos"] += pos.sum()
            # K pure cropland
            pure = (sh[None] >= 95) & (np.nan_to_num(gp) >= 95) & np.isfinite(ew) & np.isfinite(evi)
            if pure.any():
                d = (ew - evi)[pure]
                tot["pure_n"] += d.size
                tot["pure_absdiff_sum"] += np.abs(d).sum()
                tot["pure_over_005"] += (np.abs(d) > 0.05).sum()
        # L stuck dates
        raw = r.raw_series("evi")
        for k in range(1, raw.shape[0]):
            for j in range(k):
                if (raw[k] != r.nd).sum() > 100 and np.array_equal(raw[k], raw[j]):
                    flags.append(f"{i}: dates {r.dates[j]} and {r.dates[k]} identical")
        # N clear sky by latitude (rectangle centre rows, per row)
        land = np.nan_to_num(q.window(q.GRID_DIR / "land_5km.tif", r.rows, r.cols)) > 0
        nclear = np.isfinite(evi).sum(0)
        g = r.idx["grid"]
        for rr in range(evi.shape[1]):
            if land[rr].any():
                lat = TO_LL.transform(0, g["y0"] - (r.rows[0] + rr + 0.5) * g["cell"])[1]
                lat_clear[int(np.floor(lat / 10) * 10)].append(nclear[rr][land[rr]])
        rects[i] = (r.rows, r.cols, np.nanmean(evi, 0) if has_e.any() else None)
        del r, evi, gp, raw
    # M seams (pooled)
    for i, (ra, ca, ma) in rects.items():
        for j, (rb, cb, mb) in rects.items():
            if ma is None or mb is None or i == j:
                continue
            if cb[0] == ca[1] + 1:
                r0, r1 = max(ra[0], rb[0]), min(ra[1], rb[1])
                if r0 > r1:
                    continue
                ea, eb = ma[r0 - ra[0]:r1 - ra[0] + 1], mb[r0 - rb[0]:r1 - rb[0] + 1]
                if ea.shape[1] < 2:  # one-cell-wide rectangle: no jump inside to compare with
                    continue
                edge, inner = np.abs(eb[:, 0] - ea[:, -1]), np.abs(ea[:, -1] - ea[:, -2])
            elif rb[0] == ra[1] + 1:
                c0, c1 = max(ca[0], cb[0]), min(ca[1], cb[1])
                if c0 > c1:
                    continue
                ea, eb = ma[:, c0 - ca[0]:c1 - ca[0] + 1], mb[:, c0 - cb[0]:c1 - cb[0] + 1]
                if ea.shape[0] < 2:
                    continue
                edge, inner = np.abs(eb[0] - ea[-1]), np.abs(ea[-1] - ea[-2])
            else:
                continue
            m = np.isfinite(edge) & np.isfinite(inner)
            if m.sum() >= 50:
                seam_ratio.append(np.median(edge[m]) / np.median(inner[m]))
                seam_n += 1
                if seam_ratio[-1] > 1.5:
                    side = "right" if cb[0] == ca[1] + 1 else "below"
                    seam_high.append(f"{i} | {j} ({side}): {seam_ratio[-1]:.3f}, n={int(m.sum())}")
    print(f"J consistency over {len(ids)} rectangles:")
    print(f"  evi present but good_pct 0/missing: {int(tot['evi_without_good']):,}; good_pct > 0 but evi missing: "
          f"{int(tot['good_without_evi']):,} (of {int(tot['evi_values']):,} evi values)")
    print(f"  evi_cropw present but cropw_sum 0: {int(tot['cropw_without_weight']):,}; cropw_sum > 0 but evi_cropw missing: "
          f"{int(tot['weight_without_cropw']):,} (of {int(tot['cropw_values']):,})")
    print(f"  cropw_sum > good pixels: {int(tot['cropw_over_good']):,}; cropw_sum > cell cropland (+2%+2px): "
          f"{int(tot['cropw_over_cropland']):,} (of {int(tot['cropw_pos']):,} cell-dates with weight)")
    if tot["pure_n"]:
        print(f"K pure cropland cell-dates (>=95% cropland, >=95% clear): n={int(tot['pure_n']):,}, mean |evi_cropw - evi| "
              f"{tot['pure_absdiff_sum'] / tot['pure_n']:.4f}, share > 0.05: {tot['pure_over_005'] / tot['pure_n']:.3%}")
    print(f"L stuck dates: {len(flags)} " + ("; ".join(flags[:5]) if flags else "(none)"))
    if seam_ratio:
        s = np.array(seam_ratio)
        print(f"M seams: {seam_n} shared edges with >= 50 cells; edge/inside jump ratio median {np.median(s):.2f}, "
              f"p10 {np.percentile(s, 10):.2f}, p90 {np.percentile(s, 90):.2f}, max {s.max():.2f}, >1.5: {(s > 1.5).sum()}")
        for h in seam_high:  # follow up with qa_flag_followup.py seam --pair <upper>,<lower>
            print(f"  edge > 1.5: {h}")
    print("N clear dates per land cell (of 23) by latitude band:")
    for lat in sorted(lat_clear, reverse=True):
        v = np.concatenate(lat_clear[lat])
        print(f"  {lat:+3d} to {lat + 10:+3d}: mean {v.mean():5.1f}, cells with 0 clear dates {np.mean(v == 0):.2%}, "
              f"< 6 clear dates {np.mean(v < 6):.2%} (n={v.size:,})")
    return ids


if __name__ == "__main__":
    main()
