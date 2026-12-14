# How we cut a global Earth Engine extraction from ~625 to ~117 EECU-hours a year (and what didn't help)

*What we learned fitting a global MODIS-to-grid extraction into a 1,000 EECU-hour/month quota, so you don't have to rerun the experiments yourself.*

---

## The goal

We needed 16-day MODIS vegetation index (EVI) values for every 5 km cell of a global equal-area grid (EPSG:6933, about 20 million cells), for many years. Each cell gets:

- the plain mean EVI of its clear pixels;
- the share of clear pixels and the mean acquisition day;
- a **cropland-weighted** EVI, where each 250 m pixel counts in proportion to its cropland share from a 30 m map.

The cropland-weighted values are needed for two different cropland map years.

The account had a noncommercial **Contributor quota of 1,000 EECU-hours a month**, and each year of data is one big job. If you're doing anything similar ("average a 250 m–1 km product onto my own grid, globally, every composite"), most of what follows will carry over.

**The short version:**

| Version | EECU-h per global year |
|---|---|
| First estimate, from a small test box scaled by land area | 58 (badly wrong) |
| What the naive global export actually cost | ~625 projected; it failed at 385 with no output (apparently not charged to the quota; see Part 3) |
| Final: fewer computed quantities + only grid tiles with cropland, as separate rectangle tasks | **117** measured (all 189 tasks: 117.2 actual vs 119.1 estimated) |

---

## Part 1: How EECU is actually charged for this kind of job

Everything else follows from one finding, which took us a failed global run to learn:

> **For a `reduceResolution` + export job, cost is roughly proportional to the total number of input pixels EE reads for every compute tile it processes. A tile costs the same whether it is cropland, desert or open ocean, and whether or not you've masked it.**

A few consequences:

1. **Masks don't save compute.** EE computes the tile and then hides the masked cells. Restricting output to cells with ≥1% cropland (28% of land cells) saved **5%**, not 72%.
2. **`clip()` and irregular export regions don't skip work.** We exported two small squares 2,000 km apart as one task with a MultiPolygon region. It cost **98 EECU-seconds**, against **14** for the two squares as separate tasks and **153** for the full box around both. EE computed most of the gap.
3. **Separate rectangular export tasks *do* skip work.** Splitting the job into rectangles that cover only the useful tiles is what finally made it affordable (Part 3).
4. **Projections with shear multiply the cost.** MODIS is on a sinusoidal grid. The further a tile is from the central meridian and the equator, the more sheared it is relative to an equal-area or lat/lon grid. The input bounding box EE has to read for one output tile grows with about |longitude| × sin(latitude). In northern Siberia or Canada, a tile can need several times as many input pixels as its area suggests.

That last point also explains the most common failure of global jobs, **`Reprojection output too large (W x H pixels)`**: a sheared, high-latitude tile asks for an input window above EE's limit.

### A cost model you can compute locally

For each compute tile of your export, transform its boundary into the input projection (sample points along the edges, not just the corners), take the bounding box and count input pixels. Add these counts over all tiles.

In our case, EECU-seconds ≈ 1,418 × (input pixels / 18.4 M) × 1.13. This was calibrated on a Kenya-sized test. It predicted **551 EECU-h** for the global year that was heading for ~625. For the full production year (189 tasks) it predicted 119.1 EECU-h against 117.2 actual. Individual tasks ranged from 0.43× to 2.0× the estimate (median 0.85×), so trust the model for totals, not for single tasks.

The same model also predicts the "Reprojection output too large" failures. It reproduced all three of ours to within 3 pixels. **Run it before every launch**, and refuse any tile above a size you know works. For us that was ~32 million input pixels, the largest piece of a test that succeeded.

---

## Part 2: Things we tried, with numbers

Unless noted, the test is one year of Terra MODIS over a Kenya box (about 36,000 land cells), the same code, one run each. We never measured run-to-run noise, so treat differences under ~15% as uncertain.

### What helped

**1. Compute fewer quantities (biggest lever inside a tile).** Cost scales with the number of separate 250 m quantities averaged to the grid, about **215 EECU-seconds per quantity per Kenya-year**. Reading the MODIS image is not the expensive part.

| Setup | Quantities averaged | EECU-s |
|---|---|---|
| Unmasked only (EVI, NDVI, clear %, day) | 4 | 860 |
| + thresholded *and* weighted cropland, 2 map years | 14 | 2,530 |
| Weighted cropland only, with NDVI | ~10 | 1,762 |
| Weighted cropland only, **no NDVI** | ~8 | **1,418** |

Dropping one cropland method saved ~30%. Dropping NDVI (kept only for a later robustness run) saved another ~20%, twice what we had guessed.

**Tip:** a weighted mean Σ(x·w)/Σ(w) needs two averaged quantities, the weighted values and the weights. Store the weight sum too: it tells you how much cropland is behind each value.

**2. Only compute tiles you need, as separate rectangle tasks.** We split the grid into 64 × 64-cell pieces (~320 km) and kept only pieces containing ≥1% cropland. We grouped those into **173 rectangles** with no empty pieces and exported each rectangle as its own task (plus 16 one- or two-cell "patch" tasks for stray cropland cells found later; together they cost almost nothing). Stitching them back locally is a one-liner (`gdalbuildvrt`). This cut the global year from ~625 to ~117 EECU-h.

| Rectangle plan | Rectangles | Est. EECU-h/year |
|---|---|---|
| Exact cover (no empty pieces) | 173 | 119 |
| Allow 1 empty piece to merge rectangles | 135 | 122 |
| Allow more gaps | 120 | 125 |

The extra tasks cost nothing extra; empty pieces do, so we took the exact cover. A higher cropland cutoff (≥25%) would have given 88 EECU-h; the floor, if only cropland *cells* could be processed, is 19.

**3. Do the heavy one-off preprocessing locally, not in EE.** The cropland input is a 30 m global map (~20 GB), aggregated once to "cropland % of each MODIS 250 m pixel". In EE, the 30 m → 250 m step failed on the same "Reprojection output too large" error after spending ~5–19 EECU-h; our notes disagree on the exact figure. Locally, it took ~36 minutes per map year on a laptop, and uploading the result as an asset uses no EECU.

**4. Get the output grid from operand order, not from `reproject()`.** We needed the cropland weights on MODIS's own 250 m grid before averaging. An explicit `.reproject(modisProjection)` on the global asset made the first global launch fail within 5 minutes. Writing the product as `modisGood.multiply(cropFraction)` (MODIS image first) makes EE compute on MODIS's grid by itself. The values were identical in our checks. **Never `.reproject()` a global 250 m input.**

**5. Check every tile's input size before launching.** Free, local, and it would have saved us a failed 385 EECU-h run.

### What didn't help

| Idea | Result | Why |
|---|---|---|
| Mask output to cropland cells (`updateMask`) | −5% | Tiles still computed in full |
| Clip to 100 km blocks with cropland, smaller tiles (Sahel test, 33% of blocks with cropland) | **+23%** (1,246 vs 1,012 EECU-s), but 38% faster wall time | Clipping doesn't skip work; smaller tiles add overhead |
| One irregular export region (MultiPolygon) | 64% of the full box, not 9% | Same as above |
| Average all bands in one `reduceResolution` | +8% (2,749 vs 2,530) | Combined image is heavier per pixel |
| Pre-align cropland assets exactly to the MODIS grid | +17% (1,656 vs 1,418), faster wall time | No saving; within noise or worse |
| Larger compute tiles to cut overhead | Fails at high latitudes | Input footprint exceeds EE's limit |

Note how often **wall time and EECU moved in opposite directions**. EE parallelises small tiles across more machines, which is faster but not cheaper. Don't read cost from how long a task took.

---

## Part 3: Estimating cost (and how our estimates went wrong)

1. **Don't scale a small test by land area.** Our 58 EECU-h/year estimate scaled the Kenya test by land cells (×150). It missed ocean tiles, which are computed even though they're empty, and the ~1.8× extra input from shear at high latitudes. The real figure was ~10× higher.
2. **Don't project from task progress.** EE's progress percentage isn't linear in cost. Mid-run projections of 1.3× the estimate ended at 0.72×.
3. **Small samples of the final job can still mislead.** Our 14-rectangle test came in at 0.76× the model estimate, and the full set came in at **0.98×**. The test rectangles weren't a representative mix. Budget with the model, not the sample ratio.
4. **Quota maths:** EE ran **2 tasks at a time** on our account, so our 189 tasks took about 17.5 hours of wall time for 117 EECU-h. A long queue that looks stalled usually isn't; refresh the task list.
5. **Failed tasks apparently don't count against the quota.** We tracked monthly usage by summing `batch_eecu_usage_seconds` over every task in the EE task list. By mid-month that came to 935.5 EECU-h, which would have left only ~64 for the rest of the month. But the Cloud Console quota page (*Noncommercial EECU-seconds per month*: limit 3,600,000 EECU-seconds, which is 1,000 EECU-h) showed 1,965,116 EECU-seconds used, or 545.9 EECU-h. That matches the sum over **succeeded tasks only** (545.2 EECU-h). The 389.9 EECU-h reported for our failed tasks, nearly all of it the failed 385 EECU-h global run, was never charged. The EE docs don't say this directly; it's what our numbers show. Either way, **read usage from the quota page, not from the task list.** If we'd trusted our own sum, we'd have waited two weeks for a reset with almost half the month's quota unused.
6. **Know what happens at the limit.** The quota applies per Cloud project, resets at midnight Pacific Time on the 1st of each calendar month, and unused hours don't roll over. It isn't a hard cut-off. Over the limit, the project drops into *restricted mode*: one batch task at a time and fewer workers. Tasks that enter restricted mode stay there until they finish, even after the monthly reset. For a job of a few hundred tasks, that turns hours into days. So don't start a batch that could cross the limit, especially near the end of the month.

---

## Part 4: Correctness traps that cost money if you find them late

These don't save EECU directly, but each one would have forced a full re-run if found after production. All are cheap to test with small interactive requests.

- **`formatOptions.noData` was ignored** in our GeoTIFF exports, so masked cells were written as 0. A 0 is a valid EVI. Use `image.unmask(-32768)` before exporting.
- **Uploaded assets with a custom WKT can be silently shifted.** Our sinusoidal cropland assets had an "unknown" datum. EE treated it as different from MODIS's and moved the layer 10–25 km at mid-latitudes, but only ~0.5 km near the equator. Our first test region was Kenya, so it looked fine. Fix: `img.changeProj(img.projection(), modisProjection)`. **Test regions should span latitudes and longitudes, not just one country.**
- **Year-wrapping dates.** The last 16-day composite of a year runs into January, so a mean of "day of year" is meaningless there unless you unwrap it.
- **Exports reaching the projection's edge** fail with "transformed to NaN". Keep the region a few rows inside the poles.
- **Band names are dropped** in Drive GeoTIFFs. Save the band list yourself.
- **Your *local* reference can be the thing that's wrong.** When our QA flagged cropland in "non-cropland" cells, EE turned out to be right. The local 5 km reference had been built with `gdalwarp -r average`, which uses bounding boxes of sheared source pixels and misplaced cropland by up to ~25 points between neighbouring cells. Sampling at 125 m with nearest neighbour and then averaging blocks fixed it. When two sides disagree, compute an exact answer for a small window before deciding which to fix.

---

## The recipe, if you're doing something similar

1. **Write a local footprint/cost model first.** For every compute tile: transform the tile boundary into the input projection, take the bounding box and count input pixels. Calibrate EECU per input pixel on one small, cheap test export.
2. **Compute only what you'll use.** Every averaged quantity costs about the same. Drop backup indices and redundant variants from the main run.
3. **Restrict area with separate rectangle tasks covering only useful tiles**, not with masks, `clip()` or irregular regions. Stitch locally.
4. **Pick tile sizes so every tile is under a proven input-size cap.** Check this locally before launch. Smaller isn't cheaper.
5. **Pre-process static inputs locally** (land cover aggregation and the like) and upload them as assets.
6. **Never `.reproject()` large inputs.** Let operand order set the grid.
7. **Before the big run, test interactively in several latitude and longitude bands:** alignment against native pixels, no-data coding, edge cells. Then run a few production tasks and QA them before launching the rest.
8. **Budget from the model,** and track actual against estimated cost per task as the run goes.
9. **Check remaining quota on the Cloud Console quota page before each big launch,** not by adding up the task list, and leave enough margin that no run crosses the limit.

With all of this, one global year of the full product (7 bands × 23 dates over every cropland tile on Earth) costs ~117 EECU-h. That's about 12% of a monthly Contributor quota, against ~60% for the naive version, which also didn't finish.
