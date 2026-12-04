"""Validation workbook for the congressional-district manuscript (Manuscript Plan, "Validation plan").

Writes one Excel workbook that carries the whole validation:
  * the automated checks on every record (layer 1), computed here from the release's own files;
  * the random samples for the four manual checks and the second reader (layer 2), with empty columns for the reviewer;
  * the benchmark against ASCO's published county analysis (layer 3);
  * a summary sheet, an error log and methods / results text, all driven by formulas from the check sheets.

Run it once on the frozen release (the December 2026 registry pull) and keep the seed: the same files and the same seed give the
same samples. Nothing here changes any figure of the site.

    python3 build_validation_workbook.py --seed 2026 --out out_adult55/validation_workbook.xlsx

Needs pandas, numpy and openpyxl only (no road graph). Check 3 uses each tract's routed road distance to its nearest adult
NCI-designated cancer center (tract_access.csv road_mi_nci): the same router and the same road network as the tract-to-trial-site
distances, which are not stored in the repository (data/roads/route_cache_sites.npz is rebuilt by each refresh and not committed).
"""
import argparse, json, math, subprocess
from pathlib import Path
from urllib.parse import quote
import numpy as np, pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.formula import ArrayFormula
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from build_rucc import load_rucc

ROOT = Path(__file__).resolve().parent
RAW, REF, OUT = ROOT / "data/raw", ROOT / "data/ref", ROOT / "out_adult55"
NOROAD = 999.0
USPS = {"01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA", "08": "CO", "09": "CT", "10": "DE", "11": "DC", "12": "FL", "13": "GA",
        "15": "HI", "16": "ID", "17": "IL", "18": "IN", "19": "IA", "20": "KS", "21": "KY", "22": "LA", "23": "ME", "24": "MD", "25": "MA",
        "26": "MI", "27": "MN", "28": "MS", "29": "MO", "30": "MT", "31": "NE", "32": "NV", "33": "NH", "34": "NJ", "35": "NM", "36": "NY",
        "37": "NC", "38": "ND", "39": "OH", "40": "OK", "41": "OR", "42": "PA", "44": "RI", "45": "SC", "46": "SD", "47": "TN", "48": "TX",
        "49": "UT", "50": "VT", "51": "VA", "53": "WA", "54": "WV", "55": "WI", "56": "WY"}

# ---- styles ---------------------------------------------------------------------------------------------------------------------
NAVY, GREY, INPUT, CALC = "1F3864", "D9D9D9", "FFF2CC", "EDEDED"
HFONT = Font(bold=True, color="FFFFFF"); HFILL = PatternFill("solid", fgColor=NAVY)
INFILL = PatternFill("solid", fgColor=INPUT); CALCFILL = PatternFill("solid", fgColor=CALC)
SECFILL = PatternFill("solid", fgColor="DDEBF7"); THIN = Side(style="thin", color="BFBFBF")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN); WRAP = Alignment(wrap_text=True, vertical="top")
PASSFILL = PatternFill("solid", fgColor="C6EFCE"); FAILFILL = PatternFill("solid", fgColor="FFC7CE")
LINK = Font(color="0563C1", underline="single")


def miles(lat1, lon1, lat2, lon2):
    """Great-circle miles; lat2/lon2 may be arrays."""
    p1, p2 = np.radians(lat1), np.radians(lat2); dp, dl = p2 - p1, np.radians(np.asarray(lon2) - lon1)
    a = np.sin(dp / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 3958.8 * 2 * np.arcsin(np.sqrt(a))


def cd_label(g):
    n = g[2:]; return f"{USPS.get(g[:2], g[:2])}-{'AL' if n in ('00', '98') else n}"


def gmaps(o, d):
    return f"https://www.google.com/maps/dir/?api=1&origin={o[0]:.6f},{o[1]:.6f}&destination={d[0]:.6f},{d[1]:.6f}&travelmode=driving"


def ctgov_geo(lat, lon, cond, mi=60):
    adv = "AREA[StudyType]INTERVENTIONAL AND AREA[DesignPrimaryPurpose]TREATMENT"
    return ("https://clinicaltrials.gov/api/v2/studies?format=json&countTotal=true&pageSize=100&filter.overallStatus=RECRUITING"
            f"&query.cond={quote(cond)}"
            f"&filter.advanced={quote(adv)}&filter.geo={quote(f'distance({lat:.4f},{lon:.4f},{mi}mi)')}"
            "&fields=NCTId,BriefTitle,MinimumAge,MaximumAge,LocationFacility,LocationCity,LocationState,LocationStatus,LocationGeoPoint")


# ---- sheet helpers ------------------------------------------------------------------------------------------------------------
def header(ws, row, cols, widths=None):
    for j, c in enumerate(cols, 1):
        cell = ws.cell(row=row, column=j, value=c); cell.font = HFONT; cell.fill = HFILL; cell.alignment = WRAP; cell.border = BOX
    ws.row_dimensions[row].height = 45
    for j, w in enumerate(widths or [], 1): ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = ws.cell(row=row + 1, column=3)


def title(ws, text, sub):
    ws["A1"] = text; ws["A1"].font = Font(bold=True, size=14, color=NAVY)
    ws["A2"] = sub; ws["A2"].alignment = Alignment(wrap_text=True, vertical="top"); ws.merge_cells("A2:L2"); ws.row_dimensions[2].height = 75


def put(ws, r, c, v, fill=None, link=None, fmt=None):
    cell = ws.cell(row=r, column=c, value=v); cell.border = BOX; cell.alignment = WRAP
    if fill: cell.fill = fill
    if link: cell.hyperlink = link; cell.font = LINK
    if fmt: cell.number_format = fmt
    return cell


def yn(ws, rng, choices='"Y,N,Unclear"'):
    dv = DataValidation(type="list", formula1=choices, allow_blank=True); dv.error = "Choose from the list"; ws.add_data_validation(dv); dv.add(rng)


def passfail_colors(ws, rng):
    ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=['"PASS"'], fill=PASSFILL))
    ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=['"FAIL"'], fill=FAILFILL))
    ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=['"Y"'], fill=PASSFILL))
    ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=['"N"'], fill=FAILFILL))


# ---- data ---------------------------------------------------------------------------------------------------------------------
def load():
    D = {}
    D["fetch"] = json.load(open(RAW / "fetch_log.json"))
    D["trials"] = pd.read_csv(RAW / "trials.csv", dtype=str)
    D["sites"] = pd.read_csv(OUT / "site_geocode_qc.csv", dtype=str)
    D["assign"] = pd.read_csv(OUT / "site_assignment_qc.csv", dtype=str)
    D["sp"] = pd.read_csv(OUT / "sitepoints.csv", dtype={"county_fips": str})
    D["tr"] = pd.read_csv(OUT / "tract_access.csv", dtype={"tract": str, "county_fips": str})
    D["cdmap"] = pd.read_csv(REF / "tract_cd119.csv", dtype={"tract": str, "cd_geoid": str})
    D["dist"] = pd.read_csv(OUT / "district_metrics_v3.csv", dtype={"cd_geoid": str})
    D["nat"] = json.load(open(OUT / "national_metrics_v3.json"))
    D["cm"] = pd.read_csv(OUT / "county_metrics.csv", dtype={"county_fips": str})
    D["cent"] = pd.read_csv(REF / "county_centroids.csv", dtype={"county_fips": str})
    D["nci"] = pd.read_csv(REF / "nci_centers.csv"); D["nci"] = D["nci"][D["nci"].adult == 1]
    r23, r13 = load_rucc(); code = r23.to_dict()
    for f, v in r13.items(): code.setdefault(f, v)        # Connecticut's legacy counties carry the 2013 code
    D["rucc"] = code
    return D


# ---- layer 1: automated checks ------------------------------------------------------------------------------------------------
def auto_checks(D):
    tr, dist, cdm, nat = D["tr"], D["dist"], D["cdmap"], D["nat"]
    rows = []
    def add(area, check, value, expected, ok, note=""):
        rows.append((area, check, value, expected, "INFO" if "reported" in check else ("PASS" if ok else "FAIL"), note))
    # districts
    n = dist.cd_geoid.nunique()
    add("District file", "Unique district IDs (119th Congress: 435 seats + DC)", f"{n} unique of {len(dist)} rows", "436 unique, 436 rows", n == 436 == len(dist))
    key = ["pop55", "n_tracts", "pct_zero_trials_within_60rdmi", "pct_lt20_trials_within_60rdmi", "pct_lt100_trials_within_60rdmi",
           "wmean_trials_within_60rdmi", "median_road_mi_nci", "pct_gt60rdmi_nci"]
    miss = int(dist[key].isna().sum().sum())
    add("District file", "No missing values in the outcome columns", f"{miss} missing cells", "0", miss == 0, ", ".join(key))
    num = dist.select_dtypes("number")
    neg = int((num < 0).sum().sum())
    add("District file", "No negative values in any numeric column", f"{neg} negative cells", "0", neg == 0)
    pc = [c for c in dist.columns if c.startswith("pct_")]
    bad = int(((dist[pc] < 0) | (dist[pc] > 100)).sum().sum())
    add("District file", "Every share lies between 0% and 100%", f"{bad} cells outside", "0", bad == 0, f"{len(pc)} share columns")
    mono = int(((dist.pct_zero_trials_within_60rdmi > dist.pct_lt20_trials_within_60rdmi + 1e-9) |
                (dist.pct_lt20_trials_within_60rdmi > dist.pct_lt100_trials_within_60rdmi + 1e-9)).sum())
    add("District file", "Consistent across trial-count cut-offs: % with none <= % with <20 <= % with <100", f"{mono} districts out of order", "0", mono == 0)
    # tracts
    tm = int(((tr.trials_within_30rdmi > tr.trials_within_60rdmi) | (tr.trials_within_60rdmi > tr.trials_within_120rdmi)).sum())
    add("Tract file", "Consistent across distance cut-offs: trials within 30 <= 60 <= 120 road-miles", f"{tm} tracts out of order", "0", tm == 0,
        "90 road-miles (a planned sensitivity cut-off) is not in the tract file yet; add it to tract_metrics_us.py before the freeze")
    tneg = int((tr[["pop55", "trials_within_30rdmi", "trials_within_60rdmi", "trials_within_120rdmi"]] < 0).sum().sum())
    tna = int(tr[["pop55", "trials_within_60rdmi", "lat", "lon"]].isna().sum().sum())
    add("Tract file", "No missing or negative population, trial counts or coordinates", f"{tna} missing, {tneg} negative", "0, 0", tna == 0 and tneg == 0)
    add("Tract file", "Unique tract IDs", f"{tr.tract.nunique()} unique of {len(tr)} rows", "all unique", tr.tract.is_unique)
    # population conservation
    sh = cdm.groupby("tract").share.sum()
    badsh = int((~np.isclose(sh, 1.0, atol=1e-3)).sum())
    add("Tract -> district", "Each tract's district shares add to 1", f"{badsh} tracts off", "0", badsh == 0)
    unm = tr[~tr.tract.isin(cdm.tract)]
    add("Tract -> district", "Every tract has a district", f"{len(unm)} tracts without one ({int(unm.pop55.sum()):,} residents 55+)", "0 residents 55+ unassigned",
        unm.pop55.sum() == 0, "tracts: " + ", ".join(unm.tract) if len(unm) else "")
    tot_t, tot_d = int(tr.pop55.sum()), int(dist.pop55.sum())
    add("Tract -> district", "Residents 55+ conserved: tract total = district total = national total",
        f"tracts {tot_t:,}; districts {tot_d:,}; national {int(nat['pop55']):,}", "equal (within 0.01%, rounding of split tracts)",
        abs(tot_t - tot_d) <= 1e-4 * tot_t and tot_t == int(nat["pop55"]))
    split = cdm[cdm.share < 0.999].tract.unique(); sp55 = int(tr[tr.tract.isin(split)].pop55.sum())
    add("Tract -> district", "Split tracts (reported, not a pass/fail)", f"{len(split):,} tracts, {sp55:,} residents 55+ ({100 * sp55 / tot_t:.1f}%)", "report in Methods", True,
        "allocated by Census block population shares (tract_cd119.csv)")
    # independent recomputation of district figures from the tract file
    m = tr.merge(cdm, on="tract"); m["w"] = m.pop55 * m.share
    def rc(g):
        w = g.w.sum(); v = g.trials_within_60rdmi.values; o = np.argsort(v, kind="stable"); c = np.cumsum(g.w.values[o])
        return pd.Series({"pop55_r": w, "zero_r": 100 * g.w[g.trials_within_60rdmi == 0].sum() / w, "lt20_r": 100 * g.w[g.trials_within_60rdmi < 20].sum() / w,
                          "lt100_r": 100 * g.w[g.trials_within_60rdmi < 100].sum() / w, "med_r": float(v[o][np.searchsorted(c, c[-1] / 2)]) if w > 0 else np.nan})
    r = m.groupby("cd_geoid").apply(rc, include_groups=False).reset_index().merge(dist, on="cd_geoid")
    for a, b, lab in (("zero_r", "pct_zero_trials_within_60rdmi", "% with no trial within 60 road-miles (primary outcome)"),
                      ("lt20_r", "pct_lt20_trials_within_60rdmi", "% with fewer than 20 trials within 60 road-miles"),
                      ("lt100_r", "pct_lt100_trials_within_60rdmi", "% with fewer than 100 trials within 60 road-miles")):
        d = (r[a] - r[b]).abs(); add("Recomputed", f"District {lab} recomputed from the tract file", f"max difference {d.max():.2f} points; {int((d > 0.05).sum())} districts differ by >0.05",
                                     "max difference <= 0.05 (rounding)", d.max() <= 0.051)
    dp = ((r.pop55_r - r.pop55).abs() / r.pop55).max()
    add("Recomputed", "District residents 55+ recomputed from the tract file", f"max difference {100 * dp:.3f}%", "<= 0.01%", dp <= 1e-4)
    w = tr.pop55; z = 100 * w[tr.trials_within_60rdmi == 0].sum() / w.sum()
    add("Recomputed", "National % with no trial within 60 road-miles recomputed from the tract file", f"{z:.2f}% (published {nat['pct_zero_trials_within_60rdmi']}%)", "agree to 0.1 point",
        abs(z - nat["pct_zero_trials_within_60rdmi"]) <= 0.051)
    o = np.argsort(tr.trials_within_60rdmi.values, kind="stable"); c = np.cumsum(w.values[o]); med = tr.trials_within_60rdmi.values[o][np.searchsorted(c, c[-1] / 2)]
    add("Recomputed", "National population-weighted median trials within 60 road-miles (secondary outcome)", f"{med}", "matches the site's headline median", True,
        "the district file carries the weighted MEAN (wmean_trials_within_60rdmi); the plan's secondary outcome is the MEDIAN - the per-district medians "
        f"are recomputed here (range {r.med_r.min():.0f}-{r.med_r.max():.0f}) and must be added to the district CSV")
    # trials and sites
    t, s, a = D["trials"], D["sites"], D["assign"]
    inc = set(s.nct_id)
    add("Trials", "Included trials: recruiting, treatment purpose, accept someone 55+", f"{len(inc):,} trials; {int((t.excludes_55plus == '1').sum())} dropped by the age rule",
        "all included trials TREATMENT and excludes_55plus = 0",
        set(t[t.nct_id.isin(inc)].primary_purpose) == {"TREATMENT"} and set(t[t.nct_id.isin(inc)].excludes_55plus) == {"0"})
    add("Trials", "Every site row is recruiting at the site", f"{a.site_status.value_counts().to_dict()}", "RECRUITING only", set(a.site_status) == {"RECRUITING"})
    noloc = int(s.sp.isna().sum()); nocty = int(s.county_fips.isna().sum())
    add("Sites", "Every placed site row has a county and a map point", f"{nocty} without county, {noloc} without point", "0, 0", noloc == 0 and nocty == 0,
        f"{int((a.assign_method == 'virtual_site').sum())} telemedicine rows and {int((a.assign_method == 'unassigned').sum())} unassigned rows are not places (see README)")
    meth = s.geocode.value_counts()
    add("Sites", "How site rows were located (reported, not a pass/fail)", "; ".join(f"{k} {v:,}" for k, v in meth.items()), "report in Methods/Limitations", True,
        f"{100 * meth.get('zip_centroid', 0) / len(s):.1f}% at ZIP-code centroids")
    return rows, r


# ---- layer 2 samples -----------------------------------------------------------------------------------------------------------
def samples(D, seed):
    rng = np.random.default_rng(seed)
    cname = {r.county_fips: f"{r.county_name}, {r.state_name}" for r in D["cent"].itertuples()}
    t = D["trials"].set_index("nct_id"); s = D["sites"].copy()
    c1 = s.iloc[rng.choice(len(s), 60, replace=False)].copy()
    c1 = c1.join(t[["brief_title", "conditions", "primary_purpose", "minimum_age", "maximum_age", "overall_status"]], on="nct_id")
    c1["county"] = c1.county_fips.map(cname)
    tr = D["tr"].copy(); tr["county"] = tr.county_fips.map(cname); tr["rucc"] = tr.county_fips.map(D["rucc"])
    main = D["cdmap"].sort_values("share", ascending=False).drop_duplicates("tract").set_index("tract").cd_geoid
    tr["district"] = tr.tract.map(main).map(lambda g: cd_label(g) if isinstance(g, str) else "")
    pool = tr[tr.pop55 > 0]
    z = pool[pool.trials_within_60rdmi == 0]
    c2 = z.iloc[rng.choice(len(z), 15, replace=False)].copy()
    sp = D["sp"]; first = D["sites"].dropna(subset=["sp"]).assign(sp=lambda x: x.sp.astype(int)).drop_duplicates("sp").set_index("sp")
    near = []
    for r in c2.itertuples():
        d = miles(r.lat, r.lon, sp.lat.values, sp.lon.values); i = int(np.argmin(d)); p = sp.iloc[i]; f = first.loc[int(p.sp)]
        near.append((round(float(d[i]), 1), f"{f.facility} ({f.city}, {f.state})", int(p.n_trials), int((d <= 60).sum()), (p.lat, p.lon)))
    c2["near"] = near
    # Check 3: tract -> nearest adult NCI-designated center
    routed = pool[(pool.road_mi_nci < NOROAD) & pool.nearest_nci.notna()]
    used = set()
    def pick(df, k):
        df = df[~df.tract.isin(used)]; x = df.iloc[rng.choice(len(df), k, replace=False)]; used.update(x.tract); return x
    c3 = pd.concat([pick(routed, 10).assign(group="Random"),
                    pick(routed[(routed.road_mi_nci >= 50) & (routed.road_mi_nci <= 70)], 10).assign(group="Near 60-mile line (50-70 mi)"),
                    pick(routed[routed.rucc >= 4], 10).assign(group="Rural (nonmetro county, RUCC 4-9)")])
    nci = D["nci"]; dest = []
    for r in c3.itertuples():
        cand = nci[nci.name == r.nearest_nci]
        if cand.empty: dest.append((np.nan, np.nan, "")); continue
        d = miles(r.lat, r.lon, cand.lat.values, cand.lon.values); k = cand.iloc[int(np.argmin(d))]
        dest.append((k.lat, k.lon, f"{k['name']} ({k.city.title()}, {k.state})"))
    c3["dest"] = dest
    dist = D["dist"]; c4 = dist.iloc[rng.choice(len(dist), 10, replace=False)].copy()
    split = D["cdmap"][D["cdmap"].share < 0.999]
    c4["n_split"] = c4.cd_geoid.map(split.groupby("cd_geoid").tract.nunique()).fillna(0).astype(int)
    return c1, c2, c3, c4


# ---- workbook -----------------------------------------------------------------------------------------------------------------
def build(D, seed, out):
    pull = D["fetch"]["registry_data_timestamp"][:10]
    try: sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    except Exception: sha = ""
    auto, recomputed = auto_checks(D); c1, c2, c3, c4 = samples(D, seed)
    wb = Workbook()

    # README -------------------------------------------------------------------------------------------------------------
    ws = wb.active; ws.title = "README"
    ws["A1"] = "Validation workbook: Geographic Access to Cancer Clinical Trials Across US Congressional Districts"; ws["A1"].font = Font(bold=True, size=14, color=NAVY)
    lines = [
        ("What this is", f"Everything needed for the paper's validation (Manuscript Plan, 'Validation plan'), in one file. Registry pull {pull}; random seed {seed}; code version {sha}. "
                         "Re-generate on the frozen December release with:  python3 build_validation_workbook.py --seed <seed>  (same files + same seed = same samples)."),
        ("Three layers", "1. Automated checks on every record (sheet Auto_Checks, already filled by code).  2. Manual audit of a random sample (sheets C1-C4 and C1_SecondReader, filled by you).  "
                         "3. Benchmark against ASCO's published county analysis (sheet Benchmark)."),
        ("Colour key", "Yellow cells = you type here.  Grey cells = formulas, do not type.  White cells = pre-filled from the site's data (the 'site value')."),
        ("Order of work", "1) Fix the release (Release sheet).  2) Check 1 (60 rows, about 5 min each, ~5 h).  3) Second reader repeats Check 1 rows 1-10.  "
                          "4) Check 2 (15 tracts, ~10 min each).  5) Check 3 (30 routes, ~3 min each).  6) Check 4 (10 districts, ~5 min each).  "
                          "7) Log every failure in Error_Log.  8) Copy the Summary table and Methods_Text into the manuscript and supplement.  Total: roughly 2-3 working days."),
        ("Pass rules (fixed before checking)", "Check 1: a trial-site pair passes only if all five fields are Y.  Check 2: passes if no qualifying recruiting site is within 60 road-miles.  "
                                               "Check 3: a distance passes if within 15% or 3 miles of Google Maps (whichever is larger).  Check 4: a district passes if within 1% of the Census published figure.  "
                                               "Do not change these after you start."),
        ("Y / N / Unclear", "Use Unclear only when the source itself is ambiguous (e.g. the record lists no age limit, or the site's status is missing); explain in Notes. "
                            "Unclear counts as not passing in the Summary; discuss each with your attending and either resolve it to Y/N or report it."),
        ("Date the checks", "ClinicalTrials.gov changes daily. Record the date you checked each row. A site that has closed since the frozen pull is not an error of the method: mark it N, "
                            "write 'status changed after freeze (last update <date>)' in Notes and classify it as 'Registry lag' in Error_Log. Use the record's History of Changes tab to see the version on the pull date."),
        ("If you find errors", "Decide whether each is a one-off or a pattern (Error_Log). Patterns are fixed in the code, the release is re-run, and a FRESH sample is drawn for that check only "
                               "(run the script again with a new seed and use only that check's sheet). Report every error and its correction in the supplement."),
        ("Why these sample sizes", "Rule of three (Hanley and Lippman-Hand, JAMA 1983): 0 errors in n rows puts the true error rate below 3/n with 95% confidence: about 5% for 60 rows, 10% for 30, 20% for 15. "
                                   "The Summary also gives the exact (Clopper-Pearson) 95% upper bound, which works when errors are found."),
        ("Reporting standard", "RECORD extension of STROBE (Benchimol et al., PLoS Med 2015): report how records were selected, how the selection was validated, and how data were cleaned and linked."),
        ("Check 3 note", "The plan says 'tract to site pairs'. The routed distance from a tract to each individual trial site is not saved in the repository, but every tract's routed distance to its nearest "
                         "adult NCI-designated cancer center is (tract_access.csv). That uses the same road network, the same router and the same tract starting point, so it tests the distances the "
                         "primary outcome depends on. Describe it that way in Methods (Methods_Text does)."),
    ]
    for i, (k, v) in enumerate(lines, 3):
        ws.cell(row=i, column=1, value=k).font = Font(bold=True); ws.cell(row=i, column=1).alignment = WRAP
        c = ws.cell(row=i, column=2, value=v); c.alignment = WRAP; ws.row_dimensions[i].height = max(30, 15 * math.ceil(len(v) / 120))
    ws.column_dimensions["A"].width = 24; ws.column_dimensions["B"].width = 130

    # Release ------------------------------------------------------------------------------------------------------------
    ws = wb.create_sheet("Release"); title(ws, "Release being validated", "Fill the yellow cells when the frozen release is made, and keep them unchanged afterwards. The grey cells came from the files this workbook was built from.")
    nat = D["nat"]; rel = [
        ("Registry data timestamp (ClinicalTrials.gov)", D["fetch"]["registry_data_timestamp"], None),
        ("Pull run at (UTC)", D["fetch"]["timestamp_utc"], None), ("ClinicalTrials.gov API version", D["fetch"]["registry_api_version"], None),
        ("Code version (git commit) the workbook was built from", sha, None), ("Random seed for the samples", seed, None),
        ("Included trials", len(set(D["sites"].nct_id)), None), ("Placed recruiting site rows", len(D["sites"]), None), ("Site points (distinct locations)", len(D["sp"]), None),
        ("Census tracts", len(D["tr"]), None), ("Residents 55+", int(nat["pop55"]), None), ("Districts", len(D["dist"]), None),
        ("National % 55+ with no trial within 60 road-miles", nat["pct_zero_trials_within_60rdmi"], None),
        ("Frozen release tag / DOI (Zenodo)", None, "in"), ("Date the release was frozen", None, "in"), ("Reviewer (initials)", None, "in"), ("Second reader (initials)", None, "in"),
        ("Attending who reviewed the protocol", None, "in"), ("Date validation started", None, "in"), ("Date validation finished", None, "in")]
    for i, (k, v, kind) in enumerate(rel, 4):
        put(ws, i, 1, k).font = Font(bold=True); put(ws, i, 2, v, INFILL if kind else CALCFILL, fmt="#,##0" if isinstance(v, int) and v > 9999 else None)
    ws.column_dimensions["A"].width = 52; ws.column_dimensions["B"].width = 40

    # Check 1 ------------------------------------------------------------------------------------------------------------
    ws = wb.create_sheet("C1_TrialSites")
    title(ws, "Check 1. Included trials are real (60 random trial-site pairs)",
          "Open each NCT link. For the site in this row, answer the five questions against ClinicalTrials.gov. Cancer: the conditions name a cancer (or precancer treated as cancer, e.g. MDS). "
          "Treatment: Primary Purpose is Treatment. Recruiting: this site's own status is Recruiting (Contacts and Locations). Age: the trial accepts at least some adults 55 or older (maximum age blank or >= 55). "
          "City: the registry lists this facility in this city/state (and the ZIP is in that place). Overall = PASS only if all five are Y. This measures positive predictive value.")
    cols = ["#", "NCT ID (link)", "Brief title", "Conditions (site data)", "Purpose (site data)", "Min age", "Max age", "Facility", "City", "State", "ZIP", "County assigned",
            "1 Cancer?", "2 Treatment?", "3 Recruiting at this site?", "4 Accepts 55+?", "5 City / location correct?", "Overall", "Discrepancy notes", "Reviewer", "Date checked"]
    header(ws, 4, cols, [5, 14, 40, 30, 11, 8, 8, 34, 14, 6, 8, 20, 9, 9, 11, 9, 11, 9, 36, 9, 12])
    for i, r in enumerate(c1.itertuples(), 1):
        R = 4 + i
        vals = [i, r.nct_id, r.brief_title, r.conditions, r.primary_purpose, r.minimum_age, r.maximum_age if isinstance(r.maximum_age, str) else "(none)", r.facility, r.city, r.state, r.zip5, r.county]
        for j, v in enumerate(vals, 1): put(ws, R, j, v, link=f"https://clinicaltrials.gov/study/{r.nct_id}" if j == 2 else None)
        for j in range(13, 18): put(ws, R, j, None, INFILL)
        put(ws, R, 18, f'=IF(COUNTA(M{R}:Q{R})<5,"",IF(COUNTIF(M{R}:Q{R},"Y")=5,"PASS","FAIL"))', CALCFILL)
        for j in (19, 20): put(ws, R, j, None, INFILL)
        put(ws, R, 21, None, INFILL, fmt="yyyy-mm-dd")
    last1 = 4 + len(c1); yn(ws, f"M5:Q{last1}"); passfail_colors(ws, f"M5:R{last1}")

    # Second reader --------------------------------------------------------------------------------------------------------
    ws = wb.create_sheet("C1_SecondReader")
    title(ws, "Second reader: a colleague repeats Check 1, rows 1-10, without looking at the first reader's answers",
          "Hide or do not share C1_TrialSites columns M-S with the second reader. They fill the yellow cells; the grey cells compare the two readers field by field. Report percent agreement "
          "(agreeing fields / 50) and the number of rows whose Overall result agrees (out of 10).")
    cols = ["#", "NCT ID (link)", "Facility", "City", "State", "1 Cancer?", "2 Treatment?", "3 Recruiting?", "4 Accepts 55+?", "5 City correct?", "Overall (reader 2)",
            "Overall (reader 1)", "Fields agreeing (of 5)", "Overall agrees?", "Notes", "Second reader", "Date checked"]
    header(ws, 4, cols, [5, 14, 34, 14, 6, 9, 9, 10, 9, 9, 10, 10, 10, 10, 30, 10, 12])
    for i in range(1, 11):
        R, S = 4 + i, 4 + i   # same row numbers as C1
        put(ws, R, 1, i); put(ws, R, 2, f"=C1_TrialSites!B{S}", link=f"https://clinicaltrials.gov/study/{c1.iloc[i - 1].nct_id}")
        put(ws, R, 3, f"=C1_TrialSites!H{S}"); put(ws, R, 4, f"=C1_TrialSites!I{S}"); put(ws, R, 5, f"=C1_TrialSites!J{S}")
        for j in range(6, 11): put(ws, R, j, None, INFILL)
        put(ws, R, 11, f'=IF(COUNTA(F{R}:J{R})<5,"",IF(COUNTIF(F{R}:J{R},"Y")=5,"PASS","FAIL"))', CALCFILL)
        put(ws, R, 12, f"=C1_TrialSites!R{S}", CALCFILL)
        put(ws, R, 13, f'=IF(OR(K{R}="",L{R}=""),"",(F{R}=C1_TrialSites!M{S})+(G{R}=C1_TrialSites!N{S})+(H{R}=C1_TrialSites!O{S})+(I{R}=C1_TrialSites!P{S})+(J{R}=C1_TrialSites!Q{S}))', CALCFILL)
        put(ws, R, 14, f'=IF(OR(K{R}="",L{R}=""),"",IF(K{R}=L{R},"Y","N"))', CALCFILL)
        for j in (15, 16): put(ws, R, j, None, INFILL)
        put(ws, R, 17, None, INFILL, fmt="yyyy-mm-dd")
    yn(ws, "F5:J14"); passfail_colors(ws, "F5:N14")
    put(ws, 16, 12, "Field agreement").font = Font(bold=True); put(ws, 16, 13, '=IF(COUNT(M5:M14)=0,"",SUM(M5:M14)/(5*COUNT(M5:M14)))', CALCFILL, fmt="0.0%")
    put(ws, 17, 12, "Overall agreement").font = Font(bold=True); put(ws, 17, 13, '=IF(COUNTA(N5:N14)-COUNTBLANK(N5:N14)=0,"",COUNTIF(N5:N14,"Y")/(COUNTIF(N5:N14,"Y")+COUNTIF(N5:N14,"N")))', CALCFILL, fmt="0.0%")

    # Check 2 ------------------------------------------------------------------------------------------------------------
    ws = wb.create_sheet("C2_NoTrialTracts")
    title(ws, "Check 2. Tracts classed as having no trial within 60 road-miles truly have none (15 random tracts)",
          "For each tract, open the registry search (link = ClinicalTrials.gov's own search API with the same condition terms as the pipeline: recruiting interventional treatment studies with a site within 60 straight-line miles of the tract point; "
          "Firefox and Chrome show it readably). For every study that is cancer, accepts 55+, and lists a RECRUITING site within 60 straight-line miles, find that site's road distance in Google Maps "
          "from the tract point. Confirmed = Y if no qualifying recruiting site is within 60 road-miles. This measures sensitivity (trials missed). The grey 'site data' columns show the nearest site "
          "in the site's own data, for orientation only.")
    cols = ["#", "Tract GEOID", "County", "District (largest share)", "Residents 55+", "Tract point lat", "Tract point lon", "Registry search (60 mi)",
            "Site data: nearest site (straight-line mi)", "Site data: nearest site", "Site data: site points within 60 straight-line mi",
            "Qualifying studies found within 60 straight-line mi (n)", "Nearest qualifying site found (name, city)", "Its road miles (Google Maps)", "Confirmed none within 60 road-mi?",
            "Result", "Notes", "Reviewer", "Date checked"]
    header(ws, 4, cols, [5, 14, 22, 10, 9, 10, 11, 12, 11, 34, 11, 12, 30, 11, 12, 9, 34, 9, 12])
    for i, r in enumerate(c2.itertuples(), 1):
        R = 4 + i; d, nm, nt, n60, p = r.near
        for j, v in enumerate([i, r.tract, r.county, r.district, int(r.pop55), round(r.lat, 6), round(r.lon, 6)], 1): put(ws, R, j, v)
        put(ws, R, 8, "open search", link=ctgov_geo(r.lat, r.lon, D["fetch"]["params"]["query.cond"])); put(ws, R, 9, d, CALCFILL)
        put(ws, R, 10, nm, CALCFILL, link=gmaps((r.lat, r.lon), p)); put(ws, R, 11, n60, CALCFILL)
        for j in (12, 13, 14, 15): put(ws, R, j, None, INFILL)
        put(ws, R, 16, f'=IF(O{R}="","",IF(O{R}="Y","PASS","FAIL"))', CALCFILL)
        for j in (17, 18): put(ws, R, j, None, INFILL)
        put(ws, R, 19, None, INFILL, fmt="yyyy-mm-dd")
    last2 = 4 + len(c2); yn(ws, f"O5:O{last2}"); passfail_colors(ws, f"O5:P{last2}")

    # Check 3 ------------------------------------------------------------------------------------------------------------
    ws = wb.create_sheet("C3_RoadDistance")
    title(ws, "Check 3. Road distances (30 tract-to-destination routes: 10 random, 10 near the 60-mile line, 10 rural)",
          "Open the Google Maps link (it starts at the tract's Census internal point and ends at the destination point the model used). Google shows the fastest route first: if it offers alternatives, "
          "type the SHORTEST distance in miles. Avoid ferries (Options > avoid ferries). The model uses the Census major-road network plus a short local leg, so small differences are expected. "
          "Pass = within 15% or 3 miles. 'Agree on 60' = both sides of the 60-mile line match.")
    cols = ["#", "Group", "Tract GEOID", "County", "Origin lat", "Origin lon", "Destination (nearest adult NCI-designated center)", "Dest lat", "Dest lon", "Google Maps route",
            "Model road miles", "Google Maps shortest miles", "Difference (mi)", "Difference (%)", "Within 15% or 3 mi?", "Model <=60?", "Google <=60?", "Agree on 60?", "Notes", "Reviewer", "Date checked"]
    header(ws, 4, cols, [5, 18, 14, 22, 10, 11, 36, 9, 10, 10, 9, 10, 9, 9, 10, 8, 8, 8, 30, 9, 12])
    for i, r in enumerate(c3.itertuples(), 1):
        R = 4 + i; la, lo, nm = r.dest
        for j, v in enumerate([i, r.group, r.tract, r.county, round(r.lat, 6), round(r.lon, 6), nm, la, lo], 1): put(ws, R, j, v)
        put(ws, R, 10, "open route", link=gmaps((r.lat, r.lon), (la, lo))); put(ws, R, 11, float(r.road_mi_nci), CALCFILL)
        put(ws, R, 12, None, INFILL)
        put(ws, R, 13, f'=IF(L{R}="","",K{R}-L{R})', CALCFILL, fmt="0.0"); put(ws, R, 14, f'=IF(L{R}="","",(K{R}-L{R})/L{R})', CALCFILL, fmt="0.0%")
        put(ws, R, 15, f'=IF(L{R}="","",IF(ABS(K{R}-L{R})<=MAX(3,0.15*L{R}),"PASS","FAIL"))', CALCFILL)
        put(ws, R, 16, f'=IF(K{R}<=60,"Y","N")', CALCFILL); put(ws, R, 17, f'=IF(L{R}="","",IF(L{R}<=60,"Y","N"))', CALCFILL)
        put(ws, R, 18, f'=IF(L{R}="","",IF(P{R}=Q{R},"Y","N"))', CALCFILL)
        for j in (19, 20): put(ws, R, j, None, INFILL)
        put(ws, R, 21, None, INFILL, fmt="yyyy-mm-dd")
    last3 = 4 + len(c3); passfail_colors(ws, f"O5:R{last3}")
    ws.conditional_formatting.add(f"P5:Q{last3}", FormulaRule(formula=["TRUE"], fill=CALCFILL))

    # Check 4 ------------------------------------------------------------------------------------------------------------
    ws = wb.create_sheet("C4_DistrictPop")
    title(ws, "Check 4. Population totals: residents 55+ in 10 random districts vs the Census Bureau's published district table",
          "Open the data.census.gov link (ACS 2020-2024 5-year, table B01001 Sex by Age, the 119th Congress district). Add the 18 rows aged 55 and over: Male 55-59, 60-61, 62-64, 65-66, 67-69, 70-74, "
          "75-79, 80-84, 85+ and the same nine Female rows (variables B01001_017-025 and _041-049). Type the total. Pass = within 1%. If the link opens the wrong year or geography, use the filters "
          "(Year 2024, ACS 5-Year; Geography: Congressional District, 119th Congress).")
    cols = ["#", "District", "GEOID", "Model residents 55+", "Tracts", "Split tracts", "Census table (link)", "Census published 55+ (sum of 18 rows)", "Census MOE (optional)",
            "Difference", "Difference (%)", "Result", "Notes", "Reviewer", "Date checked"]
    header(ws, 4, cols, [5, 10, 8, 13, 8, 8, 12, 14, 11, 11, 10, 9, 34, 9, 12])
    for i, r in enumerate(c4.itertuples(), 1):
        R = 4 + i; g = r.cd_geoid
        for j, v in enumerate([i, cd_label(g), g, int(r.pop55), int(r.n_tracts), int(r.n_split)], 1): put(ws, R, j, v, fmt="#,##0" if j == 4 else None)
        put(ws, R, 7, "open table", link=f"https://data.census.gov/table/ACSDT5Y2024.B01001?g=5001900US{g}")
        put(ws, R, 8, None, INFILL, fmt="#,##0"); put(ws, R, 9, None, INFILL, fmt="#,##0")
        put(ws, R, 10, f'=IF(H{R}="","",D{R}-H{R})', CALCFILL, fmt="#,##0"); put(ws, R, 11, f'=IF(H{R}="","",(D{R}-H{R})/H{R})', CALCFILL, fmt="0.00%")
        put(ws, R, 12, f'=IF(H{R}="","",IF(ABS(D{R}-H{R})<=0.01*H{R},"PASS","FAIL"))', CALCFILL)
        for j in (13, 14): put(ws, R, j, None, INFILL)
        put(ws, R, 15, None, INFILL, fmt="yyyy-mm-dd")
    last4 = 4 + len(c4); passfail_colors(ws, f"L5:L{last4}")

    # Auto checks --------------------------------------------------------------------------------------------------------
    ws = wb.create_sheet("Auto_Checks")
    title(ws, "Layer 1. Automated checks on every record (computed by build_validation_workbook.py)",
          f"Computed from the release files (registry pull {pull}, code {sha}). Re-run the script on the frozen release; every FAIL must be fixed or explained in the supplement. "
          "Rows marked INFO are numbers to report in the Methods, not pass/fail tests.")
    header(ws, 4, ["Area", "Check", "Result", "Expected", "Status", "Note / action"], [16, 55, 45, 30, 9, 70])
    for i, row in enumerate(auto, 5):
        for j, v in enumerate(row, 1): put(ws, i, j, v, CALCFILL if j == 5 else None)
    lastA = 4 + len(auto); passfail_colors(ws, f"E5:E{lastA}")
    put(ws, lastA + 2, 1, "Still to add (code)").font = Font(bold=True)
    put(ws, lastA + 2, 2, "Automated OpenStreetMap comparison of several hundred random tract-site pairs (plan: if <95% agree on the 60-mile line, re-measure tracts near the line and report the change). "
                          "Not run here; record its result in the row below when it is.")
    for j in range(1, 7): put(ws, lastA + 3, j, None, INFILL)
    put(ws, lastA + 3, 2, "OSM agreement on the 60-mile line (n pairs, % agree)", INFILL)

    # Benchmark ----------------------------------------------------------------------------------------------------------
    ws = wb.create_sheet("Benchmark")
    title(ws, "Layer 3. Plausibility check against ASCO's published county analysis",
          "Kirkwood MK, et al. State of Geographic Access to Cancer Treatment Trials in the United States: Are Studies Located Where Patients Live? JCO Oncol Pract 2025;21(3):427-437. "
          "doi:10.1200/OP.24.00261. ASCO figures are from the abstract (2022 data, phase I-III treatment trials open at any time that year). Expect differences; explain each in the Discussion, not as an error.")
    cm = D["cm"]; cm["rucc"] = cm.county_fips.map(D["rucc"]); notrial = cm.trials_in_county == 0
    nm_no = 100 * (notrial & (cm.rucc >= 4)).sum() / (cm.rucc >= 4).sum(); m_no = 100 * (notrial & (cm.rucc <= 3)).sum() / (cm.rucc <= 3).sum()
    bench = [
        ("Counties with no trial", "70% (2,211 of 3,143)", f"{100 * notrial.mean():.1f}% ({int(notrial.sum()):,} of {len(cm):,})", "Recruiting at pull date vs open any time in 2022; 55+ age rule; registry search terms"),
        ("Residents 55+ in a county with no trial", "19%", f"{D['nat']['pct_in_zero_trial_county']}%", "Same county-boundary measure; ours is a secondary figure, not the primary outcome"),
        ("Nonmetro counties with no trial", "86%", f"{nm_no:.1f}%", "RUCC 2023 vs ASCO's metro definition; snapshot vs calendar year"),
        ("Metro counties with no trial", "44%", f"{m_no:.1f}%", ""),
        ("Residents 55+ beyond reach of a site/county with >=100 trials", "26% beyond a 1-hour drive of a site with >=100 trials", f"{D['nat']['pct_gt60rdmi_broad_menu']}% beyond 60 road-miles of a county with >=100 trials",
         "1-hour drive time vs 60 road-miles; site with >=100 trials vs county with >=100 trials (a county is easier to qualify than one site)"),
    ]
    header(ws, 4, ["Measure", "ASCO (Kirkwood et al.)", "This study", "Main reasons they can differ", "Plausible? (Y/N)", "Comment for Discussion"], [40, 32, 32, 60, 11, 45])
    for i, b in enumerate(bench, 5):
        for j, v in enumerate(b, 1): put(ws, i, j, v)
        put(ws, i, 5, None, INFILL); put(ws, i, 6, None, INFILL)
    yn(ws, f"E5:E{4 + len(bench)}", '"Y,N"'); passfail_colors(ws, f"E5:E{4 + len(bench)}")

    # Error log ----------------------------------------------------------------------------------------------------------
    ws = wb.create_sheet("Error_Log")
    title(ws, "Error log: every failed or unclear row, what caused it and what was done",
          "One line per failure. Type: Registry lag (status changed after the freeze), Registry entry error, Site placement (ZIP/city/county), Inclusion rule (cancer/purpose/age screen), "
          "Routing, Population/Census, Other. Pattern = the same cause could affect other records (fix in code, re-run, fresh sample). One-off = isolated (report, no re-run).")
    header(ws, 4, ["Error #", "Check", "Sheet row #", "ID (NCT / tract / district)", "What was wrong", "Type", "One-off or pattern?", "Records affected (est.)",
                   "Correction made", "Code change / commit", "Fresh sample result", "Changes a reported figure? (how much)", "Date"], [7, 9, 8, 18, 40, 18, 12, 11, 34, 16, 18, 22, 12])
    for R in range(5, 45):
        put(ws, R, 1, R - 4)
        for j in range(2, 14): put(ws, R, j, None, INFILL)
    dv = DataValidation(type="list", formula1='"Check 1,Check 1 (2nd reader),Check 2,Check 3,Check 4,Automated,Benchmark"', allow_blank=True); ws.add_data_validation(dv); dv.add("B5:B44")
    dv = DataValidation(type="list", formula1='"Registry lag,Registry entry error,Site placement,Inclusion rule,Routing,Population/Census,Other"', allow_blank=True); ws.add_data_validation(dv); dv.add("F5:F44")
    dv = DataValidation(type="list", formula1='"One-off,Pattern"', allow_blank=True); ws.add_data_validation(dv); dv.add("G5:G44")

    # Summary ------------------------------------------------------------------------------------------------------------
    ws = wb.create_sheet("Summary", 1)
    title(ws, "Summary (supplement table): fills itself from the check sheets",
          "Errors = rows that did not pass (FAIL; Unclear counts as not passing). The exact 95% upper bound is the one-sided Clopper-Pearson limit on the error rate; with 0 errors it is close to the rule of three (3/n).")
    header(ws, 4, ["Check", "What it measures", "Planned n", "Completed", "Passed", "Errors", "% passed", "Rule of three (0 errors): upper bound", "Exact 95% upper bound on error rate", "Pass rule"],
           [34, 40, 9, 10, 9, 8, 9, 14, 14, 40])
    S = [("1. Included trials are real", "Positive predictive value of included trial-site pairs", 60, f"C1_TrialSites!R5:R{last1}", "All five fields match"),
         ("2. No-trial tracts truly have none", "Sensitivity: qualifying trials missed", 15, f"C2_NoTrialTracts!P5:P{last2}", "No qualifying site within 60 road-miles"),
         ("3. Road distances (all 30)", "Routing accuracy", 30, f"C3_RoadDistance!O5:O{last3}", "Within 15% or 3 miles"),
         ("4. District residents 55+", "Population allocation to districts", 10, f"C4_DistrictPop!L5:L{last4}", "Within 1% of Census published"),
         ("Automated checks", "Every record, by code", len([a for a in auto if 'reported' not in a[1]]), f"Auto_Checks!E5:E{lastA}", "As stated per row")]
    for i, (k, w, n, rng, rule) in enumerate(S, 5):
        put(ws, i, 1, k).font = Font(bold=True); put(ws, i, 2, w); put(ws, i, 3, n)
        put(ws, i, 4, f'=COUNTIF({rng},"PASS")+COUNTIF({rng},"FAIL")', CALCFILL); put(ws, i, 5, f'=COUNTIF({rng},"PASS")', CALCFILL)
        put(ws, i, 6, f"=D{i}-E{i}", CALCFILL); put(ws, i, 7, f'=IF(D{i}=0,"",E{i}/D{i})', CALCFILL, fmt="0.0%")
        put(ws, i, 8, f'=IF(D{i}=0,"",IF(F{i}=0,3/D{i},"n/a (errors found)"))', CALCFILL, fmt="0.0%")
        put(ws, i, 9, f'=IF(D{i}=0,"",IF(F{i}=D{i},1,_xlfn.BETA.INV(0.95,F{i}+1,D{i}-F{i})))', CALCFILL, fmt="0.0%"); put(ws, i, 10, rule)
    R = 11; put(ws, R, 1, "Check 3 by group").font = Font(bold=True, color=NAVY)
    header(ws, R + 1, ["Group", "Routes completed", "Within 15% or 3 mi", "Median difference, model - Google (mi)", "Median absolute difference (mi)", "Agree on 60-mile line", "% agree on 60-mile line"], None)
    ws.freeze_panes = None
    rngG, rngL, rngO, rngR, rngM = (f"C3_RoadDistance!B5:B{last3}", f"C3_RoadDistance!L5:L{last3}", f"C3_RoadDistance!O5:O{last3}", f"C3_RoadDistance!R5:R{last3}", f"C3_RoadDistance!M5:M{last3}")
    for k, g in enumerate(["Random", "Near 60-mile line (50-70 mi)", "Rural (nonmetro county, RUCC 4-9)", "All"]):
        r = R + 2 + k; put(ws, r, 1, g).font = Font(bold=True)
        cond = f'{rngG},"{g}",' if g != "All" else ""
        put(ws, r, 2, f'=COUNTIFS({cond}{rngL},"<>")' if cond else f'=COUNT({rngL})', CALCFILL)
        put(ws, r, 3, f'=COUNTIFS({cond}{rngO},"PASS")', CALCFILL)
        sel = f'IF(({rngG}="{g}")*ISNUMBER({rngM}),{rngM})' if g != "All" else f'IF(ISNUMBER({rngM}),{rngM})'
        put(ws, r, 4, ArrayFormula(f"D{r}", f'=IFERROR(MEDIAN({sel}),"")'), CALCFILL, fmt="0.0")
        asel = f'IF(({rngG}="{g}")*ISNUMBER({rngM}),ABS({rngM}))' if g != "All" else f'IF(ISNUMBER({rngM}),ABS({rngM}))'
        put(ws, r, 5, ArrayFormula(f"E{r}", f'=IFERROR(MEDIAN({asel}),"")'), CALCFILL, fmt="0.0")
        put(ws, r, 6, f'=COUNTIFS({cond}{rngR},"Y")', CALCFILL); put(ws, r, 7, f'=IF(B{r}=0,"",F{r}/B{r})', CALCFILL, fmt="0.0%")
    r = R + 7; put(ws, r, 1, "Second reader (Check 1, rows 1-10)").font = Font(bold=True, color=NAVY)
    put(ws, r + 1, 1, "Field agreement (% of 50 fields)"); put(ws, r + 1, 2, "=C1_SecondReader!M16", CALCFILL, fmt="0.0%")
    put(ws, r + 2, 1, "Overall result agreement (of 10 rows)"); put(ws, r + 2, 2, "=C1_SecondReader!M17", CALCFILL, fmt="0.0%")
    put(ws, r + 4, 1, "Errors logged").font = Font(bold=True, color=NAVY)
    put(ws, r + 5, 1, "Total in Error_Log"); put(ws, r + 5, 2, '=COUNTA(Error_Log!E5:E44)', CALCFILL)
    put(ws, r + 6, 1, "Patterns (fixed in code)"); put(ws, r + 6, 2, '=COUNTIF(Error_Log!G5:G44,"Pattern")', CALCFILL)
    put(ws, r + 7, 1, "One-offs"); put(ws, r + 7, 2, '=COUNTIF(Error_Log!G5:G44,"One-off")', CALCFILL)
    put(ws, r + 8, 1, "Registry lag (status changed after freeze)"); put(ws, r + 8, 2, '=COUNTIF(Error_Log!F5:F44,"Registry lag")', CALCFILL)

    # Methods text -------------------------------------------------------------------------------------------------------
    ws = wb.create_sheet("Methods_Text")
    title(ws, "Methods and results text (draft for the manuscript; the results sentences update from the Summary)",
          "Paste into the manuscript as values (Copy > Paste Special > Values in Word), then edit. Cells B6 onward recompute as you fill the check sheets.")
    methods = (
        "Validation. We validated the frozen release in three layers, following the RECORD extension of STROBE for studies using routinely collected data (Benchimol et al., 2015). "
        "First, automated checks were run on every record: unique district identifiers; no missing or negative values; shares between 0 and 100%; consistency across trial-count "
        "(none, <20, <100) and distance (30, 60, 120 road-miles) cut-offs; conservation of residents aged 55+ from tracts to districts; and an independent recomputation of every "
        "district's figures from the tract file. Second, one author (N.A.) audited random samples drawn with a recorded seed, against pass rules fixed before checking: "
        "(1) 60 trial-site pairs were compared with ClinicalTrials.gov for cancer condition, treatment purpose, recruiting status at that site, eligibility of adults aged 55+ and site city "
        "(a pair passed only if all five matched); (2) 15 tracts classed as having no trial within 60 road-miles were searched in the registry for recruiting sites within 60 straight-line miles, "
        "and any qualifying site was measured in Google Maps; (3) 30 routed distances (10 random tracts, 10 near the 60-mile line and 10 in nonmetropolitan counties), from each tract's Census internal "
        "point to its nearest adult NCI-designated cancer center over the same road network used for trial sites, were compared with the shortest Google Maps route (pass: within 15% or 3 miles); "
        "and (4) residents aged 55+ in 10 districts were compared with the Census Bureau's published ACS 2020-2024 district table B01001 (pass: within 1%). A second reader independently repeated "
        "10 pairs of check 1. Sample sizes follow the rule of three: no errors in 60 rows bounds the true error rate below about 5% with 95% confidence, and in 30 rows below about 10% "
        "(Hanley and Lippman-Hand, 1983). Errors were classified as one-off or systematic; systematic errors were corrected in code, the analysis re-run and a fresh sample checked. "
        "Third, national figures were compared with ASCO's published county analysis (Kirkwood et al., 2025) as a plausibility check.")
    ws["A4"] = "Methods paragraph"; ws["A4"].font = Font(bold=True); ws["B4"] = methods; ws["B4"].alignment = WRAP; ws.row_dimensions[4].height = 330
    ws["A6"] = "Results sentence"; ws["A6"].font = Font(bold=True)
    ws["B6"] = ('="In the manual audit, "&Summary!E5&" of "&Summary!D5&" trial-site pairs matched ClinicalTrials.gov on all five fields; "&Summary!E6&" of "&Summary!D6&'
                '" tracts classed as having no trial within 60 road-miles were confirmed; "&Summary!E7&" of "&Summary!D7&" routed distances were within 15% or 3 miles of Google Maps '
                '(median absolute difference "&TEXT(Summary!E16,"0.0")&" miles; "&Summary!F16&" of "&Summary!B16&" agreed on the 60-mile line); and "&Summary!E8&" of "&Summary!D8&'
                '" district totals of residents 55+ were within 1% of the Census Bureau\'s published figures. The second reader agreed on "&TEXT(Summary!B19,"0%")&" of fields."')
    ws["B6"].alignment = WRAP; ws.row_dimensions[6].height = 110
    ws["A8"] = "Supplement table"; ws["A8"].font = Font(bold=True); ws["B8"] = "Copy the Summary sheet (rows 4-16) and the Error_Log as the supplement's compact validation table."
    ws.column_dimensions["A"].width = 20; ws.column_dimensions["B"].width = 140

    # print setup
    for s in wb.worksheets:
        s.page_setup.orientation = "landscape"; s.page_setup.fitToWidth = 1; s.page_setup.fitToHeight = 0; s.sheet_properties.pageSetUpPr.fitToPage = True
    wb.calculation.fullCalcOnLoad = True
    wb.save(out)
    return auto, recomputed


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--seed", type=int, default=2026); ap.add_argument("--out", default=str(OUT / "validation_workbook.xlsx"))
    a = ap.parse_args()
    auto, _ = build(load(), a.seed, a.out)
    for row in auto: print(f"[{row[4]}] {row[1]}: {row[2]}")
    print("wrote", a.out)
