"""Tier 4 — "Of these existing facilities, which would close the largest coverage gap?" (maximal covering location problem).

Usage: python tier4_covering.py [--candidates data/ref/candidates_registry.csv] [--label "registry stand-in"]

METHODOLOGY (this text is reproduced verbatim in the output and the web page):
  Candidate universe. Existing facilities capable of hosting a trial, from the supplied candidates file (intended: Commission on
  Cancer-accredited programs plus NCORP affiliates; the stand-in used when those were unreachable is every US facility that hosted an
  interventional oncology treatment trial started 2016 or later on ClinicalTrials.gov). Candidates are excluded if (a) their county
  already hosts a limited menu (20 or more listed trials) or (b) the facility itself already hosts a listed trial
  today. A facility is one institution at one ZIP code, as on the map: a candidate spelled differently from a recruiting
  site of the same institution at the same ZIP is that site, and spellings of one candidate are ranked once. An entry
  that is a telemedicine service rather than a place, or is listed under a mistyped ZIP code, is not a candidate. Candidates are located by ZIP-code centroid (city centroid for a ZIP larger than 100 square miles, or as fallback) and
  joined to the highway network like every other point in this project.
  Objective (primary). Residents aged 55+ who today have no listed cancer treatment trial within 60 road-miles of their
  census tract's population center, and who would have one if a trial opened at the candidate (i.e. the candidate is within 60
  road-miles of their tract). Secondary view: the same, for residents who today have fewer than 20 such trials within 60 road-miles.
  Output. Every candidate ranked by the population 55+ it would newly cover (primary objective), and a greedy sequence: the best
  candidate is chosen, the residents it covers are removed, and the next best is chosen, for up to 25 steps, with the cumulative
  coverage curve. Marginal population is measured on the same road graph and tract data as the rest of the map.
  This is not a recommendation to build anything. It identifies which existing, trial-capable facilities sit nearest to the largest
  currently uncovered older populations.
"""
import argparse, json, re, time
from pathlib import Path
import numpy as np, pandas as pd, geopandas as gpd
from scipy import sparse
from scipy.spatial import cKDTree
from scipy.sparse.csgraph import dijkstra, connected_components
import config, site_names

REF, OUT, ROADS, DOCS = Path("data/ref"), Path("out_adult55"), Path("data/roads"), Path("docs")
M2MI = 1 / 1609.344; SPEED_ACCESS = 35.0; MAX_ACCESS_MI = 30.0; BAND = 60.0; GREEDY_STEPS = 25
METHOD = re.sub(r"\s+", " ", __doc__.split("METHODOLOGY")[1].split("\n", 1)[1]).strip()
for _h in ("Objective (primary).", "Output.", "This is not a recommendation"): METHOD = METHOD.replace(" " + _h, "\n\n" + _h)
SITECODE = re.compile(r"\(?\s*(site|study site|local institution|investigative site|clinical site|id|site id|site number|site #)\s*[-#:]?\s*\d+[a-z]?\s*\)?|\(\s*\d{3,6}\s*\)|/\s*id#?\s*\d+|\bsite\s+\d{2,6}\b", re.I)
def norm(x):
    y = SITECODE.sub(" ", str(x)); y = re.sub(r"[^a-z0-9 ]", " ", y.lower()); return re.sub(r"\s+", " ", y).strip()
# Registry city spellings that are not the Census Gazetteer's: consolidated cities listed under their legal names, and common short forms.
CITY_ALIAS = {("KY", "lexington"): "lexington-fayette", ("TN", "nashville"): "nashville-davidson", ("KY", "louisville"): "louisville/jefferson county",
              ("HI", "honolulu"): "urban honolulu", ("GA", "augusta"): "augusta-richmond county", ("GA", "athens"): "athens-clarke county",
              ("GA", "macon"): "macon-bibb county", ("MT", "butte"): "butte-silver bow", ("ID", "boise"): "boise city", ("CA", "ventura"): "san buenaventura (ventura)",
              ("DC", "washington d.c"): "washington", ("DC", "washington dc"): "washington", ("DC", "washington, d.c"): "washington",
              ("NY", "new york city"): "new york"}   # (the boroughs are not Gazetteer places and have no single county here, so they are left as written)
def city_keys(state, city):
    """Gazetteer keys to try for a registry city string, in order: as written (lower-cased, trailing punctuation dropped), the legal
    name of a consolidated city, then Saint/St., Ft./Fort and Mt./Mount spelled the other way. The Gazetteer writes "St. Louis",
    "Fort Worth" and "Mount Vernon"; the registry writes all of "Saint Louis", "St Louis" and "St. Louis"."""
    c = re.sub(r"\s+", " ", str(city or "").strip().lower()).strip(" .,"); out = [c]
    a = CITY_ALIAS.get((state, c))
    if a: out.append(a)
    for pat, rep in ((r"\bsaint ", "st. "), (r"\bst ", "st. "), (r"\bst\. ", "saint "), (r"\bft\.? ", "fort "), (r"\bfort ", "ft. "), (r"\bmt\.? ", "mount "), (r"\bmount ", "mt. ")):
        d = re.sub(pat, rep, c)
        if d != c and d not in out: out.append(d)
    return out
# state FIPS -> postal abbreviation (50 states + DC)
USPS = {"01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA", "08": "CO", "09": "CT", "10": "DE", "11": "DC", "12": "FL", "13": "GA", "15": "HI",
        "16": "ID", "17": "IL", "18": "IN", "19": "IA", "20": "KS", "21": "KY", "22": "LA", "23": "ME", "24": "MD", "25": "MA", "26": "MI", "27": "MN",
        "28": "MS", "29": "MO", "30": "MT", "31": "NE", "32": "NV", "33": "NH", "34": "NJ", "35": "NM", "36": "NY", "37": "NC", "38": "ND", "39": "OH",
        "40": "OK", "41": "OR", "42": "PA", "44": "RI", "45": "SC", "46": "SD", "47": "TN", "48": "TX", "49": "UT", "50": "VT", "51": "VA", "53": "WA",
        "54": "WV", "55": "WI", "56": "WY"}


def to5070(lon, lat):
    p = gpd.GeoSeries(gpd.points_from_xy(lon, lat), crs=4326).to_crs(5070); return np.column_stack([p.x.values, p.y.values])


def miles(a, b):
    """Approximate miles between two (lat, lon) points (flat-earth, fine within a state)."""
    return float(np.hypot((a[0] - b[0]) * 69.0, (a[1] - b[1]) * 69.0 * np.cos(np.radians(a[0]))))


def county_polygons():
    """County polygons (EPSG:4326, columns GEOID, geometry) from the Census cartographic boundary file, with Connecticut's eight
    legacy counties spliced in from the 2021 file (the 2023 file carries planning regions; every other file here uses the legacy
    counties). Needs data/geo/cb.zip and data/geo/cb500_2021.zip."""
    counties = gpd.read_file("zip://data/geo/cb.zip")[["STATEFP", "GEOID", "geometry"]]
    ct2021 = gpd.read_file("zip://data/geo/cb500_2021.zip"); ct2021 = ct2021[ct2021.STATEFP == "09"][["STATEFP", "GEOID", "geometry"]].to_crs(counties.crs)
    counties = pd.concat([counties[counties.STATEFP != "09"], ct2021], ignore_index=True)
    return gpd.GeoDataFrame(counties, geometry="geometry", crs=ct2021.crs)[["GEOID", "geometry"]].to_crs(4326)


# Registry city names that are not one Census place in one county. New York City's boroughs are counties, not places; "New York"
# is the postal name of Manhattan, while the Census place "New York" spans five counties and its single point is in Brooklyn
# (metrics_us.py keeps a borough given by the ZIP's first three digits). Such a name is placed at the county's population centre.
CITY_COUNTY = {("NY", "new york"): "36061", ("NY", "new york city"): "36061", ("NY", "manhattan"): "36061", ("NY", "brooklyn"): "36047",
               ("NY", "bronx"): "36005", ("NY", "the bronx"): "36005", ("NY", "queens"): "36081", ("NY", "staten island"): "36085"}
OFFSHORE_MI = 1.0      # a place point farther than this from any county's land is moved to where the place's people live
_GAZ = None


def gazetteer_points():
    """Census Gazetteer places as (state, place) -> list of (lat, lon, county FIPS, land sq mi); one list because a name can occur
    more than once in a state (Burbank, CA is a city in Los Angeles County and a CDP in Santa Clara County). Shared by county
    assignment (metrics_us.py) and site placement (SiteLocator), so the two can never disagree about where a city is.

    The county is the one holding the place's internal point. A point that lies in no county's land - the place takes in water,
    and the Census point of a place is not always on land - takes the nearest county (23 places: Santa Monica, Monterey,
    Portland ME, Dunedin, ...; before October 2026 they had no county and a row naming them could not be placed by its city). A
    point more than OFFSHORE_MI from land is also moved: San Francisco's is in the Pacific near the Farallon Islands, 28 miles
    from the nearest San Francisco tract with residents, and the 103 registry rows that name the city without a usable ZIP (ZIP
    94143, UCSF's own) were drawn there - 50 road-miles from the city's population centre. Such a point is replaced by the
    residents-55+-weighted centre of the county's census tracts nearest it (no farther than the nearest one plus the place's radius),
    which puts San Francisco 1.1 miles from UCSF Parnassus. The point and county of each place are computed once per run."""
    global _GAZ
    if _GAZ is not None: return _GAZ
    gz = gazetteer_frame(); out = {}
    for s, p, la, lo, cf, ar in zip(gz.state, gz.place, gz.lat, gz.lon, gz.county_fips, gz.aland_sqmi):
        out.setdefault((s, p), []).append((float(la), float(lo), cf if isinstance(cf, str) else "", float(ar)))
    cent = pd.read_csv(REF / "county_centroids.csv", dtype={"county_fips": str}).set_index("county_fips")
    for (s, k), cf in CITY_COUNTY.items():
        if cf in cent.index: out[(s, k)] = [(float(cent.lat[cf]), float(cent.lon[cf]), cf, 0.0)]
    _GAZ = out
    return out


_GAZ_FRAME = None


def gazetteer_frame():
    """data/ref/gazetteer_places.csv as a DataFrame (state, place, geoid, lat, lon, name, aland_sqmi) with `county_fips` added:
    the county of each place's point, by the rules in gazetteer_points() (a point off any county's land takes the nearest county;
    one more than OFFSHORE_MI out to sea is moved to its county's residents). build_places.py reads this for the search box."""
    global _GAZ_FRAME
    if _GAZ_FRAME is not None: return _GAZ_FRAME
    gz = pd.read_csv(REF / "gazetteer_places.csv", dtype={"state": str, "place": str, "geoid": str})
    gz["aland_sqmi"] = pd.to_numeric(gz["aland_sqmi"], errors="coerce").fillna(0.0) if "aland_sqmi" in gz.columns else 0.0
    co = county_polygons()
    pts = gpd.GeoDataFrame(gz[["lat", "lon"]], geometry=gpd.points_from_xy(gz.lon, gz.lat), crs=4326)
    j = gpd.sjoin(pts, co, how="left", predicate="within"); j = j[~j.index.duplicated(keep="first")]
    gz["county_fips"] = j.GEOID.reindex(gz.index).values; gz["lat"] = gz.lat.astype(float); gz["lon"] = gz.lon.astype(float)
    off = gz.county_fips.isna()
    if off.any():
        p5 = gpd.GeoDataFrame(gz.loc[off, ["lat"]], geometry=gpd.points_from_xy(gz.lon[off], gz.lat[off]), crs=4326).to_crs(5070)
        n = gpd.sjoin_nearest(p5, co.to_crs(5070), how="left", distance_col="d_m"); n = n[~n.index.duplicated(keep="first")]
        gz.loc[off, "county_fips"] = n.GEOID.reindex(gz.index[off]).values
        far = n.index[(n.d_m / 1609.344 > OFFSHORE_MI).values]
        if len(far):
            tr = pd.read_csv(REF / "tracts_us.csv", dtype={"tract": str, "county_fips": str}); tr = tr[tr.pop55 > 0]
            for i in far:
                t = tr[tr.county_fips == gz.at[i, "county_fips"]]
                if t.empty: continue
                d = np.hypot((t.lat.values - gz.at[i, "lat"]) * 69.0, (t.lon.values - gz.at[i, "lon"]) * 69.0 * np.cos(np.radians(gz.at[i, "lat"])))
                sel = d <= d.min() + max(1.0, float(np.sqrt(gz.at[i, "aland_sqmi"] / np.pi))); w = t.pop55.values[sel].astype(float)
                gz.at[i, "lat"] = float((t.lat.values[sel] * w).sum() / w.sum()); gz.at[i, "lon"] = float((t.lon.values[sel] * w).sum() / w.sum())
    _GAZ_FRAME = gz
    return gz


def find_place(state, city, near=None):
    """(lat, lon, county FIPS, land sq mi) of the Census place a registry city string names (tier4_covering.city_keys spellings),
    or None. When the name occurs more than once in the state, the largest place within 40 miles of `near` (lat, lon: the ZIP, or
    the county the row is in) is taken, else the nearest; without a hint, the largest. Superior, WI is a city of 37 square miles
    and a village of one square mile five miles south of it: a hospital in "Superior" is in the city."""
    g = gazetteer_points()
    for k in city_keys(state, city):
        c = g.get((state, k))
        if c:
            if len(c) == 1: return c[0]
            if near:
                close = [q for q in c if miles(near, q) <= 40.0]
                return max(close, key=lambda q: q[3]) if close else min(c, key=lambda q: miles(near, q))
            return max(c, key=lambda q: q[3])
    return None


class SiteLocator:
    """Where a facility is, from its ZIP code and city: the ZIP centroid - or, for a large ZIP, the centroid of its city.

    A ZIP code of more than BIG_ZIP_SQMI square miles is typical of a rural hub: the town in one corner, range or forest in the rest.
    Its centroid is in open country (16 miles from Billings for ZIP 59101, 15 from Great Falls for 59405, 18 from Durango for
    81301, 180 from Fairbanks for 99701), which put the hospital - and every trial in it - that far from the people of its own
    town. A site in such a ZIP is placed at the Census centroid of the city the registry names, when that city is more than
    CITY_MIN_MI from the ZIP centroid (otherwise the two agree) and within twice the ZIP's radius of it (otherwise city and ZIP
    disagree, and the ZIP is kept as the more specific of the two). City points come from gazetteer_points()."""
    BIG_ZIP_SQMI = 100.0; CITY_MIN_MI = 3.0

    def __init__(self):
        zc = pd.read_csv(REF / "zcta_pop55.csv", dtype={"zcta": str}); self.zip = {z: (float(a), float(b)) for z, a, b in zip(zc.zcta, zc.lat, zc.lon)}
        ar = pd.read_csv(REF / "zcta_land_area.csv", dtype={"zcta": str}) if (REF / "zcta_land_area.csv").exists() else pd.DataFrame({"zcta": [], "land_sqmi": []})
        self.area = dict(zip(ar.zcta, ar.land_sqmi.astype(float)))
        gazetteer_points()

    def city(self, state, city, near=None):
        v = find_place(state, city, near)
        return (v[0], v[1]) if v else None

    def by_zip(self, zip5, state, city):
        """(lat, lon, how) for a ZIP that has a centroid; how is "zip_centroid" or "city_centroid_large_zip". None if the ZIP is unknown."""
        z = self.zip.get(zip5)
        if z is None: return None
        a = self.area.get(zip5, 0.0); c = self.city(state, city, near=z)
        if c and a > self.BIG_ZIP_SQMI:
            d = float(np.hypot((z[0] - c[0]) * 69.0, (z[1] - c[1]) * 69.0 * np.cos(np.radians(z[0]))))
            if self.CITY_MIN_MI < d <= max(2.0 * np.sqrt(a / np.pi), 10.0): return c[0], c[1], "city_centroid_large_zip"
        return z[0], z[1], "zip_centroid"


def facility_keys(cand, sites):
    """One institution at one ZIP code in one county is one facility (site_names.py), for candidates as for recruiting sites.

    cand: DataFrame with name, city, zip, county_fips and fac (norm(name)). sites: site_assignment_qc rows with county_fips, facility,
    city, zip, nct_id, fac (and assign_method). Returns (key, hosting): key[i] is the facility key of candidate row i, the same for
    every spelling the rules fold together; hosting maps a facility key to the number of listed trials recruiting there today.
    Until November 2026 the key was the exact spelling, so "Mayo Clinic Health System-Franciscan Healthcare" was ranked as a
    candidate while "Mayo Clinic Health System - Franciscan Healthcare" recruited at the same ZIP."""
    fams = site_names.load_families(REF / "site_families.csv")
    own = site_names.own_zip(sites)   # the same rule as the page data, so both fold the same rows
    sp = {(x["county_fips"], x["fac"]): x for x in site_names.spellings_from_rows(sites.assign(zip_own=own))}
    for r in cand.itertuples():                      # a spelling the recruiting sites also use keeps the ZIP their rows give
        z = str(r.zip)[:5]
        sp.setdefault((r.county_fips, r.fac), {"county_fips": r.county_fips, "fac": r.fac, "name": r.name, "city": r.city, "zip": z if re.fullmatch(r"\d{5}", z) else "", "n": 1})
    alias, _, _ = site_names.merge_map(list(sp.values()), fams)
    canon = lambda c, f: (c, alias.get((c, f), f))
    hosting = sites.assign(_k=[canon(c, f) for c, f in zip(sites.county_fips, sites.fac)]).groupby("_k").nct_id.nunique().to_dict()
    return [canon(c, f) for c, f in zip(cand.county_fips, cand.fac)], hosting


def prepare_graph():
    """Same graph preparation as route_us.py: attachable components (mainland + AK/HI >=100 nodes), fragments >=50 nodes bridged within 5 km."""
    z = np.load(ROADS / "graph_us.npz"); nodes = z["nodes"]; n = len(nodes); comp = z["comp"]
    eu, ev, emi = z["u"].astype(np.int64), z["v"].astype(np.int64), z["mi"].astype(np.float64)
    sizes = np.bincount(comp); main = int(sizes.argmax())
    lonlat = gpd.GeoSeries(gpd.points_from_xy(nodes[:, 0], nodes[:, 1]), crs=5070).to_crs(4326)
    cx = pd.DataFrame({"comp": comp, "lon": lonlat.x.values, "lat": lonlat.y.values}).groupby("comp").mean(); akhi = (cx.lon < -130) | (cx.lat < 23)
    eligible = np.zeros(len(sizes), bool); eligible[main] = True; eligible[(sizes >= 100) & akhi.reindex(range(len(sizes))).fillna(False).values] = True
    etree = cKDTree(nodes[eligible[comp]]); eidx = np.where(eligible[comp])[0]; bu, bv, bmi = [], [], []
    for c in np.where((~eligible) & (sizes >= 50))[0]:
        members = np.where(comp == c)[0]; d, i = etree.query(nodes[members]); k = int(d.argmin())
        if d[k] <= 5000: bu.append(int(members[k])); bv.append(int(eidx[i[k]])); bmi.append(float(d[k]) * M2MI); eligible[c] = True
    eu = np.concatenate([eu, np.array(bu, np.int64)]); ev = np.concatenate([ev, np.array(bv, np.int64)]); emi = np.concatenate([emi, np.array(bmi)])
    A = sparse.coo_matrix((np.concatenate([emi, emi]), (np.concatenate([eu, ev]), np.concatenate([ev, eu]))), shape=(n, n)).tocsr()
    attach_ok = eligible[comp]; tree = cKDTree(nodes[attach_ok]); aidx = np.where(attach_ok)[0]
    return nodes, A, tree, aidx


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--candidates", default="data/ref/candidates_registry.csv"); ap.add_argument("--label", default="registry stand-in (facilities that hosted an oncology treatment trial started 2016+)")
    a = ap.parse_args(); t0 = time.time(); log = {"candidates_file": a.candidates, "universe_label": a.label, "method": METHOD}
    nodes, A, tree, aidx = prepare_graph(); print(f"graph ready {time.time()-t0:.0f}s", flush=True)
    tr = pd.read_csv(OUT / "tract_access.csv", dtype={"tract": str, "county_fips": str})
    txy = to5070(tr.lon.values, tr.lat.values); td, ti = tree.query(txy); ti = aidx[ti]; t_acc = td * M2MI; t_acc[t_acc > MAX_ACCESS_MI] = np.inf
    from road_islands import Islands
    t_acc[Islands().tracts(tr.tract.values) != ""] = np.inf   # an island with no road to the mainland is not covered by a mainland candidate (road_islands.py)
    pop = tr.pop55.values.astype(np.int64); zero = (tr.trials_within_60rdmi.values == 0); lt20 = (tr.trials_within_60rdmi.values < 20)
    log["uncovered_pop55"] = {"zero_trials_within_60rdmi": int(pop[zero].sum()), "lt20_trials_within_60rdmi": int(pop[lt20].sum())}
    # ---- candidates ----
    cand = pd.read_csv(a.candidates, dtype={"county_fips": str, "zip": str}).fillna(""); cand["fac"] = cand.name.map(norm); log["candidates_read"] = len(cand)
    cm = pd.read_csv(OUT / "county_metrics.csv", dtype={"county_fips": str}).set_index("county_fips")
    sites = pd.read_csv(OUT / "site_assignment_qc.csv", dtype=str).fillna("")
    # not candidates: a registry entry that is a telemedicine service (config.VIRTUAL_SITE_PATTERN), and an entry listed under a ZIP
    # that metrics_us.zip_typos judged a typing error (the facility is real, but not where that ZIP is)
    typo = sites[sites.assign_method == "zip_typo_corrected"] if "assign_method" in sites.columns else sites.iloc[0:0]
    typo_keys = {(r.state, norm(r.facility), r.zip[:5]) for r in typo.itertuples()}
    virt = None if config.VIRTUAL_SITES_ARE_LOCATIONS else re.compile(config.VIRTUAL_SITE_PATTERN, re.I)
    drop = np.array([(virt is not None and bool(virt.search(r.name))) or (r.state, r.fac, str(r.zip)[:5]) in typo_keys for r in cand.itertuples()], bool)
    log["excluded_not_a_place_or_mistyped_zip"] = int(drop.sum()); cand = cand[~drop].copy()
    sites = sites[sites.county_fips != ""]; sites["fac"] = sites.facility.map(norm)
    cand["fkey"], hosting = facility_keys(cand, sites)
    cand["county_trials"] = cand.county_fips.map(cm.trials_in_county).fillna(0).astype(int)
    cand["eligible_trials_at_facility"] = [int(hosting.get(k, 0)) for k in cand.fkey]
    excl_a = cand.county_trials >= 20; excl_b = cand.eligible_trials_at_facility > 0
    log["excluded_county_has_limited_menu"] = int(excl_a.sum()); log["excluded_facility_already_recruiting"] = int((~excl_a & excl_b).sum())
    cand = cand[~excl_a & ~excl_b].copy()
    # spellings of one candidate facility are one candidate: the spelling with the most trials hosted since 2016 stands for it (ties: the tidiest name)
    hosted = pd.to_numeric(cand["n_trials_hosted_2016plus"], errors="coerce").fillna(0) if "n_trials_hosted_2016plus" in cand.columns else pd.Series(0, index=cand.index)
    order = sorted(cand.index, key=lambda i: (-hosted[i], site_names._tidy(cand.at[i, "name"])))
    first = cand.loc[order].drop_duplicates("fkey").index
    log["excluded_other_spelling_of_a_candidate"] = int(len(cand) - len(first)); cand = cand.loc[sorted(first)].copy()
    # geocode: ZIP centroid, then city gazetteer
    loc = SiteLocator(); lat, lon, how = [], [], []
    for r in cand.itertuples():
        z = loc.by_zip(r.zip, r.state, r.city)
        if z: lat.append(z[0]); lon.append(z[1]); how.append("zip" if z[2] == "zip_centroid" else "city_large_zip"); continue
        c = loc.city(r.state, r.city)
        if c: lat.append(c[0]); lon.append(c[1]); how.append("city"); continue
        lat.append(np.nan); lon.append(np.nan); how.append("none")
    cand["lat"], cand["lon"], cand["geocode"] = lat, lon, how; log["geocode"] = cand.geocode.value_counts().to_dict()
    n_none = int((cand.geocode == "none").sum()); cand = cand[cand.geocode != "none"].copy()
    cxy = to5070(cand.lon.values, cand.lat.values); cd, ci = tree.query(cxy); ci = aidx[ci]; c_acc = cd * M2MI
    n_off = int((c_acc > MAX_ACCESS_MI).sum())
    cand = cand[c_acc <= MAX_ACCESS_MI].copy(); ci = ci[c_acc <= MAX_ACCESS_MI]; cxy = cxy[c_acc <= MAX_ACCESS_MI]; c_acc = c_acc[c_acc <= MAX_ACCESS_MI]
    # prefilter: only candidates within 70 straight-line miles of some under-served tract (secondary objective superset)
    ut = cKDTree(txy[lt20]); dmin, _ = ut.query(cxy); keep = dmin * M2MI <= 70
    cand = cand[keep].reset_index(drop=True); ci, c_acc = ci[keep], c_acc[keep]; log["candidates_evaluated"] = len(cand); print(f"candidates to evaluate: {len(cand)}", flush=True)
    # the last exclusion bucket, so that read - excluded - evaluated closes exactly (sites.html prints the four buckets)
    log["excluded_unlocated_or_far"] = n_none + n_off + int((~keep).sum())
    log["excluded_unlocated_or_far_detail"] = {"not_geocoded": n_none, f"more_than_{MAX_ACCESS_MI:g}_mi_from_a_road": n_off, "more_than_70_mi_from_an_underserved_tract": int((~keep).sum())}
    assert log["candidates_read"] - log["excluded_not_a_place_or_mistyped_zip"] - log["excluded_county_has_limited_menu"] - log["excluded_facility_already_recruiting"] - log["excluded_other_spelling_of_a_candidate"] - log["excluded_unlocated_or_far"] == log["candidates_evaluated"]
    # ---- one bounded Dijkstra per candidate ----
    cutoff = BAND + float(np.nanmax(t_acc[np.isfinite(t_acc)])) + float(c_acc.max()) + 0.01
    prim, sec, ntr, cover_zero = np.zeros(len(cand), np.int64), np.zeros(len(cand), np.int64), np.zeros(len(cand), np.int32), []
    B = 10
    for b0 in range(0, len(cand), B):
        idx = np.arange(b0, min(b0 + B, len(cand)))
        D = dijkstra(A, directed=False, indices=ci[idx], min_only=False, limit=cutoff)
        for k, i in enumerate(idx):
            dt = D[k, ti] + t_acc + c_acc[i]; cov = dt <= BAND
            prim[i] = pop[cov & zero].sum(); sec[i] = pop[cov & lt20].sum(); ntr[i] = cov.sum(); cover_zero.append(np.where(cov & zero)[0].astype(np.int32))
        if (b0 // B) % 25 == 0: print(f"  {b0+len(idx)}/{len(cand)} {time.time()-t0:.0f}s", flush=True)
    cand["pop55_newly_covered_zero"] = prim; cand["pop55_newly_covered_lt20"] = sec; cand["tracts_within_60rdmi"] = ntr; cand["access_mi"] = np.round(c_acc, 1)
    cand["state_name"] = cand.county_fips.map(cm.state_name); cand["county_name"] = cand.county_fips.map(cm.county_name)
    # a sponsor placeholder, a name that is no institution's (site_names.no_institution) or a bare city name: location real, facility not identified
    cand["name_is_placeholder"] = [int(site_names.is_placeholder(n, None, c) or norm(n) == norm(c) or norm(n) == "") for n, c in zip(cand.name, cand.city)]
    ranked = cand.sort_values(["pop55_newly_covered_zero", "pop55_newly_covered_lt20"], ascending=False).reset_index(drop=True); ranked["rank_zero"] = np.arange(1, len(ranked) + 1)
    ranked["rank_lt20"] = ranked.pop55_newly_covered_lt20.rank(ascending=False, method="first").astype(int)
    cols = ["rank_zero", "rank_lt20", "name", "name_is_placeholder", "city", "state", "zip", "county_name", "county_fips", "pop55_newly_covered_zero", "pop55_newly_covered_lt20", "tracts_within_60rdmi", "county_trials", "n_trials_hosted_2016plus", "geocode", "access_mi", "lat", "lon", "source"]
    cols = [c for c in cols if c in ranked.columns]; ranked[cols].to_csv(OUT / "tier4_candidates_ranked.csv", index=False)
    # ---- greedy sequence on the primary objective ----
    remaining = zero.copy(); seq = []; total_zero = int(pop[zero].sum()); cum = 0
    for step in range(GREEDY_STEPS):
        gains = np.array([int(pop[cz[remaining[cz]]].sum()) for cz in cover_zero]) if len(cover_zero) else np.array([])
        if not len(gains) or gains.max() == 0: break
        i = int(gains.argmax()); cz = cover_zero[i]; newly = cz[remaining[cz]]; cum += int(pop[newly].sum()); remaining[newly] = False
        r = cand.iloc[i]; seq.append({"step": step + 1, "name": r["name"], "placeholder": int(r.name_is_placeholder), "city": r.city, "state": r.state, "county": f"{r.county_name}, {r.state_name}", "pop55_newly_covered": int(pop[newly].sum()), "cumulative_pop55_covered": cum,
                                      "pct_of_uncovered_pop55": round(100 * cum / total_zero, 1), "lat": round(float(r.lat), 4), "lon": round(float(r.lon), 4)})
    pd.DataFrame(seq).to_csv(OUT / "tier4_greedy_sequence.csv", index=False)
    log["greedy"] = seq; log["top10_single"] = ranked.head(10)[["name", "city", "state", "county_name", "pop55_newly_covered_zero", "pop55_newly_covered_lt20"]].to_dict("records")
    log["seconds"] = round(time.time() - t0); json.dump(log, open(OUT / "tier4_log.json", "w"), indent=2)
    # web payload (top 200 ranked + greedy + method)
    top = ranked.head(200)[["rank_zero", "name", "name_is_placeholder", "city", "state", "county_name", "pop55_newly_covered_zero", "pop55_newly_covered_lt20", "tracts_within_60rdmi", "county_trials", "lat", "lon"]]
    web = {"label": a.label, "method": METHOD, "generated": time.strftime("%Y-%m-%d"), "uncovered": log["uncovered_pop55"], "counts": {k: log[k] for k in ("candidates_read", "excluded_not_a_place_or_mistyped_zip", "excluded_county_has_limited_menu", "excluded_facility_already_recruiting", "excluded_other_spelling_of_a_candidate", "excluded_unlocated_or_far", "candidates_evaluated")},
           "ranked": [[int(r.rank_zero), r.name, int(r.name_is_placeholder), r.city, r.state, r.county_name, int(r.pop55_newly_covered_zero), int(r.pop55_newly_covered_lt20), int(r.tracts_within_60rdmi), int(r.county_trials), round(float(r.lat), 3), round(float(r.lon), 3)] for r in top.itertuples()], "greedy": seq}
    (DOCS / "tier4.js").write_text("window.TIER4=" + json.dumps(web, separators=(",", ":"), ensure_ascii=False) + ";", encoding="utf-8")
    pd.set_option("display.width", 220); print(pd.DataFrame(seq)[["step", "name", "city", "state", "pop55_newly_covered", "cumulative_pop55_covered", "pct_of_uncovered_pop55"]].to_string(index=False)); print(json.dumps({k: log[k] for k in ("uncovered_pop55", "candidates_read", "excluded_not_a_place_or_mistyped_zip", "excluded_county_has_limited_menu", "excluded_facility_already_recruiting", "excluded_other_spelling_of_a_candidate", "geocode", "excluded_unlocated_or_far", "excluded_unlocated_or_far_detail", "candidates_evaluated", "seconds")}, indent=1))


if __name__ == "__main__":
    main()
