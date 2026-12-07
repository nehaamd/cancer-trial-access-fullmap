"""Census tract -> 119th Congress district shares, by where residents 55+ live (2020 Census blocks).

A census tract cut by a district line has to be divided between the districts. Until December 2026 it was divided by land area
(the Census tract-to-district relationship file): a tract with 90% of its land in one district sent 90% of its residents 55+
there, even when nearly all of them lived in the town on the other side of the line. This script divides it by people instead,
as the Census Bureau's own district figures are built: every 2020 Census block lies in exactly one tract and one district, so
a tract's share in a district = the residents 55+ of its blocks in that district / the tract's residents 55+, both from the 2020 Census.

Sources (all Census Bureau, no key needed)
  BEF   the 119th Congress block equivalency file: one row per 2020 block with its district (cd119.zip, NationalCD119.txt)
  DHC   the 2020 Census Demographic and Housing Characteristics File of each state: every block's population (geographic header)
        and its residents by sex and age (table P12; 55+ = the nine age groups from 55-59 to 85+, both sexes)
  REL   the 2020 tract-to-district relationship file (land area): used only for a tract nobody lived in in 2020

Rules
  - The weight is the block's 2020 residents aged 55+: the population every figure on the site counts. (Dividing by residents of
    all ages was tried first: in Texas 6 of 38 districts then missed the Census Bureau's published 55+ total by more than 1%,
    none with the 55+ weight - the older residents of a split tract often live on one side of it.)
  - A tract with residents in 2020 but none aged 55+ is divided by its residents of all ages; a tract with no 2020 residents
    keeps its land-area shares. Both carry almost no residents 55+ today (logged).
  - Blocks the Census Bureau assigns to no district ("ZZ", open water) are left out; their population is logged (it must be 0).
  - A part of a tract with no weight gets no row (share 0), so a tract with all its older residents on one side is whole.
  - Tracts are the ones in data/ref/tracts_us.csv (2020 tract ids, Connecticut in legacy-county form, as the 2020 blocks are).
  - The Census Bureau adds statistical noise to block counts by age; a tract part is tens of blocks, and the result is checked
    against the published district totals below.

Outputs
  data/ref/tract_cd119_parts.csv.gz        every tract x district part: its number of blocks and their 2020 residents (all ages, 55+). The
                                           blocks summed once; everything below is derived from it, so the block files are not needed again
  data/ref/tract_cd119.csv                 tract, cd_geoid, share   (the same three columns as before; every tract's shares sum to 1)
  data/ref/tract_cd119_split.csv           the tracts cut by a district line: 2020 residents (all, 55+) of each part, its share, its land share
  data/ref/tract_cd119_reconciliation.csv  each district's residents 55+ against the Census Bureau's published district figure
  data/ref/tract_cd119_log.json            counts and the summary of that reconciliation

    python3 build_tract_cd119.py [folder]           the shares, from the committed parts file (downloads only the 9 MB land-area file).
                                                    build_tracts_us.py runs this after it rewrites the tract table.
    python3 build_tract_cd119.py --blocks [folder]  first rebuild the parts file from the Census block files (needed only if the district
                                                    lines change). folder: where downloads are kept (default data/census_blocks, not
                                                    committed). The state files are 11.8 GB in all; each is deleted once its blocks are
                                                    extracted (about 40 MB is kept).
    python3 build_tract_cd119.py --check            no download: re-check the committed shares against the published district figures
"""
import io, json, sys, zipfile
from pathlib import Path
import numpy as np, pandas as pd

REF = Path("data/ref"); PARTS = REF / "tract_cd119_parts.csv.gz"
BEF = "https://www2.census.gov/programs-surveys/decennial/rdo/mapping-files/2025/119-congressional-district-befs/cd119.zip"
DHC = "https://www2.census.gov/programs-surveys/decennial/2020/data/demographic-and-housing-characteristics-file/{name}/{ab}2020.dhc.zip"
REL = "https://www2.census.gov/geo/docs/maps-data/data/rel2020/cd-sld/tab20_cd11920_tract20_natl.txt"
STATES = {"Alabama": "al", "Alaska": "ak", "Arizona": "az", "Arkansas": "ar", "California": "ca", "Colorado": "co", "Connecticut": "ct", "Delaware": "de",
          "District_of_Columbia": "dc", "Florida": "fl", "Georgia": "ga", "Hawaii": "hi", "Idaho": "id", "Illinois": "il", "Indiana": "in", "Iowa": "ia", "Kansas": "ks",
          "Kentucky": "ky", "Louisiana": "la", "Maine": "me", "Maryland": "md", "Massachusetts": "ma", "Michigan": "mi", "Minnesota": "mn", "Mississippi": "ms",
          "Missouri": "mo", "Montana": "mt", "Nebraska": "ne", "Nevada": "nv", "New_Hampshire": "nh", "New_Jersey": "nj", "New_Mexico": "nm", "New_York": "ny",
          "North_Carolina": "nc", "North_Dakota": "nd", "Ohio": "oh", "Oklahoma": "ok", "Oregon": "or", "Pennsylvania": "pa", "Rhode_Island": "ri", "South_Carolina": "sc",
          "South_Dakota": "sd", "Tennessee": "tn", "Texas": "tx", "Utah": "ut", "Vermont": "vt", "Virginia": "va", "Washington": "wa", "West_Virginia": "wv",
          "Wisconsin": "wi", "Wyoming": "wy"}
# DHC geographic header (pipe-delimited, no header row; fields counted from 0): 2 SUMLEV (100 = block, 040 = state), 7 LOGRECNO,
# 12 STATE, 14 COUNTY, 32 TRACT, 34 BLOCK, 90 POP100. Data segment 6: field 4 LOGRECNO, fields 149-197 table P12 (sex by age, 49 cells:
# total, male, 23 male age groups, female, 23 female age groups). The position is checked on every state's own total row.
G_SUMLEV, G_LOGRECNO, G_STATE, G_COUNTY, G_TRACT, G_BLOCK, G_POP = 2, 7, 12, 14, 32, 34, 90
P12_SEGMENT, P12_FIRST, P12_CELLS = 6, 149, 49
P12_55PLUS = list(range(16, 25)) + list(range(40, 49))   # 55-59, 60-61, 62-64, 65-66, 67-69, 70-74, 75-79, 80-84, 85+ for men, then women
TOL_PCT = 1.0   # the paper's audit rule: a district's residents 55+ within 1% of the Census Bureau's published figure


def fetch(url, path):
    import requests
    path = Path(path)
    if path.exists() and path.stat().st_size > 0: return path
    path.parent.mkdir(parents=True, exist_ok=True); tmp = path.with_name(path.name + ".part")
    with requests.get(url, stream=True, timeout=1800) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 20): f.write(chunk)
    tmp.rename(path); return path


def state_blocks(name, ab, dl):
    """One state's blocks: block (15-digit 2020 id), pop (all ages), pop55. Kept as a small file; the 0.03-1 GB download is then deleted."""
    cache = dl / "blocks55" / f"{ab}.csv.gz"
    if cache.exists(): return pd.read_csv(cache, dtype={"block": str})
    zpath = fetch(DHC.format(name=name, ab=ab), dl / "dhc" / f"{ab}.zip"); z = zipfile.ZipFile(zpath)
    geo = pd.read_csv(z.open(f"{ab}geo2020.dhc"), sep="|", header=None, dtype=str, usecols=[G_SUMLEV, G_LOGRECNO, G_STATE, G_COUNTY, G_TRACT, G_BLOCK, G_POP], encoding="latin-1", keep_default_na=False)
    geo.columns = ["sumlev", "logrecno", "st", "co", "tr", "bl", "pop"]
    cells = [f"c{i}" for i in range(P12_CELLS)]
    seg = pd.read_csv(z.open(f"{ab}{P12_SEGMENT:05d}2020.dhc"), sep="|", header=None, dtype=str, usecols=[4] + list(range(P12_FIRST, P12_FIRST + P12_CELLS)), encoding="latin-1", keep_default_na=False)
    seg.columns = ["logrecno"] + cells
    m = geo[geo.sumlev.isin(["040", "100"])].merge(seg, on="logrecno", how="left", validate="one_to_one")
    assert m.c0.notna().all() and (m[cells] != "").all().all(), f"{name}: blocks without table P12"
    v = m[cells].astype(np.int64); m["pop"] = m["pop"].astype(np.int64)
    # the 49 cells are the sex-by-age table: on every row the total is the row's population and the sexes and age groups add up
    assert (v.c0 == m["pop"]).all() and (v.c1 + v.c25 == v.c0).all() and (v.iloc[:, 2:25].sum(axis=1) == v.c1).all() and (v.iloc[:, 26:49].sum(axis=1) == v.c25).all(), f"{name}: table P12 is not where expected"
    m["pop55"] = v.iloc[:, P12_55PLUS].sum(axis=1)
    st = m[m.sumlev == "040"].iloc[0]; b = m[m.sumlev == "100"].copy(); b["block"] = b.st + b.co + b.tr + b.bl
    assert b.block.str.len().eq(15).all() and b.block.is_unique, f"{name}: unexpected block ids"
    assert int(b["pop"].sum()) == int(st["pop"]) and int(b.pop55.sum()) == int(st.pop55), f"{name}: blocks do not add up to the state"
    cache.parent.mkdir(parents=True, exist_ok=True); b[["block", "pop", "pop55"]].to_csv(cache, index=False); z.close(); zpath.unlink()
    return b[["block", "pop", "pop55"]]


def block_population(dl):
    """Every 2020 block of the 50 states and DC with its residents (all ages, 55+); each state is checked against its own total row."""
    parts = []
    for name, ab in STATES.items():
        parts.append(state_blocks(name, ab, dl)); print(f"  {name}: {len(parts[-1]):,} blocks", flush=True)
    return pd.concat(parts, ignore_index=True)


def block_district(dl):
    z = zipfile.ZipFile(fetch(BEF, dl / "bef" / "cd119.zip")); nat = [n for n in z.namelist() if n.lower().startswith("national")][0]
    b = pd.read_csv(z.open(nat), dtype=str, keep_default_na=False); b.columns = ["block", "cd"]
    # the zip also carries the five states redrawn since the 118th Congress as separate files: they must say what the national file says
    for n in z.namelist():
        if n == nat or not n.lower().endswith(".txt"): continue
        s = pd.read_csv(z.open(n), dtype=str, keep_default_na=False); s.columns = ["block", "cd"]
        m = s.merge(b, on="block", how="left", suffixes=("", "_nat")); assert (m.cd == m.cd_nat).all(), f"{n} disagrees with {nat}"
    assert b.block.is_unique; return b


def land_shares(dl):
    rel = pd.read_csv(fetch(REL, dl / "tab20_cd11920_tract20_natl.txt"), sep="|", dtype=str, encoding="utf-8-sig")
    rel = rel[~rel.GEOID_CD119_20.str.endswith("ZZ")].copy(); rel["a"] = rel.AREALAND_PART.astype(float)
    tot = rel.groupby("GEOID_TRACT_20").a.transform("sum"); n = rel.groupby("GEOID_TRACT_20").a.transform("count")
    rel["land_share"] = np.where(tot > 0, rel.a / tot.replace(0, np.nan), 1.0 / n)   # an all-water tract: equal parts, as before
    return rel.rename(columns={"GEOID_TRACT_20": "tract", "GEOID_CD119_20": "cd_geoid"})[["tract", "cd_geoid", "land_share"]]


def reconcile(rel, tracts):
    """Each district's residents 55+ (tract counts x shares) against the Census Bureau's published district row (the same ACS release)."""
    acs = pd.read_csv(REF / "acs_demographics.csv.gz", dtype={"geo_id": str}, usecols=["geo_id", "all", "all_moe"]); acs = acs[acs.geo_id.str.startswith("5001900US")]
    pub = acs.assign(cd_geoid=acs.geo_id.str[-4:]).set_index("cd_geoid")
    m = rel.merge(tracts[["tract", "pop55"]], on="tract"); ours = (m.pop55 * m.share).groupby(m.cd_geoid).sum()
    d = pd.DataFrame({"ours": ours, "census": pub["all"].reindex(ours.index), "census_moe": pub["all_moe"].reindex(ours.index)})
    d["pct_diff"] = 100 * (d.ours - d.census) / d.census; return d


def summary(d):
    a = d.pct_diff.abs(); worst = a.sort_values(ascending=False).head(10).index
    return {"districts": int(len(d)), "districts_without_a_published_figure": int(d.census.isna().sum()), "rule_pct": TOL_PCT, "districts_outside_rule": int((a > TOL_PCT).sum()),
            "largest_abs_pct_diff": round(float(a.max()), 2), "median_abs_pct_diff": round(float(a.median()), 3), "districts_within_0.1_pct": int((a <= 0.1).sum()),
            "districts_outside_census_margin_of_error": int(((d.ours - d.census).abs() > d.census_moe).sum()),
            "largest": [{"cd_geoid": k, "ours": int(round(d.ours[k])), "census": int(d.census[k]), "census_moe": int(round(d.census_moe[k])), "pct_diff": round(float(d.pct_diff[k]), 2)} for k in worst]}


def build_parts(dl):
    """Sum the 8.1 million blocks to tract x district parts (data/ref/tract_cd119_parts.csv.gz). Returns what it counted on the way."""
    b = block_population(dl).merge(block_district(dl), on="block", how="left")
    c = {"blocks": int(len(b)), "population_2020": int(b["pop"].sum()), "population_55plus_2020": int(b.pop55.sum()), "blocks_without_a_district_row": int(b.cd.isna().sum())}
    assert b.cd.notna().all(), "blocks in the 2020 Census that the block equivalency file does not list"
    zz = b.cd == "ZZ"; c["blocks_assigned_to_no_district"] = int(zz.sum()); c["population_in_blocks_assigned_to_no_district"] = int(b.loc[zz, "pop"].sum())
    assert c["population_in_blocks_assigned_to_no_district"] == 0, "people in blocks the Census Bureau assigns to no district"
    b = b[~zz].copy(); b["tract"] = b.block.str[:11]; b["cd_geoid"] = b.block.str[:2] + b.cd
    g = b.groupby(["tract", "cd_geoid"], as_index=False).agg(blocks=("block", "size"), pop2020=("pop", "sum"), pop55_2020=("pop55", "sum")).sort_values(["tract", "cd_geoid"])
    g.to_csv(PARTS, index=False, compression={"method": "gzip", "mtime": 0}); json.dump(c, open(REF / "tract_cd119_blocks_log.json", "w"), indent=2)
    return c


def main():
    tracts = pd.read_csv(REF / "tracts_us.csv", dtype={"tract": str, "county_fips": str})
    if "--check" in sys.argv:
        rel = pd.read_csv(REF / "tract_cd119.csv", dtype={"tract": str, "cd_geoid": str}); s = summary(reconcile(rel, tracts)); print(json.dumps(s, indent=1))
        sys.exit(0 if s["districts_outside_rule"] == 0 else 1)
    args = [a for a in sys.argv[1:] if not a.startswith("--")]; dl = Path(args[0] if args else "data/census_blocks")
    log = {"weight": "2020 Census block residents aged 55+ (DHC table P12)", "sources": {"block_districts": BEF, "block_population_by_age": DHC, "land_area_fallback": REL}}
    if "--blocks" in sys.argv or not PARTS.exists(): build_parts(dl)
    log.update(json.load(open(REF / "tract_cd119_blocks_log.json")))
    g = pd.read_csv(PARTS, dtype={"tract": str, "cd_geoid": str})
    assert int(g.pop2020.sum()) == log["population_2020"] and int(g.pop55_2020.sum()) == log["population_55plus_2020"] and int(g.blocks.sum()) == log["blocks"] - log["blocks_assigned_to_no_district"], "the parts file is not the one the block log describes"
    g = g[g.tract.isin(set(tracts.tract))].merge(land_shares(dl), on=["tract", "cd_geoid"], how="left")
    by = g.groupby("tract"); t55, tall = by.pop55_2020.transform("sum"), by.pop2020.transform("sum")
    tland = by.land_share.transform(lambda x: x.fillna(0).sum()); n = by.cd_geoid.transform("size")
    # the weight a tract is divided by: residents 55+; if it had none in 2020, residents of all ages; if it had no residents, land area
    # (renormalized over the parts that have blocks; equal parts if the land file has none of them)
    g["basis"] = np.select([t55 > 0, tall > 0], ["block_residents_55plus_2020", "block_residents_all_ages_2020"], "land_area")
    g["share"] = np.select([t55 > 0, tall > 0, tland > 0], [g.pop55_2020 / t55.replace(0, np.nan), g.pop2020 / tall.replace(0, np.nan), g.land_share.fillna(0) / tland.replace(0, np.nan)], 1.0 / n)
    split = g[n > 1].copy()   # every tract a district line cuts, including those with all their older residents on one side
    out = g[g.share > 0][["tract", "cd_geoid", "share"]].sort_values(["tract", "cd_geoid"]).reset_index(drop=True)
    ssum = out.groupby("tract").share.sum(); assert ((ssum - 1).abs() < 1e-9).all(), "shares do not sum to 1"
    missing = tracts[~tracts.tract.isin(set(out.tract))]; log["tracts_without_a_district_row"] = int(len(missing)); log["pop55_in_tracts_without_a_district_row"] = int(missing.pop55.sum())
    assert log["pop55_in_tracts_without_a_district_row"] == 0, f"tracts with residents 55+ and no district: {missing.tract.tolist()[:10]}"
    # ---- what changed against land area and against an all-ages weight, and the reconciliation with the published district figures ----
    p55 = tracts.set_index("tract").pop55; nd = out.groupby("tract").cd_geoid.size(); cut = split.tract.unique()
    land = land_shares(dl); old = land[land.tract.isin(set(tracts.tract))].rename(columns={"land_share": "share"})
    allages = g.assign(share=np.where(tall > 0, g.pop2020 / tall.replace(0, np.nan), g.share))[["tract", "cd_geoid", "share"]]
    cmp_ = out.merge(old, on=["tract", "cd_geoid"], how="outer", suffixes=("", "_land")).fillna({"share": 0.0, "share_land": 0.0}); moved = ((cmp_.share - cmp_.share_land).clip(lower=0) * cmp_.tract.map(p55)).sum()
    rec = reconcile(out, tracts); fb = g[g.basis != "block_residents_55plus_2020"]
    log.update({"tracts": int(out.tract.nunique()), "districts": int(out.cd_geoid.nunique()), "rows": int(len(out)),
                "tracts_cut_by_a_district_line": int(len(cut)), "pop55_in_tracts_cut_by_a_district_line": int(p55.reindex(cut).sum()),
                "of_which_with_all_residents_55plus_on_one_side": int((nd.reindex(cut) == 1).sum()),
                "tracts_divided_between_districts": int((nd > 1).sum()), "pop55_in_tracts_divided_between_districts": int(p55.reindex(nd[nd > 1].index).sum()),
                "tracts_divided_by_all_ages_no_55plus_in_2020": int(fb[fb.basis == "block_residents_all_ages_2020"].tract.nunique()),
                "tracts_on_land_area_no_residents_in_2020": int(fb[fb.basis == "land_area"].tract.nunique()),
                "pop55_today_in_cut_tracts_not_divided_by_residents_55plus": int(p55.reindex(fb[fb.tract.isin(set(cut))].tract.unique()).sum()),
                "residents_55plus_counted_in_a_different_district_than_under_land_area": int(round(moved)),
                "districts_vs_census_published_55plus": summary(rec),
                "the_same_check_dividing_by_residents_of_all_ages": {k: v for k, v in summary(reconcile(allages, tracts)).items() if k != "largest"},
                "the_same_check_with_land_area_shares": {k: v for k, v in summary(reconcile(old, tracts)).items() if k != "largest"}})
    assert set(out.cd_geoid) == set(old.cd_geoid), "the district list differs from the land-area file's"
    out.to_csv(REF / "tract_cd119.csv", index=False)
    split = split.assign(tract_pop55=split.tract.map(p55))[["tract", "cd_geoid", "blocks", "pop2020", "pop55_2020", "share", "land_share", "basis", "tract_pop55"]].rename(columns={"land_share": "share_land"})
    split.sort_values(["tract", "cd_geoid"]).round({"share": 6, "share_land": 6}).to_csv(REF / "tract_cd119_split.csv", index=False)
    rec.round({"ours": 1, "pct_diff": 3}).rename_axis("cd_geoid").reset_index().to_csv(REF / "tract_cd119_reconciliation.csv", index=False)
    json.dump(log, open(REF / "tract_cd119_log.json", "w"), indent=2); print(json.dumps(log, indent=1))


if __name__ == "__main__":
    main()
