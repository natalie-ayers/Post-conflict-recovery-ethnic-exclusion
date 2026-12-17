"""Helpers for check_grid_maps.ipynb (single exports, GridFile) and check_stitched_grid.ipynb (stitched years,
StitchedFile): load grid-mode exports (ee_recovery_pilot.py grid-extract) and map them.

A grid export is a GeoTIFF on the 5 km EPSG:6933 grid with bands named <YYYY_MM_DD>_<band>; Drive GeoTIFFs drop the
band names, so they come from data/derived/satellite_grid/band_index/<task>.json.
"""
import json
from pathlib import Path

import numpy as np
import pyproj
import rasterio
from rasterio.warp import reproject, Resampling
from rasterio.windows import Window

ROOT = Path(__file__).resolve().parent.parent
GRID_DIR = ROOT / "data/derived/satellite_grid"
RAW_DIR = GRID_DIR / "raw"  # download the Drive folder ee_grid_exports here
CROP_DIR = ROOT / "data/cropland/GLAD-modis250"
GLAD3KM_DIR = ROOT / "data/cropland/GLAD-3km"
COUNTRIES = ROOT / "data/derived/gadm_countries_simplified1km.parquet"

VI_SCALE = 0.0001
CROPW_SCALE = 0.1  # cropw_sum is stored x 10
MODIS_PX_PER_CELL = (5000 / 231.656358264) ** 2
_TO_LL = pyproj.Transformer.from_crs(6933, 4326, always_xy=True)
_FROM_LL = pyproj.Transformer.from_crs(4326, 6933, always_xy=True)


class GridFile:
    """One export: .band(name) -> 2-D array, .series(var) -> (dates, 3-D array), physical units, NaN = no data."""

    def __init__(self, task, raw_dir=RAW_DIR):
        self.task = task
        self.index = json.loads((GRID_DIR / "band_index" / f"{task}.json").read_text())
        files = sorted(Path(raw_dir).glob(f"{task}*.tif"))
        if not files:
            raise FileNotFoundError(f"No {task}*.tif in {raw_dir}: download it from the Drive folder first.")
        if len(files) > 1:
            raise NotImplementedError(f"{task} is split into {len(files)} Drive tiles; mosaic them first (gdalbuildvrt).")
        self.path = files[0]
        with rasterio.open(self.path) as s:
            self.data = s.read().astype("float32")
            self.transform = s.transform
        nd = self.index["nodata"]
        self.data[self.data == nd] = np.nan
        self.bands = self.index["bands"]
        if len(self.bands) != self.data.shape[0]:
            raise ValueError(f"{len(self.bands)} names in the band index but {self.data.shape[0]} bands in the file")
        self.rows, self.cols = self.index["export_rows"], self.index["export_cols"]
        self.dates = sorted({b[:10] for b in self.bands})
        self.vars = list(dict.fromkeys(b[11:] for b in self.bands))

    @staticmethod
    def scale_for(var):
        if var.endswith(("evi", "ndvi", "evi_crop", "ndvi_crop", "evi_cropw")):
            return VI_SCALE
        if var.endswith("cropw_sum"):
            return CROPW_SCALE
        return 1.0

    def band(self, name):
        return self.data[self.bands.index(name)] * self.scale_for(name[11:])

    def series(self, var):
        return self.dates, np.stack([self.band(f"{d}_{var}") for d in self.dates])

    def extent(self):
        """matplotlib imshow extent (EPSG:6933 metres)."""
        t, (h, w) = self.transform, self.data.shape[1:]
        return [t.c, t.c + w * t.a, t.f + h * t.e, t.f]

    def window(self):
        """Window of the full 5 km grid that this export covers (for reading other grid-aligned layers)."""
        h, w = self.data.shape[1:]
        return Window(self.cols[0], self.rows[0], w, h)

    def rc(self, lon, lat):
        x, y = _FROM_LL.transform(lon, lat)
        return int((self.transform.f - y) // -self.transform.e), int((x - self.transform.c) // self.transform.a)


def grid_layer(path, win):
    """Read a full-grid 5 km layer (crop_max_5km, cropshare_5km_<y>) for the same window as an export."""
    with rasterio.open(path) as s:
        a = s.read(1, window=win).astype("float32")
        if s.nodata is not None:
            a[a == s.nodata] = np.nan
    return a


def glad3km_on_grid(year, gf):
    """GLAD's own 3 km cropland % product, area-averaged onto the export's 5 km cells (independent comparison)."""
    with rasterio.open(GLAD3KM_DIR / f"Global_cropland_3km_{year}.tif") as s:
        out = np.full(gf.data.shape[1:], np.nan, "float32")
        reproject(s.read(1).astype("float32"), out, src_transform=s.transform, src_crs=s.crs, src_nodata=255,
                  dst_transform=gf.transform, dst_crs="EPSG:6933", dst_nodata=np.nan, resampling=Resampling.average)
    return out


STITCHED_DIR = GRID_DIR / "stitched"
PLAN = GRID_DIR / "plans/modis_crop1_shard64_gap0.json"


class StitchedFile:
    """One stitched year (stitch_grid_year.py): full 6,948 x 2,937 grid, read lazily one band or window at a time
    (a whole year as float32 is ~13 GB). Values in physical units, NaN = no data (incl. cells outside the plan)."""

    def __init__(self, year, task="grid_modis_terra_{y}_comb_fix"):
        self.year = int(year)
        self.task = task.format(y=year)
        self.path = STITCHED_DIR / f"{self.task}.tif"
        self.index = json.loads((STITCHED_DIR / f"{self.task}.json").read_text())
        self.bands = self.index["bands"]
        self.nd = self.index["nodata"]
        with rasterio.open(self.path) as s:
            if s.count != len(self.bands):
                raise ValueError(f"{len(self.bands)} names in the band index but {s.count} bands in {self.path.name}")
            self.transform, self.shape = s.transform, (s.height, s.width)
        self.dates = sorted({b[:10] for b in self.bands})
        self.vars = list(dict.fromkeys(b[11:] for b in self.bands))
        self.epochs = sorted({v.split("_")[0][1:] for v in self.vars if v.endswith("_evi_cropw")})

    def _scale(self, a, var):
        a = a.astype("float32")
        a[a == self.nd] = np.nan
        return a * GridFile.scale_for(var)

    def band(self, name, win=None):
        """One band, whole grid or a rasterio Window."""
        with rasterio.open(self.path) as s:
            return self._scale(s.read(self.bands.index(name) + 1, window=win), name[11:])

    def series(self, var, win):
        """(dates, 3-D array) of one variable in a window (use a window: the whole grid is 23 x 82 MB)."""
        with rasterio.open(self.path) as s:
            a = s.read([self.bands.index(f"{d}_{var}") + 1 for d in self.dates], window=win)
        return self.dates, self._scale(a, var)

    def annual(self, var="evi"):
        """Per cell: mean over dates and number of dates with a value; per date: number of cells with a value.
        The files are pixel-interleaved (reading one band decompresses all of them), so all dates are read together,
        one strip of 256 rows at a time: one pass over the file instead of one per date."""
        idx = [self.bands.index(f"{d}_{var}") + 1 for d in self.dates]
        mean = np.full(self.shape, np.nan, "float32")
        n = np.zeros(self.shape, "int16")
        per_date = np.zeros(len(self.dates), "int64")
        with rasterio.open(self.path) as s:
            for r0 in range(0, self.shape[0], 256):
                h = min(256, self.shape[0] - r0)
                a = self._scale(s.read(idx, window=Window(0, r0, self.shape[1], h)), var)
                ok = np.isfinite(a)
                n[r0:r0 + h] = ok.sum(0)
                with np.errstate(all="ignore"):
                    mean[r0:r0 + h] = np.where(ok, a, 0).sum(0) / n[r0:r0 + h]
                per_date += ok.sum((1, 2))
        return mean, n, dict(zip(self.dates, per_date.tolist()))

    def point(self, lon, lat):
        """All bands of the cell containing (lon, lat): {var: array over dates}."""
        r, c = self.rc(lon, lat)
        with rasterio.open(self.path) as s:
            a = s.read(window=Window(c, r, 1, 1))[:, 0, 0]
        return {v: self._scale(np.array([a[self.bands.index(f"{d}_{v}")] for d in self.dates]), v) for v in self.vars}

    def rc(self, lon, lat):
        x, y = _FROM_LL.transform(lon, lat)
        c, r = ~self.transform * (x, y)
        return int(r), int(c)

    def window(self, lon0, lon1, lat0, lat1):
        """Window covering a lon/lat box (EPSG:6933 is cylindrical, so the box maps to a rectangle of cells)."""
        r0, c0 = self.rc(lon0, lat1)
        r1, c1 = self.rc(lon1, lat0)
        r0, c0 = max(r0, 0), max(c0, 0)
        r1, c1 = min(r1, self.shape[0] - 1), min(c1, self.shape[1] - 1)
        return Window(c0, r0, c1 - c0 + 1, r1 - r0 + 1)

    def extent(self, win=None):
        """matplotlib imshow extent (EPSG:6933 metres) of the grid or a window."""
        t = self.transform
        if win is None:
            win = Window(0, 0, self.shape[1], self.shape[0])
        x0, y0 = t * (win.col_off, win.row_off)
        x1, y1 = t * (win.col_off + win.width, win.row_off + win.height)
        return [x0, x1, y1, y0]


def coarsen(a, k):
    """Block mean of a 2-D array over k x k cells, ignoring NaN (for global display)."""
    h, w = a.shape[0] // k * k, a.shape[1] // k * k
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN blocks -> NaN
        return np.nanmean(a[:h, :w].reshape(h // k, k, w // k, k), axis=(1, 3))


def plan_rects():
    """Export rectangles of the plan: list of {'id', 'rows', 'cols', ...}."""
    return json.loads(PLAN.read_text())["rectangles"]


def rect_outlines(ax, sf, win=None, color="m", lw=0.6, label=True):
    """Draw the export rectangles (inclusive row/col ranges) that fall in the map, labelled with their ids."""
    from matplotlib.patches import Rectangle
    t, cell = sf.transform, sf.transform.a
    r0, c0 = (win.row_off, win.col_off) if win is not None else (0, 0)
    r1, c1 = (r0 + win.height, c0 + win.width) if win is not None else sf.shape
    for rc in plan_rects():
        (ra, rb), (ca, cb) = rc["rows"], rc["cols"]
        if rb < r0 or ra >= r1 or cb < c0 or ca >= c1:
            continue
        x0, y0 = t * (ca, rb + 1)
        ax.add_patch(Rectangle((x0, y0), (cb - ca + 1) * cell, (rb - ra + 1) * cell, fill=False, ec=color, lw=lw))
        if label:
            xm, ym = t * ((max(ca, c0) + min(cb + 1, c1)) / 2, (max(ra, r0) + min(rb + 1, r1)) / 2)
            ax.text(xm, ym, rc["id"], color=color, fontsize=7, ha="center", va="center")


_countries = None


def borders(ax, extent, color="k", lw=0.5):
    """Country borders (GADM, simplified) clipped to the map."""
    global _countries
    import geopandas as gpd
    if _countries is None:
        _countries = gpd.read_parquet(COUNTRIES).to_crs(6933)
    x0, x1, y0, y1 = extent
    _countries.boundary.cx[x0:x1, y0:y1].plot(ax=ax, color=color, lw=lw)
    ax.set_xlim(x0, x1)
    ax.set_ylim(y0, y1)


def lonlat_ticks(ax):
    """Label EPSG:6933 axes in degrees."""
    import matplotlib.ticker as mt
    ax.xaxis.set_major_formatter(mt.FuncFormatter(lambda x, _: f"{_TO_LL.transform(x, 0)[0]:.1f}°"))
    ax.yaxis.set_major_formatter(mt.FuncFormatter(lambda y, _: f"{_TO_LL.transform(0, y)[1]:.1f}°"))


def show(ax, arr, extent, title, cmap="viridis", vmin=None, vmax=None, cbar=True, border=True, bad=None):
    """Map an array; bad = colour for no data (NaN), e.g. "0.85" for grey (default: transparent)."""
    if bad is not None:
        import matplotlib.pyplot as plt
        cmap = plt.get_cmap(cmap).copy()
        cmap.set_bad(bad)
    im = ax.imshow(arr, extent=extent, cmap=cmap, vmin=vmin, vmax=vmax, interpolation="nearest")
    if border:
        borders(ax, extent)
    lonlat_ticks(ax)
    ax.set_title(title, fontsize=10)
    if cbar:
        ax.figure.colorbar(im, ax=ax, shrink=0.75)
    return im
