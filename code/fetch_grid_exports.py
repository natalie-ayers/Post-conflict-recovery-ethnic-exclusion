"""Download grid-extract GeoTIFFs from the Drive folder ee_grid_exports to data/derived/satellite_grid/raw/<year>/.

Uses the Earth Engine login (its OAuth scopes include Drive), so no separate Drive setup is needed.
Files already present with the same size are skipped.

    python code/fetch_grid_exports.py grid_modis_terra_2014_comb_r        # every file whose name starts with this
    python code/fetch_grid_exports.py grid_modis_terra_2014_comb_r --list # only list what is on Drive
"""
import argparse
import re
import io
from pathlib import Path

import ee
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data/derived/satellite_grid/raw"
FOLDER = "ee_grid_exports"


def drive_service():
    creds = ee.data.get_persistent_credentials()
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def list_files(svc, prefix, folder=FOLDER):
    q = f"name = '{folder}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    folders = svc.files().list(q=q, fields="files(id)").execute()["files"]
    out = []
    for f in folders:
        q = f"'{f['id']}' in parents and name contains '{prefix}' and trashed = false"
        token = None
        while True:
            r = svc.files().list(q=q, fields="nextPageToken, files(id, name, size, modifiedTime)",
                                 pageSize=1000, pageToken=token).execute()
            out += [x for x in r["files"] if x["name"].startswith(prefix)]
            token = r.get("nextPageToken")
            if not token:
                break
    return sorted(out, key=lambda x: x["name"])


def download(svc, f, dest):
    req = svc.files().get_media(fileId=f["id"])
    buf = io.FileIO(dest.with_suffix(dest.suffix + ".part"), "wb")
    dl = MediaIoBaseDownload(buf, req, chunksize=64 * 1024 * 1024)
    done = False
    while not done:
        _, done = dl.next_chunk()
    buf.close()
    dest.with_suffix(dest.suffix + ".part").rename(dest)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("prefix")
    p.add_argument("--out", type=Path, help="default raw/<year>/ for the year in the prefix, else raw/")
    p.add_argument("--list", action="store_true")
    a = p.parse_args()
    svc = drive_service()
    files = list_files(svc, a.prefix)
    names = [f["name"] for f in files]
    dups = {n for n in names if names.count(n) > 1}
    if dups:
        print(f"WARNING: duplicate names on Drive (re-runs?), keeping the newest: {sorted(dups)}")
        newest = {}
        for f in files:
            if f["name"] not in newest or f["modifiedTime"] > newest[f["name"]]["modifiedTime"]:
                newest[f["name"]] = f
        files = sorted(newest.values(), key=lambda x: x["name"])
    if a.out is None:
        m = re.search(r"_(\d{4})_", a.prefix)
        a.out = RAW_DIR / m.group(1) if m else RAW_DIR
    a.out.mkdir(parents=True, exist_ok=True)
    total = 0
    for f in files:
        size = int(f.get("size", 0))
        total += size
        dest = a.out / f["name"]
        status = "on Drive"
        if not a.list:
            if dest.exists() and dest.stat().st_size == size:
                status = "already here"
            else:
                download(svc, f, dest)
                status = "downloaded"
        print(f"  {f['name']:60s} {size / 1e6:8.1f} MB  {status}")
    print(f"{len(files)} files, {total / 1e6:.1f} MB")


if __name__ == "__main__":
    ee.Initialize(project="recovery-ethnic-exclusion")
    main()
