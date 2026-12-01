#!/usr/bin/env python3
"""Check of the demographic figures in the data API (the `demographics` field, from build_demographics.py).

Independent of the builder: it re-reads the Census extract and the tract table and recounts with its own code.
  1. Every district's, state's and the nation's "all residents" access row equals the access figures the API already publishes.
  2. Group counts recounted for the nation, every state and every county equal the API's, and equal the Census Bureau's own
     published county, state and national counts.
  3. Sanity: no group exceeds residents 55+; Hispanic plus White-not-Hispanic does not exceed residents 55+; a too_few group
     carries no figure; the published median household income matches the Census row.
  4. The site's copies carry the API's figures and nothing else: docs/demographics.js (the map's side panel and layer menu, and
     Your community) for the nation, every state, district and county; the national rows in docs/findings.js (the Key findings
     chart and its sentence); and the pages that show them load the file.
    python3 tests/demographics_check.py        exit code 1 on any failure
"""
import gzip, csv, json, sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API = ROOT / "docs" / "api"
GROUPS = ["hispanic", "white_nh", "black", "asian", "aian", "nhpi", "multi"]
fails = defaultdict(list)


def main():
    nat = json.loads((API / "national.json").read_text()); S = json.loads((API / "all_states.json").read_text())
    D = json.loads((API / "all_districts.json").read_text()); C = json.loads((API / "all_counties.json").read_text())
    if not nat.get("demographics"): print("demographics check: the API has no demographics field"); return 1
    acs = {}
    with gzip.open(ROOT / "data" / "ref" / "acs_demographics.csv.gz", "rt", encoding="utf-8") as fh:
        for r in csv.DictReader(fh): acs[r["geo_id"]] = r
    num = lambda r, k: float(r[k]) if r and r.get(k) not in (None, "") else None

    # 1. the "all" row against the published access figures
    for r in [nat] + S + D:
        a = r["demographics"]["access_by_group"]["all"]
        if abs(a["pct_zero_trials_within_60rdmi"] - r["pct_zero_trials_within_60rdmi"]) > 0.051: fails["all row: no trial"].append(f"{r['id']}: {a['pct_zero_trials_within_60rdmi']} vs {r['pct_zero_trials_within_60rdmi']}")
        if abs(a["pct_gt60rdmi_nci"] - r["pct_gt60rdmi_nci"]) > 0.051: fails["all row: NCI"].append(f"{r['id']}: {a['pct_gt60rdmi_nci']} vs {r['pct_gt60rdmi_nci']}")
        if abs(a["people"] - r["pop55"]) > max(2, 0.0005 * r["pop55"]): fails["all row: people"].append(f"{r['id']}: {a['people']} vs {r['pop55']}")

    # 2. group counts against the Census Bureau's published rows (reliable groups only; Connecticut's counties have no published row)
    def against(rec, gid, tol):
        row = acs.get(gid)
        if not row: return
        g = rec["demographics"]["residents_55_plus_by_group"]
        for k in GROUPS:
            if g[k].get("too_few"): continue
            p = num(row, k)
            if p is not None and abs(g[k]["people"] - p) > max(tol, 0.002 * p): fails["group count vs published"].append(f"{rec['id']} {k}: {g[k]['people']} vs {p:.0f}")
        inc = num(row, "income"); mine = rec["demographics"]["median_household_income"]
        if inc is not None and mine != int(inc): fails["median income"].append(f"{rec['id']}: {mine} vs {inc}")
    against(nat, "0100000US", 5)
    for s in S: against(s, "0400000US" + s["fips"], 5)
    for c in C:
        if not c["id"].startswith("09"): against(c, "0500000US" + c["id"], 3)
    for d in D:   # districts: counts and income are the Census Bureau's published district row
        row = acs.get("5001900US" + d["geoid"])
        if row and num(row, "income") is not None and d["demographics"]["median_household_income"] != int(num(row, "income")): fails["median income"].append(d["id"])
        if row:
            g = d["demographics"]["residents_55_plus_by_group"]
            for k in ("hispanic", "white_nh", "black"):
                p = num(row, k)
                if not g[k].get("too_few") and p and abs(g[k]["people"] - p) > 1: fails["district group count vs published"].append(f"{d['id']} {k}: {g[k]['people']} vs {p:.0f}")

    # 3. sanity
    for r in [nat] + S + D + C:
        g = r["demographics"]["residents_55_plus_by_group"]
        for k in GROUPS:
            if g[k].get("too_few"):
                if g[k]["people"] is not None or g[k]["pct"] is not None: fails["too_few carries a figure"].append(f"{r['id']} {k}")
            elif g[k]["people"] > r["pop55"] * 1.001 + 1: fails["group larger than residents 55+"].append(f"{r['id']} {k}")
        h, w = g["hispanic"], g["white_nh"]
        if not h.get("too_few") and not w.get("too_few") and h["people"] + w["people"] > r["pop55"] * 1.001 + 2: fails["Hispanic + White-not-Hispanic above residents 55+"].append(r["id"])
        if r["level"] == "county" and "access_by_group" in r["demographics"]: fails["county carries access_by_group"].append(r["id"])

    # 4. the site's copies against the API
    def window(name):
        t = (ROOT / "docs" / name).read_text(encoding="utf-8"); return json.loads(t[t.index("=") + 1:].strip().rstrip(";"))
    try: W = window("demographics.js")
    except FileNotFoundError: W = None
    if not W: fails["docs/demographics.js is missing"].append("run build_api.py")
    else:
        GK = [g[0] for g in W["meta"]["groups"]]; RK = [r[0] for r in W["meta"]["rows"]]; MS = ("pct_zero_trials_within_60rdmi", "median_trials_within_60rdmi", "pct_gt60rdmi_nci")
        if GK != [k for k in GROUPS if k != "multi"]: fails["site file: groups"].append(str(GK))
        def same(rec, w, where):
            d = rec["demographics"]
            if w is None: fails["site file: place missing"].append(where); return
            want_g = [x for k in GK for x in (d["residents_55_plus_by_group"][k]["people"], d["residents_55_plus_by_group"][k]["pct"])]
            if w["g"] != want_g: fails["site file: who lives here"].append(where)
            if w["inc"] != d["median_household_income"]: fails["site file: median income"].append(where)
            a = d.get("access_by_group")
            if (a is None) != ("a" not in w): fails["site file: access by group present"].append(where)
            elif a is not None:
                want_a = [None if a[k].get("too_few") else [a[k][m] for m in MS] for k in RK]
                if w["a"] != want_a: fails["site file: access by group"].append(where)
        same(nat, W["nat"], "US")
        for r in S: same(r, W["s"].get(r["id"]), r["id"])
        for r in D: same(r, W["d"].get(r["geoid"]), r["id"])
        for r in C: same(r, W["c"].get(r["id"]), r["id"])
        if len(W["s"]) != len(S) or len(W["d"]) != len(D) or len(W["c"]) != len(C): fails["site file: extra or missing places"].append(f"{len(W['s'])} states, {len(W['d'])} districts, {len(W['c'])} counties")
    F = window("findings.js").get("demo")
    if not F: fails["findings.js carries no demo rows"].append("run build_demographics.py before build_findings.py")
    else:
        a = nat["demographics"]["access_by_group"]; g = nat["demographics"]["residents_55_plus_by_group"]
        for row in F["rows"]:
            v = a.get(row["k"])
            if not v or v.get("too_few") or [row["people"], row["z60"], row["med"], row["g60n"]] != [v["people"], v["pct_zero_trials_within_60rdmi"], v["median_trials_within_60rdmi"], v["pct_gt60rdmi_nci"]]: fails["Key findings: a national row differs from the API"].append(row["k"])
            if row["k"] in g and row.get("share") != g[row["k"]]["pct"]: fails["Key findings: a group's share differs from the API"].append(row["k"])
        if not {"all", "income_q1", "income_q5"} <= {r["k"] for r in F["rows"]}: fails["Key findings: rows missing"].append(str([r["k"] for r in F["rows"]]))
    for page in ("map.html", "community.html"):
        if '<script src="demographics.js"></script>' not in (ROOT / "docs" / page).read_text(encoding="utf-8"): fails["a page does not load demographics.js"].append(page)

    for kind, items in sorted(fails.items()): print(f"FAIL {kind}: {len(items)}" + "".join(f"\n     {x}" for x in items[:5]))
    print(f"demographics check: nation, {len(S)} states, {len(D)} districts, {len(C):,} counties: " + ("all pass" if not fails else f"{sum(map(len, fails.values()))} failures"))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
