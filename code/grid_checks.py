"""Helpers for check_grid_maps.ipynb: load grid-mode exports (ee_recovery_pilot.py grid-extract) and map them.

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


def show(ax, arr, extent, title, cmap="viridis", vmin=None, vmax=None, cbar=True, border=True):
    im = ax.imshow(arr, extent=extent, cmap=cmap, vmin=vmin, vmax=vmax, interpolation="nearest")
    if border:
        borders(ax, extent)
    lonlat_ticks(ax)
    ax.set_title(title, fontsize=10)
    if cbar:
        ax.figure.colorbar(im, ax=ax, shrink=0.75)
    return im
