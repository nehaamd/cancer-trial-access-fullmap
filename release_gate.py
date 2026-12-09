"""Release gate: the last step of a refresh. If anything here fails the refresh stops and nothing is published;
GitHub Actions then emails the failure. Writes RELEASE_GATE.md.

Checks
  1. Classification audit has no unreviewed strings (audit_cancer_types.py; see qc_cancer_type_audit.md)
  2. The registry pull is complete (every study the registry counted was fetched) and newer than the previous snapshot; headline numbers
     are within plausible bounds, the population 55+ equals the ACS reference, and nothing jumped from the previous snapshot
     (a jump means the registry pull or a pipeline stage broke, not that access changed in a week)
  2b. The road network still routes short local trips sensibly and has not invented water crossings (route_us.py LOCAL_CHECKS),
      and few residents have a site nearby in a straight line but none by road (route_sites_us.py)
  2c. No site row is drawn at a county center when its stated city lies elsewhere (such rows are left unlocated), and no county's
      only located sites sit at the county center (route_sites_us.py)
  3. The published payload is internally consistent (trial count, county / district / state counts, no NaN in headline fields,
     every district's context block from tract tables, district case counts equal to the apportioned metrics file, and every page's
     data file built from this pull, changes.js included)
    python3 release_gate.py
"""
import gzip, json, os, subprocess, sys
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parent
def find(name, required=True):
    for d in (ROOT, ROOT / "docs", ROOT / "out_adult55", ROOT / "data" / "raw", ROOT / "data" / "ref"):
        if (d / name).exists(): return d / name
    if required: sys.exit(f"release gate: missing input {name}")
    return None
rows = []
def check(name, detail, ok): rows.append((name, detail, ok)); print(("  PASS  " if ok else "  FAIL  ") + name + " — " + detail)

# 1. classification audit
r = subprocess.run([sys.executable, str(ROOT / "audit_cancer_types.py")], capture_output=True, text=True)
check("Classification audit: no unreviewed condition strings", (r.stdout.strip().splitlines()[0] if r.stdout.strip() else r.stderr.strip()[:200]), r.returncode == 0)

# 2. the registry pull: complete and new. fetch_us.py only warns when it fetched fewer studies than the registry counted; a lost last page
# (543 of 4,543 studies on 11 Oct 2026, about 12%) would pass every bound and drift tolerance below, so it is checked here.
skip_fetch = bool(os.environ.get("REFRESH_SKIP_FETCH"))   # run_refresh.sh re-running the method on the pull already in data/raw/
flog = json.load(open(find("fetch_log.json"))); tot, got = flog.get("api_total_count"), flog.get("studies_fetched")
if tot is not None and got is not None:
    check("Registry pull complete (studies fetched vs the registry's own count)", f"{got:,} of {tot:,} studies; {flog.get('duplicate_study_rows_dropped', 0)} repeated across pages dropped", abs(got - tot) <= max(5, 0.01 * tot))
else: check("Registry pull complete (studies fetched vs the registry's own count)", "fetch_log.json has no count (a pull reused from disk, or made before October 2026)", skip_fetch)

# 2. headline numbers: bounds and drift
nat = json.load(open(find("national_metrics_v3.json"))); D = json.loads(find("data.js").read_text().split("=", 1)[1].strip().rstrip(";")); meta = D["meta"]
check("Trial count plausible (2,000–8,000)", f"{meta['trials']:,} eligible trials", 2000 <= meta["trials"] <= 8000)
ref55 = int(pd.read_csv(find("county_pop55.csv"), dtype={"county_fips": str}).pop55.sum())   # was a 90-110 million band; the population is reference data and must not move
check("Population 55+ equals the ACS reference (data/ref/county_pop55.csv)", f"{nat['pop55']:,} vs {ref55:,}", nat["pop55"] == ref55 and 90e6 <= nat["pop55"] <= 110e6)
for k, lo, hi in (("pct_lt20_trials_within_60rdmi", 5, 30), ("pct_zero_trials_within_60rdmi", 1, 15), ("pct_gt60rdmi_broad_menu", 20, 60), ("pct_gt60rdmi_nci", 25, 65), ("median_road_mi_nci", 25, 90)):
    check(f"{k} within bounds [{lo}, {hi}]", str(nat[k]), lo <= nat[k] <= hi)
snaps = sorted((ROOT / "data" / "snapshots").glob("*/national_metrics_v3.json")) if (ROOT / "data" / "snapshots").exists() else []
if snaps:
    prev = json.load(open(snaps[-1])); plog = json.load(open(snaps[-1].parent / "fetch_log.json")) if (snaps[-1].parent / "fetch_log.json").exists() else {}
    pt = plog.get("timestamp_utc", snaps[-1].parent.name)[:10]
    # a refresh publishes a new pull: the same or an older one means the fetch did not happen (until October 2026 a failed fetch fell through
    # run_refresh.sh and the chain republished the previous pull)
    newer = flog.get("timestamp_utc", "") > plog.get("timestamp_utc", "") and (flog.get("registry_data_timestamp") or "") >= (plog.get("registry_data_timestamp") or "")
    check(f"The pull is newer than the previous snapshot ({pt})", f"pulled {flog.get('timestamp_utc', '?')[:16]} (registry data {(flog.get('registry_data_timestamp') or '?')[:10]}) after {plog.get('timestamp_utc', '?')[:16]} (registry data {(plog.get('registry_data_timestamp') or '?')[:10]})", newer or skip_fetch)
    mv_prev, mv_now = int(prev.get("method_version", 1)), int(nat.get("method_version", 1))
    if mv_prev != mv_now:
        # the previous pull was calculated with an earlier method (config.METHOD_CHANGES): a step between the two is expected and is not drift
        check(f"Drift vs the pull of {pt}", f"skipped once: the method changed (version {mv_prev} -> {mv_now}); the bounds above still apply", True)
    else:
        for k, tol in (("pct_lt20_trials_within_60rdmi", 1.5), ("pct_zero_trials_within_60rdmi", 1.0), ("pct_gt60rdmi_broad_menu", 2.0), ("pct_gt60rdmi_nci", 1.0), ("median_road_mi_nci", 5)):
            check(f"{k} moved less than {tol} since {pt}", f"{prev[k]} -> {nat[k]}", abs(nat[k] - prev[k]) <= tol)
        pcsv = snaps[-1].parent / "trials.csv"   # the trial count's own drift (the 2,000-8,000 band above would pass a pull that lost a third of its trials)
        if pcsv.exists():
            tp = pd.read_csv(pcsv, dtype=str, keep_default_na=False, usecols=lambda c: c in ("nct_id", "excludes_55plus")); n_prev = int((tp.excludes_55plus == "0").sum()) if "excludes_55plus" in tp.columns else len(tp)
            check(f"Eligible trial count moved less than 10% since {pt}", f"{n_prev:,} -> {meta['trials']:,}", abs(meta["trials"] - n_prev) <= 0.10 * n_prev)
    pc = (ROOT / "data" / "snapshots" / snaps[-1].parent.name / "county_metrics.csv")
    if pc.exists():
        a = pd.read_csv(pc, dtype={"county_fips": str}); b = pd.read_csv(find("county_metrics.csv"), dtype={"county_fips": str})
        ta, tb = a.trials_in_county.sum(), b.trials_in_county.sum()
        check("County trial-site total moved less than 15% since the previous pull", f"{ta:,} -> {tb:,}", abs(tb - ta) <= 0.15 * max(ta, 1))
else:
    check("Drift vs previous snapshot", "no previous snapshot yet (first run) — skipped", True)

# 2b. road network: a fault in the graph shows up as short trips routed the long way round, or as water crossed where there is no bridge
rl = json.load(open(find("route_log.json"))); lc = rl.get("local_checks")
if lc: check(f"Local route checks ({lc['land']} short trips, {lc['water']} water crossings; road_local_checks.csv)", f"{lc['routes'] - lc['failed']}/{lc['routes']} within tolerance" + ("; outside: " + "; ".join(lc["failed_routes"]) if lc["failed"] else ""), lc["failed"] == 0)
else: check("Local route checks", "route_log.json has no local_checks (route_us.py not re-run?)", False)
sl = json.load(open(find("route_sites_log.json"))).get("screen_site_near_in_straight_line_far_by_road")
if sl: check("Residents 55+ with a site within 20 straight-line miles but none within 60 road-miles (ceiling 100,000; water barriers explain the rest)", f"{sl['pop55']:,} in {sl['tracts']:,} tracts; largest: " + ", ".join(f"{c['county']} {c['pop55']:,}" for c in sl["largest_counties"][:4]), sl["pop55"] <= 100_000)
else: check("Near-in-a-straight-line, far-by-road screen", "route_sites_log.json has no screen (route_sites_us.py not re-run?)", False)
nx = rl.get("nci_next")   # the county card's next-nearest NCI centers (route_us.py): the all-pairs ranking must put the published nearest center first
if nx: check("Next-nearest NCI centers agree with the nearest (all-pairs ranking vs single-source routing)", f"first-ranked center differs for {nx['first_name_differs']} counties; max miles difference {nx['max_abs_mi_diff_first_vs_nearest']}; {nx['counties_with_next1']} counties have a second center by road, {nx['counties_with_next2']} a third", nx["first_name_differs"] == 0 and (nx["max_abs_mi_diff_first_vs_nearest"] or 0) <= 0.1)
rv = rl["router_validation"]; check("Router vs published city-pair distances (mean difference below 5%, every pair routable)", f"{rv['pairs']} pairs, mean {rv['mean_abs_pct_diff']}%, max {rv['max_abs_pct_diff']}%, unroutable {rv['unroutable_pairs']}", rv["mean_abs_pct_diff"] < 5 and rv["unroutable_pairs"] == 0)
# 2c. site placement: a row whose city lies far from the county its ZIP gave it is not located at all (route_sites_us.py); a point at the
# county center would be a phantom site that counts as "a trial within 60 road-miles" for residents who have none (Tuscola County MI, Oct 2026)
slog = json.load(open(find("route_sites_log.json"))); gc = slog.get("geocode", {})
if "unlocated_rows" in slog:
    check("No site row drawn at a county center when its stated city lies elsewhere", f"{slog['unlocated_rows']} rows left unlocated and dropped; county-center placements: {gc.get('county_centroid', 0)}", "county_centroid_city_disagrees" not in gc and slog["unlocated_rows"] <= 200)
else: check("No site row drawn at a county center when its stated city lies elsewhere", "route_sites_log.json predates this rule (route_sites_us.py not re-run?)", False)
gq = pd.read_csv(find("site_geocode_qc.csv"), dtype=str).fillna("")
only_cc = gq.groupby("county_fips").geocode.apply(lambda s: (s == "county_centroid").all()); only_cc = only_cc[only_cc].index.tolist()
check("No county whose only located sites sit at the county center (ZIP and city both unknown)", f"{int((gq.geocode == 'county_centroid').sum())} such rows; counties with nothing else: {len(only_cc)}" + (" (" + ", ".join(only_cc[:6]) + ")" if only_cc else ""), not only_cc and (gq.geocode == "county_centroid").sum() <= 100)

# 3. payload consistency
T = D["T"]; check("data.js trial list matches meta.trials", f"{len(T['id']):,} vs {meta['trials']:,}", len(T["id"]) == meta["trials"])
# 3a. the reviewed trial list (data/ref/trial_review.csv, applied by qc_us.py): no trial it excludes is on the published list, and every
# trial it includes that is in this pull and open to people 55+ is. A list that exists and was not applied (qc_log.json carries no
# count of it) fails too. Kept trials that carry a review word and have not been read are reported, never held.
rvp = find("trial_review.csv", required=False)
if rvp:
    rv = pd.read_csv(rvp, dtype=str, keep_default_na=False); ql = json.load(open(ROOT / "out" / "qc_log.json")) if (ROOT / "out" / "qc_log.json").exists() else {}
    onlist = set(T["id"]); exc = set(rv.nct_id[rv.verdict == "exclude"]); inc = set(rv.nct_id[rv.verdict == "include"])
    tq = pd.read_csv(find("trials.csv"), dtype=str, keep_default_na=False); open55 = set(tq.nct_id[pd.to_numeric(tq.max_age_years, errors="coerce").fillna(999) >= 55])
    rawp = find("trials_raw.csv", required=False); in_pull = set(pd.read_csv(rawp, dtype=str, usecols=["nct_id"]).nct_id) if rawp else set()
    wrong_in = sorted(exc & onlist); lost = sorted(n for n in inc & in_pull if n in open55 and n not in onlist) + sorted(n for n in inc & in_pull if n not in set(tq.nct_id))
    check("Reviewed trial list applied (data/ref/trial_review.csv)",
          f"{len(exc & in_pull)} of {len(exc)} excluded trials are in this pull, {len(wrong_in)} of them published; {len(inc & in_pull)} of {len(inc)} included trials are in this pull, {len(lost)} of them missing"
          + (f" ({', '.join((wrong_in + lost)[:6])})" if wrong_in or lost else "") + f"; {ql.get('review_candidates_unread', 'unknown number of')} kept trials carry a review word and have not been read (out/qc_review_candidates.csv)",
          not wrong_in and not lost and "reviewed_list_rows" in ql)
check("436 districts and 51 states in the payload", f"{len(D['districts'])} districts, {len(D['state_data'])} states", len(D["districts"]) == 436 and len(D["state_data"]) == 51)
check("3,143 counties in the payload", f"{len(D['counties']):,}", len(D["counties"]) == 3143)
bad = [k for k, d in D["districts"].items() if any(d[f] is None or d[f] != d[f] for f in ("l20", "z60", "g60b", "g60n"))]
check("No district with a missing headline figure", f"{len(bad)} missing", not bad)
nm = sum(1 for d in D["districts"].values() if not d.get("member")); check("Vacant seats are few (member list loaded)", f"{nm} districts without a member", nm <= 8)
st = pd.read_csv(find("state_metrics_v3.csv")); check("Every state has residents 55+ and a finite access share", f"{len(st)} rows", len(st) == 51 and st.pct_lt20_trials_within_60rdmi.notna().all())
nt = sum(1 for d in D["districts"].values() if (d.get("ctx") or {}).get("ctx_src") == "tract")
check("Every district's household and incidence figures come from tract tables (build_tract_context.py ran)", f"{nt}/{len(D['districts'])} districts marked ctx_src = tract", nt == len(D["districts"]))
dm = pd.read_csv(find("district_metrics_v3.csv"), dtype={"cd_geoid": str}).set_index("cd_geoid")
off = [k for k, d in D["districts"].items() if k in dm.index and d["ctx"].get("cases") is not None and abs(d["ctx"]["cases"] - dm.loc[k, "inc_all_cases_sum"]) > 1]
check("Published district cancer-case counts equal the apportioned counts in district_metrics_v3.csv", f"{len(off)} districts differ" + (": " + ", ".join(off[:6]) if off else ""), not off)
# every page's data file is from this pull (a stage that silently kept an old file would leave one page on the previous refresh); changes.js
# ("Recent changes") must compare this pull with the previous one: until October 2026 it was built after this gate had already passed
def js(name): return json.loads(find(name).read_text(encoding="utf-8").split("=", 1)[1].strip().rstrip(";"))
pull_min = flog["timestamp_utc"][:16].replace("T", " "); CH = js("changes.js")["summary"]
pulls = {"data.js": meta.get("pull_utc", "")[:16], "changes.js": CH.get("current_pull", "")[:16].replace("T", " "), "findings.js": js("findings.js")["meta"].get("pull"),
         "community.js": js("community.js")["meta"].get("pull"), "find_data.js": js("find_data.js")["meta"].get("registry_pull")}
stale = {k: v for k, v in pulls.items() if v != (pull_min if len(v or "") > 10 else pull_min[:10])}
check("Every page's data file is from this pull (data.js, changes.js, findings.js, community.js, find_data.js)", f"pull {pull_min} UTC" + ("; from another pull: " + ", ".join(f"{k} {v}" for k, v in stale.items()) if stale else "; all agree") + f"; changes.js compares with the pull of {CH.get('previous_pull', '?')[:10]}", not stale and CH.get("trials_current") == meta["trials"])
# the map page fetches the gzipped tract files first and checks the decompressed length against data.js / rucc.js: each .gz must decompress
# to its .bin byte for byte, and each .bin must have the length the page expects (a stale .gz would serve the previous refresh's tracts)
gzn = []
for name, want in (("tracts60.bin", meta.get("tracts_bin", {}).get("bytes")), ("tract_county.bin", js("rucc.js")["meta"].get("tract_county_bin", {}).get("bytes"))):
    b_, g_ = find(name, required=False), find(name + ".gz", required=False)
    if b_ is None or g_ is None: gzn.append(f"{name}{'' if b_ else ' missing'}{'' if g_ else ': no .gz'}"); continue
    raw = b_.read_bytes()
    try: same = gzip.decompress(g_.read_bytes()) == raw
    except Exception: same = False
    if not same: gzn.append(f"{name}.gz does not decompress to {name}")
    if len(raw) != want: gzn.append(f"{name} is {len(raw):,} bytes, the payload says {want}")
check("Compressed tract files (tracts60.bin.gz, tract_county.bin.gz) decompress to the plain files, whose lengths match data.js and rucc.js", "; ".join(gzn) if gzn else "both match", not gzn)

# 4. the question box's offline suites (ASK_CONTRACT.md §8): the engine's tool semantics against independently computed expectations, the
# step protocol with a scripted model, and the client's pure half. Each runs when its file exists (a suite not yet written is reported and
# skipped, as the previous gate did); a suite that fails, or Node missing when a suite exists, stops the refresh (the box answers from the
# files this refresh publishes). RELEASE_GATE_SKIP_NODE=1 skips the suites on a machine without Node.
def ask_suites():
    import shutil
    suites = [("worker/tests/engine.test.js", "engine"), ("worker/tests/loop.test.js", "loop"), ("worker/tests/claims.test.js", "claims (per-place attribution)"), ("worker/tests/methods.test.js", "standard methods"), ("worker/tests/client.test.js", "client"), ("worker/tests/eval_checks.test.js", "eval checks")]
    present = [(ROOT / p, label) for p, label in suites if (ROOT / p).exists()]
    if not present: check("Question-box offline suites (engine, loop, client)", "no suite present yet (worker/tests/*.test.js) — skipped", True); return
    node = shutil.which("node")
    if os.environ.get("RELEASE_GATE_SKIP_NODE"): check("Question-box offline suites (engine, loop, client)", f"{len(present)} suite(s) present; skipped: RELEASE_GATE_SKIP_NODE is set", True); return
    if not node: check("Question-box offline suites (engine, loop, client)", f"{len(present)} suite(s) present but node is not on the PATH (needs Node 22; actions/setup-node, or RELEASE_GATE_SKIP_NODE=1)", False); return
    if (ROOT / "worker/tests/eval_expected.py").exists():   # the live eval's expectations are rebuilt from this refresh's files so the next eval run reads current facts
        r = subprocess.run([sys.executable, "-I", str(ROOT / "worker/tests/eval_expected.py")], capture_output=True, text=True, cwd=ROOT)
        check("Question-box eval expectations rebuilt from the refreshed files (eval_expected.py)", (r.stdout.strip().splitlines() or [r.stderr.strip()[:200]])[-1], r.returncode == 0)
    if (ROOT / "worker/tests/expected.py").exists():   # the engine suite's expected values are an independent Python recount of THIS refresh's files.
        # Until November 2026 the suite was compared with the committed file from an earlier pull, so any refresh that changed a count it
        # pins (cosponsors, facilities, trials) would have stopped here; no refresh had reached this point since the suites joined the gate.
        r = subprocess.run([sys.executable, "-I", str(ROOT / "worker/tests/expected.py")], capture_output=True, text=True, cwd=ROOT)
        check("Question-box engine expectations rebuilt from the refreshed files (expected.py)", (r.stdout.strip().splitlines() or [r.stderr.strip()[-200:]])[-1][:200], r.returncode == 0)
    for path, label in present:
        try:
            r = subprocess.run([node, str(path)], capture_output=True, text=True, cwd=ROOT, timeout=600)
            lines = [l for l in (r.stdout.strip().splitlines() + r.stderr.strip().splitlines()) if l.strip()]
            detail = (lines[-1] if lines else "no output")[:200]
            if r.returncode != 0:
                fails = [l for l in lines if l.startswith("FAIL")]; detail = f"exit {r.returncode}; " + ("; ".join(fails[:3])[:300] if fails else detail)
            check(f"Question-box {label} suite ({path.relative_to(ROOT)})", detail, r.returncode == 0)
        except subprocess.TimeoutExpired:
            check(f"Question-box {label} suite ({path.relative_to(ROOT)})", "timed out after 600 s", False)
ask_suites()


# 3c. Key findings carries its figures in the page itself, for readers without JavaScript (prerender_findings.js writes them from
# findings.js at each refresh). A page whose written figures are not this refresh's would show old numbers to those readers.
def findings_page():
    import shutil
    if not (ROOT / "prerender_findings.js").exists(): return
    node = shutil.which("node"); name = "Key findings: the figures written into the page are this refresh's (prerender_findings.js --check)"
    if os.environ.get("RELEASE_GATE_SKIP_NODE"): check(name, "skipped: RELEASE_GATE_SKIP_NODE is set", True); return
    if not node: check(name, "node is not on the PATH", False); return
    r = subprocess.run([node, str(ROOT / "prerender_findings.js"), "--check"], capture_output=True, text=True, cwd=ROOT)
    check(name, ((r.stdout.strip() or r.stderr.strip()).splitlines() or ["no output"])[-1][:200], r.returncode == 0)


findings_page()

# Newer yearly sources (information only; never stops a refresh). The Census and State Cancer Profiles publish once a year and
# are re-run by hand (config.ACS_YEAR; fetch_cancer_burden.py), so nothing else says when the site falls a release behind.
def newer_sources():
    import re, urllib.request, config
    notes = []
    try:
        req = urllib.request.Request(config.acs_url("b01001", config.ACS_YEAR + 1), method="HEAD")
        with urllib.request.urlopen(req, timeout=30) as r: newer = r.status == 200
    except Exception as e:
        newer = None if not getattr(e, "code", None) == 404 else False
    notes.append(f"ACS {config.ACS_YEAR + 1} 5-year is published: re-run the Census steps with config.ACS_YEAR = {config.ACS_YEAR + 1}" if newer
                 else f"ACS {config.ACS_YEAR} 5-year is the newest" if newer is False else "ACS: could not check")
    try:
        have = json.load(open(ROOT / "data/ref/cancer_burden_log.json"))["sites"]["all"]["title"].split(", ")[-1]
        url = "https://statecancerprofiles.cancer.gov/incidencerates/index.php?age=001&areatype=state&cancer=001&race=00&sex=0&stage=999&stateFIPS=00&type=incd&year=0&output=1"
        txt = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "us-trial-access-map/3.0 (research)"}), timeout=60).read().decode("utf-8", "replace")
        m = re.search(r"(\d{4}-\d{4})", txt[:2000]); live = m.group(1) if m else None
        notes.append(f"incidence {live} is published (site uses {have}): re-run fetch_cancer_burden.py" if live and live != have
                     else f"incidence {have} is the newest" if live else "incidence: could not check")
    except Exception:
        notes.append("incidence: could not check")
    for n in notes:
        if "is published" in n: print(f"::warning title=Newer source data::{n}")
    return "; ".join(notes)
check("Newer yearly sources (information only)", newer_sources(), True)

ok = all(r[2] for r in rows)
md = ["# Release gate", "", f"**{'PASS' if ok else 'FAIL'}** — {sum(1 for r in rows if r[2])}/{len(rows)} checks pass", "", "| Check | Detail | Result |", "|---|---|---|"] + [f"| {n} | {d} | {'✓' if o else '✗'} |" for n, d, o in rows] + [""]
(ROOT / "RELEASE_GATE.md").write_text("\n".join(md)); print(f"\nrelease gate: {'PASS' if ok else 'FAIL — nothing will be published'}"); sys.exit(0 if ok else 1)
