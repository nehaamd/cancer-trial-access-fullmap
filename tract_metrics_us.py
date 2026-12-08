"""Tier 2.2 — tract-level access on the road network, and population-55+-weighted district / state / national metrics.

Reads data/roads/route_cache.npz (from route_us.py), data/ref/tracts_us.csv, data/ref/tract_cd119.csv, site assignments and trial table.
Writes out_adult55/tract_access.csv, district_metrics_v3.csv, state_metrics_v3.csv, national_metrics_v3.json, tract_metrics_log.json.

District weights: each tract-district record carries weight = tract pop 55+ x the share of the tract's residents 55+ who live in the
district (2020 Census blocks and the 119th Congress block equivalency file: build_tract_cd119.py; land-area shares until December 2026).
Tracts wholly inside one district (the vast majority) have share 1.
A tract with no road route to a target is treated as beyond every distance threshold and counted in pct_no_road_route_*;
medians are over residents with a road route (the same rule as build_rucc.py), and a median is NOROAD only when no resident has one.
    python3 tract_metrics_us.py                      full run (needs data/roads/route_cache.npz)
    python3 tract_metrics_us.py --from-tract-access  recompute the district / state / national files from out_adult55/tract_access.csv
"""
import json, sys
import config
from pathlib import Path
import numpy as np, pandas as pd
from scipy import sparse

REF, OUT, ROADS, RAW = Path("data/ref"), Path("out_adult55"), Path("data/roads"), Path("data/raw")
NOROAD = 999.0
# Road-mile limits a tract's trials are counted within (trials_within_<band>rdmi). 60 is the headline; 30 and 90 are the manuscript's
# sensitivity limits (90 added December 2026); 120 is the furthest distance route_sites_us.py keeps (its BAND_MAX).
BANDS = (30, 60, 90, 120)
PHASE_MAP = {"PHASE1": "1", "EARLY_PHASE1": "1", "PHASE1;PHASE2": "1-2", "PHASE2": "2", "PHASE2;PHASE3": "2-3", "PHASE3": "3", "PHASE4": "4", "": "NA", "NA": "NA"}
SPONSOR_MAP = {"INDUSTRY": "industry", "NIH": "nih_federal", "FED": "nih_federal", "OTHER": "academic_other", "OTHER_GOV": "academic_other", "NETWORK": "academic_other", "INDIV": "academic_other", "UNKNOWN": "academic_other"}


def load_trials():
    t = pd.read_csv(RAW / "trials.csv", dtype=str, keep_default_na=False)  # keep_default_na: the registry phase "NA" (not applicable) is real data
    t = t[pd.to_numeric(t.max_age_years, errors="coerce").fillna(999) >= 55].copy()
    ct = pd.read_csv(RAW / "trial_cancer_type.csv", dtype=str).set_index("nct_id")
    t["cancer_type"] = t.nct_id.map(ct.cancer_type).fillna("other_unclassified")
    t["phase"] = t.phases.map(lambda p: PHASE_MAP.get(p, "NA")); t["sponsor"] = t.lead_sponsor_class.map(lambda s: SPONSOR_MAP.get(s, "academic_other"))
    return t.reset_index(drop=True)


def main():
    z = np.load(ROADS / "route_cache.npz", allow_pickle=True)
    tr = pd.read_csv(REF / "tracts_us.csv", dtype={"tract": str, "county_fips": str})
    assert (tr.tract.values == z["tract"]).all(), "route cache tract order does not match tracts_us.csv"
    fips = z["county_fips"]; k_of = {f: k for k, f in enumerate(fips)}
    trials = load_trials(); j_of = {n: j for j, n in enumerate(trials.nct_id)}
    sites = pd.read_csv(OUT / "site_assignment_qc.csv", dtype=str).fillna(""); sites = sites[(sites.county_fips != "") & sites.nct_id.isin(j_of)]
    # county x trial membership (sparse, bool)
    rows = sites.county_fips.map(k_of).values; cols = sites.nct_id.map(j_of).values
    M = sparse.coo_matrix((np.ones(len(rows), bool), (rows, cols)), shape=(len(fips), len(trials))).tocsr(); M.data[:] = True; M.sum_duplicates()
    cnt_county = np.asarray(M.sum(axis=1)).ravel()
    cm = pd.read_csv(OUT / "county_metrics.csv", dtype={"county_fips": str}).set_index("county_fips")
    assert (cm.reindex(fips).trials_in_county.values == cnt_county).all(), "trial-per-county recount disagrees with metrics_us.py"
    # tract x site-point proximity (sparse) per band — facility-level routing (route_sites_us.py); falls back to county centers if absent
    nT = len(tr); zs = None
    if (ROADS / "route_cache_sites.npz").exists():
        zs = np.load(ROADS / "route_cache_sites.npz", allow_pickle=True); assert (zs["tract"] == tr.tract.values).all() and (zs["trial_ids"] == trials.nct_id.values).all()
        SM = sparse.csr_matrix((np.ones(len(zs["S_indices"]), np.int32), zs["S_indices"], zs["S_indptr"]), shape=tuple(zs["S_shape"]))  # site point x trial
        pt_src, pt_t, pt_mi, n_src, SRC = zs["pt_src"], zs["pt_t"], zs["pt_mi"], SM.shape[0], SM
        print("using facility-level routing:", SM.shape[0], "site points", flush=True)
    else:
        pt_src, pt_t, pt_mi, n_src, SRC = z["pt_src"], z["pt_t"], z["pt_mi"], len(fips), M.astype(np.int32)
    one_hot = {}
    ctypes = pd.read_csv(RAW / "trial_cancer_type.csv", dtype=str, keep_default_na=False).set_index("nct_id")
    for name, keyser in (("cancer_type", trials.cancer_type), ("phase", trials.phase), ("sponsor", trials.sponsor)):
        if name == "cancer_type":
            # multi-label: a trial counts under every named cancer its conditions name (so basket trials naming colorectal count under
            # colorectal), and additionally under "multi" (its primary bucket) so the basket share stays visible. Same rule as the web filter.
            named = sorted(c for c in keyser.unique() if c not in ("multi", "other_unclassified")); cats = named + ["multi", "other_unclassified"]; ci = {c: i for i, c in enumerate(cats)}
            rows_, cols_ = [], []
            for j, (nct, prim) in enumerate(zip(trials.nct_id, keyser)):
                m = [c for c in str(ctypes.categories_matched.get(nct, "")).split(";") if c in ci]
                for c in (m if m else ([] if prim == "other_unclassified" else [prim])): rows_.append(j); cols_.append(ci[c])
                if prim in ("multi", "other_unclassified"): rows_.append(j); cols_.append(ci[prim])
            C = sparse.coo_matrix((np.ones(len(rows_)), (rows_, cols_)), shape=(len(trials), len(cats))).tocsr(); C.data[:] = 1; C.sum_duplicates()
        else:
            cats = sorted(keyser.unique()); C = sparse.coo_matrix((np.ones(len(trials)), (np.arange(len(trials)), keyser.map({c: i for i, c in enumerate(cats)}).values)), shape=(len(trials), len(cats))).tocsr()
        one_hot[name] = (cats, C)
    out = {}
    for band in BANDS:
        ok = pt_mi <= band
        P = sparse.coo_matrix((np.ones(ok.sum(), bool), (pt_t[ok], pt_src[ok])), shape=(nT, n_src)).tocsr(); P.data[:] = True; P.sum_duplicates()
        pool = (P @ SRC); pool.data[:] = 1; pool = pool.astype(np.int32)   # tract x trial, 1 if a recruiting site is within the band
        out[f"trials_within_{band}rdmi"] = np.asarray(pool.sum(axis=1)).ravel()
        if band == 60:
            for name, (cats, C) in one_hot.items():
                counts = np.asarray((pool @ C).todense())
                for i, c in enumerate(cats): out[f"t60_{name}_{c}"] = counts[:, i].astype(int)
    for k, v in out.items(): tr[k] = v
    for lab in ("broad", "lim", "nci"):
        d = z[f"t_{lab}"]; h = z[f"t_{lab}_hr"]
        tr[f"road_mi_{lab}"] = np.where(np.isfinite(d), np.round(d, 1), NOROAD); tr[f"drive_hr_{lab}"] = np.where(np.isfinite(h), np.round(h, 2), NOROAD)
    cent = pd.read_csv(REF / "county_centroids.csv", dtype={"county_fips": str}); nci = config.nci_targets()
    # "District of Columbia" once (until October 2026 the tract labels, and from them the "most often" broad menu of DC, DC-98, MD-4 and MD-5
    # on the pages, read "District of Columbia, District of Columbia"). Only DC: seven counties share their state's name (Oklahoma County,
    # New York County, Utah County, ...) and keep the state ("Oklahoma, Oklahoma"), or the label would read as the state.
    cname = np.where(cent.state_fips.astype(str).str.zfill(2) == "11", cent.county_name, cent.county_name + ", " + cent.state_name)
    tr["nearest_broad"] = np.where(z["t_broad_src"] >= 0, cname[np.clip(z["t_broad_src"], 0, None)], "NO ROAD CONNECTION")
    tr["nearest_nci"] = np.where(z["t_nci_src"] >= 0, nci.name.values[np.clip(z["t_nci_src"], 0, None)], "NO ROAD CONNECTION")
    tr.loc[tr.road_mi_broad == 0, "nearest_broad"] = cname[tr.loc[tr.road_mi_broad == 0, "county_fips"].map(k_of).values]
    tr["trials_in_own_county"] = cnt_county[tr.county_fips.map(k_of).values]
    # county household context and all-sites incidence inherited by each tract (ACS household tables and State Cancer Profiles are
    # county-level); district/state figures below are residents-55+-weighted means of the county values, so a district that is
    # 70% one county and 30% another gets a 70/30 blend by where its older residents live — not by land area.
    cov = pd.read_csv(REF / "county_covariates.csv", dtype={"county_fips": str}).set_index("county_fips")
    for col, src_ in (("acs_no_vehicle", "pct_hh_no_vehicle"), ("acs_uninsured", "uninsured_rate"), ("acs_uninsured_55_64", "uninsured_rate_55_64"), ("acs_poverty", "poverty_rate")):
        tr[col] = tr.county_fips.map(cov[src_])
    tr["acs_broadband"] = tr.county_fips.map(100 * cov.hh_broadband / cov.hh_total.replace(0, np.nan))
    inc = pd.read_csv(REF / "cancer_incidence_county.csv", dtype={"county_fips": str}); inc = inc[inc.site == "all"].set_index("county_fips")
    tr["inc_all_rate"] = tr.county_fips.map(inc.rate.where(inc.status.isin(["ok", "small_numbers"])))
    tr["inc_all_cases"] = tr.county_fips.map(inc.avg_annual_count.where(inc.status.isin(["ok", "small_numbers"])))
    tr["on_main_road_network"] = (z["t_component"] == int(z["main_component"])).astype(int)
    tr.to_csv(OUT / "tract_access.csv", index=False)
    aggregate(tr)


def aggregate(tr):
    """District, state and national metrics from the tract table (tract_access.csv)."""
    # ---- district metrics ----
    rel = pd.read_csv(REF / "tract_cd119.csv", dtype={"tract": str, "cd_geoid": str}); rel["share"] = rel.share.astype(float)
    m = rel.merge(tr, on="tract", how="inner"); m["w"] = m.pop55 * m.share
    tcols = [c for c in tr.columns if c.startswith("t60_")]
    bands = [b for b in BANDS if f"trials_within_{b}rdmi" in tr.columns]   # a tract table written before December 2026 has no 90-mile column
    # each county's average annual cancer cases (State Cancer Profiles, a county figure) are apportioned to an area by the share of the
    # county's residents 55+ who live in it, as build_tract_context.py does for the published ctx blocks: a district inside one big county
    # gets its share of the county's cases, not the whole county's, and a county split between districts is counted once in total.
    # For a state or the nation every tract of a county is present with share 1, so the apportioned sum is the county's own count.
    cpop = tr.groupby("county_fips").pop55.sum().replace(0, np.nan)

    def agg(g):
        W = g.w.sum()
        if W == 0: return pd.Series({"pop55": 0})
        wm = lambda c: float((g[c] * g.w).sum() / W); pct = lambda mask: round(100 * float(g.loc[mask, "w"].sum() / W), 1)
        def modal(g_, name, dist):   # the target most residents with a road route are nearest to; the no-route label only when nobody has a route
            h = g_[g_[dist] < NOROAD]; return (h if len(h) else g_).groupby(name).w.sum().idxmax()
        def shares(g_, name, dist, top=3):   # the targets nearest to the most residents, as [name, % of all residents 55+] for the top few (residents with a road route; the
            h = g_[g_[dist] < NOROAD]; s = h.groupby(name).w.sum().sort_values(ascending=False).head(top)   # rest, incl. no-route, is the remainder to 100). JSON, one cell
            return json.dumps([[n, round(100 * float(v) / W, 1)] for n, v in s.items()])
        def wmed(c):   # population-weighted median over residents with a road route; NOROAD when no resident has one
            s = g[g[c] < NOROAD].sort_values(c); Wr = s.w.sum()
            return float(s.loc[s.w.cumsum() >= Wr / 2, c].iloc[0]) if Wr > 0 else NOROAD
        r = {"pop55": int(round(W)), "n_tracts": len(g),
             "pct_zero_trials_within_60rdmi": pct(g.trials_within_60rdmi == 0), "pct_lt20_trials_within_60rdmi": pct(g.trials_within_60rdmi < 20),
             "pct_lt100_trials_within_60rdmi": pct(g.trials_within_60rdmi < 100), "pct_in_zero_trial_county": pct(g.trials_in_own_county == 0),
             # the same share at the other distance limits (the manuscript's sensitivity analysis: 30 and 90 road-miles)
             **{f"pct_zero_trials_within_{b}rdmi": pct(g[f"trials_within_{b}rdmi"] == 0) for b in bands if b != 60},
             "pct_gt60rdmi_broad_menu": pct(g.road_mi_broad > 60), "pct_gt120rdmi_broad_menu": pct(g.road_mi_broad > 120),
             "pct_gt60rdmi_limited_menu": pct(g.road_mi_lim > 60), "pct_gt60rdmi_nci": pct(g.road_mi_nci > 60), "pct_gt120rdmi_nci": pct(g.road_mi_nci > 120),
             "pct_no_road_route_broad": pct(g.road_mi_broad >= NOROAD), "pct_no_road_route_nci": pct(g.road_mi_nci >= NOROAD),
             "median_road_mi_nci": round(wmed("road_mi_nci"), 0), "median_road_mi_broad_menu": round(wmed("road_mi_broad"), 0), "median_road_mi_limited_menu": round(wmed("road_mi_lim"), 0),
             "wmean_trials_within_60rdmi": round(wm("trials_within_60rdmi"), 0), "wmean_trials_within_30rdmi": round(wm("trials_within_30rdmi"), 0),
             **({"wmean_trials_within_90rdmi": round(wm("trials_within_90rdmi"), 0)} if 90 in bands else {}), "wmean_trials_within_120rdmi": round(wm("trials_within_120rdmi"), 0), "wmean_trials_in_own_county": round(wm("trials_in_own_county"), 0),
             "modal_nearest_nci": modal(g, "nearest_nci", "road_mi_nci"), "modal_nearest_broad": modal(g, "nearest_broad", "road_mi_broad"),
             "nearest_nci_shares": shares(g, "nearest_nci", "road_mi_nci"), "nearest_broad_shares": shares(g, "nearest_broad", "road_mi_broad")}
        for c in tcols: r["wmean_" + c] = round(wm(c), 0)
        def wm_avail(c):
            m = g[c].notna(); Wm = g.loc[m, "w"].sum(); return (round(float((g.loc[m, c] * g.loc[m, "w"]).sum() / Wm), 1) if Wm > 0 else None, round(100 * float(Wm / W), 1))
        for c in ("acs_no_vehicle", "acs_broadband", "acs_uninsured", "acs_uninsured_55_64", "acs_poverty", "inc_all_rate"): r[c], r[c + "_pop_covered_pct"] = wm_avail(c)
        r["inc_all_cases_sum"] = int(round(float((g.inc_all_cases.fillna(0) * g.w / g.county_fips.map(cpop)).fillna(0).sum()))) if "county_fips" in g else None
        return pd.Series(r)
    dist = m.groupby("cd_geoid").apply(agg, include_groups=False).reset_index()
    dist["state_fips"] = dist.cd_geoid.str[:2]; dist["cd"] = dist.cd_geoid.str[2:]
    dist.to_csv(OUT / "district_metrics_v3.csv", index=False)
    # share check: every tract's shares sum to 1
    ssum = rel.groupby("tract").share.sum(); share_bad = int(((ssum - 1).abs() > 1e-6).sum())
    # ---- state and national (whole tracts, no shares) ----
    tr["w"] = tr.pop55; tr["state_fips"] = tr.county_fips.str[:2]
    st = tr.groupby("state_fips").apply(agg, include_groups=False).reset_index(); st.to_csv(OUT / "state_metrics_v3.csv", index=False)
    nat = agg(tr); nat = {k: (int(v) if isinstance(v, (np.integer,)) else float(v) if isinstance(v, (np.floating,)) else v) for k, v in nat.items()}
    # kept with every snapshot, so a later refresh knows whether two pulls were calculated the same way. A re-aggregation of an existing
    # tract table (--from-tract-access) keeps that table's own version (its stamp, or the version in force at its pull date), so re-running
    # it on old files does not mark them with rules that were registered later.
    nat["method_version"] = config.METHOD_VERSION
    if "--from-tract-access" in sys.argv:
        try:
            prev = json.load(open(OUT / "national_metrics_v3.json")).get("method_version", 1)
            pulled = json.load(open("data/raw/fetch_log.json")).get("timestamp_utc", "")
            nat["method_version"] = config.method_of(prev, pulled)
        except (OSError, ValueError) as e:   # no stamp to keep: say so, since the current version may postdate this tract table's rules
            print(f"WARNING: --from-tract-access could not read the existing method stamp ({type(e).__name__}: {e}); national_metrics_v3.json is "
                  f"stamped with the current METHOD_VERSION {config.METHOD_VERSION}, which may be later than the rules this tract table was calculated with", flush=True)
    json.dump(nat, open(OUT / "national_metrics_v3.json", "w"), indent=2, default=str)
    # invariants
    mono = np.zeros(len(tr), bool); zmono = 0
    for a, b in zip(bands, bands[1:]):   # more road-miles can only add trials, and can only lower the share of residents with none
        mono |= (tr[f"trials_within_{a}rdmi"] > tr[f"trials_within_{b}rdmi"]).values
        zmono += int((dist[f"pct_zero_trials_within_{b}rdmi"] > dist[f"pct_zero_trials_within_{a}rdmi"] + 1e-9).sum())
    # a tract on an island with no road to the mainland (road_islands.py) has no road to its own county's menu: Vashon Island in King County
    isl_f = REF / "road_islands_tracts.csv"; joined = ~tr.tract.isin(set(pd.read_csv(isl_f, dtype=str).tract)) if isl_f.exists() else np.ones(len(tr), bool)
    inv = {"tract_pool_monotone_violations": int(mono.sum()), "distance_bands": bands, "district_pct_zero_trials_monotone_violations": zmono,
           "tract_broad_ge_limited_violations": int((tr.road_mi_broad < tr.road_mi_lim - 1e-6).sum()),
           "tract_in_menu_county_nonzero_violations": int((joined & (tr.trials_in_own_county >= 100) & (tr.road_mi_broad > 0)).sum() + (joined & (tr.trials_in_own_county >= 20) & (tr.road_mi_lim > 0)).sum()),
           "tracts_where_own_county_trials_exceed_60mi_pool": int((tr.trials_in_own_county > tr.trials_within_60rdmi).sum()),  # expected >0 with facility routing: a large county's trials can be >60 road-mi from some of its own tracts
           "pop55_in_those_tracts": int(tr.pop55[tr.trials_in_own_county > tr.trials_within_60rdmi].sum()),
           "district_pct120_le_pct60_violations": int((dist.pct_gt120rdmi_broad_menu > dist.pct_gt60rdmi_broad_menu + 1e-9).sum()),
           "tract_share_sum_not_1": share_bad, "districts": len(dist), "district_pop55_total": int(dist.pop55.sum()), "tract_pop55_total": int(tr.pop55.sum()),
           "tracts_with_no_district_row": int((~tr.tract.isin(set(rel.tract))).sum()), "pop55_in_tracts_with_no_district_row": int(tr.loc[~tr.tract.isin(set(rel.tract)), "pop55"].sum())}
    json.dump({"national": nat, "invariants": inv}, open(OUT / "tract_metrics_log.json", "w"), indent=2, default=str)
    print(json.dumps(inv, indent=1)); print({k: nat[k] for k in ("pop55", "pct_zero_trials_within_60rdmi", "pct_lt20_trials_within_60rdmi", "pct_in_zero_trial_county", "pct_gt60rdmi_broad_menu", "pct_gt120rdmi_broad_menu", "pct_gt60rdmi_nci", "median_road_mi_nci", "pct_no_road_route_broad")})


if __name__ == "__main__":
    if "--from-tract-access" in sys.argv:
        aggregate(pd.read_csv(OUT / "tract_access.csv", dtype={"tract": str, "county_fips": str}))
    else:
        main()
