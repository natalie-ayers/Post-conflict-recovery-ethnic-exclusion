"""Follow-up tests for false-positive candidates flagged by qa_rect_exports.py / qa_grid_extra.py.

  tiling  (check F): for each rectangle, rank the 64-cell piece-boundary column pairs among all column pairs (median jump
          of annual mean EVI), and the per-date ratio of the boundary jump to the jump one column inside.
          A real seam ranks near the 100th percentile with a per-date ratio well above 1.
  seam    (check M/H): for a vertically adjacent pair (upper, lower), rank the shared edge row pair among all row pairs of
          the shared column strip, and the per-date ratio of the edge jump to the neighbouring row pairs.
  goodzero (check J, first count): cell-dates with EVI present but good_pct stored as 0. good_pct is rounded, so 0 means
          fewer than 0.5% of the cell's land pixels were good (at most ~2 of ~466). Five tests, every rectangle, all
          years given; the last year is compared with the others:
          (1) good_pct stored as 0 vs missing (no data) where EVI is present; missing would be a bug, not rounding
          (2) the low tail of good_pct (0-5) among EVI-present cell-dates: more cloud raises 1-5 as well as 0
          (3) zeros (and all EVI-present cell-dates) by composite date, by 10-degree latitude band and by rectangle:
              weather spreads over seasons and regions; a bad composite or tile sits in one date or rectangle.
              Dates of the last year with zeros > 1.3x or EVI-present < 0.97x the median of the other years are
              broken down by latitude band, rectangle and observation day (3a+)
          (4) zeros by the cell's clear dates in the year (link to check N)
          (5) EVI and observation day (doy - composite start, expected 0-15) of the zero cell-dates vs all cell-dates
          Writes qa/goodzero_<years>.txt and a log.md entry.

Usage:
  python code/qa_flag_followup.py tiling --years 2014,2015 --rects r041,r052
  python code/qa_flag_followup.py seam --years 2014,2015 --pair r091,r096
  python code/qa_flag_followup.py goodzero --years 2014,2015,2016,2017,2018,2019,2020,2021,2022
"""
import argparse, datetime as dt, re, sys, warnings
from collections import defaultdict
from pathlib import Path
import numpy as np
import pyproj
sys.path.insert(0, str(Path(__file__).parent))
import qa_rect_exports as q
from qa_rect_exports import Rect, SHARD
from stage_log import Tee, append_log, files_version
warnings.filterwarnings("ignore", category=RuntimeWarning)
TASK = "grid_modis_terra_{y}_comb_fix_{r}"
TO_LL = pyproj.Transformer.from_crs(6933, 4326, always_xy=True)


def tiling(y, rid):
    r = Rect(TASK.format(y=y, r=rid))
    evi = r.series("evi")
    mean = np.nanmean(evi, 0)
    dx = np.abs(np.diff(mean, axis=1))
    colmed = np.nanmedian(dx, 0)
    b = np.arange(SHARD - 1, dx.shape[1], SHARD)
    ok = np.isfinite(colmed)
    pct = {int(j): round(100 * (colmed[ok] < colmed[j]).mean()) for j in b if np.isfinite(colmed[j])}
    d = np.abs(np.diff(evi, axis=2))
    ratios = [np.nanmedian(d[t][:, b]) / np.nanmedian(d[t][:, b - 1]) for t in range(d.shape[0])]
    nb = {int(j): int(np.isfinite(dx[:, j]).sum()) for j in b}
    print(f"{y} {rid}: boundary col pair -> percentile {pct}; cells per boundary {nb}; "
          f"per-date boundary/one-inside median {np.nanmedian(ratios):.2f}")


def seam(y, up, lo):
    a, b = Rect(TASK.format(y=y, r=up)), Rect(TASK.format(y=y, r=lo))
    assert a.rows[1] + 1 == b.rows[0], "pair must be vertically adjacent (upper, lower)"
    c0, c1 = max(a.cols[0], b.cols[0]), min(a.cols[1], b.cols[1])
    ea = a.series("evi")[:, :, c0 - a.cols[0]:c1 - a.cols[0] + 1]
    eb = b.series("evi")[:, :, c0 - b.cols[0]:c1 - b.cols[0] + 1]
    st = np.concatenate([ea, eb], axis=1)
    k = ea.shape[1]
    rowmed = np.nanmedian(np.abs(np.diff(np.nanmean(st, 0), axis=0)), 1)
    ok = np.isfinite(rowmed)
    print(f"{y} {up}|{lo}: edge row-pair median {rowmed[k-1]:.4f}; percentile among {ok.sum()} row pairs "
          f"{100 * (rowmed[ok] < rowmed[k-1]).mean():.0f}")
    print("   row pairs k-6..k+4 (edge = 6th):", " ".join(f"{v:.4f}" for v in rowmed[max(k - 6, 0):k + 5]))
    d = np.abs(np.diff(st, axis=1))
    r = [np.nanmedian(d[t, k - 1]) / np.nanmedian(np.r_[d[t, k - 2], d[t, k]]) for t in range(d.shape[0])]
    print(f"   per-date edge / neighbouring row pairs: median {np.nanmedian(r):.2f}, range {np.nanmin(r):.2f}-{np.nanmax(r):.2f}")


PCT = (1, 5, 25, 50, 75, 95, 99)


def goodzero_year(y):
    """Counts for one year over all rectangles (see the module docstring, tests 1-5)."""
    s = {"n_evi": 0, "zero": 0, "gp_missing": 0, "gp_out": 0, "good_no_evi": 0, "low": np.zeros(6, int),
         "zero_t": None, "evi_t": None, "lat": defaultdict(int), "rect": {}, "clear": defaultdict(int),
         "zv": [], "zoff": [], "off_all": np.zeros(40, int), "all_evi_pct": None,
         "rect_t": {}, "lat_t": defaultdict(lambda: np.zeros((2, 23), int)), "rect_ll": {}, "off_t": np.zeros((23, 40), int)}
    pre = TASK.format(y=y, r="r")
    files = sorted(q.raw_dir(pre).glob(f"{pre}[0-9][0-9][0-9].tif"))
    sample = []  # 1 in 50 of all EVI values, for reference percentiles
    for f in files:
        rid = re.search(r"_(r\d{3})\.tif$", f.name).group(1)
        r = Rect(TASK.format(y=y, r=rid))
        evi, gp = r.series("evi"), r.raw_series("good_pct")
        doy = r.raw_series("doy")
        has_e = np.isfinite(evi)
        gp_nd = gp == r.nd
        zero = has_e & (gp == 0)
        s["n_evi"] += has_e.sum()
        s["zero"] += zero.sum()
        s["gp_missing"] += (has_e & gp_nd).sum()
        s["gp_out"] += ((~gp_nd) & ((gp < 0) | (gp > 100))).sum()
        s["good_no_evi"] += (~has_e & ~gp_nd & (gp > 0)).sum()
        for v in range(6):
            s["low"][v] += (has_e & (gp == v)).sum()
        zt, et = zero.sum((1, 2)), has_e.sum((1, 2))
        s["zero_t"] = zt if s["zero_t"] is None else s["zero_t"] + zt
        s["evi_t"] = et if s["evi_t"] is None else s["evi_t"] + et
        s["rect"][rid] = int(zero.sum())
        s["rect_t"][rid] = np.stack([zt, et])
        g = r.idx["grid"]
        cy, cx = (r.rows[0] + r.rows[1] + 1) / 2, (r.cols[0] + r.cols[1] + 1) / 2
        s["rect_ll"][rid] = TO_LL.transform(g["x0"] + cx * g["cell"], g["y0"] - cy * g["cell"])
        for rr in range(zero.shape[1]):
            lat = TO_LL.transform(0, g["y0"] - (r.rows[0] + rr + 0.5) * g["cell"])[1]
            s["lat_t"][int(np.floor(lat / 10) * 10)] += np.stack([zero[:, rr].sum(1), has_e[:, rr].sum(1)])
        zr = zero.sum((0, 2))
        for rr in np.nonzero(zr)[0]:
            lat = TO_LL.transform(0, g["y0"] - (r.rows[0] + rr + 0.5) * g["cell"])[1]
            s["lat"][int(np.floor(lat / 10) * 10)] += int(zr[rr])
        nclear = has_e.sum(0)  # clear dates of each cell in the year
        cz = np.broadcast_to(nclear, zero.shape)[zero]
        s["clear"]["0-5"] += int((cz <= 5).sum())
        s["clear"]["6-11"] += int(((cz > 5) & (cz <= 11)).sum())
        s["clear"]["12-23"] += int((cz > 11).sum())
        start = np.array([dt.date(*map(int, d.split("_"))).timetuple().tm_yday for d in r.dates], float)
        off = doy - start[:, None, None]
        s["zv"].append(evi[zero])
        s["zoff"].append(off[zero])
        for t in range(off.shape[0]):
            ot = off[t][has_e[t] & (doy[t] != r.nd)]
            s["off_t"][t] += np.bincount(np.clip(ot.astype(int) + 5, 0, 39), minlength=40)
        oa = off[has_e & (doy != r.nd)]
        s["off_all"] += np.bincount(np.clip(oa.astype(int) + 5, 0, 39), minlength=40)
        sample.append(evi[has_e][::50])
        s["dates"] = [d[5:] for d in r.dates]
        del r, evi, gp, doy
    s["zv"], s["zoff"] = np.concatenate(s["zv"]), np.concatenate(s["zoff"])
    s["all_evi_pct"] = np.percentile(np.concatenate(sample), PCT)
    s["files"] = files
    return s


def goodzero(years):
    S = {y: goodzero_year(y) for y in years}
    tgt, oth = years[-1], years[:-1]
    print(f"goodzero: EVI present but good_pct stored as 0; years {years[0]}-{tgt}, target {tgt}, "
          f"{len(S[tgt]['files'])} rectangles each")
    print("\n(1) stored 0 vs missing, where EVI is present (missing would be a bug)")
    print(" year  EVI values    good_pct=0  good_pct missing  good_pct outside 0-100  good_pct>0 & EVI missing")
    for y in years:
        s = S[y]
        print(f" {y} {s['n_evi']:>12,} {s['zero']:>12,} {s['gp_missing']:>16,} {s['gp_out']:>22,} {s['good_no_evi']:>24,}")
    print("\n(2) low tail of good_pct among EVI-present cell-dates (count; per 1,000 EVI values)")
    print(" year " + "".join(f"{'gp=' + str(v):>20}" for v in range(6)))
    for y in years:
        s = S[y]
        print(f" {y} " + "".join(f"{c:>11,} ({1000 * c / s['n_evi']:5.2f})" for c in s["low"]))
    rel = lambda c, y: c / S[y]["n_evi"]
    for v in range(6):
        o = [rel(S[y]["low"][v], y) for y in oth]
        print(f"  gp={v}: {tgt} rate / {oth[0]}-{oth[-1]} mean {rel(S[tgt]['low'][v], tgt) / np.mean(o):.2f} "
              f"(others range {min(o) / np.mean(o):.2f}-{max(o) / np.mean(o):.2f})")
    print("\n(3a) by composite date: zeros (EVI-present cell-dates, thousands)")
    print(" date  " + "".join(f"{y:>16}" for y in years) + f"   {tgt}/median others, zeros  EVI")
    for t, d in enumerate(S[tgt]["dates"]):
        zs = [S[y]["zero_t"][t] for y in years]
        es = [S[y]["evi_t"][t] for y in years]
        mz, me = np.median(zs[:-1]), np.median(es[:-1])
        print(f" {d} " + "".join(f"{z:>8,} ({e / 1e3:5.0f})" for z, e in zip(zs, es))
              + f"   {zs[-1] / mz if mz else np.nan:10.2f} {es[-1] / me:5.2f}")
    flag = [t for t, d in enumerate(S[tgt]["dates"])
            if S[tgt]["zero_t"][t] > 1.3 * np.median([S[y]["zero_t"][t] for y in oth])
            or S[tgt]["evi_t"][t] < 0.97 * np.median([S[y]["evi_t"][t] for y in oth])]
    for t in flag:
        d = S[tgt]["dates"][t]
        print(f"\n(3a+) date {d} (zeros > 1.3x or EVI-present < 0.97x the median of other years)")
        print("  by latitude band: zeros {tgt} vs median others; EVI-present {tgt} vs median others (thousands)".format(tgt=tgt))
        for b in sorted(S[tgt]["lat_t"], reverse=True):
            z = [S[y]["lat_t"][b][0, t] for y in oth if b in S[y]["lat_t"]]
            e = [S[y]["lat_t"][b][1, t] for y in oth if b in S[y]["lat_t"]]
            zt_, et_ = S[tgt]["lat_t"][b][:, t]
            print(f"   {b:+4d}: zeros {zt_:>7,} vs {np.median(z):>9,.0f} ({zt_ - np.median(z):+8,.0f}); EVI {et_ / 1e3:7.1f} vs "
                  f"{np.median(e) / 1e3:7.1f} ({(et_ - np.median(e)) / 1e3:+7.1f}, min-max others {min(e) / 1e3:.1f}-{max(e) / 1e3:.1f})")
        print("  observation day of cells (doy - composite start; bins of the cell mean, -5..34): share in 0-6 / 7-9 / 10-15, "
              "min and max offset")
        for y in years:
            h = S[y]["off_t"][t]
            sh = lambda a, b: 100 * h[a + 5:b + 6].sum() / h.sum()
            nz = np.nonzero(h)[0] - 5
            print(f"   {y}: {sh(0, 6):5.1f}% / {sh(7, 9):5.1f}% / {sh(10, 15):5.1f}%; min {nz.min()}, max {nz.max()} "
                  f"(n={h.sum():,})")
        de = {rid: S[tgt]["rect_t"][rid][1, t] - np.median([S[y]["rect_t"][rid][1, t] for y in oth]) for rid in S[tgt]["rect_t"]}
        dz = {rid: S[tgt]["rect_t"][rid][0, t] - np.median([S[y]["rect_t"][rid][0, t] for y in oth]) for rid in S[tgt]["rect_t"]}
        neg = sum(v for v in de.values() if v < 0)
        print(f"  by rectangle: {sum(v < 0 for v in de.values())} of {len(de)} have fewer EVI-present cells than the median of "
              f"other years (sum {neg:,.0f}); net {sum(de.values()):+,.0f}")
        print("  10 largest EVI-present deficits: rect (centre lon, lat): EVI deficit; zeros excess; "
              "EVI-present {} / min-max others".format(tgt))
        for rid in sorted(de, key=de.get)[:10]:
            lo, la = S[tgt]["rect_ll"][rid]
            e = [S[y]["rect_t"][rid][1, t] for y in oth]
            print(f"   {rid} ({lo:7.1f}, {la:5.1f}): {de[rid]:+9,.0f}; {dz[rid]:+7,.0f}; "
                  f"{S[tgt]['rect_t'][rid][1, t]:,} / {min(e):,}-{max(e):,}")
    print("\n(3b) by 10-degree latitude band (zeros)")
    print(" band   " + "".join(f"{y:>9}" for y in years) + f"   {tgt} - max others")
    for b in sorted({k for y in years for k in S[y]["lat"]}, reverse=True):
        zs = [S[y]["lat"].get(b, 0) for y in years]
        print(f" {b:+4d}  " + "".join(f"{z:>9,}" for z in zs) + f"   {zs[-1] - max(zs[:-1]):+,}")
    print("\n(3c) by rectangle")
    ex = {rid: S[tgt]["rect"][rid] - max(S[y]["rect"].get(rid, 0) for y in oth) for rid in S[tgt]["rect"]}
    tot_ex = S[tgt]["zero"] - max(S[y]["zero"] for y in oth)
    above = [rid for rid in ex if ex[rid] > 0]
    print(f"  {len(above)} of {len(ex)} rectangles have more zeros in {tgt} than in any other year; "
          f"sum of those excesses {sum(ex[r_] for r_ in above):,} (total {tgt} minus highest other year: {tot_ex:+,})")
    print("  top 15 by excess over the highest other year: rect, " + " ".join(str(y) for y in years))
    for rid in sorted(ex, key=ex.get, reverse=True)[:15]:
        print(f"   {rid} {ex[rid]:+7,}: " + " ".join(f"{S[y]['rect'].get(rid, 0):,}" for y in years))
    print("\n(4) zeros by the cell's clear dates in the year (share of the year's zeros)")
    print(" year " + "".join(f"{k:>16}" for k in ("0-5", "6-11", "12-23")))
    for y in years:
        c = S[y]["clear"]
        n = sum(c.values())
        print(f" {y} " + "".join(f"{c[k]:>8,} ({100 * c[k] / n:4.1f}%)" for k in ("0-5", "6-11", "12-23")))
    print("\n(5) EVI and observation day in zero cell-dates (all EVI-present cell-dates for reference)")
    print(" year  EVI percentiles " + "/".join(str(p) for p in PCT) + "  share<0  share>0.8  top value share"
          "   offset 0-15  offset median")
    for y in years:
        s = S[y]
        zv = s["zv"]
        vals, cnt = np.unique(np.round(zv, 4), return_counts=True)
        off = s["zoff"][np.isfinite(s["zoff"]) & (s["zoff"] > -1000)]
        print(f" {y} " + " ".join(f"{v:.3f}" for v in np.percentile(zv, PCT))
              + f"  {100 * (zv < 0).mean():5.2f}%  {100 * (zv > 0.8).mean():5.2f}%"
              + f"  {100 * cnt.max() / zv.size:5.2f}% ({vals[cnt.argmax()]:.4f})"
              + f"  {100 * ((off >= 0) & (off <= 15)).mean():6.2f}%  {np.median(off):5.1f}")
        oa = s["off_all"]
        print(f"   all: " + " ".join(f"{v:.3f}" for v in s["all_evi_pct"])
              + f"  offset 0-15 in all EVI cell-dates: {100 * oa[5:21].sum() / oa.sum():6.2f}%")
    return S


def run_goodzero(years):
    with Tee() as t:
        S = goodzero(years)
    q.QA_DIR.mkdir(parents=True, exist_ok=True)
    report = q.QA_DIR / f"goodzero_{years[0]}-{years[-1]}.txt"
    report.write_text(t.text, encoding="utf-8")
    tgt = S[years[-1]]
    counts = [f"years {years[0]}-{years[-1]}, {len(tgt['files'])} rectangles in {years[-1]}"]
    counts += [f"{y}: EVI {S[y]['n_evi']:,}; good_pct 0 {S[y]['zero']:,}; missing {S[y]['gp_missing']:,}"
               for y in years]
    counts += [f"full output: {report.relative_to(q.ROOT).as_posix()}"]
    warn = [f"{y}: {S[y]['gp_missing']:,} EVI values with good_pct missing" for y in years if S[y]["gp_missing"]]
    append_log(q.QA_DIR, "QA follow-up goodzero (J)", f"grid_modis_terra {years[0]}-{years[-1]}", counts=counts,
               warnings=warn, inputs=[files_version(f"rectangle exports {y}", S[y]["files"]) for y in years],
               status="FLAGS" if warn else "OK")


ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("test", choices=["tiling", "seam", "goodzero"])
ap.add_argument("--years", required=True)
ap.add_argument("--rects", help="tiling: comma list")
ap.add_argument("--pair", help="seam: upper,lower")
a = ap.parse_args()
if a.test == "goodzero":
    run_goodzero(a.years.split(","))
    sys.exit()
for y in a.years.split(","):
    if a.test == "tiling":
        for rid in a.rects.split(","):
            tiling(y, rid)
    else:
        seam(y, *a.pair.split(","))
