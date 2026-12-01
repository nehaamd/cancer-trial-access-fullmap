"""Data for find.html (ZIP-code lookup): ZCTA centroids with their county, and the coordinates of every recruiting-site
location ("site point") in the web payload. Nothing here is personal data; the page does all matching in the browser.

Sources: zcta_popcenter.csv (each ZIP code area's population-weighted center, build_zcta_centers.py; where that file is absent the
Census internal points of zcta_pop55.csv are used, which for a large or split ZIP code lie far from its residents: 183 miles for
99701, Fairbanks), zcta_pop55.csv (the ZIP code areas and their residents 55+, config.ACS_YEAR release), zcta_county.csv (ZCTA -> county, the same
file the pipeline uses to assign sites to counties), sitepoints.csv (site-point coordinates from route_sites_us.py; order = DATA.SP).

Writes docs/find_data.js (window.FIND): {zcta: {"77030": [lat, lon, "48201"], ...}, sp: [[lat, lon, "48201"], ...], meta},
and docs/zip_county.json ({county: [its ZIP codes]}), which the map's search box loads the first time a ZIP code is typed.
A ZIP code that is no Census area (a post-office-box or single-building ZIP such as 48764 or 48106) has no county here. A county
guessed from the ZIP's first three digits is not offered: prefix 487 is mostly Tuscola County, while 48764 (Tawas City) is in Iosco
County (a prefix file, zip3_county.json, was written on 10-11 October 2026 and removed for that reason; the pages send such a ZIP to
the city search instead).
Distances on the page are straight-line from the ZCTA center to the site point, multiplied by 1.20 — a rounded factor; the median
road / straight-line ratio measured on this project's highway network is 1.18 (10th–90th percentile 1.09–1.34), and the page quotes
the measured figure from route_log.json — and labelled as estimates.

Trials for adults under 55 (since December 2026). The map and every access figure count trials open to at least one patient aged 55 or
older, so DATA.T leaves out a trial whose maximum age is below 55, and a 34-year-old who typed their age here saw an incomplete list.
FIND.extra carries those trials for this page only: every recruiting treatment trial whose maximum age is at least ADULT_AGE and
below 55 (236 of them on 30 Nov 2026; a trial that takes only children stays out). Their site rows are placed by the map's own rules,
metrics_us.assign_sites and route_sites_us.locate, run over the same rows the map's pipeline sees plus these trials' rows; the map's
own rows must come out exactly as published (checked below, and the build stops if they do not), so the two lists place a hospital at
the same point. Nothing in data.js, the API or any access figure reads FIND.extra. Shape:
    extra.T      the columns of DATA.T for these trials (find.html appends them to its copy of the table)
    extra.tele   {index in extra.T: [states]} for rows that are a telemedicine service, as DATA.T.tele
    extra.pts    [[lat, lon, county], ...] locations that are no site point of the map; they follow FIND.sp in the page's list
    extra.at     [[site point, county, facility, city, ZIP, unresolved 0/1, [indices in extra.T], doubt or null], ...]
"""
import json, re
from datetime import date
from pathlib import Path
import pandas as pd

ADULT_AGE = 18      # FIND.extra: trials whose maximum age is from this up to 54 (a trial for children only is not listed)
MAP_MIN_MAX_AGE = 55   # the map's rule, as in tract_metrics_us.load_trials: maximum age absent or at least 55


def find(name):
    for d in [".", "data/ref", "out_adult55", "data/raw", "docs"]:
        p = Path(d) / name
        if p.exists(): return p
    raise FileNotFoundError(name)


def extra_trials(D):
    """FIND.extra (module docstring), or None when the registry files or the placement tables are not present (a page-only rebuild)."""
    raw = Path("data/raw")
    if not (raw / "trials.csv").exists() or not (raw / "us_sites.csv").exists() or not Path("data/geo/cb.zip").exists():
        print("find_data.js: FIND.extra not built (data/raw or data/geo missing)"); return None
    import metrics_us, route_sites_us, site_names
    from tract_metrics_us import PHASE_MAP, SPONSOR_MAP
    from build_webapp_data_v3 import clean_name, code_like
    T = D["T"]; t = pd.read_csv(raw / "trials.csv", dtype=str, keep_default_na=False); mx = pd.to_numeric(t.max_age_years, errors="coerce")
    kept = t[mx.fillna(999) >= MAP_MIN_MAX_AGE]; assert list(kept.nct_id) == list(T["id"]), "trials.csv and DATA.T list different trials: run build_webapp_data_v3.py first"
    x = t[(mx >= ADULT_AGE) & (mx < MAP_MIN_MAX_AGE)].reset_index(drop=True); k_of = {n: k for k, n in enumerate(x.nct_id)}
    children_only = int((mx < ADULT_AGE).sum())
    # ---- the trial table, column for column as build_webapp_data_v3.py writes DATA.T ----
    ctype = pd.read_csv(raw / "trial_cancer_type.csv", dtype=str).fillna("").set_index("nct_id")
    t_idx = {c: i for i, (c, _) in enumerate(T["types"])}; other = t_idx["other_unclassified"]
    ct = [ctype.cancer_type.get(n, "") if ctype.cancer_type.get(n, "") in t_idx else "other_unclassified" for n in x.nct_id]
    def cats_for(n, primary):
        m = [c for c in str(ctype.categories_matched.get(n, "")).split(";") if c in t_idx]
        if m: return sorted({t_idx[c] for c in m})
        return [] if primary == "other_unclassified" else [t_idx[primary]]
    def age_years(v):
        m = re.match(r"([\d.]+)\s*(Year|Month|Week|Day)", str(v or ""), re.I)
        return None if not m else round(float(m.group(1)) / {"year": 1, "month": 12, "week": 52, "day": 365}[m.group(2).lower()], 1)
    def contact_short(v, n=200):
        parts = [p.strip() for p in str(v or "").split("; ") if p.strip()]; out = []
        for p in parts:
            if len("; ".join(out + [p])) <= n: out.append(p)
            else: break
        if not out and parts: return parts[0][:n].rsplit(" ", 1)[0] + " …"
        return "; ".join(out)
    col = lambda c: x[c].fillna("") if c in x.columns else pd.Series([""] * len(x))
    sponsors = [s[0] for s in T["sponsors"]]
    XT = {"id": x.nct_id.tolist(), "title": x.brief_title.tolist(), "ph": [T["phases"].index(PHASE_MAP.get(p, "NA")) for p in x.phases],
          "sp": [sponsors.index(SPONSOR_MAP.get(s, "academic_other")) for s in x.lead_sponsor_class], "spn": col("lead_sponsor").tolist(),
          "iv": [v[:160] for v in col("intervention_names")], "ivt": col("intervention_types").tolist(),
          "amin": [age_years(v) for v in x.minimum_age], "amax": [age_years(v) for v in x.maximum_age], "start": col("start_date").tolist(),
          "upd": col("last_update_posted").tolist(), "cc": [contact_short(v) for v in col("central_contact")],
          "ct": [t_idx[c] for c in ct], "cats": [cats_for(n, c) for n, c in zip(x.nct_id, ct)],
          "multi": [ctype.multi_subtype.get(n, "") if c == "multi" else "" for n, c in zip(x.nct_id, ct)],
          "oral": [{"oral": 1, "non_oral": 0}.get(v, -1) for v in (x.oral_route if "oral_route" in x.columns else ["indeterminate"] * len(x))],
          "kw": [(str(c or "") + ";" + str(k or "")).lower()[:400] for c, k in zip(col("conditions"), col("keywords"))]}
    missing = [k for k in T if isinstance(T[k], list) and len(T[k]) == len(T["id"]) and k not in XT]
    assert not missing, f"DATA.T has per-trial columns FIND.extra does not carry: {missing}"
    # ---- where their sites are: the map's own placement rules, with the map's rows as the context they were written for ----
    sites = pd.read_csv(raw / "us_sites.csv", dtype=str).fillna(""); sites = sites[sites.nct_id.isin(set(kept.nct_id) | set(x.nct_id))].reset_index(drop=True)
    cent = pd.read_csv(find("county_centroids.csv"), dtype={"county_fips": str, "state_fips": str})
    a = metrics_us.assign_sites(sites, cent).fillna("")
    pub = pd.read_csv(find("site_assignment_qc.csv"), dtype=str).fillna(""); mine = a[a.nct_id.isin(set(kept.nct_id))].reset_index(drop=True)
    same = len(mine) == len(pub) and all((mine[c].astype(str).values == pub[c].astype(str).values).all() for c in ("nct_id", "county_fips", "assign_method", "zip_fix", "zip_city", "city_fix"))
    assert same, "with the under-55 trials' rows added, the map's own site rows are no longer placed as published (site_assignment_qc.csv): FIND.extra would disagree with the map"
    y = a[a.nct_id.isin(k_of)].copy(); virt = y[y.assign_method == "virtual_site"]; tele = {str(k_of[n]): sorted(set(g.state)) for n, g in virt.groupby("nct_id")}
    unassigned = int(((y.county_fips == "") & (y.assign_method != "virtual_site")).sum()); y = y[(y.county_fips != "") & y.county_fips.isin(set(D["counties"]))].copy()
    y["zip5"] = y.zip.str.extract(r"(\d{5})", expand=False).fillna("")
    y["lat"], y["lon"], y["geocode"] = route_sites_us.locate(y); unlocated = int(y.lat.isna().sum()); y = y[y.lat.notna()].copy()
    key = lambda la, lo: f"{round(float(la), 4)},{round(float(lo), 4)}"
    sp = pd.read_csv(find("sitepoints.csv"), dtype={"county_fips": str}).sort_values("sp"); sp_of = {key(r.lat, r.lon): int(r.sp) for r in sp.itertuples()}
    y["pt"] = [key(la, lo) for la, lo in zip(y.lat, y.lon)]
    new = y[~y.pt.isin(sp_of)].drop_duplicates("pt").sort_values("pt"); pts = []
    for r in new.itertuples(): sp_of[r.pt] = len(sp) + len(pts); pts.append([round(float(r.lat), 3), round(float(r.lon), 3), r.county_fips])
    y["sp"] = y.pt.map(sp_of)
    # one entry per location, facility, ZIP and city spelling, as DATA.SPX; the ZIP is printed only when the row was placed by it
    y["zip_ok"] = [z if (g in ("zip_centroid", "city_centroid_large_zip", "city_centroid_zip_spans_counties") and len(z) == 5) else "" for z, g in zip(y.zip5, y.geocode)]
    y["city_row"] = [f if (v == "zip" and f) else c.strip() for c, v, f in zip(y.city, y.zip_city, y.city_fix)]
    y["flag"] = [f"{z}|{pl}|{mi}" if v == "ambiguous" else "" for z, pl, mi, v in zip(y.zip5, y.zip_place, y.zip_city_mi, y.zip_city)]
    y["name"] = y.facility.map(clean_name)
    at = []
    for (s_, cf, nm, zz, cty, flg), g in y.groupby(["sp", "county_fips", "name", "zip_ok", "city_row", "flag"]):
        doubt = None
        if flg: z_, pl_, mi_ = flg.split("|"); doubt = [z_, pl_, int(mi_) if mi_.isdigit() else None]
        raw_name = g.facility.iloc[0]
        at.append([int(s_), cf, nm, cty, zz, int(code_like(nm) or site_names.is_placeholder(raw_name, None, cty)), sorted({k_of[n] for n in g.nct_id}), doubt])
    placed = {k for e in at for k in e[6]}
    log = {"trials": len(x), "rule": f"maximum age {ADULT_AGE} to {MAP_MIN_MAX_AGE - 1}", "children_only_not_listed": children_only, "site_rows": int(len(y)), "entries": len(at), "new_points": len(pts),
           "trials_with_a_located_site": len(placed), "trials_remote_only": len([k for k in tele if int(k) not in placed]), "rows_unassigned": unassigned, "rows_unlocated": unlocated,
           "map_rows_reproduced": int(len(pub))}
    print("find_data.js: FIND.extra", json.dumps(log))
    return {"T": XT, "tele": tele, "pts": pts, "at": at, "log": log}


def docs_dir():
    return Path("docs") if Path("docs").is_dir() and not Path("data.js").exists() else Path(".")


def main():
    D = json.loads(open(docs_dir() / "data.js", encoding="utf-8").read()[len("window.DATA="):].rstrip().rstrip(";"))
    counties = set(D["counties"])
    z = pd.read_csv(find("zcta_pop55.csv"), dtype={"zcta": str}); zc = pd.read_csv(find("zcta_county.csv"), dtype=str).drop_duplicates("zcta").set_index("zcta").county_fips
    # A ZIP that spans counties is labelled with the county where most of its residents 55+ live (zcta_county_parts.csv), not
    # the one holding most of its land: someone typing 49684 is far more likely in Traverse City than in rural Leelanau County.
    if Path(find("zcta_county.csv")).with_name("zcta_county_parts.csv").exists():
        pp = pd.read_csv(Path(find("zcta_county.csv")).with_name("zcta_county_parts.csv"), dtype={"zcta": str, "county_fips": str}); pp = pp[pp.pop55_share.notna()]
        zc = zc.copy(); zc.update(pp.sort_values("pop55_share", ascending=False).drop_duplicates("zcta").set_index("zcta").county_fips)
    # the map's search box uses the same ZIP -> county table (docs/zip_county.json: county -> its ZIP codes)
    by_county = {}
    for zip5, cf in sorted(zc.items()):
        if cf in counties: by_county.setdefault(cf, []).append(zip5)
    (docs_dir() / "zip_county.json").write_text(json.dumps(dict(sorted(by_county.items())), separators=(",", ":")), encoding="utf-8")
    z["county"] = z.zcta.map(zc); z = z[z.county.isin(counties) & z.lat.notna()]
    center_src = "Census ZCTA internal points"
    try:
        pc = pd.read_csv(find("zcta_popcenter.csv"), dtype={"zcta": str}).drop_duplicates("zcta").set_index("zcta")
        z["lat"] = z.zcta.map(pc.lat).fillna(z.lat); z["lon"] = z.zcta.map(pc.lon).fillna(z.lon)
        center_src = f"population-weighted ZCTA centers (build_zcta_centers.py: {int((z.zcta.map(pc.source) == 'tract_weighted').sum()):,} of {len(z):,} from tract population centers, the rest Census internal points)"
    except FileNotFoundError: pass
    zcta = {r.zcta: [round(float(r.lat), 3), round(float(r.lon), 3), r.county] for r in z.itertuples()}
    sp = pd.read_csv(find("sitepoints.csv"), dtype={"county_fips": str}).sort_values("sp")
    assert list(sp.sp) == list(range(len(sp))) and len(sp) == len(D["SP"]), "sitepoints.csv must match DATA.SP one-to-one, in order"
    pts = [[round(float(r.lat), 3), round(float(r.lon), 3), r.county_fips] for r in sp.itertuples()]
    road_note = "median road-mile / straight-line ratio on this project's highway network"
    try:
        rr = json.load(open(find("route_log.json")))["road_over_straightline_ratio_broad"]; road_note += f" is {rr['median']:.2f}; 10th-90th percentile {rr['p10']:.2f}-{rr['p90']:.2f}"
    except Exception: pass
    out = {"meta": {"built": str(date.today()), "zctas": len(zcta), "sitepoints": len(pts), "road_factor": 1.2, "road_factor_note": road_note, "zcta_centers": center_src,
                    "registry_pull": D["meta"]["pull"], "trials": D["meta"]["trials"]}, "zcta": zcta, "sp": pts}
    extra = extra_trials(D)
    if extra:
        out["meta"]["extra"] = extra.pop("log"); out["extra"] = extra
    s = json.dumps(out, separators=(",", ":"), ensure_ascii=False); (docs_dir() / "find_data.js").write_text("window.FIND=" + s + ";", encoding="utf-8")
    print("find_data.js KB", len(s) // 1024, "| ZCTAs", len(zcta), "| site points", len(pts), "| ZIP centers:", center_src)


if __name__ == "__main__":
    main()
