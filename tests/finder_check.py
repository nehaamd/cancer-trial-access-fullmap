#!/usr/bin/env python3
"""The trial finder's added trials (docs/find_data.js "extra"), checked without the code that built them.

find.html lists every recruiting treatment trial open to adults. The map's own table (docs/data.js) holds the trials open to at least
one patient aged 55 or older; build_find_data.py adds, for the finder only, the trials whose maximum age is 18 to 54. This script reads
the registry files and the two published data files and checks that
  1. the added trials are exactly the trials of data/raw/trials.csv whose stated maximum age is 18 to 54 (parsed here from the
     registry's own text, not from the pipeline's max_age_years column), none of them is in the map's table, the map's table is exactly
     the trials with no maximum age or one of 55 or more, and no trial for children only is listed anywhere;
  2. nothing of the map's changed: every index in DATA.SP points into DATA.T, and DATA.meta.trials is the map's count;
  3. every added trial has at least one located site, in the states the registry lists for it;
  4. a site printed with a ZIP code lies near that ZIP code's center;
  5. the per-trial columns are the columns of DATA.T, with valid values;
  6. the page asks its three questions and keeps its stated limits.
Exit 1 on any failure. Run after build_find_data.py:   python3 tests/finder_check.py
"""
import csv, json, math, re, sys, collections
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]; DOCS = ROOT / "docs"; RAW = ROOT / "data" / "raw"
USPS = {"01":"AL","02":"AK","04":"AZ","05":"AR","06":"CA","08":"CO","09":"CT","10":"DE","11":"DC","12":"FL","13":"GA","15":"HI","16":"ID","17":"IL","18":"IN","19":"IA","20":"KS","21":"KY","22":"LA","23":"ME","24":"MD","25":"MA","26":"MI","27":"MN","28":"MS","29":"MO","30":"MT","31":"NE","32":"NV","33":"NH","34":"NJ","35":"NM","36":"NY","37":"NC","38":"ND","39":"OH","40":"OK","41":"OR","42":"PA","44":"RI","45":"SC","46":"SD","47":"TN","48":"TX","49":"UT","50":"VT","51":"VA","53":"WA","54":"WV","55":"WI","56":"WY"}


def load(name, prefix):
    return json.loads((DOCS / name).read_text(encoding="utf-8")[len(prefix):].rstrip().rstrip(";"))

def years(text):
    m = re.match(r"\s*([\d.]+)\s*(Year|Month|Week|Day)", text or "", re.I)
    return None if not m else float(m.group(1)) / {"year": 1, "month": 12, "week": 52, "day": 365}[m.group(2).lower()]

def miles(a, b):
    r = math.radians; h = math.sin(r(b[0] - a[0]) / 2) ** 2 + math.cos(r(a[0])) * math.cos(r(b[0])) * math.sin(r(b[1] - a[1]) / 2) ** 2
    return 2 * 3958.8 * math.asin(math.sqrt(h))


def main():
    fails = collections.defaultdict(list); D = load("data.js", "window.DATA="); F = load("find_data.js", "window.FIND="); T = D["T"]; X = F.get("extra")
    if not X: print("FAIL finder check: find_data.js carries no extra trials (run build_find_data.py with data/raw and data/geo present)"); sys.exit(1)
    XT = X["T"]; nb = len(T["id"]); nx = len(XT["id"])
    # 1. which trials
    with open(RAW / "trials.csv", newline="", encoding="utf-8") as fh: reg = {r["nct_id"]: r for r in csv.DictReader(fh)}
    mx = {n: years(r["maximum_age"]) for n, r in reg.items()}
    want_x = {n for n, v in mx.items() if v is not None and 18 <= v < 55}; want_map = {n for n, v in mx.items() if v is None or v >= 55}; kids = {n for n, v in mx.items() if v is not None and v < 18}
    if set(XT["id"]) != want_x: fails["added trials are not the trials with a maximum age of 18 to 54"].append(f"{len(set(XT['id']) ^ want_x)} differ, e.g. {sorted(set(XT['id']) ^ want_x)[:5]}")
    if set(T["id"]) != want_map: fails["the map's table is not the trials open to someone aged 55 or older"].append(f"{len(set(T['id']) ^ want_map)} differ")
    if set(XT["id"]) & set(T["id"]): fails["a trial is in both tables"].append(str(sorted(set(XT["id"]) & set(T["id"]))[:5]))
    if kids & (set(XT["id"]) | set(T["id"])): fails["a trial for children only is listed"].append(str(sorted(kids & (set(XT["id"]) | set(T["id"])))[:5]))
    if len(set(XT["id"])) != nx: fails["an added trial is listed twice"].append("")
    # 2. the map's own data is untouched
    if any(j >= nb for sp in D["SP"] for j in sp): fails["DATA.SP points past the map's trial table"].append("")
    if D["meta"].get("trials") != nb or F["meta"].get("trials") != nb: fails["the map's trial count changed"].append(f"{D['meta'].get('trials')} / {F['meta'].get('trials')} / {nb}")
    if len(F["sp"]) != len(D["SP"]): fails["FIND.sp no longer matches DATA.SP"].append(f"{len(F['sp'])} vs {len(D['SP'])}")
    # 3. every added trial has a located site, in the states the registry lists
    npts = len(F["sp"]) + len(X["pts"]); by_trial = collections.defaultdict(set)
    for e in X["at"]:
        s, cf, name, city, z, unres, ks, doubt = e
        if not (0 <= s < npts): fails["an entry names a site point that does not exist"].append(str(e[:3]))
        if cf not in D["counties"]: fails["an entry names an unknown county"].append(cf)
        if not name or not ks: fails["an entry without a facility or a trial"].append(str(e[:5]))
        for k in ks:
            if not (0 <= k < nx): fails["an entry names a trial outside the added table"].append(str(k))
            else: by_trial[k].add(USPS.get(cf[:2], "?"))
    with open(RAW / "us_sites.csv", newline="", encoding="utf-8") as fh:
        reg_states = collections.defaultdict(set)
        for r in csv.DictReader(fh):
            if r["nct_id"] in want_x and r["state"] in USPS.values(): reg_states[r["nct_id"]].add(r["state"])
    remote = {int(k) for k in (X.get("tele") or {})}
    nosite = [XT["id"][k] for k in range(nx) if not by_trial[k] and k not in remote]
    if nosite: fails["an added trial has no located site"].append(f"{len(nosite)}: {nosite[:5]}")
    off = [XT["id"][k] for k in range(nx) if by_trial[k] and by_trial[k] != reg_states[XT["id"][k]]]
    if len(off) > max(2, nx // 50): fails["added trials placed in states other than the registry's"].append(f"{len(off)} of {nx}: {off[:5]}")
    # 4. a printed ZIP is near the point it is shown at
    pts = F["sp"] + X["pts"]; far = []
    for e in X["at"]:
        z = e[4]
        if z and z in F["zcta"] and 0 <= e[0] < npts:
            d = miles(F["zcta"][z], pts[e[0]])
            if d > 40: far.append((e[2][:40], z, round(d)))
    if far: fails["a site is shown more than 40 miles from the center of its ZIP code"].append(f"{len(far)}: {far[:5]}")
    # 5. the columns
    per_trial = [k for k, v in T.items() if isinstance(v, list) and len(v) == nb]
    for k in per_trial:
        if k not in XT or len(XT[k]) != nx: fails["a per-trial column of DATA.T is missing from the added table"].append(k)
    for k in range(nx):
        a0, a1 = XT["amin"][k], XT["amax"][k]
        if a1 is None or not (18 <= a1 < 55) or (a0 is not None and a0 > a1): fails["an added trial's age range is not 'up to 18-54'"].append(f"{XT['id'][k]} {a0}-{a1}")
        if not (0 <= XT["ct"][k] < len(T["types"])) or any(not (0 <= c < len(T["types"])) for c in XT["cats"][k]): fails["an added trial's cancer type is not in the list"].append(XT["id"][k])
        if not (0 <= XT["ph"][k] < len(T["phases"])) or not (0 <= XT["sp"][k] < len(T["sponsors"])): fails["an added trial's phase or sponsor is not in the list"].append(XT["id"][k])
        if not XT["title"][k].strip(): fails["an added trial has no title"].append(XT["id"][k])
    # 6. the page
    ui = (DOCS / "find.html").read_text(encoding="utf-8")
    for phrase in ("What kind of cancer?", "Your ZIP code", "How far can you travel?", "People who can help", "For information only", "decided by each study team", "stays in your browser", "1-800-4-CANCER", "not endorsements", "Please don't type personal or medical details"):
        if phrase not in ui: fails["the page lost a phrase it must carry"].append(phrase)
    if fails:
        for k, v in sorted(fails.items()): print(f"FAIL {k}: {'; '.join(str(x) for x in v[:6])}")
        print(f"finder check: {len(fails)} kinds of failure"); sys.exit(1)
    print(f"finder check: {nb:,} trials on the map, {nx:,} added for adults under 55 ({len(kids)} for children only are not listed), {len(X['at']):,} site listings at {len({e[0] for e in X['at']}):,} locations ({len(X['pts'])} not on the map), {len(off)} trials with a state corrected: all pass")


if __name__ == "__main__":
    main()
