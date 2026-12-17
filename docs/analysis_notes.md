# Notes for the analysis stage (grid satellite data)

Things to handle when the stitched MODIS grid files are used for estimation. Background in `docs/grid_qa_report.md`.

## 1. Minimum pixel thresholds: set these before using a cell-date

Some values in the files rest on only 1–2 MODIS pixels. They are valid, but very noisy. Two bands tell you how much is behind each value, and **every cell-date should pass a minimum on both** before entering the analysis:

| Band | What it measures | Rounding to know about |
|---|---|---|
| `good_pct` | % of the cell's land pixels that were clear (good quality) that date; behind `evi` | Whole %: `good_pct` = 0 with an `evi` value means under 0.5% clear (about 1–2 pixels). This happens in 0.5% of EVI values. |
| `c<epoch>_cropw_sum` | Effective number of clear cropland pixels behind `evi_cropw` (cell = ~466 pixels; stored × 10) | `cropw_sum` = 0 with an `evi_cropw` value means under 0.05 effective pixels. This happens in 2.7% of evi_cropw values. |

**How much each threshold keeps** (cells with ≥25% cropland on the 2015 map, all 2014 dates in the 80 rectangles checked so far, 10.6 million cell-dates with an `evi_cropw` value):

| Rule | Cell-dates kept |
|---|---|
| cropw_sum ≥ 5 px (1% of the cell) | 99.2% |
| cropw_sum ≥ 25 px (~5% of the cell, ~1.3 km²) | 97.9% |
| cropw_sum ≥ 50 px (~11%) | 96.6% |
| cropw_sum ≥ 100 px (~21%) | 94.2% |
| good_pct ≥ 25% and cropw_sum ≥ 25 px | 96.1% |
| good_pct ≥ 50% and cropw_sum ≥ 25 px | 93.4% |

The median cell-date has 263 effective cropland pixels, so most of the data is well above any of these.

**A suggested starting point** (a choice to make, not something the QA decided): `cropw_sum ≥ 25` effective pixels for cropland EVI, and `good_pct ≥ 25` for all-land EVI.

**Before fixing the cutoff, check by group status.** Cloud cover, and cropland fragmentation in smallholder areas, may differ between excluded and included groups' cells. A rule that drops more cell-dates for one status would bias the comparison. Compare retention by status (and by region and season) and pick a cutoff where it doesn't differ sharply. Also report the main results at a second threshold as a robustness check.

The share of cells that are never clear rises sharply above 60°N (mean clear dates per year: 22 at 10–40°N, 17 at 50–60°N, 14 at 60–70°N). There is little cropland there, but expect thinner time series in boreal cropland (Canada, Russia).

## 2. Other things to remember

- **No data** is −32768 in every band. Exact 0 in `evi` is a real value (bare ground, water edges), not missing.
- **Scales:** `evi` and `evi_cropw` × 0.0001; `cropw_sum` × 0.1; `good_pct` in %; `doy` in days.
- **`doy` can be 366–368.** In the last composite of a year (Dec 19), days in early January of the next year continue past 365 instead of wrapping to 1–3.
- **Outside the plan vs cloudy.** In the stitched file, use `<task>_inplan.tif`. A cell with inplan = 0 was never exported. A cell with inplan = 1 and no `evi` on any date was exported but never clear.
- **Cropland cell rule (≥25%)** should use the corrected `data/cropland/GLAD-modis250/grid5km/cropshare_5km_<epoch>.tif`, rebuilt 2026-12-10. Don't use the files in `old_gdalwarp_average/`, which misplace cropland where the MODIS grid is sheared. GLAD's own 3 km product, used in the early event screens, agrees with the corrected 5 km shares at r = 0.997–0.998, and the ≥25% flag agrees in 98.6% of cells.
- **Cropland map per event:** each event uses the GLAD map from before its year for its whole window (the `c2011_*` or `c2015_*` bands for 2014).
- **19 cells with 1–4% cropland** fell outside the main 173 export rectangles. They are covered by the 16 patch rectangles r173–r188, so every cell with ≥1% cropland in any GLAD map year is exported.
- **Sample counts (event screen)** now use the corrected 5 km shares: `python code/grid_event_screen.py` then `python code/grid_screen_tables.py`. For the main design (window 1 before / 2 after, footprint ≤75% of the country, both statuses inside cropland, ≥10 cropland control cells of each status) the count is 240 events in 51 countries; 82 of them in 2011–2018.
- **October 2022 MODIS gap.** Terra MODIS acquired no data from 10 to 22 October 2022 (orbit lowering). In the 2022 file, the 30 September composite covers only days 273–283 and the 16 October composite only days 296–304, with about 2% and 6% fewer cells with EVI than usual (`docs/grid_qa_report.md`, Section 5.12). For events whose window includes autumn 2022, check whether these two dates matter (e.g. as a peak-season date), and consider a robustness check without them. The cropland maps also change by year: 2022 carries only `c2019_*` bands.
- **Visual checks of the stitched files:** `code/check_stitched_grid.ipynb` (helpers `code/grid_checks.py`: `StitchedFile` reads one band, window or point; the files are pixel-interleaved, so read many dates at once, e.g. `StitchedFile.annual()` or `series(var, window)`, rather than band by band).
- **Thresholds and group status:** the cutoffs in Section 1 are a starting point only. Don't fix them until retention by group status has been checked.
