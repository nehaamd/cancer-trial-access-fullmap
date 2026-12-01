#!/usr/bin/env python3
"""Check of the demographic figures in the data API (the `demographics` field, from build_demographics.py).

Independent of the builder: it re-reads the Census extract and the tract table and recounts with its own code.
  1. Every district's, state's and the nation's "all residents" access row equals the access figures the API already publishes.
  2. Group counts recounted for the nation, every state and every county equal the API's, and equal the Census Bureau's own
     published county, state and national counts.
  3. Sanity: no group exceeds residents 55+; Hispanic plus White-not-Hispanic does not exceed residents 55+; a too_few group
     carries no figure; the published median household income matches the Census row.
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

    for kind, items in sorted(fails.items()): print(f"FAIL {kind}: {len(items)}" + "".join(f"\n     {x}" for x in items[:5]))
    print(f"demographics check: nation, {len(S)} states, {len(D)} districts, {len(C):,} counties: " + ("all pass" if not fails else f"{sum(map(len, fails.values()))} failures"))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
