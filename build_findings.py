"""Build docs/findings.js: the few numbers the Key findings page needs, taken from the pipeline outputs so the page
stays current after a refresh without loading the 7 MB map payload. The map page reads the same file for the number of
people behind its national headline, so the two pages cannot disagree.

Inputs (repository root or the pipeline folders): data.js, national_metrics_v3.json, state_metrics_v3.csv, tract_access.csv,
rucc.js, burden.js, cosponsors.js, oncologists.js and geo.js. Run after build_webapp_data_v3.py / build_rucc.py / build_burden_access.py /
build_oncologists.py / fetch_cosponsors.py:
    python3 build_findings.py

findings.js also carries "methods": the values the Methods & data page (methods.html) prints in its methods text, key terms and
data dates, so that page does not load the map payload either.
"""
import json, math, sys, datetime
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parent

def find(name):
    for d in (ROOT, ROOT / "docs", ROOT / "out_adult55", ROOT / "data" / "ref"):
        if (d / name).exists(): return d / name
    sys.exit(f"missing input: {name}")

def load_js(name):
    s = find(name).read_text(); return json.loads(s.split("=", 1)[1].strip().rstrip(";"))

D = load_js("data.js"); RU = load_js("rucc.js"); BU = load_js("burden.js"); CO = load_js("cosponsors.js")
nat = json.load(open(find("national_metrics_v3.json")))
st = pd.read_csv(find("state_metrics_v3.csv"), dtype={"state_fips": str})

FIPS2USPS = {"01":"AL","02":"AK","04":"AZ","05":"AR","06":"CA","08":"CO","09":"CT","10":"DE","11":"DC","12":"FL","13":"GA","15":"HI","16":"ID","17":"IL","18":"IN","19":"IA","20":"KS","21":"KY","22":"LA","23":"ME","24":"MD","25":"MA","26":"MI","27":"MN","28":"MS","29":"MO","30":"MT","31":"NE","32":"NV","33":"NH","34":"NJ","35":"NM","36":"NY","37":"NC","38":"ND","39":"OH","40":"OK","41":"OR","42":"PA","44":"RI","45":"SC","46":"SD","47":"TN","48":"TX","49":"UT","50":"VT","51":"VA","53":"WA","54":"WV","55":"WI","56":"WY"}
SD = D["state_data"]; DI = D["districts"]; meta = D["meta"]; core = meta["nat_core"]

def none_if_noroad(v): return None if v is None or v >= 999 else int(v)

def people_counts():
    """Residents 55+ behind the four national shares, counted over census tracts.

    The share is published to one decimal, so the share times the population is not the count: 4.2% of 98.6 million is
    4.14 million ("4.1 million"), where 4.16 million residents ("4.2 million") have no trial within 60 road-miles.
    Stops if a count and its published share disagree by more than rounding, which would mean tract_access.csv and
    data.js come from different runs."""
    t = pd.read_csv(find("tract_access.csv"), usecols=["pop55", "trials_within_60rdmi", "road_mi_nci", "road_mi_broad"])
    n = {"l20": t.pop55[t.trials_within_60rdmi < 20].sum(), "z60": t.pop55[t.trials_within_60rdmi == 0].sum(),
         "g60n": t.pop55[t.road_mi_nci > 60].sum(), "g60b": t.pop55[t.road_mi_broad > 60].sum()}
    if int(t.pop55.sum()) != int(core["p"]): sys.exit(f"tract_access.csv population {int(t.pop55.sum()):,} differs from data.js {int(core['p']):,}")
    for k, v in n.items():
        if abs(100 * v / core["p"] - core[k]) > 0.051: sys.exit(f"tract count for {k} ({100 * v / core['p']:.2f}%) disagrees with the published share ({core[k]}%)")
    # the typical resident: the population-weighted median number of trials within 60 road-miles (the mean, t60, is pulled up by a few
    # very large metropolitan areas: more than half of residents 55+ have fewer trials within reach than the mean)
    t = t.sort_values("trials_within_60rdmi"); cum = t.pop55.cumsum()
    med = int(t.trials_within_60rdmi[cum >= t.pop55.sum() / 2].iloc[0])
    return {**{"people_" + k: int(v) for k, v in n.items()}, "t60_med": med}

states = []
for _, r in st.iterrows():
    usps = FIPS2USPS.get(r.state_fips)
    if not usps or usps not in SD: continue
    s = SD[usps]; ru = RU["states"].get(usps) or {}
    nm = ru.get("nonmetro"); m = ru.get("metro")
    states.append({"usps": usps, "name": s["name"], "pop55": int(r.pop55), "l20": float(r.pct_lt20_trials_within_60rdmi), "z60": float(r.pct_zero_trials_within_60rdmi),
                   "g60b": float(r.pct_gt60rdmi_broad_menu), "g60n": float(r.pct_gt60rdmi_nci), "medn": none_if_noroad(r.median_road_mi_nci), "t60": int(r.wmean_trials_within_60rdmi),
                   "counties": s["counties"], "broad": s["broad"], "limited": s["limited"], "trials": s["trials"], "ndist": s["ndist"],
                   "nonmetro_pct": round(100 * nm["p"] / (nm["p"] + m["p"]), 1) if nm and m and (nm["p"] + m["p"]) else None,
                   "nonmetro_l20": round(nm["l20"], 1) if nm else None, "metro_l20": round(m["l20"], 1) if m else None})
states.sort(key=lambda x: -x["l20"])

worst_d = sorted(DI.items(), key=lambda kv: -kv[1]["l20"])[:10]
worst_z = sorted(DI.items(), key=lambda kv: (-kv[1]["z60"], -kv[1]["l20"]))[:10]   # the same table at the "no trial" line, the map's opening line since 16 Nov 2026
drow = lambda k, d: {"k": k, "label": f"{d['st']}-{'AL' if d['cd'] in ('0', '98') else d['cd']}", "member": d.get("member"), "party": d.get("party"), "l20": d["l20"], "z60": d["z60"], "medn": d.get("medn"), "pop55": d["p"]}
districts = {"n": len(DI), "all_beyond_60_broad": sum(1 for d in DI.values() if d["g60b"] >= 99.95), "half_lt20": sum(1 for d in DI.values() if d["l20"] >= 50),
             "worst": [drow(k, d) for k, d in worst_d], "worst_none": [drow(k, d) for k, d in worst_z]}

bills = []
for k, b in CO["bills"].items():
    sp = CO["members"][b["sponsor"]]
    bills.append({"key": k, "label": b["label"], "short": b["short"], "chamber": "House" if b["type"] == "hr" else "Senate", "url": b.get("url"), "introduced": b["introduced"],
                  "sponsor": f"{sp['name']} ({sp['party']}-{sp['state']})", "n_cosponsors": b["n_cosponsors"], "parties": b["parties"], "latest_action": b["latest_action"], "topic": b.get("topic")})

def geo_area(geom):
    """Spherical area (steradians) of a GeoJSON Polygon / MultiPolygon, the same sum d3.geoArea makes (the map used d3.geoArea for
    the key-terms land shares, so the shares printed on the methods page are the ones the map printed)."""
    rad, quarter = math.pi / 180, math.pi / 4
    polys = [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"] if geom["type"] == "MultiPolygon" else []
    total = 0.0
    for poly in polys:
        ring_sum = 0.0
        for ring in poly:
            pts = ring[:-1] if len(ring) > 1 and ring[0] == ring[-1] else ring   # d3 streams a ring without its closing point
            if not pts: continue
            lam0, phi0 = pts[0][0] * rad, pts[0][1] * rad / 2 + quarter; cos0, sin0 = math.cos(phi0), math.sin(phi0)
            for lon, lat in [q[:2] for q in pts[1:]] + [pts[0][:2]]:
                lam, phi = lon * rad, lat * rad / 2 + quarter
                dl = lam - lam0; sd = 1 if dl >= 0 else -1; ad = sd * dl
                c, sn = math.cos(phi), math.sin(phi); k = sin0 * sn
                ring_sum += math.atan2(k * sd * math.sin(ad), cos0 * c + k * math.cos(ad))
                lam0, cos0, sin0 = lam, c, sn
        total += 2 * math.pi + ring_sum if ring_sum < 0 else ring_sum
    return 2 * total

def key_term_shares():
    """The three shares the key term "Residents short of trials" quotes: the share of all residents 55+ short of trials who live in a
    county drawn with a circle (at least 500 such residents), and the shares of land and of residents 55+ in the counties where most
    residents 55+ are short (over half with fewer than 20 trials within 60 road-miles)."""
    try: G = load_js("geo.js")
    except SystemExit: return None
    ar = {f["properties"]["id"]: geo_area(f["geometry"]) for f in G["counties"]["features"]}
    allv = drawn = pop = pop_maj = area = area_maj = 0.0
    allz = drawnz = popz = areaz = 0.0
    for k, c in D["counties"].items():
        p = c["p"]; u = BU["county"].get(k); pop += p; area += ar.get(k, 0)
        if not u or u.get("l20") is None: continue
        n = u["n_l20"] if isinstance(u.get("n_l20"), (int, float)) else p * u["l20"] / 100
        allv += n
        if n >= 500: drawn += n
        if u["l20"] > 50: pop_maj += p; area_maj += ar.get(k, 0)
        # the same three figures at the "no trial" line, the map's opening line since 16 Nov 2026
        nz = u["n_z60"] if isinstance(u.get("n_z60"), (int, float)) else p * (u.get("z60") or 0) / 100
        allz += nz
        if nz >= 500: drawnz += nz
        if (u.get("z60") or 0) > 50: popz += p; areaz += ar.get(k, 0)
    return {"drawn_pct": round(100 * drawn / allv, 6) if allv else None, "area_pct": round(100 * area_maj / area, 6) if area else None,
            "pop_pct": round(100 * pop_maj / pop, 6) if pop else None,
            "drawn_pct_none": round(100 * drawnz / allz, 6) if allz else None, "area_pct_none": round(100 * areaz / area, 6) if area else None,
            "pop_pct_none": round(100 * popz / pop, 6) if pop else None}

def methods_block():
    """Everything methods.html fills in from data: the map payload's meta values the methods text quotes, and the optional layers'
    source dates (each null when its file is missing, and the page then leaves that paragraph out, as the map did)."""
    try: ON = load_js("oncologists.js")
    except SystemExit: ON = None
    nci = meta.get("nci") or {"locations": len(D["nci"]), "centers": None, "excluded": []}
    bur = meta["burden"]; sn = {s[0]: s[1] for s in D["states"]}
    topics = []
    for t in (CO["meta"].get("topics") or {}).values():
        if t["name"] not in topics: topics.append(t["name"])
    return {k: meta.get(k) for k in ("registry_data_timestamp", "pull", "trials", "facilities", "facilities_named", "sites_unresolved", "sitepoints", "virtual_sites", "zip_typos", "zip_city", "graph_note",
                                     "router", "plan", "pct_multi", "pct_unclassified", "acs", "members_pull")} | {
        "burden": {"period": bur["period"], "pulled": bur.get("pulled"), "not_available_states": bur.get("not_available_states") or []},
        "state_names": {s: sn.get(s, s) for s in (bur.get("not_available_states") or [])},
        "nci": {"locations": nci.get("locations"), "centers": nci.get("centers"), "excluded": nci.get("excluded") or []},
        "rucc": bool(RU), "burden_layer": bool(BU),
        "oncologists": {"source_modified": ON["meta"].get("source_modified"), "pulled": ON["meta"].get("pulled")} if ON else None,
        "cosponsors": {"bills": [b["label"] for b in CO["bills"].values()], "topics": topics, "fetched": CO["meta"]["fetched"]} if CO else None,
        "key_terms": key_term_shares(), "review": review_block(), "islands": islands_block()}


def review_block():
    """The trials read one by one against the cancer rule (qc_us.py, data/ref/trial_review.csv), as applied to the pull the site's data
    was built from: None when that pull was screened before the list existed, and the methods text then describes the keyword screen
    alone. The counts are of trials open to people 55 and older, the trials the map counts."""
    p = ROOT / "out" / "qc_log.json"
    q = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    if not q.get("reviewed_list_rows"): return None
    return {"rows": q["reviewed_list_rows"], "excluded": q.get("reviewed_excluded_55plus", 0), "included": q.get("reviewed_included_55plus", 0)}


def islands_block():
    """Census tracts on islands no road reaches, scored as having no road route (road_islands.py), as the routing that built the site's
    data applied them (route_log.json): None when that routing ran before the rule."""
    p = ROOT / "out_adult55" / "route_log.json"
    isl = (json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}).get("islands_without_a_road") or {}
    return {"tracts": isl["tracts"], "pop55": isl["pop55"]} if isl.get("tracts") else None

def demo_block():
    """National access by group for Key findings (build_demographics.py): one row per group of residents 55+ and for the lowest- and
    highest-income fifths of census tracts. None when the file is absent, and the page then leaves the section out."""
    p = ROOT / "out_adult55" / "demographics.json"
    if not p.exists(): return None
    DM = json.loads(p.read_text(encoding="utf-8")); nat = DM["national"]["US"]; a = nat["access"]
    labels = {"all": "All residents 55 and older", **{k: v for k, v in DM["meta"]["groups"].items() if k != "multi"},
              "income_q1": "Lowest-income fifth of neighborhoods", "income_q5": "Highest-income fifth of neighborhoods"}
    rows = []
    for k, lab in labels.items():
        v = a.get(k)
        if not v or not v.get("reliable"): continue
        g = nat["groups"].get(k)
        rows.append({"k": k, "label": lab, "people": v["people"], "share": g["pct"] if g and g.get("reliable") else None,
                     "z60": v["pct_zero_trials_within_60rdmi"], "med": v["median_trials_within_60rdmi"], "g60n": v["pct_gt60rdmi_nci"]})
    return {"rows": rows, "source": DM["meta"]["source"], "cuts": DM["meta"]["income_fifth_cuts"], "cv_max_pct": round(100 * DM["meta"]["cv_max"])}

out = {
    "built": datetime.date.today().isoformat(),
    "meta": {"pull": meta["pull"], "registry_data_timestamp": meta.get("registry_data_timestamp"), "trials": meta["trials"], "facilities": meta["facilities"], "facilities_named": meta.get("facilities_named"), "sites_unresolved": meta.get("sites_unresolved"), "sitepoints": meta["sitepoints"],
             "plan": meta["plan"], "incidence_period": meta["burden"]["period"], "acs": meta.get("acs"), "members_pull": meta["members_pull"].split(" ")[0], "cosponsors_fetched": CO["meta"]["fetched"], "router": meta["router"], "n_tracts": core["nt"], "n_nci": len(D["nci"]),
             "nci_centers": (meta.get("nci") or {}).get("centers"), "nci_excluded": (meta.get("nci") or {}).get("excluded", []), "graph_note": meta.get("graph_note")},
    "nat": {**{k: core[k] for k in ("p", "l20", "z60", "l100", "zc", "g60b", "g120b", "g60l", "g60n", "g120n", "nr", "medb", "medn", "medl", "t30", "t60", "t120", "own")},
            **people_counts()},
    "rural": {"metro": RU["nat"]["metro"], "nonmetro": RU["nat"]["nonmetro"]},
    "states": states, "states_no_broad": sum(1 for s in states if s["broad"] == 0), "states_no_broad_list": [s["name"] for s in sorted(states, key=lambda x: x["name"]) if s["broad"] == 0],
    "districts": districts,
    "burden": {k: BU["summary"]["nat"][k] for k in ("hb_la_counties", "hb_la_pop55", "hb_la_cases", "counties_classified")},
    "bills": bills, "topics": CO["meta"].get("topics", {}),
    "methods": methods_block(),
    "demo": demo_block(),
}
DOCS = ROOT / "docs" if (ROOT / "docs").is_dir() and not (ROOT / "data.js").exists() else ROOT
Path(DOCS / "findings.js").write_text("window.FINDINGS=" + json.dumps(out, separators=(",", ":")) + ";")
print("findings.js written:", len(states), "states;", out["states_no_broad"], "states with no broad-menu county;", districts["all_beyond_60_broad"], "districts fully beyond 60 mi of a broad menu;", [(b["label"], b["n_cosponsors"]) for b in bills])
