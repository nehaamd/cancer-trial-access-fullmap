"""Islands with no road to the mainland: the neighbourhoods and places a ferry is the only way out of.

The routing (route_sites_us.py, route_us.py) joins every tract point to the nearest node of the highway graph within 30 straight-line
miles and adds that straight leg to the road distance. Nothing in that step knows about water. An island that has no highway of its
own (Nantucket, Martha's Vineyard, the San Juan Islands, Vashon, Santa Catalina) is therefore joined straight across the water to a
mainland highway and scored as if one could drive off it, while a place where the only short way is a ferry and the road goes the
long way round (south Whidbey, the New York shore of Lake Champlain) is scored by the road. The project's rule is road distance with
no ferries; this script makes the first case follow it.

Rule: a tract counts as joined to the road network only if a road joins it. Tested with the Census Bureau's full road files
(TIGER/Line "All Roads", every local street and bridge), which the highway graph leaves out:
  1. CANDIDATES. Tracts whose straight leg to the highway graph crosses open water (more than WATER_MI outside every county polygon
     of the cartographic boundary file, which is clipped to the shoreline). Every other tract's leg stays on land and is left alone.
  2. LOCAL ROADS. The All Roads files of the candidates' counties and of every county within NEIGHBOUR_MI of a candidate, vehicle
     classes only (DRIVABLE; footpaths, stairways, bike and bridle paths are left out). Lines are joined where they share a vertex
     (1 m grid), so a bridge joins the island to the shore and a ferry, which is not a road, does not.
  3. TEST. A local road component is "joined to the mainland" if it contains a primary or secondary road (S1100, S1200) lying on the
     highway graph's own network: within MAJOR_M of a node of an attachable component that was not itself joined by a gap bridge
     (tier4_covering.prepare_graph). A candidate tract is CUT OFF when its own boundary (Census cartographic tract file) holds roads
     and none of them belongs to a joined component. The tract's whole boundary is used, not its internal point: the point of a
     mainland tract can fall on an uninhabited island that the tract takes in (Fire Island off Anchorage, Protection Island and
     McNeil Island in Washington). A tract with roads on both sides (Washington Island and the tip of the Door Peninsula) stays
     joined and is listed in the log as mixed; a tract with no road inside it is left as it is.
  4. ISLANDS. Every candidate tract that is not joined is listed with its island (the local road component of its nearest road).
     Each island's footprint (its roads, buffered by FOOTPRINT_MI) is written too, so the weekly routing can tell which site points
     and county centres lie on it.

Known answers (run with --check): the script stops unless these come out as stated, so a missing bridge segment or a broken
download cannot pass silently. Cut off: Nantucket, Martha's Vineyard, Vashon Island, the San Juan Islands, Santa Catalina.
Joined: Galveston Island, Key West, north Whidbey Island (Deception Pass bridge), Bainbridge Island (Agate Pass bridge).

Rebuilt yearly with the road graph (build_roads_us.py), not weekly: the weekly refresh reads the two outputs.
Outputs: data/ref/road_islands_tracts.csv, data/ref/road_islands.geojson, data/ref/road_islands_candidates.csv (every candidate
         and its result), data/ref/road_islands_log.json
Inputs: data/roads/graph_us.npz, data/ref/tracts_us.csv, data/geo/cb.zip; All Roads files are cached in data/geo/allroads/.
"""
import argparse, json, sys, time
from pathlib import Path
import numpy as np, pandas as pd, requests
import geopandas as gpd, shapely
from scipy import sparse
from scipy.spatial import cKDTree
from scipy.sparse.csgraph import connected_components
from tier4_covering import to5070

REF, ROADS, GEO = Path("data/ref"), Path("data/roads"), Path("data/geo")
CACHE = GEO / "allroads"
ALLROADS = "https://www2.census.gov/geo/tiger/TIGER2025/ROADS/tl_2025_{fips}_roads.zip"
CT_REGIONS = [f"091{i}0" for i in range(1, 10)]   # Connecticut's All Roads files are by planning region since 2022, not by county
M2MI = 1 / 1609.344; MI = 1609.344
WATER_MI = 0.05            # a leg with more open water than this is a candidate
NEIGHBOUR_MI = 15.0        # counties this close to a candidate tract are read too, so a bridge's far end is in the graph
MAJOR_M = 100.0            # a primary/secondary road vertex this close to a highway-graph node lies on that road
LOCAL_RADIUS_MI = 0.25     # a tract is joined if any road this close to its point is joined to the mainland
NEAREST_MI = 5.0           # ... or, with no joined road that close, if the nearest road within this distance is
FOOTPRINT_MI = 0.3         # an island's footprint: its roads buffered by this
JOINED_SHARE_MAX = 0.0     # a tract is cut off when no more than this share of the road vertices inside it is joined
MIXED_MIN = 0.10           # a joined tract with at least this share of its road vertices not joined is listed as mixed
TRACTS = "https://www2.census.gov/geo/tiger/GENZ2023/shp/cb_2023_us_tract_500k.zip"
GRID_M = 1.0               # vertices on this grid are the same point
DRIVABLE = {"S1100", "S1200", "S1400", "S1500", "S1630", "S1640", "S1730", "S1740", "S1780"}
MAJOR = {"S1100", "S1200"}
MAX_ACCESS_MI = 30.0       # route_sites_us.py: a tract farther than this from the highway graph is off the network anyway
KNOWN = {   # (lat, lon) of a point on the place, and whether the place must come out cut off
    "Nantucket, MA": ((41.2835, -70.0995), True),
    "Martha's Vineyard (Edgartown), MA": ((41.3890, -70.5134), True),
    "Vashon Island, WA": ((47.4473, -122.4598), True),
    "Friday Harbor, San Juan Island, WA": ((48.5343, -123.0171), True),
    "Avalon, Santa Catalina Island, CA": ((33.3428, -118.3278), True),
    "Galveston Island, TX": ((29.2830, -94.8250), False),
    "Key West, FL": ((24.5600, -81.7800), False),
    "Oak Harbor, north Whidbey Island, WA": ((48.2930, -122.6430), False),
    "Bainbridge Island, WA": ((47.6262, -122.5212), False),
}


def natural_graph():
    """Highway-graph nodes of the attachable components that are joined without a gap bridge (tier4_covering.prepare_graph)."""
    z = np.load(ROADS / "graph_us.npz"); nodes = z["nodes"]; comp = z["comp"]
    sizes = np.bincount(comp); main = int(sizes.argmax())
    ll = gpd.GeoSeries(gpd.points_from_xy(nodes[:, 0], nodes[:, 1]), crs=5070).to_crs(4326)
    cx = pd.DataFrame({"comp": comp, "lon": ll.x.values, "lat": ll.y.values}).groupby("comp").mean(); akhi = (cx.lon < -130) | (cx.lat < 23)
    nat = np.zeros(len(sizes), bool); nat[main] = True; nat[(sizes >= 100) & akhi.reindex(range(len(sizes))).fillna(False).values] = True
    # the attachable set used for tracts includes fragments of >= 50 nodes joined by a gap bridge of up to 5 km (prepare_graph)
    att = nat.copy(); etree = cKDTree(nodes[nat[comp]])
    for c in np.where((~nat) & (sizes >= 50))[0]:
        m = np.where(comp == c)[0]
        if etree.query(nodes[m])[0].min() <= 5000: att[c] = True
    return nodes, comp, nat, att


def fetch_tracts():
    p = GEO / "tracts_500k.zip"
    if not p.exists() or p.stat().st_size == 0:
        r = requests.get(TRACTS, timeout=600); r.raise_for_status(); p.write_bytes(r.content)
    return p


def water_on_legs(a, b, polys, tree):
    out = np.zeros(len(a))
    for k, s in enumerate(shapely.linestrings(np.stack([a, b], 1))):
        idx = tree.query(s, predicate="intersects")
        out[k] = (s.difference(shapely.union_all(polys[idx])).length if len(idx) else s.length) * M2MI
    return out


def fetch(fips):
    CACHE.mkdir(parents=True, exist_ok=True); p = CACHE / f"tl_2025_{fips}_roads.zip"
    if not p.exists() or p.stat().st_size == 0:
        r = requests.get(ALLROADS.format(fips=fips), timeout=300); r.raise_for_status(); p.write_bytes(r.content)
    return p


def _key(xy):
    k = np.round(xy / GRID_M).astype(np.int64) + 10_000_000
    return k[:, 0] * 20_000_001 + k[:, 1]


def read_county(f, want=None):
    """One All Roads file: its vertices on a 1 m grid, the road components within the file, which of them hold a primary or
    secondary road on the highway graph's natural network, and the keys of every line end (lines of neighbouring files meet at
    line ends). With want (a set of component numbers), also the lines of those components."""
    g = gpd.read_file(f"zip://{f}", columns=["MTFCC"]); g = g[g.MTFCC.isin(DRIVABLE)].to_crs(5070)
    if g.empty: return None
    geoms = shapely.get_parts(g.geometry.values); mt = np.repeat(g.MTFCC.values, shapely.get_num_geometries(g.geometry.values))
    xy, li = shapely.get_coordinates(geoms, return_index=True); key = _key(xy)
    uk, first, inv = np.unique(key, return_index=True, return_inverse=True); n = len(uk); uxy = np.round(xy[first] / GRID_M) * GRID_M
    same = np.where(li[1:] == li[:-1])[0]
    ncomp, comp = connected_components(sparse.coo_matrix((np.ones(len(same), np.int8), (inv[same], inv[same + 1])), shape=(n, n)), directed=False)
    maj = np.zeros(n, bool); maj[inv[np.isin(mt[li], list(MAJOR))]] = True
    joined = np.zeros(ncomp, bool)
    if maj.any():
        d, _ = _NAT.query(uxy[maj], distance_upper_bound=MAJOR_M); joined[comp[maj][np.isfinite(d)]] = True
    ends = np.r_[0, np.where(li[1:] != li[:-1])[0], np.where(li[1:] != li[:-1])[0] + 1, len(li) - 1]
    out = {"ncomp": ncomp, "joined": joined, "end_key": key[ends], "end_comp": comp[inv[ends]].astype(np.int64)}
    # the query points near this file: every component within LOCAL_RADIUS_MI, and the nearest road within NEAREST_MI
    lo, hi = uxy.min(0) - NEAREST_MI * MI, uxy.max(0) + NEAREST_MI * MI
    q = np.where(((_Q >= lo) & (_Q <= hi)).all(1))[0]; hits = []
    if len(q):
        t = cKDTree(uxy); dd, ii = t.query(_Q[q], distance_upper_bound=NEAREST_MI * MI)
        for k, d_, i_, ball in zip(q, dd, ii, t.query_ball_point(_Q[q], LOCAL_RADIUS_MI * MI)):
            if np.isfinite(d_): hits.append((int(k), float(d_) * M2MI, int(comp[i_]), sorted({int(c) for c in comp[ball]})))
    out["hits"] = hits
    # road vertices inside each candidate tract's own boundary, by component
    inside = []
    if _TP is not None:
        b = shapely.bounds(_TP); near = np.where((b[:, 2] >= uxy[:, 0].min()) & (b[:, 0] <= uxy[:, 0].max()) & (b[:, 3] >= uxy[:, 1].min()) & (b[:, 1] <= uxy[:, 1].max()))[0]
        for k in near:
            m = (uxy[:, 0] >= b[k, 0]) & (uxy[:, 0] <= b[k, 2]) & (uxy[:, 1] >= b[k, 1]) & (uxy[:, 1] <= b[k, 3])
            if not m.any(): continue
            idx = np.where(m)[0]; idx = idx[shapely.contains_xy(_TP[k], uxy[idx, 0], uxy[idx, 1])]
            if len(idx):
                cs, n_ = np.unique(comp[idx], return_counts=True); inside.append((int(k), cs.astype(np.int64), n_.astype(np.int64)))
    out["inside"] = inside
    if want is not None:
        keep = np.unique(li[np.isin(comp[inv], list(want))]); out["lines"] = shapely.to_wkb(geoms[keep]); out["line_comp"] = comp[inv[np.searchsorted(li, keep)]]
    return out


def _job(args): return args[0], read_county(*args[1:])


def main():
    global _NAT, _Q, _TP
    _TP = None
    ap = argparse.ArgumentParser(); ap.add_argument("--check", action="store_true", help="stop unless the known places come out right")
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args(); t0 = time.time(); log = {}
    nodes, gcomp, nat, att = natural_graph()
    _NAT = cKDTree(nodes[nat[gcomp]]); att_idx = np.where(att[gcomp])[0]; att_tree = cKDTree(nodes[att_idx])
    tr = pd.read_csv(REF / "tracts_us.csv", dtype={"tract": str, "county_fips": str})
    txy = to5070(tr.lon.values, tr.lat.values); td, ti = att_tree.query(txy); ti = att_idx[ti]; on_net = td * M2MI <= MAX_ACCESS_MI
    land = gpd.read_file(f"zip://{GEO / 'cb.zip'}")[["GEOID", "geometry"]].to_crs(5070); polys = land.geometry.values; ptree = shapely.STRtree(polys)
    water = np.zeros(len(tr)); water[on_net] = water_on_legs(txy[on_net], nodes[ti[on_net]], polys, ptree)
    cand = np.where(water > WATER_MI)[0]
    kxy = to5070(np.array([v[0][1] for v in KNOWN.values()]), np.array([v[0][0] for v in KNOWN.values()]))
    _Q = np.vstack([txy[cand], kxy])                                           # the known places are tested whatever their legs
    # each candidate tract's boundary (cartographic file, clipped to the shoreline). Connecticut's tracts were renumbered in 2022 and
    # tracts_us.csv keeps the older numbers, so a tract with no boundary under its own number takes the one its point lies in.
    tp = gpd.read_file(f"zip://{fetch_tracts()}", columns=["GEOID"]).to_crs(5070); by_id = dict(zip(tp.GEOID, tp.geometry.values)); tpt = shapely.STRtree(tp.geometry.values)
    polys_c = []
    for i in cand:
        g_ = by_id.get(tr.tract[i])
        if g_ is None and tr.pop55[i] > 0:
            h = tpt.query(shapely.points(txy[i]), predicate="within"); g_ = tp.geometry.values[h[0]] if len(h) else None
        polys_c.append(g_ if g_ is not None else shapely.Polygon())
    _TP = np.array(polys_c, dtype=object); has_poly = np.array([not g_.is_empty for g_ in polys_c]); del tp, by_id, tpt
    log["candidate_tracts"] = int(len(cand)); log["candidate_pop55"] = int(tr.pop55.values[cand].sum())
    print(f"{len(cand)} candidate tracts ({tr.pop55.values[cand].sum():,} residents 55+) {time.time()-t0:.0f}s", flush=True)
    pts = gpd.GeoSeries(gpd.points_from_xy(_Q[:, 0], _Q[:, 1]), crs=5070).buffer(NEIGHBOUR_MI * MI)
    near = gpd.sjoin(land, gpd.GeoDataFrame(geometry=pts, crs=5070), predicate="intersects").GEOID.unique()
    fips = sorted({f for f in near if not f.startswith("09")}); fips += CT_REGIONS if any(f.startswith("09") for f in near) else []
    files = [fetch(f) for f in fips]; log["all_roads_files"] = len(fips)
    del nodes, polys, ptree, land
    import multiprocessing as mp
    with mp.get_context("fork").Pool(a.workers) as pool: res = dict(pool.imap_unordered(_job, [(k, f) for k, f in enumerate(files)], chunksize=4))
    print(f"{len(files)} All Roads files read {time.time()-t0:.0f}s", flush=True)
    # one numbering of components across files, then components that share a line end are one
    off = {}; tot = 0
    for k in range(len(files)):
        if res[k] is not None: off[k] = tot; tot += res[k]["ncomp"]
    ek = np.concatenate([res[k]["end_key"] for k in off]); ec = np.concatenate([res[k]["end_comp"] + off[k] for k in off])
    o = np.argsort(ek, kind="stable"); ek, ec = ek[o], ec[o]; s_ = np.where(ek[1:] == ek[:-1])[0]
    ncc, cc = connected_components(sparse.coo_matrix((np.ones(len(s_), np.int8), (ec[s_], ec[s_ + 1])), shape=(tot, tot)), directed=False)
    joined = np.zeros(ncc, bool); joined[cc[np.concatenate([np.where(res[k]["joined"])[0] + off[k] for k in off])]] = True
    log["road_components"] = int(ncc); log["components_joined_to_the_highway_network"] = int(joined.sum())
    near_d = np.full(len(_Q), np.inf); near_c = np.full(len(_Q), -1); ball = [set() for _ in range(len(_Q))]
    for k in off:
        for q, d_, c_, cs in res[k]["hits"]:
            if d_ < near_d[q]: near_d[q] = d_; near_c[q] = cc[c_ + off[k]]
            ball[q].update(int(cc[c + off[k]]) for c in cs)

    n_in = np.zeros(len(cand), np.int64); n_join = np.zeros(len(cand), np.int64); big = [dict() for _ in range(len(cand))]
    for k in off:
        for q, cs, n_ in res[k]["inside"]:
            g_ = cc[cs + off[k]]; n_in[q] += n_.sum(); n_join[q] += n_[joined[g_]].sum()
            for c_, m_ in zip(g_, n_):
                if not joined[c_]: big[q][int(c_)] = big[q].get(int(c_), 0) + int(m_)

    def point_status(q):                                                        # True joined, False cut off, None no road near
        if any(joined[c] for c in ball[q]): return True
        return None if near_c[q] < 0 else bool(joined[near_c[q]])

    def status(q):
        """A candidate tract is cut off when its own boundary holds roads and none of them is joined to the highway network. A tract
        with roads on both sides (an island and a piece of the mainland) stays joined: where its residents live is not known here."""
        if q >= len(cand): return point_status(q)                                # the known places are points
        if n_in[q] == 0: return None
        return not (n_join[q] / n_in[q] <= JOINED_SHARE_MAX)

    bad = []
    for j, (name_, (_, cut)) in enumerate(KNOWN.items()):
        s = status(len(cand) + j); ok = (s is False) if cut else (s is True)
        print(f"  known: {name_}: {'cut off' if s is False else 'joined' if s else 'no road near'} ({'as expected' if ok else 'WRONG'})", flush=True)
        if not ok: bad.append(name_)
    log["known_answers"] = {n: ("pass" if n not in bad else "FAIL") for n in KNOWN}
    if bad and a.check: sys.exit(f"known places came out wrong: {bad}")
    st = [status(q) for q in range(len(cand))]
    share = np.where(n_in > 0, n_join / np.maximum(n_in, 1), np.nan)
    log["candidates_joined"] = int(sum(s is True for s in st)); log["candidates_no_road_in_tract"] = int(sum(s is None for s in st))
    mixed = [q for q in range(len(cand)) if st[q] is True and 0 < n_in[q] and JOINED_SHARE_MAX < share[q] < 1 - MIXED_MIN and tr.pop55[cand[q]] > 0]
    log["mixed_tracts_left_joined"] = {"rule": f"roads inside the tract are partly joined and partly not (at least {MIXED_MIN:.0%} of road vertices not joined); left as joined",
                                       "tracts": len(mixed), "pop55": int(tr.pop55.values[cand[mixed]].sum()) if mixed else 0,
                                       "list": [{"tract": tr.tract[cand[q]], "pop55": int(tr.pop55[cand[q]]), "share_of_road_vertices_joined": round(float(share[q]), 3)} for q in mixed]}
    isl = pd.DataFrame([(tr.tract[i], tr.county_fips[i], int(tr.pop55[i]), max(big[q], key=big[q].get), round(float(water[i]), 2), int(n_in[q]))
                        for q, i in enumerate(cand) if st[q] is False], columns=["tract", "county_fips", "pop55", "component", "water_mi_on_leg", "road_vertices"])
    pd.DataFrame({"tract": tr.tract.values[cand], "county_fips": tr.county_fips.values[cand], "pop55": tr.pop55.values[cand], "lat": tr.lat.values[cand], "lon": tr.lon.values[cand],
                  "water_mi_on_leg": water[cand].round(2), "road_vertices_in_tract": n_in, "share_joined": np.round(share, 4),
                  "point_on": ["joined road" if point_status(q) is True else "road not joined" if point_status(q) is False else "no road near" for q in range(len(cand))],
                  "result": ["joined" if s is True else "cut off" if s is False else "no road in tract" for s in st]}).to_csv(REF / "road_islands_candidates.csv", index=False)
    cent = pd.read_csv(REF / "county_centroids.csv", dtype={"county_fips": str}).set_index("county_fips")
    order = list(isl.groupby("component").pop55.sum().sort_values(ascending=False).index); first = isl.groupby("component").county_fips.first(); seen = {}; name = {}
    for c in order:
        f = first[c]; seen[f] = seen.get(f, 0) + 1
        name[c] = f"{cent.county_name.get(f, f)}, {cent.state_name.get(f, '')}" + (f" ({seen[f]})" if seen[f] > 1 else "")
    isl["island"] = isl.component.map(name)
    # footprints: the islands' own roads, buffered. Second read of the files that hold them.
    want = {}
    for c in order:
        for k in off:
            loc = np.where(cc[off[k]: off[k] + res[k]["ncomp"]] == c)[0]
            if len(loc): want.setdefault(k, set()).update(loc.tolist())
    del res
    with mp.get_context("fork").Pool(a.workers) as pool: res2 = dict(pool.imap_unordered(_job, [(k, files[k], w) for k, w in want.items()]))
    parts = {c: [] for c in order}
    for k, r in res2.items():
        g_ = shapely.from_wkb(r["lines"]); gc_ = cc[r["line_comp"] + off[k]]
        for c in set(gc_) & set(order): parts[c].append(g_[gc_ == c])
    feats = [{"island": name[c], "tracts": int((isl.component == c).sum()), "pop55": int(isl.pop55[isl.component == c].sum()),
              "geometry": shapely.simplify(shapely.union_all(shapely.buffer(np.concatenate(parts[c]), FOOTPRINT_MI * MI, quad_segs=4)), 60)} for c in order]
    fp = gpd.GeoDataFrame(feats, crs=5070).to_crs(4326)
    fp.geometry = shapely.set_precision(fp.geometry.values, 1e-5)
    isl = isl.drop(columns="component").sort_values(["island", "tract"])
    isl.to_csv(REF / "road_islands_tracts.csv", index=False)
    (REF / "road_islands.geojson").unlink(missing_ok=True); fp.to_file(REF / "road_islands.geojson", driver="GeoJSON")
    log.update(island_tracts=len(isl), island_pop55=int(isl.pop55.sum()), islands=fp[["island", "tracts", "pop55"]].to_dict("records"),
               parameters={"WATER_MI": WATER_MI, "NEIGHBOUR_MI": NEIGHBOUR_MI, "MAJOR_M": MAJOR_M, "LOCAL_RADIUS_MI": LOCAL_RADIUS_MI, "NEAREST_MI": NEAREST_MI, "FOOTPRINT_MI": FOOTPRINT_MI,
                           "JOINED_SHARE_MAX": JOINED_SHARE_MAX, "source": "TIGER/Line 2025 All Roads; tract boundaries cb_2023_us_tract_500k", "drivable_classes": sorted(DRIVABLE)},
               graph_version=json.load(open(ROADS / "graph_stats.json")).get("graph_version"), seconds=round(time.time() - t0))
    json.dump(log, open(REF / "road_islands_log.json", "w"), indent=1)
    print(fp[["island", "tracts", "pop55"]].to_string(index=False)); print(f"{len(isl)} tracts, {isl.pop55.sum():,} residents 55+ on islands with no road; {log['candidates_no_road_in_tract']} candidates with no road in the tract; {log['mixed_tracts_left_joined']['tracts']} mixed tracts left joined", flush=True)


if __name__ == "__main__":
    main()
