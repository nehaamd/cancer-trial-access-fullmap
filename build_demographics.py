#!/usr/bin/env python3
"""Who lives here, and access by group: race and ethnicity of residents 55+, median household income, and the access figures
split by group, for every county, congressional district and state and for the nation.

Source: American Community Survey 5-year estimates (config.ACS_YEAR), the same release as the site's other household figures.

    Residents 55+ by group   B01001I Hispanic or Latino; B01001H White alone, not Hispanic or Latino; B01001B Black or African American
                             alone; B01001D Asian alone; B01001C American Indian and Alaska Native alone; B01001E Native Hawaiian and
                             Other Pacific Islander alone; B01001G Two or more races. Cells 013-016 (men 55-64 ... 85+) and 028-031
                             (women). The race groups are "alone" and include Hispanic or Latino people, so the groups overlap.
    All residents 55+        B01001, the same cells as build_tracts_us.py (the site's pop55).
    Median household income  B19013, as the Census Bureau publishes it for each county, congressional district (119th Congress),
                             state and the nation. Connecticut's eight former counties have no published figure since 2022.
    Income fifths            Census tracts ranked by their own B19013 median and cut into fifths of residents 55+ nationally.

Method
  - Counts are summed from census tracts, as the access figures are (a tract split by a district boundary counts by its
    tract_cd119.csv share). A district's "who lives here" counts are the Census Bureau's own published district row instead. Margins of error of a sum are the root of the summed squares of the cell margins (the Census Bureau's
    approximation for aggregated estimates).
  - A group's figures are shown only when its count is reliable: coefficient of variation (MOE / 1.645 / estimate) at most 30%.
    Otherwise the field says too_few (fewer people than the survey can estimate well); nothing is hidden silently.
  - Access by group uses each tract's own access figures (tract_access.csv) weighted by the group's residents 55+ in the tract,
    with the definitions of tract_metrics_us.py and build_findings.py: share with no trial within 60 road-miles; the weighted median
    number of trials within 60 road-miles; share more than 60 road-miles from an NCI-designated center (no road route counts as more).
    The row "all" reproduces the published figures and is checked against them.

Output: out_adult55/demographics.json ({national, state, district, county} -> id -> record), read by build_api.py, plus
out_adult55/demographics_qc.json (tract sums against the published county, state and national estimates).
Run after build_tract_context.py and before build_findings.py (Key findings carries the national rows) and build_api.py:  python3 build_demographics.py [--refetch]
"""
import json, math, sys
import config
from pathlib import Path
import numpy as np, pandas as pd, requests

ROOT = Path(__file__).resolve().parent
OUTDIR = ROOT / "out_adult55" if (ROOT / "out_adult55").is_dir() else ROOT
BASE = config.acs_url("{}")
BAD = {"", "-666666666", "-999999999", "-888888888", "-222222222", "-333333333", "-555555555"}
CV_MAX = 0.30
GROUPS = {   # key: (table, label)
    "hispanic": ("b01001i", "Hispanic or Latino"),
    "white_nh": ("b01001h", "White, not Hispanic or Latino"),
    "black": ("b01001b", "Black or African American"),
    "asian": ("b01001d", "Asian"),
    "aian": ("b01001c", "American Indian and Alaska Native"),
    "nhpi": ("b01001e", "Native Hawaiian and Other Pacific Islander"),
    "multi": ("b01001g", "Two or more races"),
}
CELLS_RACE = [13, 14, 15, 16, 28, 29, 30, 31]                       # B01001A-I: 55-64, 65-74, 75-84, 85+, men then women
CELLS_ALL = list(range(17, 26)) + list(range(41, 50))                # B01001: 55-59 ... 85+, men then women (build_covariates.py)
INCOME_FIFTHS = ["income_q1", "income_q2", "income_q3", "income_q4", "income_q5"]
INCOME_LABEL = {"income_q1": "Lowest-income fifth of neighborhoods", "income_q2": "Second fifth", "income_q3": "Middle fifth",
                "income_q4": "Fourth fifth", "income_q5": "Highest-income fifth of neighborhoods"}


def find(name):
    for d in (ROOT, ROOT / "data" / "ref", ROOT / "out_adult55", ROOT / "docs", ROOT / "data" / "raw"):
        if (d / name).exists(): return d / name
    sys.exit(f"build_demographics: missing input {name}")


def stream(table, cells, prefix_keep):
    """Stream one ACS table; return {geo_id: (estimate, moe)} for rows whose GEO_ID starts with one of prefix_keep, summing the
    given cells (moe = root of summed squares). A suppressed cell makes the row's value NaN."""
    up = table.upper(); out = {}
    with requests.get(BASE.format(table), stream=True, timeout=1800) as r:
        r.raise_for_status(); r.encoding = "utf-8"; idx = None
        for line in r.iter_lines(decode_unicode=True):
            if not line: continue
            if idx is None:
                h = line.split("|"); idx = {c: i for i, c in enumerate(h)}
                ecols = [idx[f"{up}_E{c:03d}"] for c in cells]; mcols = [idx[f"{up}_M{c:03d}"] for c in cells]; continue
            if not line.startswith(prefix_keep): continue
            p = line.split("|")
            es = [p[i] for i in ecols]; ms = [p[i] for i in mcols]
            if any(x in BAD for x in es): out[p[0]] = (np.nan, np.nan); continue
            moe = math.sqrt(sum(float(x) ** 2 for x in ms if x not in BAD))
            out[p[0]] = (sum(float(x) for x in es), moe)
    print(f"  {table}: {len(out):,} rows", flush=True)
    return out


KEEP = ("1400000US", "0500000US", "0400000US", "0100000US", "5001900US")


def fetch():
    cache = (ROOT / "data" / "ref" if (ROOT / "data" / "ref").is_dir() else ROOT) / "acs_demographics.csv.gz"   # the extract as downloaded (about 5 MB), so a refresh does not depend on the Census site
    if config.acs_cache_ok(cache) and "--refetch" not in sys.argv:
        return pd.read_csv(cache, dtype={"geo_id": str}).set_index("geo_id")
    cols = {}
    for k, (table, _) in GROUPS.items():
        d = stream(table, CELLS_RACE, KEEP); cols[k] = {g: v[0] for g, v in d.items()}; cols[k + "_moe"] = {g: v[1] for g, v in d.items()}
    d = stream("b01001", CELLS_ALL, KEEP); cols["all"] = {g: v[0] for g, v in d.items()}; cols["all_moe"] = {g: v[1] for g, v in d.items()}
    d = stream("b19013", [1], KEEP); cols["income"] = {g: v[0] for g, v in d.items()}; cols["income_moe"] = {g: v[1] for g, v in d.items()}
    df = pd.DataFrame(cols).round(1); df.index.name = "geo_id"
    df.reset_index().to_csv(cache, index=False); config.acs_cache_mark(cache)
    return df


def reliable(est, moe):
    return bool(est is not None and np.isfinite(est) and est > 0 and np.isfinite(moe) and (moe / 1.645) / est <= CV_MAX)


def wmedian(vals, w):
    o = np.argsort(vals, kind="stable"); v, ww = vals[o], w[o]; W = ww.sum()
    if W <= 0: return None
    return int(v[np.searchsorted(np.cumsum(ww), W / 2)])


def access(g, w):
    """Access figures for weights w over the tracts in g (same definitions as tract_metrics_us.py / build_findings.py)."""
    W = float(w.sum())
    if W <= 0: return None
    t60 = g.trials_within_60rdmi.to_numpy(); nci = g.road_mi_nci.to_numpy()
    return {"pct_zero_trials_within_60rdmi": round(100 * float(w[t60 == 0].sum()) / W, 1),
            "median_trials_within_60rdmi": wmedian(t60.astype(float), w),
            "pct_gt60rdmi_nci": round(100 * float(w[nci > 60].sum()) / W, 1)}


def summarize(g, share, published_income, published_row=None):
    """One place's record. g: its tracts (a DataFrame with group counts and access columns); share: each tract's weight (1, or the
    district share). published_income: (estimate, moe) or None."""
    s = share.to_numpy()
    all_n = float((g["all"].fillna(0).to_numpy() * s).sum()); all_m = math.sqrt(float(((g["all_moe"].fillna(0).to_numpy() * s) ** 2).sum()))
    rec = {"pop55": int(round(all_n)), "pop55_moe": int(round(all_m)), "groups": {}, "access": {}}
    rec["access"]["all"] = {**access(g, g["all"].fillna(0).to_numpy() * s), "people": int(round(all_n)), "reliable": True} if all_n > 0 else None
    for k in GROUPS:
        n = float((g[k].fillna(0).to_numpy() * s).sum()); m = math.sqrt(float(((g[k + "_moe"].fillna(0).to_numpy() * s) ** 2).sum()))
        ok = reliable(n, m)
        # who lives here: a congressional district uses the Census Bureau's own published row (a tract split by a district line is
        # shared out by where its residents 55+ of all groups lived in 2020, which is fine for an access share but can misplace a small group's count)
        pn, pm, pall = n, m, all_n
        if published_row is not None and np.isfinite(published_row.get(k, np.nan)) and np.isfinite(published_row.get("all", np.nan)) and published_row["all"] > 0:
            pn, pm, pall = float(published_row[k]), float(published_row[k + "_moe"]), float(published_row["all"])
        pok = reliable(pn, pm)
        rec["groups"][k] = {"people": int(round(pn)) if pok else None, "pct": round(100 * pn / pall, 1) if pok and pall > 0 else None,
                            "moe": int(round(pm)), "reliable": pok}
        rec["access"][k] = {**access(g, g[k].fillna(0).to_numpy() * s), "people": int(round(n)), "reliable": True} if ok else {"reliable": False}
    for q in INCOME_FIFTHS:
        mask = (g.income_fifth == q).to_numpy(); w = g["all"].fillna(0).to_numpy() * s * mask
        n = float(w.sum()); m = math.sqrt(float(((g["all_moe"].fillna(0).to_numpy() * s * mask) ** 2).sum()))
        ok = reliable(n, m)
        rec["access"][q] = {**access(g, w), "people": int(round(n)), "reliable": True} if ok else {"reliable": False}
    if published_income and np.isfinite(published_income[0]):
        rec["median_household_income"] = {"value": int(published_income[0]), "moe": int(published_income[1]) if np.isfinite(published_income[1]) else None}
    else:
        rec["median_household_income"] = None
    return rec


def main():
    acs = fetch()
    tr = pd.read_csv(find("tract_access.csv"), dtype={"tract": str, "county_fips": str},
                     usecols=["tract", "county_fips", "pop55", "trials_within_60rdmi", "road_mi_nci"])
    rel = pd.read_csv(find("tract_cd119.csv"), dtype={"tract": str, "cd_geoid": str}); rel["share"] = rel.share.astype(float)

    # tracts: Connecticut is keyed on its legacy counties in the map and on planning regions in the ACS; tract codes match
    tacs = acs[acs.index.str.startswith("1400000US")].copy(); tacs.index = tacs.index.str[-11:]
    ct = {g[:2] + g[-6:]: g for g in tacs.index if g.startswith("09")}
    tr["acs_key"] = np.where(tr.tract.str.startswith("09"), (tr.tract.str[:2] + tr.tract.str[-6:]).map(ct), tr.tract)
    tr = tr.join(tacs, on="acs_key")
    matched = tr["all"].notna()
    print(f"tracts matched to the ACS: {matched.sum():,} of {len(tr):,}; residents 55+ on matched tracts {100 * tr.pop55[matched].sum() / tr.pop55.sum():.2f}%")
    # Control each tract's counts to the site's own residents 55+ (tract_access.csv pop55, which sums to the published county figures).
    # In the 2020-2024 release the two agree everywhere except Suffolk County, New York, whose 369 tract rows sum to about 3.8% fewer
    # residents 55+ than the county row the site's figures match. Scaling keeps each tract's shares and makes every count add up to
    # the population the rest of the site uses. The tracts adjusted are recorded in demographics_qc.json.
    diff = (tr["all"].fillna(0) - tr.pop55).abs(); adj = tr[(diff > 0.5) & (tr["all"].fillna(0) > 0)]
    print(f"B01001 55+ against the site's pop55: total {tr['all'].sum():,.0f} vs {tr.pop55.sum():,}; tracts differing: {(diff > 0.5).sum():,} in {adj.county_fips.nunique()} counties")
    f = (tr.pop55 / tr["all"]).where(tr["all"].fillna(0) > 0, 1.0)
    for k in list(GROUPS) + ["all"]: tr[k] = tr[k] * f; tr[k + "_moe"] = tr[k + "_moe"] * f
    # In those counties the tract rows' mix of groups also differs from the county row, so each group is then scaled to the Census
    # Bureau's published county count for that group (the tracts keep their relative shares of the group).
    for cf in adj.county_fips.unique():
        gid = "0500000US" + cf
        if gid not in acs.index: continue
        sel = tr.county_fips == cf
        for k in GROUPS:
            tot, pubv = tr.loc[sel, k].sum(), acs.at[gid, k]
            if tot > 0 and np.isfinite(pubv): g_ = pubv / tot; tr.loc[sel, k] *= g_; tr.loc[sel, k + "_moe"] *= g_
    tr.loc[tr["all"].isna() | (tr["all"] <= 0), "all"] = tr.pop55   # a tract the ACS leaves blank keeps the site's count (it has no group counts)
    adjusted = {"tracts": int(len(adj)), "by_county": {c: int(n) for c, n in adj.groupby("county_fips").size().items()},
                "factor_range": [round(float(f[adj.index].min()), 4), round(float(f[adj.index].max()), 4)] if len(adj) else None}

    # income fifths: tracts ranked by median household income, cut at fifths of residents 55+ (tracts with no published median are left out)
    ok = tr.income.notna() & (tr["all"].fillna(0) > 0)
    srt = tr[ok].sort_values("income"); cum = srt["all"].cumsum() / srt["all"].sum()
    cuts = [float(srt.income[cum >= q].iloc[0]) for q in (0.2, 0.4, 0.6, 0.8)]
    tr["income_fifth"] = None
    tr.loc[ok, "income_fifth"] = pd.cut(tr.loc[ok, "income"], [-np.inf] + cuts + [np.inf], labels=INCOME_FIFTHS, right=True).astype(str)
    cover = 100 * tr["all"][ok].sum() / tr["all"].sum()
    print(f"income fifths: cut points {[int(c) for c in cuts]}; residents 55+ in tracts with a published median {cover:.1f}%")

    pub = lambda gid: (acs.at[gid, "income"], acs.at[gid, "income_moe"]) if gid in acs.index else None
    one = pd.Series(1.0, index=tr.index)
    out = {"meta": {"source": f"U.S. Census Bureau, American Community Survey {config.ACS_SPAN} 5-year estimates (tables B01001, B01001B-I, B19013)",
                    "acs_year": config.ACS_YEAR, "acs_span": config.ACS_SPAN.replace("-", "–"), "cv_max": CV_MAX, "income_fifth_cuts": [int(c) for c in cuts], "income_cover_pct": round(cover, 1),
                    "groups": {k: v[1] for k, v in GROUPS.items()}, "income_fifths": INCOME_LABEL},
           "national": {"US": summarize(tr, one, pub("0100000US"))}, "state": {}, "district": {}, "county": {}}
    tr["state_fips"] = tr.county_fips.str[:2]
    for sf, g in tr.groupby("state_fips"): out["state"][sf] = summarize(g, one.loc[g.index], pub("0400000US" + sf))
    for cf, g in tr.groupby("county_fips"): out["county"][cf] = summarize(g, one.loc[g.index], None if cf.startswith("09") else pub("0500000US" + cf))
    m = rel.merge(tr, on="tract", how="inner")
    for cd, g in m.groupby("cd_geoid"):
        gid = "5001900US" + cd
        out["district"][cd] = summarize(g, g.share, pub(gid), acs.loc[gid] if gid in acs.index else None)

    # QC: tract sums against the Census Bureau's own published counts (non-Connecticut counties, states, nation)
    qc = {}
    for level, prefix, keys in (("county", "0500000US", [k for k in out["county"] if not k.startswith("09")]), ("state", "0400000US", list(out["state"])), ("national", "0100000US", ["US"])):
        worst = {}
        for k in keys:
            gid = prefix + ("" if k == "US" else k)
            if gid not in acs.index: continue
            rec = out[level][k]
            for grp in list(GROUPS) + ["all"]:
                tsum = rec["pop55"] if grp == "all" else (tr.loc[(tr.county_fips == k) if level == "county" else (tr.state_fips == k) if level == "state" else tr.index, grp].sum())
                p = acs.at[gid, grp]
                if not np.isfinite(p): continue
                d = abs(float(tsum) - float(p)); rel_d = d / max(float(p), 1)
                if grp not in worst or d > worst[grp][0]: worst[grp] = (d, rel_d, k, float(tsum), float(p))
        qc[level] = {g: {"max_abs_diff": round(v[0], 1), "rel": round(v[1], 5), "where": v[2], "tract_sum": round(v[3]), "published": round(v[4])} for g, v in worst.items()}
    qc["controlled_to_site_pop55"] = adjusted
    (OUTDIR / "demographics_qc.json").write_text(json.dumps(qc, indent=1))
    print("QC, tract sums against published estimates (largest gap per group):")
    for level, d in qc.items():
        if level in ("county", "state", "national"): print(f"  {level}: " + "; ".join(f"{g} {v['max_abs_diff']:,.0f} ({v['where']})" for g, v in d.items()))

    (OUTDIR / "demographics.json").write_text(json.dumps(out, separators=(",", ":")))
    nat = out["national"]["US"]
    print("national, residents 55+:", nat["pop55"], {k: v["pct"] for k, v in nat["groups"].items()})
    print("national access, all:", nat["access"]["all"])
    for lv in ("county", "district", "state"):
        tot = len(out[lv]) * len(GROUPS); rel_n = sum(r["groups"][k]["reliable"] for r in out[lv].values() for k in GROUPS)
        print(f"{lv}: {len(out[lv]):,} places; group figures reliable {rel_n:,} of {tot:,} ({100 * rel_n / tot:.0f}%); median income published {sum(1 for r in out[lv].values() if r['median_household_income']):,}")


if __name__ == "__main__":
    main()
