"""Tier 2.1 (part 2) — routing on the national highway graph.

For every county population center (2020 Census) and every census-tract internal point:
  * road miles (and indicative drive hours along the same shortest-mile route) to the nearest broad-menu county (>=100 trials),
    limited-menu county (>=20 trials) and NCI-designated treating center;
  * the set of trial-hosting counties within 120 road-miles (used for "trials within 30/60/120 road-miles" pools).
Also: published city-pair driving distances re-computed on the graph (router validation), and a table of local routes -
short in-town trips and water crossings - that guard against the two ways a highway graph goes wrong (LOCAL_CHECKS).

Points are joined to the graph by a straight-line "access" edge to the nearest road node (35 mph), exactly as in the Texas build.
Counties and NCI centers get their own graph node (so they can be Dijkstra sources); tracts are leaves (distance = nearest
road node's distance + access length), which is numerically identical to giving them a node.

Outputs: out_adult55/county_road_distances.csv, out_adult55/road_validation.csv, out_adult55/road_local_checks.csv, out_adult55/county_pairs_within_120rdmi.csv,
         out_adult55/county_pairs_all_within_60rdmi.csv (every county pair within 60 road-miles, for build_oncologists.py),
         data/roads/route_cache.npz (tract-level arrays), out_adult55/route_log.json
"""
import json, time
from pathlib import Path
import numpy as np, pandas as pd, geopandas as gpd
from scipy import sparse
from scipy.spatial import cKDTree
from scipy.sparse.csgraph import dijkstra
import config

REF, OUT, ROADS = Path("data/ref"), Path("out_adult55"), Path("data/roads")
SPEED_ACCESS = 35.0; M2MI = 1 / 1609.344; NOROAD = 999.0  # 999 = no road connection (island / disconnected network); never a real distance
LIM, BRD = config.MENU_THRESHOLDS["limited"], config.MENU_THRESHOLDS["broad"]
NEAR_ALL_MI = 60.0   # county_pairs_all_within_60rdmi.csv: the reach build_oncologists.py counts oncologists within (its REACH_MI)

# Published driving distances, city centre to city centre, approximate Google Maps / AAA values (rounded). Chosen to span flat
# (Plains, Florida), mountainous (Rockies, Appalachians, Sierra) and sparse (Dakotas, Wyoming, Alaska) terrain.
VALIDATION = [
 ("Los Angeles", "06037", "San Francisco", "06075", 382), ("Los Angeles", "06037", "Las Vegas", "32003", 270), ("Los Angeles", "06037", "Phoenix", "04013", 373),
 ("Phoenix", "04013", "Albuquerque", "35001", 420), ("Denver", "08031", "Salt Lake City", "49035", 520), ("Denver", "08031", "Kansas City MO", "29095", 605),
 ("Seattle", "53033", "Portland", "41051", 174), ("Seattle", "53033", "Spokane", "53063", 280), ("Portland", "41051", "Boise", "16001", 430),
 ("Salt Lake City", "49035", "Boise", "16001", 340), ("Chicago", "17031", "Minneapolis", "27053", 408), ("Chicago", "17031", "St. Louis", "29510", 297),
 ("Chicago", "17031", "Detroit", "26163", 283), ("Minneapolis", "27053", "Fargo", "38017", 234), ("Billings", "30111", "Bismarck", "38015", 414),
 ("Atlanta", "13121", "Nashville", "47037", 250), ("Atlanta", "13121", "Charlotte", "37119", 245), ("Atlanta", "13121", "Jacksonville", "12031", 346),
 ("New York", "36061", "Boston", "25025", 215), ("New York", "36061", "Washington DC", "11001", 226), ("Washington DC", "11001", "Pittsburgh", "42003", 245),
 ("Miami", "12086", "Orlando", "12095", 236), ("Miami", "12086", "Tampa", "12057", 280), ("Memphis", "47157", "Nashville", "47037", 212),
 ("New Orleans", "22071", "Houston", "48201", 350), ("Oklahoma City", "40109", "Kansas City MO", "29095", 350), ("Omaha", "31055", "Denver", "08031", 540),
 ("Las Vegas", "32003", "Salt Lake City", "49035", 420), ("Rapid City", "46103", "Sioux Falls", "46099", 348), ("Cheyenne", "56021", "Casper", "56025", 178),
 ("Little Rock", "05119", "Memphis", "47157", 137), ("Reno", "32031", "Sacramento", "06067", 132), ("Bangor", "23019", "Boston", "25025", 236),
 ("Missoula", "30063", "Billings", "30111", 344), ("Charleston WV", "54039", "Pittsburgh", "42003", 227), ("Anchorage", "02020", "Fairbanks", "02090", 358),
 ("El Paso", "48141", "San Antonio", "48029", 552), ("Amarillo", "48375", "Oklahoma City", "40109", 260),
]

# Local routes re-checked on every run (road_local_checks.csv). The city pairs above cannot see a fault that only affects the last
# few miles of a trip, and they cannot see a link that should not exist. Two kinds of route are therefore checked as well:
#   "land"  - short trips between two points of one town, and a few longer ones, that the first national graph got badly wrong
#             (a tract joined to the dead end of a one-way carriageway and routed 60-300 miles); fails if the network distance is
#             more than 2 x the approximate driving distance + 5 miles;
#   "water" - pairs separated by a sound, bay, lake or large river with no bridge nearby; fails if the network distance is less
#             than 0.6 x the approximate driving distance, i.e. if the graph has invented a crossing.
# Driving distances are approximate (rounded map values) and are used only as this coarse screen, never as a result.
LOCAL_CHECKS = [
 ("Bremerton WA to Seattle (the drive is around the Sound through Tacoma)", (47.567, -122.632), (47.606, -122.332), 65, "water"),
 ("Oak Harbor WA to Everett (by Deception Pass)", (48.293, -122.643), (47.979, -122.202), 60, "water"),
 ("Cape May NJ to Lewes DE (around Delaware Bay)", (38.935, -74.906), (38.774, -75.139), 180, "water"),
 ("Greenport NY to New London CT (around Long Island Sound)", (41.103, -72.359), (41.356, -72.100), 200, "water"),
 ("Plattsburgh NY to Burlington VT (around Lake Champlain by Rouses Point)", (44.699, -73.453), (44.476, -73.212), 60, "water"),
 ("Port Bolivar TX to Galveston (around Galveston Bay)", (29.385, -94.760), (29.301, -94.797), 125, "water"),
 ("Kingston WA to Edmonds (around Puget Sound)", (47.798, -122.497), (47.811, -122.377), 95, "water"),
 ("Lake Providence LA to Mayersville MS (across the Mississippi; bridges at Vicksburg and Greenville)", (32.805, -91.171), (32.902, -91.051), 70, "water"),
 ("Manchester OH to Tollesboro KY (across the Ohio by the Maysville bridge)", (38.688, -83.609), (38.559, -83.577), 30, "water"),
 ("Rising Sun IN to Burlington KY (across the Ohio by I-275)", (38.949, -84.854), (39.029, -84.724), 25, "water"),
 ("Port Orchard WA to Bremerton (around Sinclair Inlet)", (47.540, -122.636), (47.567, -122.632), 9, "water"),
 ("Tucson AZ: Ajo Way at Mission Road to Banner University Medical Center", (32.178, -110.998), (32.240, -110.946), 7, "land"),
 ("Traverse City MI: Chums Corner to Munson Medical Center", (44.660, -85.656), (44.762, -85.642), 7, "land"),
 ("Kalispell MT: Evergreen to Logan Health", (48.232, -114.277), (48.214, -114.325), 4, "land"),
 ("Spokane WA: South Hill to Sacred Heart Medical Center", (47.620, -117.393), (47.648, -117.413), 3, "land"),
 ("Waterloo IA: north-east side to MercyOne", (42.487, -92.283), (42.4615, -92.3137), 4, "land"),
 ("Pueblo CO: Belmont to Parkview Medical Center", (38.237, -104.673), (38.281, -104.612), 4, "land"),
 ("Desert Hot Springs CA to Eisenhower Medical Center, Rancho Mirage", (33.961, -116.502), (33.762, -116.407), 18, "land"),
 ("Rhinelander WI to Minocqua", (45.637, -89.412), (45.871, -89.711), 27, "land"),
 ("Duluth MN: Lakeside to Essentia Health St. Mary's", (46.837, -92.012), (46.794, -92.094), 5, "land"),
 ("Mackinaw City MI to St. Ignace (over the Mackinac Bridge)", (45.777, -84.727), (45.866, -84.728), 7, "land"),
 ("Staten Island NY to Lower Manhattan (over the Verrazzano Bridge)", (40.579, -74.151), (40.713, -74.006), 15, "land"),
 ("Missoula MT to Kalispell", (46.872, -113.994), (48.196, -114.313), 120, "land"),
]
LOCAL_LAND_MAX = lambda real: 2.0 * real + 5.0
LOCAL_WATER_MIN = lambda real: 0.6 * real


def to5070(lon, lat):
    p = gpd.GeoSeries(gpd.points_from_xy(lon, lat), crs=4326).to_crs(5070); return np.column_stack([p.x.values, p.y.values])


def main():
    t0 = time.time(); log = {}
    z = np.load(ROADS / "graph_us.npz"); nodes = z["nodes"]; n = len(nodes); comp = z["comp"]
    eu, ev, emi, ehr = z["u"].astype(np.int64), z["v"].astype(np.int64), z["mi"].astype(np.float64), z["hr"].astype(np.float64)
    # --- which components may points attach to? The mainland network, plus Alaska / Hawaii components of >=100 nodes.
    #     Everything else is a stray fragment of TIGER linework (a topology break); fragments of >=50 nodes are bridged to the
    #     nearest attachable node with a connector if the gap is <= 5 km, otherwise ignored. ---
    sizes = np.bincount(comp); main = int(sizes.argmax())
    lonlat = gpd.GeoSeries(gpd.points_from_xy(nodes[:, 0], nodes[:, 1]), crs=5070).to_crs(4326)
    cx = pd.DataFrame({"comp": comp, "lon": lonlat.x.values, "lat": lonlat.y.values}).groupby("comp").mean()
    akhi = (cx.lon < -130) | (cx.lat < 23)
    eligible = np.zeros(len(sizes), bool); eligible[main] = True; eligible[(sizes >= 100) & akhi.reindex(range(len(sizes))).fillna(False).values] = True
    etree = cKDTree(nodes[eligible[comp]]); eidx = np.where(eligible[comp])[0]
    bridged, bu, bv, bmi = [], [], [], []
    for c in np.where((~eligible) & (sizes >= 50))[0]:
        members = np.where(comp == c)[0]; d, i = etree.query(nodes[members]); k = int(d.argmin())
        if d[k] <= 5000: bu.append(int(members[k])); bv.append(int(eidx[i[k]])); bmi.append(float(d[k]) * M2MI); bridged.append((int(c), int(sizes[c]), round(float(d[k]))))
    log["fragments_bridged"] = {"n": len(bridged), "detail(component,nodes,gap_m)": bridged[:40], "fragments_ge50_not_bridged": int(((~eligible) & (sizes >= 50)).sum() - len(bridged))}
    eu = np.concatenate([eu, np.array(bu, np.int64)]); ev = np.concatenate([ev, np.array(bv, np.int64)])
    emi = np.concatenate([emi, np.array(bmi)]); ehr = np.concatenate([ehr, np.array(bmi) / 25.0])
    for c, _, _ in bridged: eligible[c] = True
    attach_ok = eligible[comp]; tree = cKDTree(nodes[attach_ok]); aidx = np.where(attach_ok)[0]
    log["attachable_nodes_share"] = round(float(attach_ok.mean()), 4)
    MAX_ACCESS_MI = 30.0  # a point more than 30 straight-line miles from any primary/secondary road is "off the road network"
    cent = pd.read_csv(REF / "county_centroids.csv", dtype={"county_fips": str, "state_fips": str})
    cm = pd.read_csv(OUT / "county_metrics.csv", dtype={"county_fips": str, "state_fips": str}).set_index("county_fips")
    nci = config.nci_targets()
    tr = pd.read_csv(REF / "tracts_us.csv", dtype={"tract": str, "county_fips": str})
    # --- county and NCI nodes appended to the graph with access edges ---
    cxy = to5070(cent.lon.values, cent.lat.values); cd, ci = tree.query(cxy); ci = aidx[ci]
    nxy = to5070(nci.lon.values, nci.lat.values); nd, ni = tree.query(nxy); ni = aidx[ni]
    # Islands with no road to the mainland (road_islands.py, built by build_road_islands.py): their tracts and counties are taken off the
    # graph. Before December 2026 the straight access leg joined them to a mainland highway across the water.
    from road_islands import Islands
    isl = Islands(); t_island = isl.tracts(tr.tract.values) != ""; c_island = isl.counties(cent.county_fips.values, tr) != ""
    c_far = cd * M2MI > MAX_ACCESS_MI; c_off = c_far | c_island; cd = np.where(c_off, 1e9, cd)  # off-network county centres: access edge effectively infinite
    log["islands_without_a_road"] = {"tracts": int(t_island.sum()), "pop55": int(tr.pop55.values[t_island].sum()), "counties": [f"{r.county_name} ({r.state_fips})" for r, o in zip(cent.itertuples(), c_island) if o]}
    log["counties_off_road_network_gt30mi"] = [f"{r.county_name} ({r.state_fips})" for r, o in zip(cent.itertuples(), c_far) if o]
    nc, nn = len(cent), len(nci)
    c_node = np.arange(n, n + nc); n_node = np.arange(n + nc, n + nc + nn); N = n + nc + nn
    au = np.concatenate([eu, c_node, n_node]); av = np.concatenate([ev, ci, ni])
    ami = np.concatenate([emi, cd * M2MI, nd * M2MI]); ahr = np.concatenate([ehr, cd * M2MI / SPEED_ACCESS, nd * M2MI / SPEED_ACCESS])
    A = sparse.coo_matrix((np.concatenate([ami, ami]), (np.concatenate([au, av]), np.concatenate([av, au]))), shape=(N, N)).tocsr()
    H = sparse.coo_matrix((np.concatenate([ahr, ahr]), (np.concatenate([au, av]), np.concatenate([av, au]))), shape=(N, N)).tocsr()
    from scipy.sparse.csgraph import connected_components as _cc
    _, comp_ext = _cc(A, directed=False); comp = comp_ext[:n]
    log["county_access_mi"] = {"median": round(float(np.median(cd) * M2MI), 2), "p90": round(float(np.percentile(cd, 90) * M2MI), 2), "max": round(float(cd.max() * M2MI), 1)}
    # --- tracts as leaves ---
    txy = to5070(tr.lon.values, tr.lat.values); td, ti = tree.query(txy); ti = aidx[ti]; t_acc = td * M2MI
    t_off = t_acc > MAX_ACCESS_MI; t_acc = np.where(t_off | t_island, np.inf, t_acc)
    log["tracts_off_road_network_gt30mi"] = {"n": int(t_off.sum()), "pop55": int(tr.pop55.values[t_off].sum()), "of_which_alaska": int((t_off & (tr.county_fips.str[:2] == "02").values).sum())}
    log["tract_access_mi"] = {"median": round(float(np.median(t_acc)), 2), "p90": round(float(np.percentile(t_acc, 90)), 2), "max": round(float(t_acc.max()), 1)}
    fips = cent.county_fips.values; trials = cm.reindex(fips).trials_in_county.fillna(0).astype(int).values
    broad_src = c_node[trials >= BRD]; lim_src = c_node[trials >= LIM]; trial_src_mask = trials > 0

    def hours_along_tree(dist, pred, sources_idx):
        """Drive hours along the shortest-mile tree returned by dijkstra(min_only=True, return_predecessors=True)."""
        order = np.argsort(dist); order = order[np.isfinite(dist[order])]
        hr = np.full(N, np.inf); hr[sources_idx] = 0.0
        p = pred[order]; ok = p >= 0
        o, p = order[ok], p[ok]
        eh = np.asarray(H[p, o]).ravel()
        hr_list = hr  # sequential accumulation in distance order (a parent is always processed before its children)
        for k in range(len(o)):
            hr_list[o[k]] = hr_list[p[k]] + eh[k]
        return hr

    def nearest(sources, label):
        dist, pred, src = dijkstra(A, directed=False, indices=sources, min_only=True, return_predecessors=True)
        hr = hours_along_tree(dist, pred, sources)
        print(f"  {label}: {len(sources)} sources, {time.time()-t0:.0f}s", flush=True)
        return dist, hr, src

    Db, Hb, Sb = nearest(broad_src, "broad menu"); Dl, Hl, Sl = nearest(lim_src, "limited menu"); Dn, Hn, Sn = nearest(n_node, "NCI centers")
    # --- every county's road miles to every NCI location, for the next-nearest centers (the county card's "+2 more"; batches of 8 sources, as the pools below) ---
    NCI_NEXT = 2   # centers listed after the nearest one
    dn_all = np.full((nn, nc), np.inf, dtype=np.float32)
    for b0 in range(0, nn, 8):
        D = dijkstra(A, directed=False, indices=n_node[b0:b0 + 8], min_only=False); dn_all[b0:b0 + 8] = D[:, c_node].astype(np.float32); del D
    dn_all[:, c_off] = np.inf   # off-network county centres have no road distance at all
    nci_rank = np.argsort(dn_all, axis=0, kind="stable")   # per county: NCI rows in distance order
    print(f"  NCI centers, all pairs: {nn} sources x {nc} counties, {time.time()-t0:.0f}s", flush=True)
    cname = {c: (r.county_name if str(r.state_fips).zfill(2) == "11" else f"{r.county_name}, {r.state_name}") for c, r in zip(c_node, cent.itertuples())}; nname = dict(zip(n_node, nci.name))   # "District of Columbia", not "District of Columbia, District of Columbia"; only DC: Oklahoma County, Oklahoma and New York County, New York keep their state (until October 2026 the name test dropped it for 139 counties' nearest broad menu)

    def county_row(k):
        node = c_node[k]; f = fips[k]; r = {"county_fips": f, "county_name": cent.county_name.iat[k], "state_fips": cent.state_fips.iat[k], "trials_in_county": int(trials[k]),
                                          "access_mi": round(float(cd[k] * M2MI), 1) if not c_off[k] else NOROAD, "on_main_network": int(comp_ext[node] == np.bincount(comp).argmax() and not c_island[k])}
        for lab, D, Hh, S, thr, names in (("broad", Db, Hb, Sb, BRD, cname), ("limited", Dl, Hl, Sl, LIM, cname), ("nci", Dn, Hn, Sn, None, nname)):
            if thr is not None and trials[k] >= thr:
                r[f"nearest_{lab}"] = cname[node]; r[f"road_mi_{lab}"] = 0.0; r[f"drive_hr_{lab}"] = 0.0; continue
            d = D[node] if not c_off[k] else np.inf  # off-network centres have no road distance at all
            if np.isfinite(d): r[f"nearest_{lab}"] = names[int(S[node])]; r[f"road_mi_{lab}"] = round(float(d), 1); r[f"drive_hr_{lab}"] = round(float(Hh[node]), 2)
            else: r[f"nearest_{lab}"] = "OFF ROAD NETWORK (>30 mi from a primary/secondary road)" if c_far[k] else "NO ROAD CONNECTION (island / disconnected network)"; r[f"road_mi_{lab}"] = NOROAD; r[f"drive_hr_{lab}"] = NOROAD
        # the next-nearest NCI centers after the nearest one above (same distances; the first of the all-pairs ranking is the nearest, checked in the log)
        for j in range(1, NCI_NEXT + 1):
            i = int(nci_rank[j, k]); d = float(dn_all[i, k])
            r[f"nci_next{j}_name"] = nci.name.iat[i] if np.isfinite(d) else ""; r[f"nci_next{j}_road_mi"] = round(d, 1) if np.isfinite(d) else NOROAD
        r["straightline_x1_2_broad"] = round(float(cm.loc[f, "dist_to_broad_mi"]), 1); r["straightline_x1_2_limited"] = round(float(cm.loc[f, "dist_to_limited_mi"]), 1)
        r["straightline_x1_2_nci"] = round(float(cm.loc[f, "dist_to_nci_mi"]), 1); r["straightline_nearest_nci"] = cm.loc[f, "nearest_nci"]
        return r
    rd = pd.DataFrame([county_row(k) for k in range(nc)]); rd.to_csv(OUT / "county_road_distances.csv", index=False)
    # the all-pairs ranking must agree with the single-source nearest: same center (or an equal distance) and the same miles
    first = dn_all[nci_rank[0], np.arange(nc)]; routed = np.isfinite(rd.road_mi_nci.values) & (rd.road_mi_nci.values < NOROAD)
    log["nci_next"] = {"listed": NCI_NEXT, "max_abs_mi_diff_first_vs_nearest": round(float(np.abs(first[routed] - rd.road_mi_nci.values[routed]).max()), 2) if routed.any() else None,
                       "first_name_differs": int(sum(nci.name.iat[int(nci_rank[0, k])] != rd.nearest_nci.iat[k] and abs(first[k] - rd.road_mi_nci.iat[k]) > 0.05 for k in np.where(routed)[0])),
                       "counties_with_next1": int((rd.nci_next1_road_mi < NOROAD).sum()), "counties_with_next2": int((rd.nci_next2_road_mi < NOROAD).sum())}
    unr = rd[(rd.road_mi_broad >= NOROAD) | (rd.road_mi_limited >= NOROAD) | (rd.road_mi_nci >= NOROAD)]
    log["counties_no_road_route"] = {"n": len(unr), "broad": int((rd.road_mi_broad >= NOROAD).sum()), "limited": int((rd.road_mi_limited >= NOROAD).sum()), "nci": int((rd.road_mi_nci >= NOROAD).sum()),
                                     "list": [f"{r.county_name} ({r.state_fips})" for r in unr.itertuples()]}
    # --- tract-level nearest distances (leaf = nearest node + access) ---
    tb, tl, tn = Db[ti] + t_acc, Dl[ti] + t_acc, Dn[ti] + t_acc
    tb_hr, tl_hr, tn_hr = Hb[ti] + t_acc / SPEED_ACCESS, Hl[ti] + t_acc / SPEED_ACCESS, Hn[ti] + t_acc / SPEED_ACCESS
    t_own = cm.reindex(tr.county_fips).trials_in_county.fillna(0).astype(int).values
    own_b, own_l = (t_own >= BRD) & ~t_island, (t_own >= LIM) & ~t_island   # an island tract of a menu county (Vashon in King County) has no road to the menu
    tb[own_b] = 0; tl[own_l] = 0; tb_hr[own_b] = 0; tl_hr[own_l] = 0  # a tract in a menu county is at the menu
    tb_src = np.where(np.isfinite(tb), Sb[ti], -1); tl_src = np.where(np.isfinite(tl), Sl[ti], -1); tn_src = np.where(np.isfinite(tn), Sn[ti], -1)
    # --- per-trial-county limited Dijkstra: county-county and county-tract pairs within 120 road-miles ---
    src_idx = np.where(trial_src_mask)[0]; pairs_c, pairs_t = [], []
    B = 8; cutoff = 120.0 + float(t_acc[np.isfinite(t_acc)].max()) + 0.01; import resource, gc
    for b0 in range(0, len(src_idx), B):
        idx = src_idx[b0:b0 + B]
        D = dijkstra(A, directed=False, indices=c_node[idx], min_only=False, limit=cutoff)
        dc = D[:, c_node].astype(np.float32); dt = D[:, ti].astype(np.float32); del D; gc.collect()
        ok = dc <= 120.0; s_i, c_i = np.where(ok); pairs_c.append((idx[s_i].astype(np.int32), c_i.astype(np.int32), dc[ok]))
        dt += t_acc[None, :].astype(np.float32); ok = dt <= 120.0; s_i, t_i = np.where(ok); pairs_t.append((idx[s_i].astype(np.int32), t_i.astype(np.int32), dt[ok]))
        del dc, dt, ok
        if (b0 // B) % 10 == 0: print(f"  pools batch {b0//B+1}/{(len(src_idx)+B-1)//B}, {time.time()-t0:.0f}s, peak RSS {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024:.0f} MB", flush=True)
    pairs_c = np.column_stack([np.concatenate([p[i] for p in pairs_c]) for i in range(3)]); pairs_t = np.column_stack([np.concatenate([p[i] for p in pairs_t]) for i in range(3)])
    # a county is within 0 miles of itself
    pc = pd.DataFrame({"trial_county_fips": fips[pairs_c[:, 0].astype(int)], "county_fips": fips[pairs_c[:, 1].astype(int)], "road_mi": np.round(pairs_c[:, 2], 1)})
    pc.loc[pc.trial_county_fips == pc.county_fips, "road_mi"] = 0.0
    pc.to_csv(OUT / "county_pairs_within_120rdmi.csv", index=False)
    # --- every county to every county within 60 road-miles (county_pairs_all_within_60rdmi.csv) ---
    # The pairs above start only from counties with a trial site, which is all the trial counts need. build_oncologists.py used them to
    # count the oncologists within 60 road-miles of a county, so an oncologist in a nearby county without a trial site was never
    # counted: Miller County AR showed 0 within reach while Bowie County TX (Texarkana, next door, no trial site) lists 7 (accuracy
    # check of 8 Dec 2026). The same distances, from the counties the loop above did not start from; a county is 0 miles from itself.
    rest = np.where(~trial_src_mask)[0]; near_c = [(pairs_c[:, 0].astype(np.int32), pairs_c[:, 1].astype(np.int32), pairs_c[:, 2].astype(np.float32))]
    for b0 in range(0, len(rest), B):
        idx = rest[b0:b0 + B]
        D = dijkstra(A, directed=False, indices=c_node[idx], min_only=False, limit=NEAR_ALL_MI + 0.06)
        dc = D[:, c_node].astype(np.float32); del D
        ok = dc <= NEAR_ALL_MI + 0.05; s_i, c_i = np.where(ok); near_c.append((idx[s_i].astype(np.int32), c_i.astype(np.int32), dc[ok])); del dc, ok
    na, nb, nd = (np.concatenate([p[i] for p in near_c]) for i in range(3)); nd = np.round(nd.astype(np.float64), 1); keep = nd <= NEAR_ALL_MI   # rounded as the file above is, then cut: the same pairs from either end
    pa = pd.DataFrame({"county_fips": fips[na[keep]], "near_county_fips": fips[nb[keep]], "road_mi": nd[keep]})
    own_all = pd.DataFrame({"county_fips": fips, "near_county_fips": fips, "road_mi": 0.0})   # every county, an island or off-network one too
    pa = pd.concat([pa[pa.county_fips != pa.near_county_fips], own_all], ignore_index=True).sort_values(["county_fips", "road_mi", "near_county_fips"])
    pa.to_csv(OUT / "county_pairs_all_within_60rdmi.csv", index=False)
    log["county_pairs_all_within_60rdmi"] = {"pairs": int(len(pa)), "sources_without_a_trial_site": int(len(rest)), "seconds": round(time.time() - t0)}
    print(f"  every county within {NEAR_ALL_MI:.0f} road-miles of every county: {len(pa):,} pairs, {time.time()-t0:.0f}s", flush=True)
    pt_src = pairs_t[:, 0].astype(np.int32); pt_t = pairs_t[:, 1].astype(np.int32); pt_mi = pairs_t[:, 2].astype(np.float32)
    own = (t_own > 0) & ~t_island; own_src = pd.Series(np.arange(nc), index=fips).reindex(tr.county_fips).values  # tract's own county index
    own_pairs = np.column_stack([own_src[own], np.where(own)[0], np.zeros(own.sum())])
    pt_src = np.concatenate([pt_src, own_pairs[:, 0].astype(np.int32)]); pt_t = np.concatenate([pt_t, own_pairs[:, 1].astype(np.int32)]); pt_mi = np.concatenate([pt_mi, own_pairs[:, 2].astype(np.float32)])
    np.savez_compressed(ROADS / "route_cache.npz", tract=tr.tract.values.astype(str), tract_county=tr.county_fips.values.astype(str), county_fips=fips.astype(str),
                        t_broad=tb, t_lim=tl, t_nci=tn, t_broad_hr=tb_hr, t_lim_hr=tl_hr, t_nci_hr=tn_hr,
                        t_broad_src=np.where(tb_src >= 0, tb_src - n, -1), t_lim_src=np.where(tl_src >= 0, tl_src - n, -1), t_nci_src=np.where(tn_src >= 0, tn_src - n - nc, -1),
                        t_component=np.where(t_island, -1, comp_ext[ti]), t_island=t_island, t_access_mi=np.where(np.isfinite(t_acc), t_acc, NOROAD), t_off_network=t_off, pt_src=pt_src, pt_t=pt_t, pt_mi=pt_mi, main_component=np.bincount(comp).argmax())
    log["tracts"] = len(tr); log["tract_no_road_route"] = {"broad": int((~np.isfinite(tb)).sum()), "limited": int((~np.isfinite(tl)).sum()), "nci": int((~np.isfinite(tn)).sum()),
                                                            "pop55_no_route_to_broad": int(tr.pop55.values[~np.isfinite(tb)].sum())}
    log["tract_pairs_within_120rdmi"] = int(len(pt_src)); log["county_pairs_within_120rdmi"] = int(len(pc))
    # --- router validation on published city pairs ---
    val = []; k_of = {f: k for k, f in enumerate(fips)}
    for a, fa, b, fb, pub in VALIDATION:
        D = dijkstra(A, directed=False, indices=[c_node[k_of[fa]]], min_only=True); mi = float(D[c_node[k_of[fb]]])
        val.append({"from": a, "to": b, "published_road_mi": pub, "network_mi": round(mi) if np.isfinite(mi) else None, "pct_diff": round(100 * (mi - pub) / pub, 1) if np.isfinite(mi) else None})
    vdf = pd.DataFrame(val); vdf.to_csv(OUT / "road_validation.csv", index=False)
    log["router_validation"] = {"pairs": len(vdf), "mean_abs_pct_diff": round(float(vdf.pct_diff.abs().mean()), 1), "max_abs_pct_diff": round(float(vdf.pct_diff.abs().max()), 1),
                                "unroutable_pairs": int(vdf.network_mi.isna().sum())}
    # --- local checks: short trips and water crossings (see LOCAL_CHECKS) ---
    loc = []
    for name, pa, pb, real, kind in LOCAL_CHECKS:
        xa = to5070(np.array([pa[1]]), np.array([pa[0]])); xb = to5070(np.array([pb[1]]), np.array([pb[0]])); da, ia = tree.query(xa); db, ib = tree.query(xb)
        D = dijkstra(A, directed=False, indices=[int(aidx[ia[0]])], min_only=True); mi = float(D[int(aidx[ib[0]])] + (da[0] + db[0]) * M2MI)
        ok = bool(np.isfinite(mi) and (mi <= LOCAL_LAND_MAX(real) if kind == "land" else mi >= LOCAL_WATER_MIN(real)))
        loc.append({"route": name, "kind": kind, "approx_driving_mi": real, "network_mi": round(mi, 1) if np.isfinite(mi) else None,
                    "limit": (f"at most {LOCAL_LAND_MAX(real):g}" if kind == "land" else f"at least {LOCAL_WATER_MIN(real):g}"), "ok": int(ok)})
    ldf = pd.DataFrame(loc); ldf.to_csv(OUT / "road_local_checks.csv", index=False)
    log["local_checks"] = {"routes": len(ldf), "land": int((ldf.kind == "land").sum()), "water": int((ldf.kind == "water").sum()), "failed": int((ldf.ok == 0).sum()),
                           "failed_routes": ldf.loc[ldf.ok == 0, "route"].tolist()}
    gs = json.load(open(ROADS / "graph_stats.json")); log["graph"] = {k: gs.get(k) for k in ("graph_version", "nodes", "edges", "densify_m", "connector_radius_m", "dead_end_bridges", "bridge_radius_m", "largest_component_share", "note")}
    okm = (rd.road_mi_broad > 0) & (rd.road_mi_broad < NOROAD); ratio = rd.road_mi_broad[okm] / (rd.straightline_x1_2_broad[okm] / config.ROAD_FACTOR)
    log["road_over_straightline_ratio_broad"] = {"median": round(float(ratio.median()), 3), "p10": round(float(ratio.quantile(.1)), 3), "p90": round(float(ratio.quantile(.9)), 3),
                                                 "counties_where_x1_2_underestimated": int((ratio > config.ROAD_FACTOR).sum()), "counties_compared": int(okm.sum())}
    log["seconds"] = round(time.time() - t0)
    json.dump(log, open(OUT / "route_log.json", "w"), indent=2); print(json.dumps(log, indent=1)); print(vdf.to_string(index=False)); print(ldf.to_string(index=False))


if __name__ == "__main__":
    main()
