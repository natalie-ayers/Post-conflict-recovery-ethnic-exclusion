# Quality assurance: global 5 km MODIS grid, Terra 2014

**Status:** complete for Terra 2014 (2026-12-11), Terra 2015 (2026-12-12; Section 5.5), Terra 2016 (2026-12-12; Section 5.6), Terra 2017 (2026-12-13; Section 5.7), Terra 2018 (2026-12-13; Section 5.8), Terra 2019 (2026-12-15; Section 5.9), Terra 2020 (2026-12-16; Section 5.10), Terra 2021 (2026-12-16; Section 5.11) and Terra 2022 (2026-12-17; Section 5.12; 115 bands, c2019 only). Covers the code checks run before the global export and the QA of all 189 export rectangles (173 planned + 16 patch rectangles) and of the stitched file.

**Product checked:** `grid_modis_terra_2014_comb_fix`. MOD13Q1 (Terra, collection 6.1) for 2014 is averaged in Google Earth Engine (EE) onto a fixed 5 km equal-area grid (EPSG:6933, 6,948 × 2,937 cells). It is exported as 173 rectangles that together cover every 64 × 64-cell piece of the grid with at least 1% cropland in any GLAD map year. Each rectangle is a GeoTIFF with 23 dates × 7 bands = 161 bands:

| Band | Meaning | Stored as |
|---|---|---|
| `evi` | Mean EVI over the cell's good-quality 250 m pixels (cloud, snow and ice removed) | EVI × 10⁴ |
| `good_pct` | % of the cell's land pixels that are good quality on that date | whole % |
| `doy` | Mean acquisition day of the good pixels (days of the next year continue past 365) | day |
| `c2011_evi_cropw`, `c2015_evi_cropw` | Cropland-weighted mean EVI: Σ(EVI × cropland share) / Σ(cropland share) over good pixels, using GLAD cropland 2011 or 2015 | EVI × 10⁴ |
| `c2011_cropw_sum`, `c2015_cropw_sum` | Effective cropland pixels behind the weighted mean, as a share of the whole cell × 466 pixels | pixels × 10 |

No data is −32768 in every band.

---

## 1. Summary

| Area | Result |
|---|---|
| Grid placement | Exact. Every file sits on its planned rows and columns. Values match native 250 m pixels averaged over each cell's polygon to within EVI 0.0003, including cells at the 180° meridian and in far-north Greenland. |
| EVI, good_pct, doy | Pass. All values in range. Seasonality follows each hemisphere's growing season. Every doy falls inside its composite's 16-day window. |
| Cropland bands | Pass after two fixes (Section 3). The weights match the cropland map at zero shift (r = 0.96–0.999 per rectangle) and match an exact area calculation to 0.007 pp on average. |
| No data | Pass after one fix. Masked cells are −32768, not 0. The remaining exact zeros are real EVI values: they occur about as often as −1 and +1. |
| Tiling and seams | Pass. There are no seams at the 64-cell compute-piece boundaries or across the 124 rectangle edges checked so far (median edge/inside jump ratio 1.00, maximum 1.33). Four piece-boundary flags were checked and are false positives (Section 5.1, F). |
| Reproducibility | Where production rectangles overlap the independent Kenya test export (r087, r093, r098, r105), `evi` and `good_pct` are 100% identical. `doy` differs only on 2014-12-19, exactly where the year-wrap fix (bug 4) changed it, because the Kenya test predates that fix. |
| Stitching | Exact. 0 of 4.1 million values differ between the stitched file and the source rectangles. |
| Local cropland reference | **Bug found and fixed** (Section 4). The old local 5 km cropland shares were wrong by up to ~26 pp in places. The EE exports were not affected, but local layers built from them were. |

Four bugs were found and fixed in the EE export code before the production run, and one in the local reference layers during this QA. Everything in the current production files passes.

---

## 2. Checks before any production export

These ran on small interactive requests or tiny test exports, at almost no EECU cost.

**2.1 Dataset availability (2026-12-08).** All inputs exist with the expected bands:
- MOD13Q1: 616 images, 2000-02-18 to 2026-11-17.
- MYD13Q1: 561 images from 2002-07-04.
- All five GLAD cropland maps (2003, 2007, 2011, 2015, 2019).
- Composite counts: 23 per year for Terra and Aqua (partial in the first year of each), so no missing composite is mistaken for cloud.

**2.2 Spot values (2026-12-09).** Hand-checked cells behave as expected:
- Iowa in July: EVI 0.65, 98% cropland.
- Amazon: no cropland, so the cropland bands are empty.
- Ocean: empty.
- Lagos in July: fully cloudy, so no EVI.
- Ethiopia (39.5°E, 9°N): EVI about 0.10–0.15 from January to July, peaking at 0.55 in mid-September, with the cropland mean below the all-land mean in the dry season and above it at the peak.

**2.3 Grid alignment vs native pixels (2026-12-09).** 124 cells were tested, 78 of them with EVI, including coastal cells, far-north Greenland (row 10) and both sides of the 180° meridian (columns 0 and 6946). For each cell, native 250 m MODIS was averaged over the cell polygon built locally from the grid formula and compared with the gridded value.
- Data/no-data agreement: 100% in every band.
- Largest difference: EVI 0.0003 (2.8 stored units). good_pct and cropland percentages agreed within 0.5 pp, cropw_sum within 0.7 pixels.
- A one-cell shift would change EVI by hundreds to thousands of units, so placement is exact. The leftover differences come from partial pixels at cell edges.

**2.4 Band order.** Band labels are checked against the date list in every export; a task stops if they disagree. Drive GeoTIFFs lose band names, so each export's band list is saved locally (`band_index/<task>.json`).

**2.5 Polar edge (2026-12-09).** The first test exports failed because the region reached the projection's polar edge, where EE touches row −1, which has no valid coordinates.
- Fix: exports cover grid rows 5–2738 (about 85°N to 60°S) and leave out the last column, a sliver at 180°.
- Effect on results: none. No event or cropland falls outside these rows.

**2.6 Cropland weight definition (2026-12-09).** A coastal transect showed `cropw_sum` coming out at about 0 or 1 per cell: EE's area-weighted *sum* is not a pixel count.
- Fix: an area-weighted *mean* over the whole cell (water, no-data and cloudy pixels count as 0) × 466 pixels.
- In the same check, the cropland measures had mixed bases (share of land vs share of cell). All cropland measures are now shares of the whole cell.
- After the fix, Netherlands coast cell (70% land): cropland share 50.9% vs cropw_sum 50.9%. Iowa: 94.7% vs 94.6%.
- Nothing had been exported yet.

**2.7 Weighted vs thresholded cropland EVI (2026-12-09).** This test decided which cropland measure to keep, using fragmented smallholder cells in Rwanda and Nepal at 20–40% cropland.
- Masked (50% pixel threshold) vs weighted cropland: the masked version keeps 55–67% of the weighted share in Rwanda and 72–84% in Nepal.
- EVI: the two methods differed by at most 0.02 on any date.
- Conclusion: thresholding mainly costs sample size in fragmented areas, and the weighted measure keeps it. The weighted measure became the only cropland band.

**2.8 Local cropland aggregation, 30 m → 250 m (2026-12-09).** GLAD 30 m cropland was aggregated locally to the MODIS 250 m grid (`glad_to_modis250.py`).
- In Kenya, it agreed with EE's own aggregation to a median 0.17 pp.
- Corner and pixel size are exactly the MODIS grid.
- The global 2019 cropland area is 12.2 M km², against GLAD's published ~12.4 M km².
- After upload, the EE assets are pixel-for-pixel equal to the local files at Kenya, India and Iowa.

**2.9 One-pass vs per-quantity averaging (2026-12-09).** Both versions were compared on all bands, 2 dates and 1,600 cells each. They were identical, including which cells are masked.

**2.10 High latitudes and dateline (2026-12-09).** Interactive samples from Chukotka, Alaska, Yakutia, northern Canada (65–68°N near ±180°) and Fiji ran without errors. Every cell without EVI had zero good pixels.

---

## 3. Bugs found in the EE export code (all fixed before production)

| # | Bug | How it was found | Fix | Verification | Outputs affected |
|---|---|---|---|---|---|
| 1 | **Cropland asset projection (first form).** The cropland assets carried their own sinusoidal WKT rather than MODIS's, so weights and EVI pixels were misaligned within each cell. | Comparing weighted bands with exact native-pixel values: mean error ~165 EVI units in partly cloudy cells, some above every input pixel | First `reproject`. Replaced by putting the MODIS image first in the product, which sets the output grid; `reproject` caused global failures (cost guide) | Mean error dropped to ~16 (cell-edge noise). Operand-order version identical in 1,090 cells | Kenya test files only |
| 2 | **No data written as 0.** EE ignored the export `noData` option, so masked cells came out as 0. | The QA notebook showed ~606,000 zero cell-dates in evi_cropw (no cropland) and ~64,000 in evi/doy (cloud or water) | `unmask(−32768)` before export | Tiny coastal export: 0 exact zeros, water blank in every band. Notebook integrity check added | All files before commit 625002b |
| 3 | **Cropland weights shifted north/south.** The uploaded assets' WKT has an "unknown" datum, and EE shifted it relative to MODIS's. The shift grows with latitude: ~0.5 km in Kenya (which is why the Kenya tests looked fine), 10–25 km at mid-latitudes. | The QA script's shift check: weights matched GLAD best after moving 2–4 rows | Relabel the projection (`changeProj`), no resampling | Interactive: 100% pixel-equal to the local files in Hungary, Kansas, Brazil, Kenya and Siberia. Re-export of 4 rectangles: r = 0.992–0.997 at zero shift (was 0.62) | Cropland bands of every export before commit e7da859 (10 test rectangles, Kenya tests). Unmasked bands unaffected |
| 4 | **doy across the new year.** The last composite (2014-12-19) mixes Dec 19–31 with Jan 1–3, so mean days such as (360 + 2)/2 were meaningless. | Range check: doy outside its composite's window in up to ~34,000 cells per rectangle | Days before the composite start get the year length added (Jan 1 → 366) | Every doy now within 0–16 days of its composite start | doy on 2014-12-19 only |

Two further results from the 10-rectangle test (2026-12-10):
- **Exact zeros in EVI are real.** Across 10 rectangles, raw value 0 occurs 894 times, against 660–998 times for each of −2, −1, +1 and +2, mostly over water edges and bare ground in clear cells. A no-data leak would produce tens of thousands of zeros, concentrated in cloudy cells.
- **The fix changed only what it should.** In the re-exported rectangles (r020, r077), `evi` and `good_pct` are 100% identical to the earlier export, doy differs only on 2014-12-19, and cropland bands differ in about half the cells at 42°N and about 18% at 12°N, matching the latitude pattern of bug 3.

---

## 4. Bug found in the local cropland reference (fixed during this QA)

**Symptom.** The rectangle QA flagged six rectangles in the US Plains, Mexico and the US Midwest. They had 16,000–33,000 cell-dates where EE assigned cropland weight above 1% of the cell, but the local 5 km map (`crop_max_5km`) said 0%.

**Diagnosis.** The two sides disagreed, so neither could be assumed right. I computed the exact cropland share of every cell in a 30 × 60-cell window by supersampling. The 250 m cropland layer was sampled at 100 m points over each 5 km cell; the grid is equal-area, so equal point weights are exact area weights. Results:

| Window | EE `cropw_sum` vs exact | Old local share vs exact |
|---|---|---|
| Texas/New Mexico (36°N, 106°W) | mean error 0.007 pp, max 0.99, r = 0.9998 | mean 0.18 pp, **max 20.6**, r = 0.898 |

**EE was right; the local reference was wrong.** The local layer had been built with `gdalwarp -r average` straight from 250 m to 5 km. GDAL's average uses the bounding box of each output cell's footprint in the source projection. The MODIS sinusoidal grid is sheared relative to the equal-area grid by about |longitude| × sin(latitude) (about 45° in Texas, much more in Siberia and Canada). There the bounding box covers parts of neighbouring cells. Cropland was moved between neighbours, not lost: the global total changed by 0.03%.

**Fix.** `make_crop_cells.py` now samples the 250 m layer at 125 m points on the 5 km grid (40 × 40 per cell, nearest pixel) and averages them. Tested against the exact calculation in five windows:

| Window | Old: mean / max error (pp), r | New: mean / max error (pp), r |
|---|---|---|
| r027 Texas/New Mexico | 0.18 / 20.6, 0.898 | 0.010 / 0.86, 0.9997 |
| r014 US Midwest | 0.59 / 25.7, 0.926 | 0.032 / 1.25, 0.9998 |
| r012 Russia/Kazakhstan, 53°N | 2.85 / 13.9, 0.991 | 0.37 / 1.87, 0.9999 |
| r062 Arabian Peninsula (low shear) | 0.07 / 6.0, 0.999 | 0.008 / 0.90, 1.0000 |
| r065 Thailand | 1.89 / 18.1, 0.993 | 0.12 / 1.27, 1.0000 |

**How big the old error was, by shear** (all cells with any cropland):

| Shear (\|lon\| in rad × sin\|lat\|) | Cells | Mean \|old − new\| | Cells off by >5 pp |
|---|---|---|---|
| 0–0.2 | 509,429 | 0.39 pp | 0.3% |
| 0.2–0.5 | 452,353 | 1.73 pp | 9.2% |
| 0.5–1 | 599,723 | 2.90 pp | 19.7% |
| 1–2 | 410,753 | 4.17 pp | 30.0% |

**What it affects:**
- **EE exports: not affected.** EE does its own exact area averaging. The 2015-map rectangles that differed from the old reference all pass against the new one: shift 0, no weight in zero-cropland cells.
- **Which cells were exported:** the export plan was built from the old `crop_max_5km`. With the corrected layer, only 19 cells with ≥1% cropland fell outside the 173 rectangles, each with at most 4% cropland, about 0.00006% of all cropland. They are single cells in 16 separate places (Siberia, Ladakh, Kazakhstan, northern and central Australia, Fiji and a few others; the only neighbours are a pair in Australia and three cells in Fiji). No cell with ≥5% cropland is missed, and none can pass the 25% analysis rule. To keep the set complete anyway, for robustness runs without the cropland threshold, `grid_pieces.py patch` added 16 small rectangles around them (r173–r188, about 0.001 EECU-h by the cost model) to the plan. They were exported with the rest of 2014.
- **The ≥25% cropland classification:** under the corrected layer, 23,805 cells switch from non-cropland to cropland and 28,024 the other way, out of about 679,000 (about 7.6%, concentrated at high shear), compared with the *old* 5 km layer. **No event screen or sample count used the old layer.** The early screens used GLAD's own 3 km product, which is on a latitude/longitude grid with no shear relative to EPSG:6933, so it wasn't affected. The 3 km layer agrees with the corrected 5 km shares at r = 0.997–0.998 at every shear level (old layer: down to 0.981), and the ≥25% flag agrees in 98.6% of cells. Only the export plan, the QA reference and the QA notebook used the old layer, and all three have been checked or rerun. The event screen has also been rerun with the corrected 5 km shares (`code/grid_event_screen.py`, `code/grid_screen_tables.py`). Per-event cropland cell counts agree with the 3 km version at r = 1.000, with totals 0.1–0.4% lower. The main design count (window 1 before / 2 after, footprint ≤75% of the country, both statuses inside cropland, ≥10 cropland control cells of each status) is 240 events in 51 countries, against 239 (51) with the 3 km layer. The 3 km rerun reproduces the original screen tables exactly.
- **The EE asset `glad_modis250/crop_max_5km`** is stale. It is only used with `--min-crop-pct > 0`, which the production runs don't use; it should be re-uploaded to avoid accidental use. The 250 m `cropfrac_*` assets that every export reads are unaffected: they were built locally with an exact 30 m → 250 m aggregation, and check 2.8 shows they match EE's own aggregation.
- The old files are kept in `data/cropland/GLAD-modis250/old_gdalwarp_average/`.

---

## 5. QA of the production rectangles (all 189)

Two scripts run over every downloaded rectangle: `code/qa_rect_exports.py` (checks A–I) and `code/qa_grid_extra.py` (checks J–N). Results below are for all 189 rectangles (final run 2026-12-11; an earlier run on 154 gave the same results for those). The first batch (r000–r079) covered the northern part of the plan, from about 70°N down to 10°N. The second batch adds the tropics and most of the Southern Hemisphere: Central and South America, sub-Saharan Africa, South and Southeast Asia, Australia and the Pacific (cells down to 40°S). The last 35 add the rest of the Southern Hemisphere (southern Australia, New Zealand, Patagonia), the dateline rectangles and the 16 patch rectangles, most of them a single cell. Every number below is for all 189 unless it says otherwise.

### 5.1 Per-rectangle checks (A–I): all 189 pass

| Check | What it tests | Result |
|---|---|---|
| A Structure | CRS, cell size, origin at the plan's row/column, shape, 161 bands, int16, one file per rectangle | 189/189 OK |
| B Coverage | Land cells (GADM land mask `land_5km.tif`) with EVI on at least one date; values over ocean | 176 of 187 rectangles with land at ≥99% of land cells (r183 and r184 are single ocean cells). The 11 below that (85–99%) are ice or water: Greenland's ice sheet and Iceland's glaciers (r000 85%, r004 94%), the Southern Patagonian ice fields and Tierra del Fuego (r169, r171 96%, r172), the Caspian Sea, which the GADM mask counts as land (r017, r020, r025), the Amazon estuary (r097), and one or a few island cells (r131 Fiji, r159 New Zealand). In the Caspian and Amazon cases MODIS has no land pixels at all (good_pct missing all year). None of these cells have cropland. Over ocean, `cropw_sum` is 0 rather than no data (a sum of zero weight), and EVI appears in about 3–5% of ocean cells, almost all directly next to the coastline, where a mostly-ocean cell holds some land pixels. **Correction:** the 80-rectangle draft said "99.3–100%" and "every ocean cell has no data"; both were misreadings of the script output, which was the same then as now |
| C No data | Exact zeros in evi and evi_cropw. EVI missing when no pixel is good | Zeros ≤ 0.11% of values (real values, Section 3). The highest shares are in rectangles with few valid values: r159, 60 land cells off northern New Zealand, is flagged for 3 zeros in 2,625 values, against 1 each at raw −2, −1, +1 and +2 |
| D Ranges | EVI in [−0.2, 1]; good_pct 0–100; doy within 0–16 days of its composite start; cropw_sum 0–466 | 0 values out of range in any rectangle |
| E Cropland | Shift check vs the 5 km map; weight in cells with no cropland; correlation of the clearest date's cropw_sum/466 with the cropland share; 2011 vs 2015 map | Best match at zero shift in every rectangle large enough to test. No weight above 1% of a cell without cropland. r = 0.96–1.00 (lower values only in rectangles with very little cropland). 2011 vs 2015 evi_cropw: median absolute difference ≤ 0.04 in every rectangle (≤ 0.02 in all but the 2 × 2-cell patch r187); r ≥ 0.95 in 160 of 181, 0.65–0.95 in the other 21, which have little cropland or a narrow EVI range, so small differences weigh heavily (e.g. r042, central Algerian Sahara, oasis and pivot irrigation). **Correction:** the draft said r ≥ 0.97; the lowest value (r042, 0.82) was already in the first 80 |
| F Tiling | EVI jumps across the 64-cell compute-piece boundaries vs elsewhere | 185/189 at ratio ≤ 1.5 (patch rectangles too small to test). Four flags are **false positives**: r062 (Arabian Peninsula/Red Sea, ratio 1.57), r073 (Central America coast, 1.97), r091 (Colombia, Pacific coast and Andes to the Llanos, 1.50) and r097 (Amazon mouth, 3.18, from only 57 boundary cells). Per date, the jump across the boundary roughly equals the jump one column inside (median ratio 1.09 for r091, 1.18 for r097), and the boundary columns rank at the 32nd–85th percentile of all column pairs. Each of these rectangles has a steep east–west gradient (desert to highlands, coastline, estuary) |
| G Seasonality | Mean land EVI by month | Northern growing seasons peak June–August. Sahara flat at ~0.08. Tropical rectangles flat or bimodal as expected |
| H Seams between rectangles | EVI jumps along every shared rectangle edge vs just inside | See M (pooled) |
| I Overlap with an independent export | r087, r093, r098, r105 vs the Kenya test export (8–128 × 156 shared cells) | `evi` and `good_pct` 100% identical. `doy` identical except on 2014-12-19 (1.5–3.1% of doy values, flagged). Every differing value is on that date: the old file has meaningless means across the new year (1–363), the new file has values inside the composite window (353–368). This is exactly the bug-4 fix; the Kenya test predates it |

### 5.2 Cross-band and large-area checks (J–N)

| Check | Result |
|---|---|
| J1 EVI vs good_pct | 0 cell-dates with good pixels but no EVI. 359,885 of 89.2M EVI values (0.4%) have good_pct stored as 0. Those cells have under 0.5% good pixels (1–2 pixels), and good_pct is stored as a whole percent. Never missing. |
| J2 evi_cropw vs cropw_sum | 0 cell-dates with weight but no evi_cropw. 2.73M of 77.5M (3.5%) have cropw_sum stored as 0, meaning under 0.05 effective pixels (stored × 10, rounded). |
| J3 Weight within clear pixels | 14,382 of 74.8M cell-dates (0.02%) exceed good_pct × 466 by at most 2.4 pixels, the size of good_pct's rounding (0.5% × 466 = 2.3). |
| J4 Weight within cell cropland | 0.2% (140,802 of 74.8M) exceed the cell's cropland share (with a 2 pp + 2 pixel tolerance; at 80 rectangles the largest excess was 2.55 pp), which is the residual error of the local reference. |
| K Pure cropland cells | Where a cell is ≥95% cropland and ≥95% clear, evi_cropw should equal evi. 1,324,105 cell-dates: mean difference 0.0011; none over 0.05. |
| L Repeated dates | No two dates identical in any rectangle. |
| M Seams between rectangles | All 139 shared edges with ≥50 cells: edge/inside jump ratio median 1.00 (10th–90th percentile 0.83–1.15, maximum 1.33). None over 1.5. |
| N Clear sky by latitude | Mean clear dates out of 23: 6.8 at 70–80°N, 14.2 at 60–70°N, 16.8 at 50–60°N, 19.5 at 40–50°N, 22.3 at 20–40°N, 22.5 at 10–20°N, 21.8 at 0–10°N, 21.6 at 0–10°S, 22.6 at 10–20°S, 23.0 at 20–30°S, 22.9 at 30–40°S, 22.2 at 40–50°S, 20.3 at 50–60°S (Patagonia; 2.2% of land cells never clear, the ice fields). Cells with no clear date all year: ≤0.72% of land cells below 70°N (the 40–50°N band, much of it the Caspian Sea, see B), ≤0.05% between 30°N and 30°S. Fewer than 6 clear dates: ≤0.1% of land cells in the tropics. The equatorial belt is slightly cloudier than the subtropics, as expected, but far less than the draft anticipated, because a 5 km cell needs only some clear pixels in a 16-day composite to count. |

**Implication for analysis.** Values resting on very few pixels exist (J1, J2), so set minimums on `good_pct` and `cropw_sum` before using a cell-date. See `docs/analysis_notes.md` for retention at each threshold and how to choose one.

### 5.3 Stitching

`code/stitch_grid_year.py` builds one virtual raster (VRT) over the whole grid from the rectangle files, plus a mask `_inplan.tif` (1 = inside a plan rectangle). With the mask, "never exported" can be told apart from "exported, but no clear observation all year". Before stitching it checks:
- every plan rectangle is present exactly once;
- band lists are identical;
- each file sits at its planned rows and columns;
- no two rectangles overlap.

After stitching, it reads values back through the VRT. On the first 80 rectangles: 0 of 4,121,600 values differ from the source files, and 300 of 300 sampled outside-plan cells are no data.

**Full 2014 stitch (2026-12-11).** All 189 rectangles pass the pre-checks. Read-back: 0 of 8,929,060 values differ; 300 of 300 outside-plan cells are no data. The plan mask covers 5,720,660 of 20,406,276 grid cells and **every one of the 1,602,576 cells with ≥1% cropland** in the corrected `crop_max_5km` (0 outside). Output: `stitched/grid_modis_terra_2014_comb_fix.tif`, 0.57 GB (DEFLATE, tiled), and the VRT, which reads the rectangles in `raw/2014/`. Writing the GeoTIFF took about 33 minutes on the Windows drive.

### 5.4 Final checklist

- [x] Checks A–N on all 189 rectangles (2026-12-11): all pass; every flag explained above.
- [x] Seams across all 139 neighbour edges (M).
- [x] Overlap with the independent Kenya export (I): identical except the expected doy change.
- [x] Clear sky (N) in the tropics and the Southern Hemisphere.
- [x] Full stitch with `--tif`; plan mask covers every cell with ≥1% cropland.
- [ ] Optional: share of in-plan land cells never clear all year, by region (B already shows these are ice, the Caspian and estuaries).

### 5.5 Terra 2015 (2026-12-12)

Same plan (189 rectangles), code and bands as 2014. EE cost: 108.3 EECU-h actual vs 119.1 estimated (0.91x). Checks A–N were rerun on all 189 rectangles; the 2014 run was repeated locally the same day for a direct comparison.

| Check | 2015 result |
|---|---|
| A, B, D, E, G, L | All pass, as in 2014. |
| C No data | One new flag: r161 (a small patch rectangle) has 1 exact zero in 597 values; same situation as r159 in 2014. |
| F Tiling | Seven flags, all **false positives**. r062, r073, r091 and r097 flag as in 2014 (1.52–3.35). Three new flags were already near the threshold in 2014: r041 1.25 → 1.79, r052 1.28 → 1.68, r134 1.47 → 1.73. For r052 and r134 the boundary column pairs rank at the 40th–85th percentile of all column pairs and the per-date boundary / one-column-inside ratio is 0.93–1.07. r041 is the Atlantic coast of Western Sahara (25–28°N): the only boundary with data has 25 desert cells (EVI ~0.08), and its jump (0.008) equals the jump at several non-boundary columns (0.008–0.009); the ratio is high only because both medians are tiny. |
| I Overlap | Not applicable (the independent Kenya export exists only for 2014). |
| J | 352,912 EVI values with good_pct stored as 0 (2014: 359,885); 2.74M evi_cropw with cropw_sum stored as 0 (2.73M); 12,921 cell-dates exceed good_pct × 466 (14,382); 141,034 exceed cell cropland share (140,802). Never missing in the other direction. |
| K | 1,347,539 pure cropland cell-dates: mean difference 0.0012; none over 0.05. |
| M Seams | 139 edges: median 1.02 (p10–p90 0.84–1.17). One edge over 1.5: r091 / r096 (Colombia, 128 cells, 1.72; 2014 below 1.3). **False positive:** the edge row pair ranks at the 66th percentile of the 127 row pairs in the shared column strip, and the per-date edge / neighbouring-row ratio is 1.02 (range 0.85–1.27). The "inside" reference row happens to be unusually smooth in 2015 (0.0100 vs 0.012–0.016 for nearby rows). |
| N Clear sky | Within ~0.5 clear dates of 2014 in every latitude band (e.g. 7.0 at 70–80°N, 17.2 at 50–60°N, 22.6 at 10–20°N, 19.3 at 50–60°S). |

**Stitch.** All 189 rectangles pass the pre-checks. Read-back: 0 of 8,929,060 values differ; 300 of 300 outside-plan cells are no data; 5,720,660 cells in plan (same plan mask as 2014). Output: `stitched/grid_modis_terra_2015_comb_fix.tif`, 0.57 GB, 161 bands. Because the script's read-back goes through the VRT, the GeoTIFF was also checked exhaustively without the VRT: every value of all 189 source rectangles (all 161 bands, 921,026,260 values) equals the GeoTIFF, the rectangle footprints equal the plan mask (5,720,660 cells), and all 336 blocks × 161 bands read without error with every outside-plan value no data. (A missing block would read back as no data, so the outside-plan check alone could not detect one; the rectangle comparison covers every in-plan cell.) Writing the GeoTIFF to the Windows drive took about 52 minutes of awake time (about 42 min before a laptop hibernate, 320 MB written; the last 253 MB in about 10 min after resume, flushed from `gdal_translate`'s in-memory block cache; 2014 took 33 min); for later years, consider writing the GeoTIFF to the Linux disk and copying it.

### 5.6 Terra 2016 (2026-12-12)

Same plan (189 rectangles), code and bands as 2014 and 2015. EE cost: 100.7 EECU-h actual vs 119.1 estimated (0.85x). Checks A–N were run on all 189 rectangles.

| Check | 2016 result |
|---|---|
| A, B, D, E, G, L | All pass, as in 2014 and 2015. |
| C No data | r161 again has 1 exact zero (a small patch rectangle), as in 2015. |
| F Tiling | Seven flags, all **false positives**. r062, r073, r097 and r134 flag as in 2015 (1.64–2.63); r041, r052 and r091 no longer flag. Three new flags, followed up in all three years with `qa_flag_followup.py tiling`: **r000** (Iceland, 1.64): only 2–20 cells per boundary; boundary column pairs at the 16th–81st percentile (2014: 2nd–89th; 2015: 7th–86th), per-date boundary / one-inside ratio 0.77 (2014 0.87, 2015 1.01). **r054** (southern Arabian Peninsula, 1.56): 64 cells per boundary, 29th–80th percentile (similar in 2014 and 2015), per-date ratio 1.11 (1.06, 1.00). **r165** (Bass Strait coast, 2.22): 3 and 20 cells per boundary, 4th and 93rd percentile (2014 12th/53rd, 2015 10th/55th), per-date ratio 1.17 (1.37, 1.12). No boundary ranks at the top in any year, and the per-date ratios stay near 1. |
| I Overlap | Not applicable (the independent Kenya export exists only for 2014). |
| J | 359,833 EVI values with good_pct stored as 0 (2015: 352,912); 2.72M evi_cropw with cropw_sum stored as 0 (2.74M); 14,924 cell-dates exceed good_pct × 466 (12,921); 140,276 exceed cell cropland share (141,034). Never missing in the other direction. |
| K | 1,326,328 pure cropland cell-dates: mean difference 0.0012; none over 0.05. |
| M Seams | 139 edges: median 1.00 (p10–p90 0.85–1.20), script maximum 1.51. One edge over 1.5 from the H lines (n ≥ 50): r008 / r012 (northern Scotland, 71 cells, 1.55; 2014 and 2015 below 1.5). **False positive:** the edge row pair ranks at the 73rd percentile of the 122 row pairs in the shared column strip (2014 59th, 2015 64th), and the per-date edge / neighbouring-row ratio is 1.04 (range 0.73–1.69). The "inside" reference row is unusually smooth (0.0273 vs 0.030–0.053 for nearby rows). **Correction (2026-12-15):** the edge over 1.5 on the script's own measure (M) is not r008 / r012 but **r163 / r168** (New Zealand, Cook Strait at 41.4°S, 57 cells, 1.509); r008 / r012 is over 1.5 only on the H measure. The script could not name edges when 2016 was checked; the stage-log re-run on 2026-12-15 found it. Follow-up (`qa_flag_followup.py seam --pair r163,r168`, 2014–2019): the edge row pair ranks at the 60th percentile of the 180 row pairs in the shared column strip (2014–2019: 24th, 25th, 60th, 48th, 25th, 28th), and the per-date edge / neighbouring-row ratio is 1.04 (range 0.71–1.27). **False positive**: the edge jump (0.0361) is within the range of the nearby row pairs (0.025–0.045); the ratio exceeds 1.5 because the "inside" reference row pair (0.0272) is among the smoothest of them. |
| N Clear sky | Close to 2015 in every latitude band (e.g. 7.9 at 70–80°N, 16.5 at 50–60°N, 22.4 at 10–20°N, 21.2 at 50–60°S; 2015: 7.0, 17.2, 22.6, 19.3). The largest change is the small southernmost band (5,486 cells). |

**Stitch.** All 189 rectangles pass the pre-checks. Read-back: 0 of 8,929,060 values differ; 300 of 300 outside-plan cells are no data; 5,720,660 cells in plan (same plan mask as 2014 and 2015). Output: `stitched/grid_modis_terra_2016_comb_fix.tif`, 0.57 GB, 161 bands. `verify_stitched_tif.py`: every value of all 189 source rectangles (921,026,260 values) equals the GeoTIFF, the rectangle footprints equal the plan mask, and all 336 blocks × 161 bands read without error with every outside-plan value no data. Writing the GeoTIFF took about 33 minutes.

### 5.7 Terra 2017 (2026-12-13)

Same plan (189 rectangles), code and bands as 2014–2016. EE cost: 100.7 EECU-h actual vs 119.1 estimated (0.85x), the same as 2016; no task failed. Wall time 5.3 h (2016: 9.7 h), because EE ran up to 7 tasks at once (2016: 4); the cost per task did not change. Checks A–N were run on all 189 rectangles.

| Check | 2017 result |
|---|---|
| A, B, D, E, G, L | All pass, as in 2014–2016. |
| C No data | r161 no longer has an exact zero. New: **r032** has 2 exact zeros of 1,272 valid EVI values. r032 is almost all ocean (32 land cells) and its EVI ranges down to −0.005, so values of exactly 0 are expected real values, as found for the stray zeros in 2014. |
| F Tiling | Six flags, all **false positives**. r062, r073, r097 and r134 flag as in earlier years (1.63–3.09); r000, r054 and r165 no longer flag. Two new flags, both at the 1.50 threshold, followed up for 2014–2017 with `qa_flag_followup.py tiling`: **r089** (southern Thailand and the Malay Peninsula, 92–108°E, 5–7°N): 13 and 44 cells per boundary; boundary column pairs at the 82nd and 66th percentile (2014 77th/30th, 2015 79th/48th, 2016 88th/43rd), per-date boundary / one-inside ratio 0.98 (1.19, 1.17, 1.29). **r143** (central Queensland, 142–152°E, 21–24°S): 64 cells per boundary, 76th and 71st percentile (2014 44th/77th, 2015 32nd/55th, 2016 53rd/72nd), per-date ratio 1.32 (1.02, 1.01, 1.11). No boundary ranks at the top, and the pattern is the same in every year. |
| I Overlap | Not applicable (the independent Kenya export exists only for 2014). |
| J | 376,257 EVI values with good_pct stored as 0 (2016: 359,833); 2.73M evi_cropw with cropw_sum stored as 0 (2.72M); 13,906 cell-dates exceed good_pct × 466 (14,924); 138,359 exceed cell cropland share (140,276). Never missing in the other direction. |
| K | 1,355,752 pure cropland cell-dates: mean difference 0.0012; none over 0.05. |
| M Seams | 139 edges: median 1.00 (p10–p90 0.85–1.16), script maximum 1.55. One edge over 1.5 (n ≥ 50) from the H lines: r008 / r012 (northern Scotland, 68 cells, 1.51), the same edge as 2016. **False positive:** the edge row pair ranks at the 81st percentile of the 121 row pairs in the shared column strip (2016: 73rd), and the per-date edge / neighbouring-row ratio is 1.13 (range 0.79–1.49). **Correction (2026-12-15):** as in 2016, the edge over 1.5 on the script's own measure is **r163 / r168** (New Zealand, Cook Strait, 57 cells, 1.549), not r008 / r012 (over 1.5 only on the H measure). Follow-up: the edge row pair ranks at the 48th percentile of 180 row pairs, per-date ratio 1.07 (range 0.87–1.39). **False positive** (see 5.6). |
| N Clear sky | Close to 2016 in every latitude band (e.g. 6.5 at 70–80°N, 17.0 at 50–60°N, 22.4 at 10–20°N, 20.4 at 50–60°S; 2016: 7.9, 16.5, 22.4, 21.2). The largest change is in the 70–80°N band (2,434 cells, 8.3% with no clear date), which has almost no cropland. |

**Stitch.** All 189 rectangles pass the pre-checks. Read-back: 0 of 8,929,060 values differ; 300 of 300 outside-plan cells are no data; 5,720,660 cells in plan (same plan mask as 2014–2016). Output: `stitched/grid_modis_terra_2017_comb_fix.tif`, 0.57 GB, 161 bands. The machine was hibernated while the GeoTIFF was being written; writing resumed afterwards, and the full check below confirms the file is intact. `verify_stitched_tif.py`: every value of all 189 source rectangles (921,026,260 values) equals the GeoTIFF, the rectangle footprints equal the plan mask, and all 336 blocks × 161 bands read without error with every outside-plan value no data.

### 5.8 Terra 2018 (2026-12-13)

Same plan (189 rectangles), code and quantities as 2014–2017. 2018 is the first year whose cropland bands use the **c2015 and c2019** GLAD maps (2014–2017: c2011 and c2015). EE cost: 105.9 EECU-h actual vs 119.1 estimated (0.89x); no task failed; wall time 8.1 h. Checks A–N were run on all 189 rectangles.

| Check | 2018 result |
|---|---|
| A, B, C, D, G, L | All pass. No rectangle has a flagged exact zero. |
| E Cropland | All 189 pass for both c2015 and c2019 (first use of the c2019 bands): no shift against the local 5 km cropland shares, no weight where crop_max = 0 beyond rounding. |
| F Tiling | Six flags, all **false positives**. r062, r073, r097 and r134 flag as in every year (1.59–3.23). **r091** (1.55) flags again after not flagging in 2016–2017: boundary column pair at the 88th percentile (2014–2017: 85th, 83rd, 78th, 50th), per-date boundary / one-inside ratio 1.21 (1.09, 1.31, 1.31, 1.11). One new flag, **r135** (northwestern Australian coast, 118–125°E, 18–21°S, 1.65): 58 cells on its single boundary; 94th percentile in 2018, but 43rd–78th in 2014–2017; per-date ratio 1.12 (2014–2017: 0.91–1.01). The boundary does not rank high in other years and the per-date ratio stays near 1, so this is year-specific variation, not a seam (compare r073, whose second boundary ranks at the 95th–98th percentile every year with per-date ratios 1.24–1.36). r089 and r143 no longer flag. |
| I Overlap | Not applicable (the independent Kenya export exists only for 2014). |
| J | 374,760 EVI values with good_pct stored as 0 (2017: 376,257); 2.24M evi_cropw with cropw_sum stored as 0 (2.73M); 14,528 cell-dates exceed good_pct × 466 (13,906); 141,202 exceed cell cropland share (138,359). Never missing in the other direction. The lower J2 count follows from the change of cropland epochs (c2011 replaced by c2019). |
| K | 1,313,205 pure cropland cell-dates: mean difference 0.0012; none over 0.05. |
| M Seams | 139 edges: median 1.01 (p10–p90 0.84–1.19), maximum 1.52; one edge over 1.5: **r101 / r109** (northern Peru and southern Ecuador coast, 75 cells; the H line rounds it to 1.49). New in 2018. **False positive:** the edge row pair ranks at the 51st percentile of the 191 row pairs in the shared column strip (2014–2017: 2nd, 28th, 39th, 49th), and the per-date edge / neighbouring-row ratio is 1.08 (range 0.68–1.70). As for r008 / r012 in 2016, the "inside" reference row is unusually smooth (0.0150 vs 0.016–0.026 for nearby rows). r008 / r012 is below 1.5 in 2018. |
| N Clear sky | Close to 2017 in every latitude band (e.g. 6.8 at 70–80°N, 16.4 at 50–60°N, 22.3 at 10–20°N, 20.2 at 50–60°S; 2017: 6.5, 17.0, 22.4, 20.4). The 70–80°N band (2,434 cells, almost no cropland) has 12.2% of cells with no clear date (2017: 8.3%). |

**Stitch.** All 189 rectangles pass the pre-checks. Read-back: 0 of 8,929,060 values differ; 300 of 300 outside-plan cells are no data; 5,720,660 cells in plan (same plan mask as 2014–2017). Output: `stitched/grid_modis_terra_2018_comb_fix.tif`, 0.58 GB, 161 bands. The machine slept while the GeoTIFF was being written; writing resumed on wake (about 34 minutes of run time in total). `verify_stitched_tif.py`: every value of all 189 source rectangles (921,026,260 values) equals the GeoTIFF, the rectangle footprints equal the plan mask, and all 336 blocks × 161 bands read without error with every outside-plan value no data.

### 5.9 Terra 2019 (2026-12-15)

Same plan (189 rectangles), code and quantities as 2014–2018, and the same cropland epochs as 2018 (**c2015 and c2019**; 161 bands). EE cost: 118.2 EECU-h actual vs 119.1 estimated (0.99x); no task failed; wall time 12.8 h. Checks A–N were run on all 189 rectangles.

| Check | 2019 result |
|---|---|
| A, B, C, D, G, L | All pass. No rectangle has a flagged exact zero. |
| E Cropland | All 189 pass for both c2015 and c2019: no shift against the local 5 km cropland shares, no weight where crop_max = 0 beyond rounding. |
| F Tiling | Three flags, all **known false positives**: r073 (2.15), r097 (2.70) and r134 (1.80) flag as in every year. r062, which flagged in 2014–2018, is just under the threshold (1.48). r091 and r135 (flagged in 2018) no longer flag. No new flag, so no follow-up was needed. |
| I Overlap | Not applicable (the independent Kenya export exists only for 2014). |
| J | 372,010 EVI values with good_pct stored as 0 (2018: 374,760); 2.25M evi_cropw with cropw_sum stored as 0 (2.24M); 14,026 cell-dates exceed good_pct × 466 (14,528); 142,319 exceed cell cropland share (141,202). Never missing in the other direction. |
| K | 1,310,692 pure cropland cell-dates: mean difference 0.0012; none over 0.05. |
| M Seams | 139 edges: median 0.98 (p10–p90 0.82–1.13), maximum 1.48; **no edge over 1.5** (2018: r101 / r109 at 1.52). |
| N Clear sky | Close to 2018 in every latitude band (e.g. 7.9 at 70–80°N, 17.1 at 50–60°N, 22.4 at 10–20°N, 20.1 at 50–60°S; 2018: 6.8, 16.4, 22.3, 20.2). The 70–80°N band (2,434 cells, almost no cropland) has 6.4% of cells with no clear date (2018: 12.2%). |

**Stitch.** All 189 rectangles pass the pre-checks. Read-back: 0 of 8,929,060 values differ; 300 of 300 outside-plan cells are no data; 5,720,660 cells in plan (same plan mask as 2014–2018). Output: `stitched/grid_modis_terra_2019_comb_fix.tif`, 0.58 GB, 161 bands. `verify_stitched_tif.py`: every value of all 189 source rectangles (921,026,260 values) equals the GeoTIFF, the rectangle footprints equal the plan mask, and all 336 blocks × 161 bands read without error with every outside-plan value no data.

### 5.10 Terra 2020 (2026-12-16)

Same plan (189 rectangles), code and quantities as 2014–2019, and the same cropland epochs as 2018–2019 (**c2015 and c2019**; 161 bands). EE cost: 108.1 EECU-h actual vs 119.1 estimated (0.91x); no task failed; wall time 19.3 h. Checks A–N were run on all 189 rectangles.

| Check | 2020 result |
|---|---|
| A, B, C, D, G, L | All pass. No rectangle has a flagged exact zero. |
| E Cropland | All 189 pass for both c2015 and c2019: no shift against the local 5 km cropland shares, no weight where crop_max = 0 beyond rounding. |
| F Tiling | Four flags, all **known false positives**: r062 (1.69), r073 (2.28), r097 (2.42) and r134 (1.73) flag as in every year (r062 was just under the threshold in 2019). No new flag, so no follow-up was needed. |
| I Overlap | Not applicable (the independent Kenya export exists only for 2014). |
| J | 362,336 EVI values with good_pct stored as 0 (2019: 372,010); 2.27M evi_cropw with cropw_sum stored as 0 (2.25M); 14,670 cell-dates exceed good_pct × 466 (14,026); 144,228 exceed cell cropland share (142,319). Never missing in the other direction. |
| K | 1,327,245 pure cropland cell-dates: mean difference 0.0012; none over 0.05. |
| M Seams | 139 edges: median 0.99 (p10–p90 0.81–1.17), maximum 1.72; **five edges over 1.5** (2014–2019: at most one per year). All five are **false positives**. `qa_flag_followup.py seam` was run for 2014–2020 on each, and in 2020 none of the edge row pairs ranks near the top of its shared column strip, and the per-date edge / neighbouring-row ratio stays near 1 (table below). Three pairs have not flagged before: **r006 / r010** (Yakutia, eastern Siberia, about 60°N, 125–128°E), **r063 / r071** (southern Oman and eastern Yemen, about 17.5°N, 52–55°E) and **r096 / r101** (Ecuador, on the equator, 80.5–77°W). r008 / r012 (Scotland; 2016 via H) and r101 / r109 (2018) flagged in earlier years. As in 2016 and 2018, the "inside" reference row is often unusually smooth (e.g. r006 / r010: 0.0114 against 0.014–0.020 for nearby rows), which raises the ratio without a jump at the edge. r096 / r101 is the highest (81st percentile, per-date 1.27), but 2014–2019 range from the 1st to the 47th percentile with per-date ratios 0.96–1.22, so this is year-specific variation, not a seam. |
| N Clear sky | Close to 2019 in most latitude bands (e.g. 7.4 at 70–80°N, 17.2 at 50–60°N, 22.4 at 10–20°N, 18.7 at 50–60°S; 2019: 7.9, 17.1, 22.4, 20.1). The 70–80°N band (2,434 cells, almost no cropland) has 6.8% of cells with no clear date (2019: 6.4%). |

M follow-up, 2020 (`qa_flag_followup.py seam --years 2014,...,2020`):

| Edge (upper / lower) | Cells | Edge ratio (M) | Percentile of edge row pair, 2020 (2014–2019) | Per-date ratio, median 2020 |
|---|---|---|---|---|
| r006 / r010 | 64 | 1.71 | 43 (3–29) | 0.86 |
| r008 / r012 | 65 | 1.72 | 71 (59–81) | 1.17 |
| r063 / r071 | 60 | 1.61 | 59 (40–55) | 1.14 |
| r096 / r101 | 63 | 1.59 | 81 (1–47) | 1.27 |
| r101 / r109 | 75 | 1.51 | 51 (2–51) | 1.14 |

**Stitch.** All 189 rectangles pass the pre-checks. Read-back: 0 of 8,929,060 values differ; 300 of 300 outside-plan cells are no data; 5,720,660 cells in plan (same plan mask as 2014–2019). Output: `stitched/grid_modis_terra_2020_comb_fix.tif`, 0.59 GB, 161 bands. `verify_stitched_tif.py`: every value of all 189 source rectangles (921,026,260 values) equals the GeoTIFF, the rectangle footprints equal the plan mask, and all 336 blocks × 161 bands read without error with every outside-plan value no data.

### 5.11 Terra 2021 (2026-12-16)

Same plan (189 rectangles), code and quantities as 2014–2020, and the same cropland epochs as 2018–2020 (**c2015 and c2019**; 161 bands). 2021 is the last year that carries c2015: events that use the 2015 map (event years 2016–2019) need data up to two years after the event, so from 2022 the files carry c2019 only (115 bands). EE cost: 121.0 EECU-h actual vs 119.1 estimated (1.02x); no task failed. Checks A–N were run on all 189 rectangles.

| Check | 2021 result |
|---|---|
| A, B, C, D, E, G, L | All pass. No rectangle has a flagged exact zero; cropland bands (c2015, c2019) show no shift against the local 5 km cropland shares. |
| F Tiling | Five flags: the four **known false positives** r062 (1.72), r073 (1.87), r097 (2.79) and r134 (1.75), and one **new flag, r127 (1.72)** (Far North Queensland, Cape York; the piece boundary is column 63, about 145.0°E, 84 cells). Follow-up (`qa_flag_followup.py tiling`, 2014–2021): the boundary column pair ranks at the 71st, 72nd, 58th, 62nd, 69th, 69th, 70th and 77th percentile, and the per-date boundary / one-inside ratio is 0.93–1.06. A real seam would rank near the 100th percentile with a ratio well above 1, so this is a **false positive**. |
| I Overlap | Not applicable (the independent Kenya export exists only for 2014). |
| J | 362,152 EVI values with good_pct stored as 0 (2020: 362,336); 2.26M evi_cropw with cropw_sum stored as 0 (2.27M); 15,864 cell-dates exceed good_pct × 466 (14,670); 143,653 exceed cell cropland share (144,228). Never missing in the other direction. |
| K | 1,316,361 pure cropland cell-dates: mean difference 0.0012; none over 0.05. |
| M Seams | 139 edges: median 1.01 (p10–p90 0.81–1.16), maximum 1.60; **two edges over 1.5**, both **false positives** (table below). **r008 / r012** (Scotland) flagged before (2016 via H, 2020). **r109 / r115** is new: the shared edge at about 7.9°S across northern Peru (80.5–73.9°W, 106 cells). Its edge row pair ranks at the 51st percentile in 2021 (0–42 in 2014–2020) and the per-date ratio is 1.06. As before, the "inside" reference row is unusually smooth (0.0131 against 0.014–0.016 for nearby rows), which raises the ratio without a jump at the edge. |
| N Clear sky | Close to 2020 (e.g. 6.9 at 70–80°N, 16.6 at 50–60°N, 22.5 at 10–20°N, 20.5 at 50–60°S; 2020: 7.4, 17.2, 22.4, 18.7). The 70–80°N band (2,434 cells, almost no cropland) has 4.3% of cells with no clear date (2020: 6.8%). |

M follow-up, 2021 (`qa_flag_followup.py seam --years 2014,...,2021`):

| Edge (upper / lower) | Cells | Edge ratio (M) | Percentile of edge row pair, 2021 (2014–2020) | Per-date ratio, median 2021 (2014–2020) |
|---|---|---|---|---|
| r008 / r012 | 66 | 1.60 | 61 (59–81) | 1.19 (1.02–1.17) |
| r109 / r115 | 106 | 1.52 | 51 (0–42) | 1.06 (1.03–1.19) |

**Stitch.** All 189 rectangles pass the pre-checks. Read-back: 0 of 8,929,060 values differ; 0 of 300 outside-plan cells are not no data; 5,720,660 cells in plan (same plan mask as 2014–2020). Output: `stitched/grid_modis_terra_2021_comb_fix.tif`, 0.58 GB, 161 bands. `verify_stitched_tif.py`: every value of all 189 source rectangles (921,026,260 values) equals the GeoTIFF, the rectangle footprints equal the plan mask, and all 336 blocks × 161 bands read without error with every outside-plan value no data.

### 5.12 Terra 2022 (2026-12-17)

Same plan (189 rectangles), code and quantities as 2014–2021, but with **one cropland epoch, c2019**. Events that use the 2015 map end with event year 2019 and need data only up to 2021, so 2022 has no c2015 bands. Each file therefore has 23 dates × 5 bands = **115 bands**, not 161. EE cost: 79.2 EECU-h actual vs 119.1 estimated (0.67x; the estimate assumed 7 bands); no task failed; wall time 10.1 h. December total (completed tasks only): 971.8 EECU-h of 1,000, so no task ran in restricted mode. Checks A–N were run on all 189 rectangles.

| Check | 2022 result |
|---|---|
| A, B, C, D, E, G, L | All pass. No rectangle has a flagged exact zero; the cropland bands (c2019) show no shift against the local 5 km cropland shares. |
| F Tiling | Four flags, all **known false positives**, which flag every year: r062 (1.86), r073 (2.15), r097 (2.52) and r134 (1.74). No new flag, so no follow-up was needed. |
| I Overlap | Not applicable (the independent Kenya export exists only for 2014). |
| J | 395,859 EVI values with good_pct stored as 0 (2021: 362,152), about 5% above the 2014–2021 range (352,912–376,257). The follow-up below shows that these are rounding cases (stored 0, never missing), and that the excess comes from fewer observations in 2022, mainly the October 2022 MODIS data gap. Never missing in the other direction (good_pct > 0 with EVI missing: 0 of 88,854,932). The cropland counts cover one epoch and so are about half of 2021's two-epoch counts: 908,864 evi_cropw values with cropw_sum stored as 0 (of 40,952,704); 8,589 cell-dates exceed good_pct × 466; 69,452 exceed cell cropland share. Never missing in the other direction. |
| K | 619,149 pure cropland cell-dates (one epoch; 2021: 1,316,361 over two): mean difference 0.0012; none over 0.05. |
| M Seams | 139 edges: median 0.99 (p10–p90 0.80–1.15), maximum 1.48; **no edge over 1.5** (none flagged, so no follow-up). |
| N Clear sky | Close to 2021 (e.g. 7.0 at 70–80°N, 16.6 at 50–60°N, 22.4 at 10–20°N, 20.3 at 50–60°S; 2021: 6.9, 16.6, 22.5, 20.5). The 70–80°N band (2,434 cells, almost no cropland) has 8.2% of cells with no clear date (2021: 4.3%, 2020: 6.8%). |

J follow-up, 2022 (`qa_flag_followup.py goodzero --years 2014,...,2022`; report `qa/goodzero_2014-2022.txt`). good_pct is the rounded share of a cell's land pixels with good QA, so a stored 0 with EVI present means one or two good pixels out of ~466.

| Test | Result |
|---|---|
| (1) Stored 0 or missing | All 395,859 are stored 0. No EVI value in any year 2014–2022 has good_pct missing or outside 0–100, and none has good_pct > 0 with EVI missing. The 2014–2022 counts equal the J counts of each year. |
| (2) Low tail of good_pct | The whole low tail rises together. Per 1,000 EVI values, good_pct 0, 1, 2, 3, 4 and 5 are 1.08–1.10 times the 2014–2021 mean (other years: 0.95–1.03). A larger share of 2022 cell-dates have only a few good pixels; it is not a rounding change at 0. |
| (3) Date, latitude, rectangle | Three dates exceed 1.3 times the usual zeros or fall below 0.97 times the usual EVI-present count. **16 October** has 21,575 zeros (median of 2014–2021: 11,899) and 3.85M EVI-present cell-dates (median 4.09M), lower than any other year. The deficit is worldwide: every latitude band from 60°N to 60°S, and 158 of 189 rectangles. **30 September**: 11,570 zeros (median 8,160), 4.07M EVI-present (median 4.14M); 135 of 189 rectangles. **9 May**: 9,953 zeros (median 7,654), concentrated at 0–30°N (largest deficit r065, Thailand), which looks like weather. No other date stands out, and per rectangle the excess is spread out (the largest is r012, centred near 60°E, 53°N: 31,209 zeros, 2,025 above its highest other year). |
| (4) Clear dates per year | 96.1% of zeros are in cells with 12 or more clear dates in the year (2014–2021: 95.7–96.3%). They are not the polar cells of check N. |
| (5) EVI and observation day | EVI of the zero cell-dates: 1st–99th percentiles −0.076 to 0.728, median 0.203 (2014–2021: medians 0.191–0.213); 6.8% below 0 (6.9–7.9%); the most frequent value (0.0000) is 0.05% of them. All observation days lie inside their composite window, as in every year. |

**Cause: the Terra orbit change of October 2022.** NASA lowered Terra's orbit in October 2022, as part of its exit from the morning constellation; MODIS stopped acquiring data on day 283 (10 October) and returned to normal operations on 22 October, with forward processing from day 296 (23 October) ([NASA Earthdata, "Update: Terra constellation exit maneuvers"](https://www.earthdata.nasa.gov/data/alerts-outages/update-terra-constellation-exit-maneuvers)). Our files show this gap. On the 16 October composite (days 289–304), every cell's mean observation day is at least day 296 (offset from the composite start 7–15; 2014–2021: 0–15). On the 30 September composite (days 273–288), the latest is day 283 (offset 0–10; other years 0–15), and the share of cells observed in the last 6 days of the window falls from 21–25% to 2.7%. With fewer days in the window, fewer cells have enough clear pixels, so more cells end up with one or two. The values themselves look normal (test 5), so these are **not errors**, but two 2022 dates have shorter windows (Section 6). A separate MODIS processing hold from 1 December 2022 (geolocation code for the new orbit) delayed products but did not remove data ([LAADS DAAC alert](https://ladsweb.modaps.eosdis.nasa.gov/alerts-and-issues/171766)); the December composites are normal in our files (zeros 1.04–1.05 times the median).

The QA scripts print NumPy "mean of empty slice" warnings for rectangles or edges with no valid cells (e.g. the 1–2 cell cropland comparisons that give r = nan). The same nan cases appear in the 2021 report. The warnings go to stderr, which the saved reports do not keep, so they were not recorded before.

**Stitch.** All 189 rectangles pass the pre-checks. Read-back: 0 of 6,377,900 values differ; 0 of 300 outside-plan cells are not no data; 5,720,660 cells in plan (same plan mask as 2014–2021). Output: `stitched/grid_modis_terra_2022_comb_fix.tif`, 0.45 GB, 115 bands. `verify_stitched_tif.py`: every value of all 189 source rectangles (657,875,900 values) equals the GeoTIFF, the rectangle footprints equal the plan mask, and all 336 blocks × 115 bands read without error with every outside-plan value no data.

---

## 6. Known limitations (not bugs)

- **Cell-edge pixels.** A 250 m pixel that straddles two cells counts toward both, in proportion to its overlap. Against an exact polygon average, this causes differences of up to EVI 0.0003.
- **Rounding.** good_pct is stored as a whole percent and cropw_sum to 0.1 pixel. See J1–J3.
- **Cropland maps are 4-yearly.** Each event uses the GLAD map from before its year for its whole window. The 2011 and 2015 bands agree closely (median absolute difference in evi_cropw ≤ 0.02 in every rectangle), and they differ where cropland changed.
- **Composite dates.** Each MODIS date labels a 16-day window; pixels within a cell can come from different days. `doy` gives the cell's mean acquisition day.
- **October 2022 MODIS gap.** Terra MODIS acquired no data between 10 and 22 October 2022 (orbit lowering; Section 5.12). In 2022 the 30 September composite covers only days 273–283 and the 16 October composite only days 296–304; they have about 2% and 6% fewer EVI-present cells than usual. After October 2022 Terra flies about 5 km lower, and its equator crossing time has drifted earlier since 2020. NASA reports no loss of product quality from the orbit change; analyses that compare levels across years should keep this in mind.
- **High-latitude winter.** Above 70°N there are few clear dates (snow and polar night), but there is almost no cropland there.

## 7. Scripts and reproducibility

| Script | Role |
|---|---|
| `code/ee_recovery_pilot.py grid-extract` | Builds and launches the EE exports; checks each compute piece's input size before launch |
| `code/grid_pieces.py` | Footprint model and the rectangle plan |
| `code/glad_to_modis250.py`, `code/make_crop_cells.py` | Local cropland layers (250 m shares, 5 km shares, crop_max) |
| `code/qa_rect_exports.py`, `code/qa_grid_extra.py` | Checks A–I and J–N |
| `code/stitch_grid_year.py` | Stitch plus integrity checks; `--check-only` repeats the checks on existing outputs without writing |
| `code/verify_stitched_tif.py` | Exhaustive comparison of the stitched GeoTIFF with every source rectangle |
| `code/qa_flag_followup.py` | Follow-up of tiling (F) and seam (M) flags, and of EVI with good_pct 0 (J; `goodzero`) |
| `code/compare_rect_costs.py` | Actual vs estimated EECU per rectangle |
| `code/check_stitched_grid.ipynb` (helpers in `code/grid_checks.py`) | Visual checks of the stitched years: global maps, clear dates, year-to-year change, zooms on the flagged rectangle edges, the October 2022 gap, cropland-weighted bands, site time series 2014–2022 |

**Stage logs.** Since 2026-12-15 every run of the QA, stitch and verify scripts appends an entry to a `log.md` (`code/stage_log.py`): `data/derived/satellite_grid/qa/log.md` for checks A–N, and `data/derived/satellite_grid/stitched/log.md` for stitch and verify. Each entry gives the command, the git commit, the versions of the input files (count, size, newest modification time), the counts, and any flags or failures. The QA scripts also save their full output next to the log (`qa/<task>_qa_rect.txt`, `qa/<task>_qa_extra.txt`). Terra 2014–2018 were stitched before the logs existed. Their entries were added on 2026-12-15 by re-running checks A–N, `stitch_grid_year.py --check-only` (the stitched files were not rewritten; their modification times in the log show when they were made) and `verify_stitched_tif.py` on the unchanged files.
