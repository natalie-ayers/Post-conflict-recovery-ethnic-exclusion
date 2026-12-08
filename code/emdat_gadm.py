"""Helpers for extending disaster footprints past GDIS (which ends in 2018) using EM-DAT's GADM admin units.

Used by extend_footprints_gadm.ipynb.

EM-DAT's `GADM Admin Units` column is a JSON list of the admin units a disaster affected, either admin-1
({"gid_1": "ZMB.10_1", "name_1": "Western"}) or admin-2 ({"gid_2": "BRA.19.68_2", "name_2": "Rio de Janeiro"}).
Joining those GIDs to GADM boundary files gives footprints comparable to GDIS's.
"""
import json
import re
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
EMDAT_PATH = ROOT / "data/disasters/EM-DAT-Archive/260430_emdat_archive.xlsx"
EPR_CORE_PATH = ROOT / "data/ethnic-groups/EPR-2023.csv"
COMPOSITION_PATH = ROOT / "data/derived/footprint_composition.csv"  # written by explore_epr_disaster_overlap.ipynb

# Time-bounded shocks that GDIS covers, mapped to GDIS's names. Drought and extreme temperature are dropped (not
# time-bounded shocks); wildfire, epidemic, infestation, glacial lake outburst, animal incident and impact aren't in
# GDIS, so they're left out to keep the extension comparable.
HAZARDS = {
    "Flood": "flood",
    "Storm": "storm",
    "Earthquake": "earthquake",
    "Mass movement (wet)": "landslide",
    "Volcanic activity": "volcanic activity",
    "Mass movement (dry)": "mass movement (dry)",
}
# All GDIS-covered types, including the non-shock ones. Used for control areas, which should avoid every
# recorded disaster-affected area, not just the shocks being studied.
ALL_HAZARDS = {**HAZARDS, "Drought": "drought", "Extreme temperature": "extreme temperature"}

EXCLUDED_STATUSES = ["POWERLESS", "DISCRIMINATED", "SELF-EXCLUSION"]

# EM-DAT ISO3 -> Gleditsch-Ward code for EPR countries that never appear in GDIS (so the lookup learned
# from GDIS doesn't cover them). Territories and microstates without a GW code stay unmapped ("not in EPR").
ISO_TO_GW_MANUAL = {
    "DNK": 390, "SWE": 380, "NOR": 385, "FIN": 375, "CYP": 352, "LUX": 212, "MLT": 338, "SPI": 230,  # SPI = Canary Islands
    "DJI": 522, "ERI": 531, "KWT": 690, "JOR": 663, "SGP": 830, "MDV": 781, "BLZ": 80, "SUR": 115,
    "BHS": 31, "BRB": 53, "STP": 403, "SYC": 591, "LCA": 56, "DMA": 54, "VCT": 57, "ATG": 58, "KNA": 60,
    "WSM": 990, "MHL": 983, "TUV": 973, "PLW": 986, "KIR": 946, "VUT": 935, "TON": 955, "FSM": 987,
}

DEATH_BINS = ([0, 9, 99, 999, float("inf")], ["1–9", "10–99", "100–999", "1,000+"])
AFFECTED_BINS = ([0, 999, 9_999, 99_999, 999_999, float("inf")], ["<1k", "1k–10k", "10k–100k", "100k–1M", "1M+"])
EXCLUSION_BINS = ([-0.001, 0, 0.1, 0.3, 1], ["none (0%)", "0–10%", "10–30%", "30%+"])


# ------------------------------------------------------------------------------------------------ EM-DAT
def load_emdat(first_year=2003, last_year=2023, path=EMDAT_PATH, last_gdis_year=2018, hazards=HAZARDS):
    """Natural disasters of the given types (default: time-bounded shocks), one row per disaster x country."""
    em = pd.read_excel(path)
    em["disasterno"] = em["DisNo."].str[:9]
    # countries per disaster, counted before filtering so multi-country events are recognized
    em["n_countries"] = em.groupby("disasterno")["ISO"].transform("nunique")
    em = em[(em["Disaster Group"] == "Natural") & em["Disaster Type"].isin(hazards)]
    em = em[em["Start Year"].between(first_year, last_year)].copy()
    em["hazard"] = em["Disaster Type"].map(hazards)
    em = em.rename(columns={"Start Year": "year", "Total Deaths": "deaths", "Total Affected": "affected"})
    em["period"] = pd.cut(em["year"], [0, last_gdis_year, 9999],
                          labels=[f"{first_year}–{last_gdis_year} (GDIS years)", f"{last_gdis_year + 1}+ (extension)"])
    return em.reset_index(drop=True)


def parse_gadm_units(value):
    """EM-DAT's GADM Admin Units JSON -> list of dicts (empty list if missing)."""
    return json.loads(value) if isinstance(value, str) and value.strip() else []


def add_gadm_info(em):
    """Add gadm_units (parsed list), has_gadm, n_units and gadm_level (adm1 / adm2 / adm1+adm2 / none)."""
    em = em.copy()
    em["gadm_units"] = em["GADM Admin Units"].map(parse_gadm_units)
    em["n_units"] = em["gadm_units"].str.len()
    em["has_gadm"] = em["n_units"] > 0
    levels = em["gadm_units"].map(lambda units: {("adm2" if "gid_2" in u else "adm1") for u in units})
    em["gadm_level"] = levels.map(lambda s: "+".join(sorted(s)) if s else "none")
    return em


def add_size_bins(em):
    """Event-size and spread bins. Missing deaths/affected are kept as their own 'not reported' category."""
    em = em.copy()
    for col, (edges, labels) in [("deaths", DEATH_BINS), ("affected", AFFECTED_BINS)]:
        b = pd.cut(em[col], edges, labels=labels)
        em[f"{col}_bin"] = b.cat.add_categories("not reported").fillna("not reported")
    em["multi_country"] = em["n_countries"].gt(1).map({True: "multi-country", False: "single country"})
    # Rough spread proxy available even when GADM is missing: number of places named in the free-text Location
    n_places = em["Location"].fillna("").map(lambda s: len([p for p in re.split(r"[,;]| and ", s) if p.strip()]))
    em["location_places_bin"] = pd.cut(n_places, [-1, 0, 1, 3, 9, 10_000], labels=["none", "1", "2–3", "4–9", "10+"])
    return em


# ------------------------------------------------------------------------------------------------ EPR
def iso_to_gw(composition_path=COMPOSITION_PATH):
    """EM-DAT ISO3 -> Gleditsch-Ward code: learned from the GDIS-EM-DAT match, plus ISO_TO_GW_MANUAL."""
    comp = pd.read_csv(composition_path)
    learned = comp.dropna(subset=["iso_emdat"]).groupby("iso_emdat")["gwno"].agg(lambda s: int(s.mode()[0]))
    return {**learned.to_dict(), **ISO_TO_GW_MANUAL}


def country_exclusion(years, path=EPR_CORE_PATH):
    """Country-year share of population in excluded groups (EPR Core `size`), plus number of EPR groups."""
    core = pd.read_csv(path)
    rows = [
        (r.gwid, y, r.size, r.status in EXCLUDED_STATUSES)
        for r in core.rename(columns={"from": "start", "to": "end"}).itertuples()
        for y in years if r.start <= y <= r.end
    ]
    cy = pd.DataFrame(rows, columns=["gwid", "year", "size", "excluded"])
    return cy.groupby(["gwid", "year"]).apply(
        lambda d: pd.Series({"excluded_pop_share": d.loc[d["excluded"], "size"].sum(), "n_epr_groups": len(d)}),
        include_groups=False,
    ).reset_index()


def add_exclusion(em, composition_path=COMPOSITION_PATH, epr_path=EPR_CORE_PATH):
    """Attach gwno, the country-year excluded population share, and a binned version ('not in EPR' if unmatched)."""
    em = em.copy()
    em["gwno"] = em["ISO"].map(iso_to_gw(composition_path))
    cy = country_exclusion(sorted(em["year"].unique()), epr_path)
    em = em.merge(cy, left_on=["gwno", "year"], right_on=["gwid", "year"], how="left").drop(columns="gwid")
    edges, labels = EXCLUSION_BINS
    b = pd.cut(em["excluded_pop_share"], edges, labels=labels)
    em["exclusion_bin"] = b.cat.add_categories("not in EPR").fillna("not in EPR")
    return em


def add_gdis_flag(em, composition_path=COMPOSITION_PATH):
    """in_gdis: this disaster x country already has a GDIS footprint (only possible through 2018)."""
    comp = pd.read_csv(composition_path)
    gdis_ids = set(comp["disasterno"] + "-" + comp["iso_emdat"].astype(str))
    em = em.copy()
    em["in_gdis"] = em["DisNo."].isin(gdis_ids)
    return em


# ------------------------------------------------------------------------------------------------ tables
def fill_rate(em, by, flag="has_gadm"):
    """Records, records with the flag, and % with the flag, by one or more columns."""
    return (
        em.groupby(by, observed=True)[flag]
        .agg(records="size", filled="sum", pct_filled=lambda s: round(100 * s.mean(), 1))
        .rename(columns={"filled": f"with_{flag.removeprefix('has_')}"})
    )


def fill_rate_wide(em, rows, cols, flag="has_gadm"):
    """% filled as a rows x cols table, with record counts alongside."""
    t = em.groupby([rows, cols], observed=True)[flag].agg(pct=lambda s: round(100 * s.mean(), 1), n="size")
    return t.unstack(cols)


# ------------------------------------------------------------------------------------------------ GADM footprints
def build_date(y, m, d):
    """Date from EM-DAT year/month/day columns; missing month or day falls back to the 1st."""
    parts = pd.DataFrame({"year": y, "month": m.fillna(1), "day": d.fillna(1)})
    ok = parts["year"].notna()
    out = pd.Series(pd.NaT, index=parts.index, dtype="datetime64[ns]")
    out[ok] = pd.to_datetime(parts[ok].astype(int), errors="coerce")
    return out


def units_long(em):
    """One row per EM-DAT record x GADM unit: DisNo., level (1/2), gid."""
    rows = [(dn, 2 if "gid_2" in u else 1, u.get("gid_2") or u.get("gid_1"))
            for dn, units in zip(em["DisNo."], em["gadm_units"]) for u in units]
    return pd.DataFrame(rows, columns=["DisNo.", "level", "gid"]).drop_duplicates()


def read_gadm_units(units, gadm_dir, simplify_m=250):
    """Geometries for the needed GADM units from per-country gadm41_<ISO3>.gpkg files.

    Units are looked up in the file named by their GID prefix; any not found there (e.g. GADM's disputed areas Z01,
    Z06, Z07, stored in neighboring countries' files) are searched for in the other files read. Returns gid, level,
    iso3_file and geometry in the equal-area CRS, simplified like the GDIS footprints.
    """
    import geopandas as gpd
    import pyogrio
    import shapely
    from zone_overlay import EQUAL_AREA_CRS

    gadm_dir = Path(gadm_dir)
    need = units[["level", "gid"]].drop_duplicates()
    need["iso3"] = need["gid"].str[:3]
    files = {f.stem.split("_")[1]: f for f in gadm_dir.glob("gadm41_*.gpkg")}

    def read(f, level, gids):
        col = f"GID_{level}"
        layer = f"ADM_ADM_{level}"
        if layer not in {n for n, _ in pyogrio.list_layers(f)} or not gids:
            return None
        quoted = ",".join(f"'{g}'" for g in gids)
        g = pyogrio.read_dataframe(f, layer=layer, columns=[col], where=f"{col} IN ({quoted})")
        return g.rename(columns={col: "gid"}).assign(level=level, iso3_file=f.stem.split("_")[1])

    found = []
    for (iso, level), grp in need.groupby(["iso3", "level"]):
        if iso in files:
            found.append(read(files[iso], level, grp["gid"].tolist()))
    found = [g for g in found if g is not None]
    got = set(pd.concat(found)["gid"]) if found else set()
    missing = need[~need["gid"].isin(got)]
    if len(missing):  # search the other needed files (disputed areas live in neighbors' files)
        for iso in sorted(set(need["iso3"]) & set(files)):
            for level, grp in missing.groupby("level"):
                g = read(files[iso], level, grp["gid"].tolist())
                if g is not None and len(g):
                    found.append(g)
        got = set(pd.concat(found)["gid"])
    geoms = gpd.GeoDataFrame(pd.concat(found, ignore_index=True), crs=found[0].crs).drop_duplicates("gid")
    geoms = geoms.to_crs(EQUAL_AREA_CRS)
    geoms["geometry"] = shapely.make_valid(shapely.simplify(geoms.geometry.values, simplify_m, preserve_topology=True))
    not_found = sorted(set(need["gid"]) - got)
    return geoms, not_found


def build_gadm_footprints(em, unit_geoms):
    """One footprint per EM-DAT record (disaster x country) with GADM units: the union of its units' polygons.

    Columns mirror the GDIS footprints/composition table; `source` = "EM-DAT GADM". Records without GADM units
    get no footprint (see has_footprint on the input).
    """
    import geopandas as gpd
    import shapely

    ul = units_long(em).merge(unit_geoms[["gid", "geometry"]], on="gid", how="inner")
    fp = gpd.GeoDataFrame(ul, geometry="geometry", crs=unit_geoms.crs).dissolve(by="DisNo.", aggfunc={"gid": "size"})
    fp = fp.rename(columns={"gid": "n_units_matched"}).reset_index()
    fp["geometry"] = shapely.make_valid(fp.geometry.values)

    rec = em.assign(
        start_date=build_date(em["year"], em["Start Month"], em["Start Day"]),
        end_date=build_date(em["End Year"], em["End Month"], em["End Day"]),
        date_precision=["day" if pd.notna(m) and pd.notna(d) else "month" if pd.notna(m) else "year"
                        for m, d in zip(em["Start Month"], em["Start Day"])],
    ).rename(columns={
        "ISO": "iso_emdat", "Country": "country", "hazard": "disastertype", "Disaster Subtype": "disaster_subtype",
        "Event Name": "event_name", "Region": "region", "Subregion": "subregion", "affected": "total_affected",
        "Total Damage, Adjusted ('000 US$)": "damage_adj_k_usd",
    })
    keep = ["DisNo.", "disasterno", "gwno", "country", "iso_emdat", "year", "disastertype", "disaster_subtype",
            "event_name", "region", "subregion", "start_date", "end_date", "date_precision", "deaths",
            "total_affected", "damage_adj_k_usd", "n_units", "gadm_level"]
    fp = fp.merge(rec[keep], on="DisNo.", how="left")
    fp["footprint_km2"] = fp.area / 1e6
    fp["source"] = "EM-DAT GADM"
    fp["emdat_match"] = True
    gw = fp["gwno"].astype("Int64").astype(str)
    fp["zone_id"] = fp["disasterno"] + "_" + gw.where(fp["gwno"].notna(), fp["iso_emdat"])
    return fp
