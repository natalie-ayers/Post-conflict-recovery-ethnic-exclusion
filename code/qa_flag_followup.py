"""Follow-up tests for false-positive candidates flagged by qa_rect_exports.py / qa_grid_extra.py.

  tiling  (check F): for each rectangle, rank the 64-cell piece-boundary column pairs among all column pairs (median jump
          of annual mean EVI), and the per-date ratio of the boundary jump to the jump one column inside.
          A real seam ranks near the 100th percentile with a per-date ratio well above 1.
  seam    (check M/H): for a vertically adjacent pair (upper, lower), rank the shared edge row pair among all row pairs of
          the shared column strip, and the per-date ratio of the edge jump to the neighbouring row pairs.

Usage:
  python code/qa_flag_followup.py tiling --years 2014,2015 --rects r041,r052
  python code/qa_flag_followup.py seam --years 2014,2015 --pair r091,r096
"""
import argparse, sys, warnings
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent))
from qa_rect_exports import Rect, SHARD
warnings.filterwarnings("ignore", category=RuntimeWarning)
TASK = "grid_modis_terra_{y}_comb_fix_{r}"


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


ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("test", choices=["tiling", "seam"])
ap.add_argument("--years", required=True)
ap.add_argument("--rects", help="tiling: comma list")
ap.add_argument("--pair", help="seam: upper,lower")
a = ap.parse_args()
for y in a.years.split(","):
    if a.test == "tiling":
        for rid in a.rects.split(","):
            tiling(y, rid)
    else:
        seam(y, *a.pair.split(","))
