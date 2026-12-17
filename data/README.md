# Data

Data files are not in git (CLAUDE.md rule 6). This file lists each dataset's source, version, access date and local
path. `data/manifest.csv` lists every file with its columns (or bands) and row counts; regenerate it with
`python code/make_manifest.py` after adding or rebuilding data.

Entries marked **TO FILL** need the source URL or access date from Nat. They are not guessed here.

## Input datasets

| Dataset | Local path | Version | Source | Access date |
|---|---|---|---|---|
| EPR Core (Ethnic Power Relations) | `ethnic-groups/EPR-2023.csv` | 2023 | ETH Zürich ICR, EPR Atlas. Codebook: `ethnic-groups/EPR_2021_Codebook_EPR.pdf` | **TO FILL** |
| GeoEPR (group settlement polygons) | `ethnic-groups/GeoEPR-2023/GeoEPR-2023.shp` (zip alongside) | 2023 | ETH Zürich ICR. Codebook: `GeoEPR-2023/EPR_2021_Codebook_GeoEPR.pdf` | **TO FILL** |
| GDIS (Geocoded Disasters) | `disasters/Geocoded-Disasters-GDIS/pend-gdis-1960-2018-disasterlocations-gpkg/` | 1960–2018 | NASA SEDAC. Codebooks in the same folder | **TO FILL** |
| EM-DAT archive | `disasters/EM-DAT-Archive/260430_emdat_archive.xlsx` (column descriptions: `260430_emdat_columns.csv`) | File prefix 260430; DOI 10.14428/DVN/I0LTPH (from the zip's name) | CRED / UCLouvain. Documentation PDFs in the same folder | **TO FILL** |
| GADM | `admin-boundaries/GADM-4.1/gadm41_<ISO3>.gpkg`, one file per country (list in `files.txt`) | 4.1 | gadm.org | **TO FILL** |
| GLAD global cropland, 3 km | `cropland/GLAD-3km/Global_cropland_3km_<year>.tif` (2003, 2007, 2011, 2015, 2019) | — | UMD GLAD (Potapov et al.) | **TO FILL** |
| GLAD global cropland, 30 m | Not stored locally. Earth Engine assets `users/potapovpeter/Global_cropland_<year>` | 2003–2019 map years | UMD GLAD, via Earth Engine | **TO FILL** |
| MODIS Terra vegetation indices | Not stored locally. Earth Engine `MODIS/061/MOD13Q1` (16-day, 250 m, collection 6.1), read during the grid exports | 061 | NASA LP DAAC, via Earth Engine | Read at export time (Terra 2014–2022: 2026-12-10 to 12-17) |

## Derived datasets (built by scripts in `code/`)

| Files | Built by | Notes |
|---|---|---|
| `cropland/GLAD-modis250/cropfrac_<year>.tif` | `code/glad_to_modis250.py` | Cropland % of each MODIS 250 m pixel (sinusoidal grid), from GLAD 30 m |
| `cropland/GLAD-modis250/grid5km/cropshare_5km_<year>.tif`, `crop_max_5km.tif` | `code/make_crop_cells.py` | Cropland share of each 5 km grid cell (exact, 125 m sampling); maximum over map years. `old_gdalwarp_average/` is superseded: don't use it |
| `derived/footprints_all_hazards*.gpkg`, `derived/*footprint_composition.csv`, `derived/*footprint_groups.csv`, `derived/sat_zones_*.geojson` | `code/explore_epr_disaster_overlap.ipynb` (GDIS 2003–2018), `code/extend_footprints_gadm.ipynb` with `code/emdat_gadm.py` (EM-DAT + GADM 2019–2023) | Disaster × country footprints and their overlap with GeoEPR groups |
| `derived/grid_screen/grid_screen_windows_<source>.csv` | `code/grid_event_screen.py`; tables: `code/grid_screen_tables.py` | Per-event cell counts (inside, control, by status) per window |
| `derived/satellite_grid/stitched/grid_modis_terra_<year>_comb_fix.*` | `code/ee_recovery_pilot.py grid-extract` (Earth Engine), `code/stitch_grid_year.py` | See the schema below. QA: `docs/grid_qa_report.md` |
| `derived/satellite_grid/land_5km.tif` | `code/mask_viirs_land.py` (built once from GADM, `--rebuild-land`) | Land mask on the 5 km grid, uint8, 1 = land |

## Schema: Terra MODIS on the 5 km grid (2014–2022)

### Files per year (`derived/satellite_grid/stitched/`)

| File | Contents |
|---|---|
| `grid_modis_terra_YYYY_comb_fix.tif` | The data: 161 bands (2022: 115), Int16, DEFLATE, pixel-interleaved, about 0.57–0.59 GB (2022: 0.45 GB) |
| `grid_modis_terra_YYYY_comb_fix.json` | Band index: band names in order, scale factors, no-data value, grid definition, cropland maps included (`cropland_epochs`) and the rectangle plan |
| `grid_modis_terra_YYYY_comb_fix_inplan.tif` | uint8: 1 = the cell was computed (inside a plan rectangle), 0 = never exported |
| `grid_modis_terra_YYYY_comb_fix.vrt`, `_files.txt` | Virtual mosaic of the 189 rectangles, and the list of rectangle files behind it. The `.vrt` reads the raw rectangles, so it works only while they are on disk; the `.tif` stands alone |

### Raw rectangles (originals on Google Drive)

The Earth Engine exports are 189 rectangle GeoTIFFs per year, `grid_modis_terra_YYYY_comb_fix_rNNN.tif` (1,701 files for 2014–2022, about 6.9 GB). Earth Engine wrote them to the Google Drive folder `ee_grid_exports` (the `--drive-folder` default in `code/ee_recovery_pilot.py`). **The originals live on Google Drive, in `ee_grid_exports/YYYY/`** (one subfolder per year, e.g. `ee_grid_exports/2020/`; Nat, 2026-12-17).

- **Local copies are optional.** They were downloaded to `derived/satellite_grid/raw/YYYY/` for QA and stitching, and may be deleted. Each stitched `.tif` was checked value by value against all 189 rectangles of its year (`code/verify_stitched_tif.py`; 0 differences every year), and the analysis reads only the stitched files.
- **Checksums:** `data/raw_grid_checksums.csv` (tracked in git, built by `code/checksum_raw_grid.py`) lists every rectangle file with its size, MD5 and SHA-256. MD5 is the checksum Google Drive reports for each file, so the Drive copies can be checked without downloading them; SHA-256 verifies a re-download byte for byte. Rows stay in the file after the local copies are deleted. **Drive check, 2026-12-17:** all 1,701 files are in `ee_grid_exports/YYYY/` with the recorded names and sizes (`python code/checksum_raw_grid.py --compare-drive <listing.csv>`; log in `data/log.md`). The Drive connector reports sizes but not MD5, so MD5 was not compared; a listing from the Drive API (field `md5Checksum`) would allow it.
- **What needs them on disk:** the QA scripts (`qa_rect_exports.py`, `qa_grid_extra.py`, `qa_flag_followup.py`), `stitch_grid_year.py`, `verify_stitched_tif.py` and the `.vrt` mosaics. To rerun any of these for a year, download that year's 189 files from Drive into `derived/satellite_grid/raw/YYYY/` and check them against the CSV (`python code/checksum_raw_grid.py --years YYYY` stops with FAILED if any file differs).
- **Band lists** for the raw files stay local in `derived/satellite_grid/band_index/` (one `.json` per rectangle; small, needed to read any raw file). Keep them.

### Grid

- EPSG:6933 (EASE-Grid 2.0, equal-area), 5 km cells, 6,948 columns × 2,937 rows.
- Top-left corner at (−17,367,530.45, 7,342,230.14). Pixel (row, col) is the same cell in every 5 km layer (cropland shares, `land_5km.tif`, the event screen). The grid definition is in `config/pipeline.yaml`.
- Computed cells: 5,720,660 cells inside the plan rectangles (land and ocean). The rectangles cover every 64 × 64-cell piece of the grid with at least 1% cropland in any GLAD map year (plan: `derived/satellite_grid/plans/modis_crop1_shard64_gap0.json`).

### Bands: 23 dates × 7 bands (2022: × 5), named `<YYYY_MM_DD>_<band>`

The date is the start of each 16-day MOD13Q1 composite: Jan 1, Jan 17, … Dec 19. In leap years, dates after February are one day earlier (2016 ends Dec 2, Dec 18).

| Band | Definition | Stored → real value | No data (−32768) when |
|---|---|---|---|
| `evi` | Mean EVI over the cell's good-quality 250 m pixels (SummaryQA 0 or 1: cloud, snow and ice removed) | × 0.0001 | No good pixel on that date, or no MODIS land pixels |
| `good_pct` | % of the cell's MODIS land pixels that are good quality | whole % (0–100) | No MODIS land pixels (open ocean) |
| `doy` | Mean acquisition day of the good pixels. Days in the next year continue past 365 (Jan 1 = 366, or 367 after a leap year) | day of year | Same as `evi` |
| `cE_evi_cropw` (two bands) | Cropland-weighted mean EVI: Σ(EVI × cropland share) / Σ(cropland share) over good pixels, with GLAD cropland map E | × 0.0001 | No good cropland-weighted pixels |
| `cE_cropw_sum` (two bands) | Effective number of cropland pixels behind that mean: Σ(cropland share) over good pixels | ÷ 10 = pixels; pixels ÷ 465.8 = share of the cell | Never inside the plan: 0 over ocean and where there's no cropland |

**Cropland maps (E) per year:**
- **2014–2017:** c2011 and c2015.
- **2018–2021:** c2015 and c2019.
- **2022:** c2019 only (so 5 bands per date, 115 in all).

Each event uses the map from before its year for its whole window (rule `cropland_map_for_event` in `config/sample_rules.yaml`). Years near a map change therefore carry two maps. Each `.json`'s `cropland_epochs` lists the event years each map serves. Each year's `.json` (`cropland_epochs`) confirms which maps it carries.

### Notes for use

- "Outside the plan" and "inside but no clear observation" both read as −32768. Use `_inplan.tif` to tell them apart.
- Some values rest on very few pixels. `good_pct` rounds to 0 below 0.5% while `evi` can still have a value. `cropw_sum` is stored as 0 below 0.05 pixels while `evi_cropw` can still have a value. Minimum `good_pct` and `cropw_sum` thresholds are not yet decided. When they are, they go in `config/sample_rules.yaml` (retention at each threshold: `docs/analysis_notes.md`).
- Building and checking the files: `docs/grid_qa_report.md`; visual checks: `code/check_stitched_grid.ipynb`. October 2022: MODIS acquired no data from 10 to 22 October, so the 2022 composites of 30 September and 16 October cover shorter windows (report Section 5.12). Earth Engine cost: `docs/gee_cost_optimization.md`.
