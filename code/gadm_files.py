"""Check and fill in the per-country GADM 4.1 GeoPackages (gadm41_<ISO3>.gpkg) needed for the EM-DAT extension.

Each per-country file holds every admin level available for that country as separate layers
(ADM_ADM_0, ADM_ADM_1, ADM_ADM_2, ...), so these files can replace the global gadm_410-levels.gpkg.

Usage (from the project root; GADM files expected in data/admin-boundaries/GADM-4.1/ unless --dir is given)
  python code/gadm_files.py inventory                 # which admin levels each file has, and what's missing
  python code/gadm_files.py download                  # fetch missing countries EM-DAT's GADM units need
  python code/gadm_files.py download --iso ARG,BRA    # fetch specific countries

Downloads resume partial files and retry, since the UC Davis server often times out.
"""
import argparse
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pandas as pd
import pyogrio

sys.path.insert(0, str(Path(__file__).resolve().parent))
import emdat_gadm as eg  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
GADM_DIR = ROOT / "data/admin-boundaries/GADM-4.1"
URL = "https://geodata.ucdavis.edu/gadm/gadm4.1/gpkg/gadm41_{iso}.gpkg"


def needed_units(first_year, last_year):
    """GADM admin units referenced by EM-DAT records in the given years: one row per (iso3, level, gid)."""
    em = eg.add_gadm_info(eg.load_emdat(first_year, last_year))
    units = em.explode("gadm_units").dropna(subset=["gadm_units"])["gadm_units"]
    df = pd.DataFrame({
        "level": units.map(lambda u: 2 if "gid_2" in u else 1),
        "gid": units.map(lambda u: u.get("gid_2") or u.get("gid_1")),
    }).drop_duplicates("gid")
    df["iso3"] = df["gid"].str[:3]
    return df


def inventory(args):
    d = Path(args.dir)
    files = sorted(d.glob("gadm41_*.gpkg"))
    rows = []
    for f in files:
        layers = {name: None for name, _ in pyogrio.list_layers(f)}
        levels = sorted(int(n.rsplit("_", 1)[-1]) for n in layers if n.startswith("ADM_ADM_"))
        rows.append({"iso3": f.stem.split("_")[1], "max_level": max(levels) if levels else None,
                     "levels": ",".join(map(str, levels)), "mb": round(f.stat().st_size / 1e6, 1)})
    inv = pd.DataFrame(rows, columns=["iso3", "max_level", "levels", "mb"])
    print(f"{len(inv)} GADM country files in {d}")
    if len(inv):
        print("Deepest admin level available, number of countries:")
        print(inv["max_level"].value_counts().sort_index().to_string())

    need = needed_units(args.first_year, args.last_year)
    by_country = need.groupby("iso3")["level"].max().rename("needed_level").reset_index()
    check = by_country.merge(inv, on="iso3", how="left")
    missing = check[check["max_level"].isna()]
    too_shallow = check[check["max_level"].notna() & (check["max_level"] < check["needed_level"])]
    print(f"\nEM-DAT {args.first_year}–{args.last_year} references GADM units in {len(by_country)} countries "
          f"({(need['level'] == 1).sum():,} admin-1 and {(need['level'] == 2).sum():,} admin-2 units).")
    print(f"Missing country files: {len(missing)}" + (f" -> {', '.join(missing['iso3'])}" if len(missing) else ""))
    if len(too_shallow):
        print(f"Files lacking a needed admin level: {', '.join(too_shallow['iso3'])}")
    return missing["iso3"].tolist()


def fetch(iso, dest, tries, timeout):
    """Download one country file with resume (HTTP Range) and retries."""
    url, part = URL.format(iso=iso), dest.with_suffix(".gpkg.part")
    for attempt in range(1, tries + 1):
        have = part.stat().st_size if part.exists() else 0
        req = urllib.request.Request(url, headers={"Range": f"bytes={have}-"} if have else {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r, open(part, "ab" if have else "wb") as f:
                if have and r.status != 206:  # server ignored the Range header: start over
                    f.truncate(0)
                while chunk := r.read(1 << 20):
                    f.write(chunk)
            part.rename(dest)
            return True
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            print(f"    {iso} attempt {attempt}/{tries} failed: {e}")
            time.sleep(min(60 * attempt, 300))
    return False


def download(args):
    d = Path(args.dir)
    d.mkdir(parents=True, exist_ok=True)
    isos = args.iso.split(",") if args.iso else inventory(args)
    todo = [i for i in isos if not (d / f"gadm41_{i}.gpkg").exists()]
    print(f"\nDownloading {len(todo)} country files to {d}")
    failed = [iso for iso in todo if not (print(f"  {iso}") or fetch(iso, d / f"gadm41_{iso}.gpkg", args.tries, args.timeout))]
    print(f"Done: {len(todo) - len(failed)} downloaded" + (f", failed: {', '.join(failed)}" if failed else ""))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, fn in [("inventory", inventory), ("download", download)]:
        s = sub.add_parser(name)
        s.add_argument("--dir", default=GADM_DIR)
        s.add_argument("--first-year", type=int, default=2019, help="EM-DAT years whose GADM units are needed")
        s.add_argument("--last-year", type=int, default=2023)
        s.set_defaults(fn=fn)
    sub.choices["download"].add_argument("--iso", help="comma-separated ISO3 codes (default: all missing)")
    sub.choices["download"].add_argument("--tries", type=int, default=5)
    sub.choices["download"].add_argument("--timeout", type=int, default=180, help="seconds per connection attempt")
    a = p.parse_args()
    a.fn(a)
