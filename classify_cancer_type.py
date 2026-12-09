"""Tier 2.3 — classify each trial into one major cancer category, or an explicit multi-cancer / basket bucket.

Input:  data/raw/trials.csv (conditions, keywords, brief_title, official_title)
Output: data/raw/trial_cancer_type.csv   (nct_id, cancer_type, multi_subtype, categories_matched, generic_listed, source)
        out_adult55/cancer_type_summary.json
        out_adult55/qc_cancer_type_sample_200.csv   (random sample for hand check; see VALIDATION note on self-checks)

Rules (applied to each registry condition string separately, then combined):
  S = set of named categories matched across condition strings; G = a generic/basket term was listed.
  |S| >= 2                      -> multi  ("multiple named cancers")
  |S| == 1, not G               -> that category
  |S| == 1, G of the other kind -> multi  ("basket with a named cohort")   [a blood cancer with a solid-tumour term, or a solid cancer with a blood-cancer term]
  |S| == 1, G, title is generic -> multi  ("basket with a named cohort")   [title mentions solid tumours etc. but not the category]
  |S| == 1, G, otherwise        -> that category (generic term treated as registry boilerplate; flagged generic_listed=1)
  |S| == 0, G                   -> multi  ("unspecified solid / haematologic")
  |S| == 0, not G               -> fall back to title + keywords; 1 hit -> that category; >=2 -> multi; 0 -> other_unclassified
A cancer type set by hand in data/ref/trial_review.csv (column cancer_type) replaces the result for that trial (source "reviewed").
"""
import json, re, random
from pathlib import Path
import pandas as pd

RAW, OUT = Path("data/raw"), Path("out_adult55")
I = re.I

CATS = {  # order matters only for display
 "breast":        r"breast|\btnbc\b|\bhr\+?/her2|(?<!extra)mammary|ductal carcinoma in situ|\bdcis\b|lobular carcinom",
 "lung":          r"lung|\bnsclc\b|\bsclc\b|mesotheliom|bronch|thymom|thymic|pleural|pulmonary (neoplasm|cancer|carcinom|nodule)",
 "colorectal":    r"colorectal|\bcolon\b|colonic|rectal|rectum|\bcrc\b|\bmcrc\b|adenomatous polyposis(?! coli)",
 "prostate":      r"prostat|\bcrpc\b|\bmcrpc\b|\bmhspc\b|\bcspc\b|\bhspc\b",
 "melanoma_skin": r"melanom|merkel|extramammary paget|basal cell carcinom|cutaneous squamous|\bcscc\b|skin (cancer|neoplasm|carcinom)|nonmelanoma|non-melanoma",
 "lymphoma":      r"lymphom|hodgkin|waldenstr|\bdlbcl\b|\bctcl\b|\bptcl\b|mycosis fungoides|sezary|\bnhl\b|\bmcl\b|\bpmbcl\b|richter|lymphoproliferative|castleman",
 "leukemia":      r"leuk(?!oplak)|\baml\b|\bcll\b|\bcml\b|\bsll\b|\bapl\b|hairy cell|blastic plasmacytoid",
 "myeloma":       r"myelom|plasma cell|plasmacytom|amyloidosis|\bmgus\b|smoldering|light chain",
 "mds_mpn":       r"myel?odysplas|preleukemi|\bmds\b|myelofibrosis|polycythemia|thrombocythemia|myeloproliferative|\bmpn\b|\bcmml\b|\bjmml\b|chronic myelomonocytic|juvenile myelomonocytic|myelomonocytic,? (chronic|juvenile)|atypical chronic myeloid|mastocytosis",
 "pancreatic":    r"pancrea|\bpdac\b",
 "liver_biliary": r"hep(a?to|ate)cellul|\bhcc\b|liver (cancer|neoplasm|carcinom|tumou?r)|hepatobiliary|cholangio|biliary|gallbladder|bile duct|hepatoblastom|fibrolamellar",
 "gastric_esophageal": r"gastric|stomach|esophag|oesophag|gastroesophageal|gastro-esophageal|\bgej\b|\bgea\b",
 "gynecologic":   r"ovar|endometri|cervical (cancer|carcinom|neoplasm|squamous|adenocarcinom|intraepithelial)|cervix|uterine|uterus|fallopian|primary peritoneal|vulva|vagina|gynecolog|trophoblast|leiomyosarcom",
 "bladder_urothelial": r"(?<!gall)(?<!neo)bladder|urothel|\bnmibc\b|\bmibc\b|upper (urinary )?tract|urinary tract|ureter",
 "kidney":        r"kidney|renal cell|renal (cancer|carcinom|neoplasm|tumou?r)|renal medullary|collecting duct carcinom|\brcc\b|\bccrcc\b|wilms|nephroblastom",
 "brain_cns":     r"glio|\bgbm\b|astrocytom|brain (tumou?r|cancer|neoplasm|stem)|cns (tumou?r|neoplasm|cancer)|meningiom|ependymom|medulloblastom|oligodendro|central nervous system (tumou?r|neoplasm|cancer)|diffuse midline|\bdipg\b|craniopharyngiom|pituitary|neuro-?oncolog|\bhgg\b|\blgg\b|"
                  r"embryonal tumou?r|\betmr\b|atypical teratoid|\batrt\b|pineoblastom|pineal (region|tumou?r|parenchymal)|cerebellar (neoplasm|tumou?r|pnet)|intracranial (tumou?r|neoplasm)|vestibular schwannom|acoustic neurom|cushing'?s? disease",
 "head_neck":     r"head and neck|leukoplakia|erythroplakia|esthesioneuroblastom|olfactory neuroblastom|head & neck|head[- /]neck|\bhnscc\b|\bscchn\b|oral cavity|oropharyn|laryn|pharyn|nasopharyn|hypopharyn|salivary|tongue|sinonasal|nasal cavity|paranasal|maxillary sinus|oral (cancer|squamous|carcinom)|tonsil|lip cancer|adenoid cystic",
 "sarcoma":       r"sarcom|\bgist\b|gastrointestinal stromal|desmoid|osteosarcom|angiosarcom|ewing|rhabdomyo|liposarcom|chondrosarcom|chordom|synovial|fibromatosis|nerve sheath|\bmpnst\b|giant cell tumou?r of bone|bone (cancer|tumou?r)|hemangioendotheliom",
 "neuroendocrine_endocrine": r"thyroid|adrenocortical|adrenal (cancer|carcinom|cortical)|pheochromocytom|paragangliom|neuroendocrin|\bnet\b|\bnets\b|carcinoid|parathyroid",
 "other_named":   r"testic|germ cell|seminom|penile|neuroblastom|retinoblastom|anal (cancer|carcinom|canal|squamous|hsil|high.grade squamous|intraepithelial|dysplasia|precancer)|appendi|small bowel|small intestin|unknown primary|kaposi|uveal|ocular|eye (cancer|neoplasm)|urethral|peritoneal mesotheliom|(?<!lympho)histiocyt|dendritic cell sarcom|reticular cell sarcom|langerhans|erdheim|nut carcinom|nut midline",
}
# per-string precedence: if the left regex matches a condition string, only the listed categories are kept for that string. When the rule
# names one category and the string matches none of the listed ones by the patterns above, that category is the answer (until Oct 2026
# such strings came out empty: "Chronic Myelomonocytic Leukemia" in 25 trials, "Small Lymphocytic Lymphoma", "Myeloid Sarcoma").
PRECEDENCE = [
 (r"small lymphocytic lymphoma|\bsll\b", {"leukemia"}),                   # CLL/SLL is one disease
 (r"chronic myelomonocytic|juvenile myelomonocytic|myelomonocytic,? (chronic|juvenile)|\bcmml\b|\bjmml\b|atypical chronic myeloid", {"mds_mpn"}),  # CMML/JMML/aCML are MDS/MPN overlap entities, not "leukemia" for this purpose (acute myelomonocytic leukaemia is AML)
 (r"myeloid sarcom|granulocytic sarcom|chloroma", {"leukemia"}),          # extramedullary acute myeloid leukaemia, not a soft-tissue sarcoma
 (r"histiocytic sarcom|dendritic cell sarcom|langerhans cell sarcom|reticular cell sarcom", {"other_named"}),  # histiocytic / dendritic-cell neoplasms, not soft-tissue sarcomas
 (r"plasma cell leukemia", {"myeloma"}),                                   # a plasma-cell disorder
 (r"gliosarcom", {"brain_cns"}),                                           # a glioblastoma variant, not a sarcoma
 (r"carcinosarcom", set(CATS) - {"sarcoma"}),                              # a carcinoma of its organ (uterine, ovarian: gynecologic), not a sarcoma; the stem "sarcom" sits inside the word
 (r"leiomyosarcom", {"sarcoma"}),                                          # uterine leiomyosarcoma is a sarcoma
 (r"neck.*unknown primary|unknown primary.*neck", {"head_neck"}),
 (r"lymphoblastic lymphoma", {"lymphoma", "leukemia"}),                   # keep both; combined trials are genuinely two entities
 (r"neuroendocrin|carcinoid", {"neuroendocrine_endocrine"}),               # pancreatic/lung NET -> NET, not the organ
 (r"cutaneous t-cell|cutaneous b-cell|cutaneous lymphom", {"lymphoma"}),
 (r"primary cns lymphom|cns lymphom|central nervous system lymphom", {"lymphoma"}),
 (r"uveal|ocular melanom|conjunctival melanom", {"melanoma_skin"}),
 (r"melanom", {"melanoma_skin"}),
 (r"paragangliom|pheochromocytom", {"neuroendocrine_endocrine"}),      # "paraganglioma" contains "glio"; these are neuroendocrine tumours
 (r"craniopharyngiom", {"brain_cns"}),                                   # contains "pharyn"; a sellar/CNS tumour
 (r"esthesioneuroblastom|olfactory neuroblastom", {"head_neck"}),       # sinonasal tumour, not a childhood neuroblastoma
 (r"ganglioneuroblastom", {"other_named"}),                              # neuroblastic tumour (contains "glio")
 (r"leukoplakia|erythroplakia", {"head_neck"}),                          # oral premalignant lesions (the leukaemia stem "leuk" is excluded from them)
 (r"preleukemi", {"mds_mpn"}),                                           # preleukaemia is an MDS term
]
# metastatic *site*, not a primary: the phrase that names the site of spread is blanked from the string and the rest is matched, so
# "Breast Cancer Brain Metastases" is a breast trial (not a brain one, not an unspecified one) and "Lung Cancer With Pleural Metastases"
# stays a lung trial. Until Oct 2026 the whole string was emptied, so such trials fell to "unspecified solid / hematologic" unless another
# condition string named the primary; from 10 Oct the site's category was removed from the whole string, which would also have removed a
# primary that shares the organ (none among the strings in the data then, but "lung cancer with pleural metastases" would lose "lung").
MET_SITE = [
 r"lung metasta|pulmonary metasta|endobronchial metasta|neoplasm in the lung|metasta\w* (in|to) (the )?lungs?\b",   # NCI term "Metastatic Malignant Neoplasm in the Lung"
 r"brain metasta|cns metasta|leptomening\w*|spinal metasta|spine metasta|vertebral metasta|intracranial metasta|cerebral metasta|metastatic brain tumou?r|brain tumou?rs?\W+metastatic|metasta\w* (in|to) (the )?brain|neoplasm (in|to) (the )?brain|secondary brain",
 r"liver metasta|hepatic metasta|metasta\w* (in|to) (the )?liver|neoplasm (in|to) (the )?liver",
 r"bone metasta|osseous metasta|metastatic bone disease|skeletal metasta",
 r"peritoneal metasta|carcinomatosis|pleural metasta",
 r"metastatic disease to|metastas[ei]s to the",
]
GENERIC = re.compile(r"solid tumou?r|solid neoplasm|solid malignan|advanced cancer|advanced malignan|metastatic cancer|metastatic malignan|^cancers?$|^neoplasms?$|^tumou?rs?$|^malignan(t|cy|cies)|malignan(t|cy|cies)$|"
                     r"hematologic(al)? (malignan|cancer|neoplasm)|blood cancer|^carcinoma$|^adenocarcinoma$|^metasta(tic|sis|ses)$|refractory cancer|recurrent cancer|rare (cancer|tumou?r|disease)|"
                     r"^(advanced|metastatic|recurrent|refractory|relapsed|unresectable|locally advanced)( or [a-z]+)? (cancer|carcinoma|adenocarcinoma|neoplasm|malignan|disease|tumou?r)s?$|"
                     r"(expressing|positive|mutant|mutated|altered|amplified|rearranged)[- ](solid )?(cancers?|tumou?rs?|malignan\w*|neoplasms?)$|hematopoietic and lymphatic|"
                     r"multiple (cancer|tumou?r)|various (cancer|tumou?r)|pan-?cancer|tumor agnostic|tumou?r-agnostic|any cancer|all cancer|different cancer|"
                     r"lung metasta|brain metasta|liver metasta|bone metasta|peritoneal metasta|spinal metasta|spine metasta|vertebral metasta|metastatic bone disease|metastatic brain|brain tumou?rs?\W+metastatic|metasta\w* (in|to) (the )?brain|secondary brain|oligoprogressive|neoplasm metasta|carcinomatosis|leptomening|oligometasta|hematopoietic and lymphoid|gastrointestinal (neoplasm|cancer|tumou?r|malignan|carcinom)|genitourinary (neoplasm|cancer|tumou?r|malignan)|thoracic (neoplasm|cancer|tumou?r|malignan)|gynecologic(al)? (neoplasm|cancer|tumou?r|malignan)|"
                     r"^(cancer|malignan|neoplasm|tumou?r)[a-z]* (of|in) (the )?(elderly|adult|child|older)", I)
CATRX = {k: re.compile(v, I) for k, v in CATS.items()}
PRERX = [(re.compile(p, I), keep) for p, keep in PRECEDENCE]
METRX = [re.compile(p, I) for p in MET_SITE]
CASE_SENS = {"leukemia": re.compile(r"\bB-ALL\b|\bT-ALL\b|\bALL\b(?![a-z])"), "lymphoma": re.compile(r"\bHL\b|\bFL\b|\bMZL\b"),
             "myeloma": re.compile(r"\bMM\b"), "kidney": re.compile(r"\bRCC\b"), "gynecologic": re.compile(r"\bOC\b"), "neuroendocrine_endocrine": re.compile(r"\bNET\b")}
LABEL = {"breast": "Breast", "lung": "Lung & thoracic", "colorectal": "Colorectal", "prostate": "Prostate", "melanoma_skin": "Melanoma & skin",
         "lymphoma": "Lymphoma", "leukemia": "Leukemia", "myeloma": "Myeloma & plasma cell", "mds_mpn": "MDS & MPN", "pancreatic": "Pancreatic",
         "liver_biliary": "Liver & biliary", "gastric_esophageal": "Gastric & esophageal", "gynecologic": "Gynecologic (ovarian, uterine, cervical)",
         "bladder_urothelial": "Bladder & urothelial", "kidney": "Kidney", "brain_cns": "Brain & CNS", "head_neck": "Head & neck", "sarcoma": "Sarcoma",
         "neuroendocrine_endocrine": "Neuroendocrine & endocrine", "other_named": "Other named cancer",
         "multi": "Multiple cancer types / basket or umbrella", "other_unclassified": "Other / unclassified"}


def cats_in(s):
    s = s.strip()
    if not s: return set()
    met = False
    for rx in METRX:                       # blank the metastatic-site phrase, keep whatever else the string names
        s, n = rx.subn(" ", s); met = met or n > 0
    found = {k for k, rx in CATRX.items() if rx.search(s)} | {k for k, rx in CASE_SENS.items() if rx.search(s)}
    for rx, keep in PRERX:
        if rx.search(s):
            hit = found & keep
            found = hit if (hit or met or len(keep) != 1) else set(keep)   # a one-category rule names the answer (see PRECEDENCE)
            break
    return found


HEME = {"lymphoma", "leukemia", "myeloma", "mds_mpn"}
GEN_SOLID, GEN_HEME = re.compile(r"solid", I), re.compile(r"hematolog|haematolog|hematopoietic|blood cancer|lymphoid|lymphatic", I)


def classify(conds, keywords, title, otitle):
    strings = [x for x in conds.split(";")]
    S, G, gen = set(), False, []
    for s in strings:
        S |= cats_in(s)
        if GENERIC.search(s.strip()): G = True; gen.append(s)
    src = "conditions"
    if len(S) >= 2: return "multi", "multiple named cancers", S, G, src
    if len(S) == 1:
        c = next(iter(S)); t = f"{title} {otitle}"
        # a generic term of the other kind is not boilerplate: "Relapsed or Refractory Lymphomas; Advanced Solid Tumor" enrols both
        if any(GEN_SOLID.search(g) for g in gen) if c in HEME else any(GEN_HEME.search(g) for g in gen):
            return "multi", "basket with a named cohort", S, G, src
        if G and GENERIC.search(t) and not (CATRX[c].search(t) or (c in CASE_SENS and CASE_SENS[c].search(t))):
            return "multi", "basket with a named cohort", S, G, "conditions+title"
        extra = cats_in(title) - S
        if G and extra: return "multi", "title names additional cancers", S | extra, G, "conditions+title"
        return c, "", S, G, src
    if G: return "multi", "unspecified solid / hematologic", S, G, src
    T = set()
    for s in [title, otitle] + keywords.split(";"): T |= cats_in(s)
    if len(T) == 1: return next(iter(T)), "", T, G, "title/keywords"
    if len(T) >= 2: return "multi", "multiple named cancers (title/keywords)", T, G, "title/keywords"
    if GENERIC.search(f"{title} {otitle}"): return "multi", "unspecified (title)", T, True, "title"
    return "other_unclassified", "", set(), G, "none"


def reviewed_types(path=Path("data/ref/trial_review.csv")):
    """nct_id -> cancer type set by hand in the reviewed list (data/ref/trial_review.csv, column cancer_type; see qc_us.py). It is
    for a trial kept by review whose registry conditions name a symptom or a procedure, not a cancer: there the patterns above read
    the wrong word ("Proteinuric Renal Disease" is not kidney cancer). Blank for every other trial."""
    if not path.exists(): return {}
    rv = pd.read_csv(path, dtype=str, keep_default_na=False)
    if "cancer_type" not in rv.columns: return {}
    out = {r.nct_id: r.cancer_type.strip() for r in rv.itertuples() if r.cancer_type.strip()}
    bad = {n: c for n, c in out.items() if c not in LABEL}
    if bad: raise SystemExit(f"{path}: unknown cancer_type {bad} (use one of {sorted(LABEL)})")
    return out


def main():
    t = pd.read_csv(RAW / "trials.csv", dtype=str, keep_default_na=False)
    rows = []; by_hand = reviewed_types()
    for r in t.itertuples():
        c, sub, S, G, src = classify(r.conditions, getattr(r, "keywords", ""), r.brief_title, getattr(r, "official_title", ""))
        if r.nct_id in by_hand:
            c, src = by_hand[r.nct_id], "reviewed"; sub = "set by review" if c == "multi" else ""; S = set() if c in ("multi", "other_unclassified") else {c}
        rows.append({"nct_id": r.nct_id, "cancer_type": c, "cancer_type_label": LABEL[c], "multi_subtype": sub,
                     "categories_matched": ";".join(sorted(S)), "generic_listed": int(G), "source": src})
    df = pd.DataFrame(rows); df.to_csv(RAW / "trial_cancer_type.csv", index=False)
    elig = t[pd.to_numeric(t.max_age_years, errors="coerce").fillna(999) >= 55].nct_id
    d55 = df[df.nct_id.isin(elig)]
    summ = {"trials_all": len(df), "trials_55plus": len(d55),
            "counts_55plus": d55.cancer_type_label.value_counts().to_dict(),
            "pct_multi_55plus": round(100 * (d55.cancer_type == "multi").mean(), 1),
            "pct_unclassified_55plus": round(100 * (d55.cancer_type == "other_unclassified").mean(), 1),
            "multi_subtypes_55plus": d55[d55.cancer_type == "multi"].multi_subtype.value_counts().to_dict(),
            "source_55plus": d55.source.value_counts().to_dict()}
    OUT.mkdir(exist_ok=True); json.dump(summ, open(OUT / "cancer_type_summary.json", "w"), indent=2)
    print(json.dumps(summ, indent=1))
    # hand-check sample (fixed seed so the file is reproducible)
    random.seed(20260909)
    samp = d55.merge(t[["nct_id", "brief_title", "conditions"]], on="nct_id")
    samp = samp.iloc[sorted(random.sample(range(len(samp)), 200))]
    samp["hand_check_category"] = ""; samp["agree"] = ""
    samp[["nct_id", "brief_title", "conditions", "cancer_type_label", "multi_subtype", "categories_matched", "hand_check_category", "agree"]].to_csv(OUT / "qc_cancer_type_sample_200.csv", index=False)
    unc = d55[d55.cancer_type == "other_unclassified"].merge(t[["nct_id", "brief_title", "conditions"]], on="nct_id")
    unc.to_csv(OUT / "qc_cancer_type_unclassified.csv", index=False)
    print("\nunclassified examples:"); print(unc[["nct_id", "brief_title", "conditions"]].head(25).to_string(index=False, max_colwidth=70))


if __name__ == "__main__":
    main()
