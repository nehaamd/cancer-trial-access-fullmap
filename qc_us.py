"""National QC pass: NCI treating centers with coordinates, rule-based non-oncology exclusion, the reviewed include/exclude list
(data/ref/trial_review.csv), three-way oral route classification, age caps. Rewrites data/raw/trials.csv (keeps trials_raw.csv)."""
import csv, json, re, shutil
from pathlib import Path
import pandas as pd
import config

RAW, REF, OUT = Path("data/raw"), Path("data/ref"), Path("out")

# --- NCI-designated treating centers (Comprehensive + Clinical), cancer.gov list updated 2026-06-10 ---
# Checked 2026-10-11 against cancer.gov/research/infrastructure/cancer-centers/find and NCI's Office of Cancer Centers list
# (cancercenters.cancer.gov/cancer-centers: 74 centers = 58 Comprehensive + 8 Clinical + 8 Basic Laboratory). The 8 basic-laboratory
# centers (Salk, Sanford Burnham Prebys, Cancer Center at Illinois, Purdue, Jackson Laboratory, Koch Institute at MIT, Cold Spring
# Harbor, Wistar) do not treat patients and are deliberately not listed. Tiers follow the Office of Cancer Centers list: Mount Sinai
# Tisch became Comprehensive in October 2025 (Mount Sinai release of 22 Oct 2025), which cancer.gov's page still shows as Clinical.
NCI = [
 ("O'Neal Comprehensive Cancer Center (UAB)", "birmingham", "AL", "Comprehensive"),
 ("University of Arizona Cancer Center", "tucson", "AZ", "Comprehensive"), ("Mayo Clinic Cancer Center – Phoenix", "phoenix", "AZ", "Comprehensive"),
 ("Chao Family Comprehensive Cancer Center (UC Irvine)", "orange", "CA", "Comprehensive"), ("City of Hope", "duarte", "CA", "Comprehensive"),
 ("Jonsson Comprehensive Cancer Center (UCLA)", "los angeles", "CA", "Comprehensive"), ("Stanford Cancer Institute", "stanford", "CA", "Comprehensive"),
 ("UC Davis Comprehensive Cancer Center", "sacramento", "CA", "Comprehensive"), ("Moores Comprehensive Cancer Center (UCSD)", "la jolla", "CA", "Comprehensive"),
 ("UCSF Helen Diller Family Comprehensive Cancer Center", "san francisco", "CA", "Comprehensive"), ("USC Norris Comprehensive Cancer Center", "los angeles", "CA", "Comprehensive"),
 ("University of Colorado Cancer Center", "aurora", "CO", "Comprehensive"), ("Yale Cancer Center", "new haven", "CT", "Comprehensive"),
 ("Georgetown Lombardi Comprehensive Cancer Center", "washington", "DC", "Comprehensive"),
 ("Mayo Clinic Cancer Center – Jacksonville", "jacksonville", "FL", "Comprehensive"), ("Sylvester Comprehensive Cancer Center (Miami)", "miami", "FL", "Clinical"),
 ("Moffitt Cancer Center", "tampa", "FL", "Comprehensive"), ("University of Florida Health Cancer Institute", "gainesville", "FL", "Clinical"),
 ("Winship Cancer Institute (Emory)", "atlanta", "GA", "Comprehensive"), ("University of Hawai'i Cancer Center", "urban honolulu", "HI", "Clinical"),
 ("Robert H. Lurie Comprehensive Cancer Center (Northwestern)", "chicago", "IL", "Comprehensive"), ("University of Chicago Comprehensive Cancer Center", "chicago", "IL", "Comprehensive"),
 ("IU Simon Comprehensive Cancer Center", "indianapolis city", "IN", "Comprehensive"), ("Holden Comprehensive Cancer Center (Iowa)", "iowa city", "IA", "Comprehensive"),
 ("University of Kansas Cancer Center", "kansas city", "KS", "Comprehensive"), ("Markey Cancer Center (Kentucky)", "lexington-fayette", "KY", "Comprehensive"),
 ("Sidney Kimmel Comprehensive Cancer Center (Johns Hopkins)", "baltimore", "MD", "Comprehensive"), ("UM Greenebaum Comprehensive Cancer Center", "baltimore", "MD", "Comprehensive"),
 ("Dana-Farber/Harvard Cancer Center", "boston", "MA", "Comprehensive"),
 ("Karmanos Cancer Institute (Wayne State)", "detroit", "MI", "Comprehensive"), ("University of Michigan Rogel Cancer Center", "ann arbor", "MI", "Comprehensive"),
 ("Masonic Cancer Center (Minnesota)", "minneapolis", "MN", "Comprehensive"), ("Mayo Clinic Cancer Center – Rochester", "rochester", "MN", "Comprehensive"),
 ("Siteman Cancer Center (WashU)", "st. louis", "MO", "Comprehensive"), ("Fred & Pamela Buffett Cancer Center (UNMC)", "omaha", "NE", "Clinical"),
 ("Dartmouth Cancer Center", "lebanon", "NH", "Comprehensive"), ("Rutgers Cancer Institute of New Jersey", "new brunswick", "NJ", "Comprehensive"),
 ("UNM Comprehensive Cancer Center", "albuquerque", "NM", "Comprehensive"),
 ("Montefiore Einstein Cancer Center", "bronx", "NY", "Comprehensive"), ("Herbert Irving Comprehensive Cancer Center (Columbia)", "manhattan", "NY", "Comprehensive"),
 ("Perlmutter Cancer Center (NYU Langone)", "manhattan", "NY", "Comprehensive"), ("Memorial Sloan Kettering Cancer Center", "manhattan", "NY", "Comprehensive"),
 ("Roswell Park Comprehensive Cancer Center", "buffalo", "NY", "Comprehensive"), ("Mount Sinai Tisch Cancer Center", "manhattan", "NY", "Comprehensive"),
 ("Wilmot Cancer Institute (Rochester)", "rochester", "NY", "Clinical"),
 ("Duke Cancer Institute", "durham", "NC", "Comprehensive"), ("UNC Lineberger Comprehensive Cancer Center", "chapel hill", "NC", "Comprehensive"),
 ("Wake Forest Baptist Comprehensive Cancer Center", "winston-salem", "NC", "Comprehensive"),
 ("Case Comprehensive Cancer Center", "cleveland", "OH", "Comprehensive"), ("OSU Comprehensive Cancer Center – James", "columbus", "OH", "Comprehensive"),
 ("Stephenson Cancer Center (Oklahoma)", "oklahoma city", "OK", "Clinical"), ("Knight Cancer Institute (OHSU)", "portland", "OR", "Comprehensive"),
 ("Abramson Cancer Center (Penn)", "philadelphia", "PA", "Comprehensive"), ("Fox Chase Cancer Center", "philadelphia", "PA", "Comprehensive"),
 ("Sidney Kimmel Cancer Center (Jefferson)", "philadelphia", "PA", "Comprehensive"), ("UPMC Hillman Cancer Center", "pittsburgh", "PA", "Comprehensive"),
 ("Hollings Cancer Center (MUSC)", "charleston", "SC", "Clinical"),
 ("St. Jude Children's Research Hospital", "memphis", "TN", "Comprehensive"), ("Vanderbilt-Ingram Cancer Center", "nashville-davidson", "TN", "Comprehensive"),
 ("Dan L Duncan Comprehensive Cancer Center (Baylor)", "houston", "TX", "Comprehensive"), ("Harold C. Simmons Comprehensive Cancer Center (UTSW)", "dallas", "TX", "Comprehensive"),
 ("Mays Cancer Center (UT Health San Antonio)", "san antonio", "TX", "Clinical"), ("MD Anderson Cancer Center", "houston", "TX", "Comprehensive"),
 ("Huntsman Cancer Institute (Utah)", "salt lake city", "UT", "Comprehensive"),
 ("VCU Massey Comprehensive Cancer Center", "richmond", "VA", "Comprehensive"), ("University of Virginia Cancer Center", "charlottesville", "VA", "Comprehensive"),
 ("Fred Hutch/UW/Seattle Children's Cancer Consortium", "seattle", "WA", "Comprehensive"), ("UW Carbone Cancer Center", "madison", "WI", "Comprehensive"),
]
# Where each center is drawn and measured to: the centroid of the hospital's ZIP code (the ZIP the registry lists for the center's
# own trial sites; a hospital-only ZIP that is not a Census ZIP area is replaced by the ZIP area around it). A city centroid can be
# 5-13 miles from the campus (Mayo Clinic in Phoenix and Jacksonville, USC Norris, the University of Arizona), which moved the
# "nearest NCI center" distances of nearby counties. Centers not listed here use NCI_OVERRIDE, then the city centroid: for those
# the city centroid is the closer of the two to the campus (a small city, or a ZIP area much larger than the campus).
NCI_ZIP = {
 "O'Neal Comprehensive Cancer Center (UAB)": "35233", "University of Arizona Cancer Center": "85719", "Mayo Clinic Cancer Center – Phoenix": "85054",
 "Chao Family Comprehensive Cancer Center (UC Irvine)": "92868", "City of Hope": "91010", "Jonsson Comprehensive Cancer Center (UCLA)": "90095",
 "UC Davis Comprehensive Cancer Center": "95817", "USC Norris Comprehensive Cancer Center": "90033", "University of Colorado Cancer Center": "80045",
 "Yale Cancer Center": "06510", "Georgetown Lombardi Comprehensive Cancer Center": "20007", "Mayo Clinic Cancer Center – Jacksonville": "32224",
 "Sylvester Comprehensive Cancer Center (Miami)": "33136", "Moffitt Cancer Center": "33612", "University of Florida Health Cancer Institute": "32610",
 "Winship Cancer Institute (Emory)": "30322", "Robert H. Lurie Comprehensive Cancer Center (Northwestern)": "60611", "University of Chicago Comprehensive Cancer Center": "60637",
 "IU Simon Comprehensive Cancer Center": "46202", "Holden Comprehensive Cancer Center (Iowa)": "52242", "University of Kansas Cancer Center": "66160",
 "Sidney Kimmel Comprehensive Cancer Center (Johns Hopkins)": "21287", "UM Greenebaum Comprehensive Cancer Center": "21201", "Dana-Farber/Harvard Cancer Center": "02215",
 "Karmanos Cancer Institute (Wayne State)": "48201", "Masonic Cancer Center (Minnesota)": "55455",
 "Siteman Cancer Center (WashU)": "63110", "Fred & Pamela Buffett Cancer Center (UNMC)": "68105",
 "Rutgers Cancer Institute of New Jersey": "08901", "UNM Comprehensive Cancer Center": "87102",
 "Montefiore Einstein Cancer Center": "10467", "Herbert Irving Comprehensive Cancer Center (Columbia)": "10032", "Perlmutter Cancer Center (NYU Langone)": "10016",
 "Memorial Sloan Kettering Cancer Center": "10065", "Mount Sinai Tisch Cancer Center": "10029",
 "Wilmot Cancer Institute (Rochester)": "14642", "Duke Cancer Institute": "27705", "UNC Lineberger Comprehensive Cancer Center": "27599",
 "Case Comprehensive Cancer Center": "44106", "OSU Comprehensive Cancer Center – James": "43210",
 "Stephenson Cancer Center (Oklahoma)": "73104", "Knight Cancer Institute (OHSU)": "97239", "Abramson Cancer Center (Penn)": "19104", "Fox Chase Cancer Center": "19111",
 "Sidney Kimmel Cancer Center (Jefferson)": "19107", "UPMC Hillman Cancer Center": "15232", "Hollings Cancer Center (MUSC)": "29425",
 "St. Jude Children's Research Hospital": "38105", "Dan L Duncan Comprehensive Cancer Center (Baylor)": "77030", "Harold C. Simmons Comprehensive Cancer Center (UTSW)": "75390",
 "Mays Cancer Center (UT Health San Antonio)": "78229", "MD Anderson Cancer Center": "77030", "Huntsman Cancer Institute (Utah)": "84112",
 "VCU Massey Comprehensive Cancer Center": "23298", "University of Virginia Cancer Center": "22908", "Fred Hutch/UW/Seattle Children's Cancer Consortium": "98109",
 "UW Carbone Cancer Center": "53792",
}
# NCI-designated, but treats children: kept in the list, never used as the "nearest NCI center" of residents 55+.
NCI_NOT_ADULT = {"St. Jude Children's Research Hospital"}
# One NCI designation with several campuses: each campus is a distance target, the designation is counted once.
NCI_ONE_DESIGNATION = {n: "Mayo Clinic Comprehensive Cancer Center" for n in ("Mayo Clinic Cancer Center – Phoenix", "Mayo Clinic Cancer Center – Jacksonville", "Mayo Clinic Cancer Center – Rochester")}
# Places that are not Census places or where a campus-level point is clearly better than the city centroid.
NCI_OVERRIDE = {"la jolla": (32.875, -117.236), "bronx": (40.880, -73.879), "manhattan": (40.770, -73.960), "stanford": (37.433, -122.175),
                "urban honolulu": (21.300, -157.850), "san francisco": (37.763, -122.458), "nashville-davidson": (36.144, -86.803), "lexington-fayette": (38.032, -84.508)}

ONC = re.compile(r"cancer|neoplas|carcinom|lymphom|leuka?emi|leukoplaki|myelom|sarcom|melanom|malignan|tumou?r|gliom|mesotheliom|blastom|adenoma|myelodysplas|metasta|oncolog|hodgkin|"
                 r"waldenstr|myelofibrosis|polycythemia|thrombocythemia|\bmds\b|\baml\b|\bcll\b|\bcml\b|nsclc|sclc|\bgist\b|\bmpn\b|\bhcc\b|\brcc\b|\bcrc\b|pdac|\bgbm\b|dlbcl|tnbc|"
                 r"meningiom|leptomening|ependymom|germinom|craniopharyngiom|schwannom|neurofibrom|mycosis fungoides|sezary|amyloidosis|lymphoproliferative|mastocytosis|(?<!lympho)histiocyt|"
                 r"castleman|paragangliom|pheochromocytom|desmoid|chordom|thymom|wilms|trophoblastic|plasmacytom|macroglobulinemia|\bptld\b|graft.versus.host|gvhd|\bctcl\b|\bptcl\b|\b[bt]-all\b|plasma cell|\bmgus\b|smoldering|hairy cell|"
                 r"\bn?mibc\b|\bmcl\b|hemangioendotheliom", re.I)
# Abbreviations and names added 11 Oct 2026 after a hand review of the exclusions: "NMIBC" (non-muscle-invasive bladder cancer, NCT06800963),
# "MCL" (mantle cell lymphoma, NCT07257055, whose conditions and titles say only "MCL") and epithelioid hemangioendothelioma (a vascular
# sarcoma, SARC046, NCT07104331) had excluded real cancer treatment trials.
# Wording that contains a cancer word and is not about cancer. It is blanked before ONC is applied, so a study is kept only if it
# names a cancer somewhere else: "... Who Cannot Tolerate Tumor Necrosis Factor Inhibitors" (rheumatoid arthritis), "Non-Malignant
# Disorders" and "Non-oncology Plasma Cell-related Diseases" (transplant and CAR-T studies for other diseases), myelomeningocele
# (spina bifida). "leuk" alone also matched interleukin, leukocyte and leukodystrophy, and "histiocyt" matched hemophagocytic
# lymphohistiocytosis; ONC now asks for leukemia / leukaemia / leukoplakia and for histiocytosis that is not "lympho-".
NOT_ONC = re.compile(r"tumou?r[ -]necrosis[ -]factor|non[- ]?oncolog\w*(?:\s+plasma[- ]cell)?|non[- ]?malignan\w*|non[- ]?cancer\w*|myelomeningocele|myeloschisis|"
                     r"\bmcl[- ]?(?:tear|injur\w*|sprain|rupture|reconstruct\w*|repair)", re.I)   # MCL is also the medial collateral ligament (see is_onc)
# Wording that marks a study as about the knee's medial collateral ligament: then "MCL" is the ligament, not mantle cell lymphoma.
LIGAMENT = re.compile(r"ligament|\bknee|\bacl\b|collateral", re.I)


def is_onc(conditions, title):
    """True when the registry conditions or the brief title name a cancer (after blanking the NOT_ONC wording)."""
    mecp2 = "mecp2" in f"{conditions} {title}".lower()   # there "MDS" is MECP2 duplication syndrome, not myelodysplastic syndrome
    knee = bool(LIGAMENT.search(f"{conditions} {title}"))  # there "MCL" is the medial collateral ligament, not mantle cell lymphoma
    for s in (conditions, title):
        s = NOT_ONC.sub(" ", s or "")
        if mecp2: s = re.sub(r"\bmds\b", " ", s, flags=re.I)
        if knee: s = re.sub(r"\bmcl\b", " ", s, flags=re.I)
        if ONC.search(s): return True
    return False


INJ = {"bortezomib", "carfilzomib"}
ORAL_WORD = re.compile(r"\b(oral|orally|p\.?o\.?|by mouth|per os|tablet|tablets|capsule|capsules)\b", re.I)
ORAL_FALSE = re.compile(r"\boral(?:\s|-)?(cavity|cancer|carcinoma|squamous|mucositis|lesion|health|hygiene|care|tongue|examination|mucosa|contraceptive)", re.I)
NON_ORAL = re.compile(r"\b(intravenous(?:ly)?|i\.?v\.?|infusion|infused|injection|injected|subcutaneous(?:ly)?|s\.?c\.?|intramuscular|intrathecal|intratumoral(?:ly)?|intra-tumoral|"
                      r"intravesical|intraperitoneal|intranodal|topical(?:ly)?|inhaled|inhalation|transdermal|implant)\b", re.I)


def route(ps):
    aim = ps.get("armsInterventionsModule", {}); ivs = aim.get("interventions", []) or []
    drugs = [iv for iv in ivs if (iv.get("type") or "").upper() == "DRUG"]
    names = [iv.get("name") or "" for iv in drugs] + [o for iv in drugs for o in (iv.get("otherNames") or [])]
    for nm in names:
        for tok in [t.strip("()[],;") for t in nm.lower().replace("/", " ").split()]:
            if tok.endswith(config.ORAL_SUFFIXES) and len(tok) > 6 and tok not in INJ: return "oral", f"stem:{tok}"
    ivt = ORAL_FALSE.sub(" ", " ".join(iv.get("description") or "" for iv in drugs))
    armt = ORAL_FALSE.sub(" ", " ".join(a.get("description") or "" for a in aim.get("armGroups", []) or []))
    sumt = ORAL_FALSE.sub(" ", ps.get("descriptionModule", {}).get("briefSummary") or "")
    if ORAL_WORD.search(ivt): return "oral", "intervention_text"
    if ORAL_WORD.search(armt): return "oral", "arm_text"
    if drugs and ORAL_WORD.search(sumt): return "oral", "summary_text"
    if not drugs: return "non_oral", "no_drug_intervention"
    if NON_ORAL.search(ivt + " " + armt + " " + sumt): return "non_oral", "parenteral_or_topical_route_stated"
    return "indeterminate", "drug_listed_no_route_words"


def age_years(s):
    m = re.match(r"([\d.]+)\s*(Year|Month|Week|Day)", s or "", re.I)
    if not m: return None
    return float(m.group(1)) / {"year": 1, "month": 12, "week": 52, "day": 365}[m.group(2).lower()]


# --- Reviewed trials (data/ref/trial_review.csv) ---------------------------------------------------------------------------------
# The keyword screen above reads the registry's conditions and brief title. It cannot tell a trial in people with cancer from a trial
# that only mentions cancer, and it misses a cancer trial whose conditions name a procedure or a symptom. An accuracy check of the
# 7 Dec 2026 pull found both: an HIV liver-transplant study and an HPV self-sampling study on the list, and a lung cancer surgery
# trial (condition "Segmentectomy") left off it. The file holds the trials that were read one by one against the rule below, with
# the verdict and the reason for each. It is applied after the keyword screen, at every refresh:
#   exclude  the trial is dropped even though its conditions or title name a cancer
#   include  the trial is kept even though they do not
#   keep     the trial was read and stays in (a borderline or mixed population); the row changes nothing and records the reading
# The rule (Neha, 8 Dec 2026). A trial is in when a cancer diagnosis is a qualifying condition for at least one group it enrols.
# Cancer: a malignant neoplasm (including smoldering myeloma, myelodysplastic syndromes and myeloproliferative neoplasms); ductal
# carcinoma in situ of the breast and carcinoma in situ of the bladder; a brain or other central nervous system tumour of any grade
# (meningioma, vestibular schwannoma, pituitary adenoma), which US cancer registries collect. Supportive-care trials in people with
# cancer stay in. Out: precursors (intraepithelial neoplasia, dysplasia, Barrett's esophagus, polyposis, MGUS, CCUS, clonal
# hematopoiesis), carrier and inherited-predisposition states, benign or intermediate tumours outside the brain and spine
# (neurofibromas, desmoid tumours), in situ lesions other than breast and bladder, and trials whose participants do not have cancer
# (healthy volunteers, caregivers, people at risk). When the eligibility criteria do not say, the registry conditions decide.
# A row for a trial that is not in the pull does nothing. out/qc_review_candidates.csv lists kept trials that carry one of these
# words and have not been read yet: read them and add a row here when one is out.
REVIEW = REF / "trial_review.csv"
REVIEW_VERDICTS = ("include", "exclude", "keep")
# Words that mark a kept trial for reading (never for automatic exclusion): most trials that carry one are ordinary cancer trials.
REVIEW_WORDS = re.compile(r"intraepithelial|\bhsil\b|\blsil\b|\bcin ?[123]\b|\bdysplasia|barrett|pre-?cancer|pre-?malignan|leukoplakia|polyposis|\bmgus\b|monoclonal gammopathy|"
                          r"clonal cytopenia|\bccus\b|clonal hematopoiesis|carrier|predisposition|neurofibroma|desmoid|giant cell tumou?r|parathyroid adenoma|"
                          r"squamous cell carcinoma in situ|oral carcinoma in situ|bowen|healthy (?:volunteer|participant|subject)|caregiver|bereave|"
                          r"cancer prevention|cancer screening|(?:at|high) risk (?:for|of) (?:\w+ ){0,3}(?:cancer|leukemia|lymphoma|myeloma)|hpv vaccin|hpv prevention", re.I)


def load_review(path=REVIEW):
    """nct_id -> (verdict, category). Stops on a verdict it does not know or a trial listed twice, so a typing slip cannot pass unseen."""
    if not Path(path).exists(): return {}
    out = {}
    for r in csv.DictReader(open(path, newline="", encoding="utf-8")):
        n, v = (r.get("nct_id") or "").strip(), (r.get("verdict") or "").strip().lower()
        if not n: continue
        if not re.fullmatch(r"NCT\d{8}", n): raise SystemExit(f"{path}: '{n}' is not an NCT number")
        if v not in REVIEW_VERDICTS: raise SystemExit(f"{path}: verdict '{v}' for {n} (use include, exclude or keep)")
        if n in out: raise SystemExit(f"{path}: {n} is listed twice")
        if not (r.get("reason") or "").strip(): raise SystemExit(f"{path}: {n} has no reason")
        out[n] = (v, (r.get("category") or "").strip())
    return out


def screen(t, review):
    """'' when the trial is kept; otherwise why it is dropped. The reviewed list overrides the keyword screen in both directions."""
    v = review.get(t["nct_id"], ("", ""))
    if v[0] == "exclude": return "reviewed: " + (v[1] or "not a cancer population")
    if v[0] == "include" or is_onc(t["conditions"], t["brief_title"]): return ""
    return "no cancer named in the conditions or brief title"


def review_log(review, trials, kept, excluded):
    ids, kept_ids = {t["nct_id"] for t in trials}, {t["nct_id"] for t in kept}
    exc = [n for n, v in review.items() if v[0] == "exclude" and n in ids]
    inc = [n for n, v in review.items() if v[0] == "include" and n in kept_ids]
    return {"reviewed_list_rows": len(review), "reviewed_excluded_in_this_pull": len(exc), "reviewed_included_in_this_pull": len(inc),
            "reviewed_excluded_55plus": sum(1 for t in trials if t["nct_id"] in set(exc) and not ((age_years(t.get("maximum_age")) or 999) < 55)),
            "reviewed_included_55plus": sum(1 for t in kept if t["nct_id"] in set(inc) and not int(t["excludes_55plus"]))}


def write_review_candidates(kept, review):
    """out/qc_review_candidates.csv: kept trials open to people 55+ that carry a review word and are not on the reviewed list."""
    rows = []
    for t in kept:
        if t["nct_id"] in review or int(t["excludes_55plus"]): continue
        m = REVIEW_WORDS.search(f"{t['conditions']} | {t['brief_title']}")
        if m: rows.append({"nct_id": t["nct_id"], "word": m.group(0).lower(), "brief_title": t["brief_title"], "conditions": t["conditions"], "n_us_sites": t["n_us_sites"]})
    pd.DataFrame(rows, columns=["nct_id", "word", "brief_title", "conditions", "n_us_sites"]).to_csv(OUT / "qc_review_candidates.csv", index=False)
    return len(rows)


def route_from_csv(t):
    """Oral-route class for a trial whose full registry record is not at hand (a rebuild on the pull in the repository, where
    studies_raw.jsonl is not kept): drug-name stems only. The next registry pull classifies it from the full record."""
    if "DRUG" not in (t.get("intervention_types") or "").upper().split(";"): return "non_oral", "no_drug_intervention"
    for nm in (t.get("intervention_names") or "").split(";"):
        for tok in [x.strip("()[],;") for x in nm.lower().replace("/", " ").split()]:
            if tok.endswith(config.ORAL_SUFFIXES) and len(tok) > 6 and tok not in INJ: return "oral", f"stem:{tok}"
    return "indeterminate", "drug_listed_no_route_words"


def apply_review_only():
    """Re-apply the reviewed list to the QC'd pull already in data/raw/ (REFRESH_SKIP_FETCH: a practice refresh, or a rebuild on the
    same registry pull). Excluded trials leave trials.csv and us_sites.csv; an included trial the keyword screen had dropped comes
    back from trials_raw.csv / us_sites_raw.csv. Running it twice changes nothing."""
    OUT.mkdir(exist_ok=True)
    review = load_review()
    kept = list(csv.DictReader(open(RAW / "trials.csv", newline="")))
    if not kept or "oral_route" not in kept[0]: raise SystemExit("data/raw/trials.csv is a raw pull: run qc_us.py without --review-only")
    raw_rows = {t["nct_id"]: t for t in csv.DictReader(open(RAW / "trials_raw.csv", newline=""))}
    full = {}
    if (RAW / "studies_raw.jsonl").exists():
        with open(RAW / "studies_raw.jsonl") as fh:
            for line in fh:
                ps = json.loads(line)["protocolSection"]; full[ps["identificationModule"]["nctId"]] = ps
    fields = list(kept[0].keys()); have = {t["nct_id"] for t in kept}
    kept = [t for t in kept if review.get(t["nct_id"], ("",))[0] != "exclude"]
    added = []
    for n, (v, _) in review.items():
        if v != "include" or n in have or n not in raw_rows: continue
        t = dict(raw_rows[n]); r, ev = route(full[n]) if n in full else route_from_csv(t)
        mx = age_years(t.get("maximum_age"))
        t.update({"oral_route": r, "oral_evidence": ev, "oral_candidate": int(r == "oral"), "oral_indeterminate": int(r == "indeterminate"),
                  "max_age_years": "" if mx is None else round(mx, 1), "excludes_55plus": int(mx is not None and mx < 55)})
        kept.append({k: t.get(k, "") for k in fields}); added.append(n)
    keep = {t["nct_id"] for t in kept}
    order = {n: i for i, n in enumerate(raw_rows)}; kept.sort(key=lambda t: order.get(t["nct_id"], len(order)))   # the order of the pull, as a fresh QC writes it
    sites = [s for s in csv.DictReader(open(RAW / "us_sites_raw.csv", newline="")) if s["nct_id"] in keep]
    for path, data in ((RAW / "trials.csv", kept), (RAW / "us_sites.csv", sites)):
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(data[0].keys())); w.writeheader(); w.writerows(data)
    excluded = [{"nct_id": n, "brief_title": t["brief_title"], "conditions": t["conditions"], "n_us_sites": t["n_us_sites"], "reason": screen(t, review)}
                for n, t in raw_rows.items() if n not in keep]
    pd.DataFrame(excluded).to_csv(OUT / "qc_excluded_non_oncology.csv", index=False)
    log = json.load(open(OUT / "qc_log.json")) if (OUT / "qc_log.json").exists() else {}
    tally = {}
    for t in kept: tally[t["oral_route"]] = tally.get(t["oral_route"], 0) + 1
    for t in kept: t["excludes_55plus"] = int(t["excludes_55plus"])
    log.update({"trials_raw": len(raw_rows), "excluded_non_oncology_rule": len(excluded), "trials_kept": len(kept), "site_rows_kept": len(sites),
                "route": tally, "excludes_55plus": sum(t["excludes_55plus"] for t in kept)})
    log.update(review_log(review, list(raw_rows.values()), kept, excluded))
    log["review_candidates_unread"] = write_review_candidates(kept, review)
    json.dump(log, open(OUT / "qc_log.json", "w"), indent=2)
    print(f"reviewed list re-applied to the pull in data/raw/: {len(kept):,} trials kept, {len(excluded):,} dropped "
          f"({log['reviewed_excluded_in_this_pull']} by review), {len(added)} brought back ({', '.join(added) or 'none'}); "
          f"{log['review_candidates_unread']} kept trials carry a review word and are not on the list")


def write_nci_centers():
    """data/ref/nci_centers.csv: one row per location. `center` groups the campuses of one designation; `adult` = 0 marks a center
    that does not treat adults, which stays in the file but is never a distance target (config.nci_targets() drops it)."""
    gaz = pd.read_csv(REF / "gazetteer_places.csv", dtype=str)
    gaz["lat"] = gaz.lat.astype(float); gaz["lon"] = gaz.lon.astype(float)
    zc = pd.read_csv(REF / "zcta_pop55.csv", dtype={"zcta": str}).set_index("zcta")
    unknown = set(NCI_ZIP) - {n[0] for n in NCI}
    if unknown: raise SystemExit(f"NCI_ZIP names not in the NCI list: {sorted(unknown)}")
    rows = []
    for name, place, st, tier in NCI:
        if name in NCI_ZIP:
            if NCI_ZIP[name] not in zc.index: raise SystemExit(f"ZIP {NCI_ZIP[name]} for {name} is not a Census ZIP area")
            lat, lon, src = float(zc.loc[NCI_ZIP[name], "lat"]), float(zc.loc[NCI_ZIP[name], "lon"]), "zip_centroid_" + NCI_ZIP[name]
        elif place in NCI_OVERRIDE: lat, lon = NCI_OVERRIDE[place]; src = "override"
        else:
            m = gaz[(gaz.state == st) & (gaz.place == place)]
            if m.empty: raise SystemExit(f"gazetteer miss: {place}, {st}")
            lat, lon, src = m.iloc[0].lat, m.iloc[0].lon, "gazetteer_place_centroid"
        rows.append({"name": name, "city": place, "state": st, "tier": tier, "lat": round(lat, 4), "lon": round(lon, 4), "coord_source": src,
                     "center": NCI_ONE_DESIGNATION.get(name, name), "adult": int(name not in NCI_NOT_ADULT)})
    pd.DataFrame(rows).to_csv(REF / "nci_centers.csv", index=False)
    return rows


def main():
    OUT.mkdir(exist_ok=True)
    rows = write_nci_centers()

    # fetch_us.py writes the raw pull to trials.csv / us_sites.csv; keep a *_raw copy of THIS pull (always refresh — an older copy
    # left over from a previous pull would silently be QC'd instead of the new data). Whether trials.csv is a fresh pull is read from
    # its content, not from file times (a git checkout gives every file the same time): a QC'd file carries the oral_route column.
    with open(RAW / "trials.csv", newline="") as fh: fresh_pull = "oral_route" not in next(csv.reader(fh))
    if fresh_pull or not (RAW / "trials_raw.csv").exists():
        shutil.copy(RAW / "trials.csv", RAW / "trials_raw.csv"); shutil.copy(RAW / "us_sites.csv", RAW / "us_sites_raw.csv")
    raw = {}
    with open(RAW / "studies_raw.jsonl") as fh:
        for line in fh:
            ps = json.loads(line)["protocolSection"]; raw[ps["identificationModule"]["nctId"]] = ps
    trials = list(csv.DictReader(open(RAW / "trials_raw.csv")))
    review = load_review()
    kept, excluded, tally = [], [], {}
    for t in trials:
        why = screen(t, review)
        if why:
            excluded.append({"nct_id": t["nct_id"], "brief_title": t["brief_title"], "conditions": t["conditions"], "n_us_sites": t["n_us_sites"], "reason": why}); continue
        r, ev = route(raw[t["nct_id"]])
        mx = age_years(t.get("maximum_age"))
        t.update({"oral_route": r, "oral_evidence": ev, "oral_candidate": int(r == "oral"), "oral_indeterminate": int(r == "indeterminate"),
                  "max_age_years": "" if mx is None else round(mx, 1), "excludes_55plus": int(mx is not None and mx < 55)})
        tally[r] = tally.get(r, 0) + 1
        kept.append(t)
    keep = {t["nct_id"] for t in kept}
    sites = [s for s in csv.DictReader(open(RAW / "us_sites_raw.csv")) if s["nct_id"] in keep]
    for path, data in ((RAW / "trials.csv", kept), (RAW / "us_sites.csv", sites)):
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(data[0].keys())); w.writeheader(); w.writerows(data)
    pd.DataFrame(excluded).to_csv(OUT / "qc_excluded_non_oncology.csv", index=False)
    log = {"trials_raw": len(trials), "excluded_non_oncology_rule": len(excluded), "trials_kept": len(kept), "site_rows_kept": len(sites),
           "route": tally, "excludes_55plus": sum(t["excludes_55plus"] for t in kept), "nci_treating_centers": len(rows),
           "nci_adult_locations": sum(r["adult"] for r in rows), "nci_adult_centers": len({r["center"] for r in rows if r["adult"]}), "nci_not_adult": sorted(NCI_NOT_ADULT)}
    log.update(review_log(review, trials, kept, excluded))
    log["review_candidates_unread"] = write_review_candidates(kept, review)
    json.dump(log, open(OUT / "qc_log.json", "w"), indent=2); print(json.dumps(log, indent=2))


if __name__ == "__main__":
    import sys
    if "--nci-only" in sys.argv: print("NCI center locations written:", len(write_nci_centers()))   # refresh the reference file without touching the registry pull
    if "--review-only" in sys.argv: apply_review_only()   # re-apply data/ref/trial_review.csv to the QC'd pull in data/raw/
    if "--nci-only" not in sys.argv and "--review-only" not in sys.argv: main()
