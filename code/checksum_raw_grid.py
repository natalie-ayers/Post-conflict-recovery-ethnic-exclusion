"""Checksums of the raw per-rectangle grid exports, so local copies can be deleted and a later download verified.

    python code/checksum_raw_grid.py                      # every year folder in data/derived/satellite_grid/raw/
    python code/checksum_raw_grid.py --years 2021,2022

Writes data/raw_grid_checksums.csv (tracked in git): one row per raw rectangle file with
  task, year, rect, file, bytes, md5, sha256, modified (UTC).
md5 is the checksum Google Drive reports for each file (Drive API field md5Checksum), so the Drive copies can be checked
without downloading them; sha256 is for byte-for-byte checks of a re-download.

Rows for files no longer on disk are kept (the CSV is the record after the local copies are deleted). A file still on disk
whose checksum differs from its recorded row is a failure: the script stops, writes FAILED to the log, and changes nothing.
Each year must hold one file per plan rectangle (189); a missing or extra file is also a failure.
Appends an entry to data/log.md (CLAUDE.md rule 5).
"""
import argparse
import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
from stage_log import append_log, files_version  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "derived/satellite_grid/raw"
PLAN = DATA / "derived/satellite_grid/plans/modis_crop1_shard64_gap0.json"
OUT = DATA / "raw_grid_checksums.csv"
NAME = re.compile(r"^(grid_modis_terra_(\d{4})_comb_fix)_(r\d{3})\.tif$")
COLS = ["task", "year", "rect", "file", "bytes", "md5", "sha256", "modified"]


def digest(path):
    md5, sha = hashlib.md5(), hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8 << 20), b""):
            md5.update(chunk)
            sha.update(chunk)
    return md5.hexdigest(), sha.hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--years", help="comma list (default: every year folder present)")
    a = ap.parse_args()
    years = a.years.split(",") if a.years else sorted(p.name for p in RAW.glob("[0-9][0-9][0-9][0-9]") if p.is_dir())
    plan_ids = {r["id"] for r in json.loads(PLAN.read_text())["rectangles"]}
    old = pd.read_csv(OUT, dtype=str) if OUT.exists() else pd.DataFrame(columns=COLS)
    rec = {r.file: r for r in old.itertuples()}

    rows, problems, counts, inputs, n_same, n_new = [], [], [], [], 0, 0
    for y in years:
        files = sorted((RAW / y).glob("*.tif"))
        inputs.append(files_version(f"raw {y}", files))
        ids = set()
        for f in files:
            m = NAME.match(f.name)
            if not m or m.group(2) != y:
                problems.append(f"{y}: unexpected file {f.name}")
                continue
            ids.add(m.group(3))
            md5, sha = digest(f)
            st = f.stat()
            row = {"task": m.group(1), "year": y, "rect": m.group(3), "file": f"{y}/{f.name}", "bytes": str(st.st_size),
                   "md5": md5, "sha256": sha,
                   "modified": dt.datetime.fromtimestamp(st.st_mtime, dt.timezone.utc).strftime("%Y-%m-%d %H:%M")}
            prev = rec.get(row["file"])
            if prev is not None and (prev.sha256 != sha or prev.bytes != row["bytes"]):
                problems.append(f"{row['file']}: checksum differs from the recorded one (recorded {prev.sha256[:12]}, "
                                f"now {sha[:12]})")
            if prev is not None:
                n_same += 1
            else:
                n_new += 1
            rows.append(row)
        if ids != plan_ids:
            problems.append(f"{y}: {len(ids)} rectangles; missing {sorted(plan_ids - ids)[:10]}, "
                            f"not in plan {sorted(ids - plan_ids)[:10]}")
        counts.append(f"{y}: {len(files)} files, {sum(f.stat().st_size for f in files) / 2**20:,.1f} MB")
        print(counts[-1], flush=True)

    if problems:
        for p in problems:
            print("FAILED:", p)
        append_log(DATA, "Checksums of raw grid exports", "data/raw_grid_checksums.csv", counts=counts,
                   warnings=problems, inputs=inputs, status="FAILED")
        sys.exit(1)

    seen = {r["file"] for r in rows}
    kept = [dict(zip(COLS, (getattr(r, c) for c in COLS))) for r in old.itertuples() if r.file not in seen]
    out = pd.DataFrame(rows + kept, columns=COLS).sort_values(["year", "rect"])
    out.to_csv(OUT, index=False)
    counts += [f"rows written: {len(out):,} ({len(rows):,} checked on disk: {n_same:,} matched the recorded checksum, "
               f"{n_new:,} new; {len(kept):,} kept from earlier runs, not checked in this run: other years or files no longer on disk)",
               f"years in the file: {', '.join(sorted(out.year.unique()))}"]
    print("\n".join(counts[-2:]))
    append_log(DATA, "Checksums of raw grid exports", "data/raw_grid_checksums.csv", counts=counts, inputs=inputs,
               outputs=[files_version("checksums", [OUT])])


if __name__ == "__main__":
    main()
