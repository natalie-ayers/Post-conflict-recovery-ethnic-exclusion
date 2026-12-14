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
| MODIS Terra vegetation indices | Not stored locally. Earth Engine `MODIS/061/MOD13Q1` (16-day, 250 m, collection 6.1), read during the grid exports | 061 | NASA LP DAAC, via Earth Engine | Read at export time (Terra 2014–2018: 2026-12-10 to 12-13) |

## Derived datasets (built by scripts in `code/`)

| Files | Built by | Notes |
|---|---|---|
| `cropland/GLAD-modis250/cropfrac_<year>.tif` | `code/glad_to_modis250.py` | Cropland % of each MODIS 250 m pixel (sinusoidal grid), from GLAD 30 m |
| `cropland/GLAD-modis250/grid5km/cropshare_5km_<year>.tif`, `crop_max_5km.tif` | `code/make_crop_cells.py` | Cropland share of each 5 km grid cell (exact, 125 m sampling); maximum over map years. `old_gdalwarp_average/` is superseded: don't use it |
| `derived/footprints_all_hazards*.gpkg`, `derived/*footprint_composition.csv`, `derived/*footprint_groups.csv`, `derived/sat_zones_*.geojson` | `code/explore_epr_disaster_overlap.ipynb` (GDIS 2003–2018), `code/extend_footprints_gadm.ipynb` with `code/emdat_gadm.py` (EM-DAT + GADM 2019–2023) | Disaster × country footprints and their overlap with GeoEPR groups |
| `derived/grid_screen/grid_screen_windows_<source>.csv` | `code/grid_event_screen.py`; tables: `code/grid_screen_tables.py` | Per-event cell counts (inside, control, by status) per window |
| `derived/satellite_grid/stitched/grid_modis_terra_<year>_comb_fix.*` | `code/ee_recovery_pilot.py grid-extract` (Earth Engine), `code/stitch_grid_year.py` | See the schema below. QA: `docs/grid_qa_report.md` |
| `derived/satellite_grid/land_5km.tif` | `code/mask_viirs_land.py` (built once from GADM, `--rebuild-land`) | Land mask on the 5 km grid, uint8, 1 = land |

## Schema: Terra MODIS on the 5 km grid (2014–2018)

### Files per year (`derived/satellite_grid/stitched/`)

| File | Contents |
|---|---|
| `grid_modis_terra_YYYY_comb_fix.tif` | The data: 161 bands, Int16, DEFLATE, about 0.57 GB |
| `grid_modis_terra_YYYY_comb_fix.json` | Band index: band names in order, scale factors, no-data value, grid definition, cropland maps included (`cropland_epochs`) and the rectangle plan |
| `grid_modis_terra_YYYY_comb_fix_inplan.tif` | uint8: 1 = the cell was computed (inside a plan rectangle), 0 = never exported |
| `grid_modis_terra_YYYY_comb_fix.vrt`, `_files.txt` | Virtual mosaic of the 189 rectangles, and the list of rectangle files behind it |

Raw rectangles: `derived/satellite_grid/raw/YYYY/` (189 per year), band lists in `derived/satellite_grid/band_index/`.

### Grid

- EPSG:6933 (EASE-Grid 2.0, equal-area), 5 km cells, 6,948 columns × 2,937 rows.
- Top-left corner at (−17,367,530.45, 7,342,230.14). Pixel (row, col) is the same cell in every 5 km layer (cropland shares, `land_5km.tif`, the event screen). The grid definition is in `config/pipeline.yaml`.
- Computed cells: 5,720,660 cells inside the plan rectangles (land and ocean). The rectangles cover every 64 × 64-cell piece of the grid with at least 1% cropland in any GLAD map year (plan: `derived/satellite_grid/plans/modis_crop1_shard64_gap0.json`).

### Bands: 23 dates × 7 bands, named `<YYYY_MM_DD>_<band>`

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
- **2018:** c2015 and c2019.

Each event uses the map from before its year for its whole window (rule `cropland_map_for_event` in `config/sample_rules.yaml`). Years near a map change therefore carry two maps. Each `.json`'s `cropland_epochs` lists the event years each map serves. From the same rule, 2019–2021 should carry c2015 and c2019, and 2022 onwards only c2019 (5 bands per date). Check each year's `.json` when it arrives.

### Notes for use

- "Outside the plan" and "inside but no clear observation" both read as −32768. Use `_inplan.tif` to tell them apart.
- Some values rest on very few pixels. `good_pct` rounds to 0 below 0.5% while `evi` can still have a value. `cropw_sum` is stored as 0 below 0.05 pixels while `evi_cropw` can still have a value. Minimum `good_pct` and `cropw_sum` thresholds are not yet decided. When they are, they go in `config/sample_rules.yaml` (retention at each threshold: `docs/analysis_notes.md`).
- Building and checking the files: `docs/grid_qa_report.md`. Earth Engine cost: `docs/gee_cost_optimization.md`.
