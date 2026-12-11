"""Actual vs estimated EECU for the rectangle tasks of one grid export (grid-extract --rect-plan).

  python code/compare_rect_costs.py <plan.json> grid_modis_terra_2014_comb [--project recovery-ethnic-exclusion]
"""
import argparse
import json

p = argparse.ArgumentParser()
p.add_argument("plan")
p.add_argument("desc", help="task description without the _rNNN suffix")
p.add_argument("--project", default="recovery-ethnic-exclusion")
a = p.parse_args()
import ee
ee.Initialize(project=a.project)
est = {r["id"]: r["est_eecu_h"] for r in json.load(open(a.plan))["rectangles"]}
pre = a.desc + "_"
latest = {}
for t in ee.batch.Task.list():  # newest first: keep the latest attempt of each rectangle
    s = t.status()
    d = s.get("description", "")
    if d.startswith(pre) and d[len(pre):] in est and d not in latest:
        latest[d] = s
states = [s["state"] for s in latest.values()]
print(f"{len(latest)} of {len(est)} rectangles launched:", {k: states.count(k) for k in sorted(set(states))})
te = ta = 0.0
for d, s in sorted(latest.items()):
    rid = d[len(pre):]
    act = (s.get("batch_eecu_usage_seconds") or 0) / 3600
    if s["state"] == "COMPLETED":
        te, ta = te + est[rid], ta + act
    print(f"  {rid} {s['state']:10s} est {est[rid]:5.2f}  actual {act:5.2f}  ratio {act / est[rid] if est[rid] else float('nan'):.2f}  "
          f"{s.get('error_message', '')}")
print(f"completed: est {te:.2f} EECU-h, actual {ta:.2f}, ratio {ta / te if te else float('nan'):.2f}")
