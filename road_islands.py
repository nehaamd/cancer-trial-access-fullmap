"""Islands with no road to the mainland, as the routing uses them (the lists are built by build_road_islands.py).

The highway graph joins every tract point to its nearest highway node by a straight leg of up to 30 miles, water or not. For the
tracts listed in data/ref/road_islands_tracts.csv no road makes that crossing (a ferry is the only way), so the routing scripts
take them off the graph: such a tract has a road route only to a site on its own island, measured in a straight line times
config.ROAD_FACTOR (an island has no highway in the graph to measure along). A site point that lies on one of these islands
(inside its footprint, data/ref/road_islands.geojson) is likewise reachable only from that island. A county is treated the same
way when every one of its tracts with residents is on such an island (Nantucket, Dukes and San Juan counties).

Used by route_us.py, route_sites_us.py and tier4_covering.py, so the three agree.
"""
from pathlib import Path
import numpy as np, pandas as pd
import geopandas as gpd, shapely
import config

REF = Path("data/ref")
TRACTS, FOOTPRINTS, LOG = REF / "road_islands_tracts.csv", REF / "road_islands.geojson", REF / "road_islands_log.json"
M2MI = 1 / 1609.344


class Islands:
    def __init__(self):
        for f in (TRACTS, FOOTPRINTS):
            if not f.exists(): raise FileNotFoundError(f"{f} is missing: run build_road_islands.py (it is reference data, rebuilt with the road graph)")
        t = pd.read_csv(TRACTS, dtype={"tract": str, "county_fips": str})
        self.of_tract = dict(zip(t.tract, t.island))
        fp = gpd.read_file(FOOTPRINTS).to_crs(5070)
        self.names = fp.island.values; self.geoms = fp.geometry.values; self.tree = shapely.STRtree(self.geoms)

    def tracts(self, tract_ids):
        """Island of each tract ('' where the tract is joined to the road network)."""
        return np.array([self.of_tract.get(t, "") for t in tract_ids], dtype=object)

    def points(self, xy5070):
        """Island whose footprint each point lies in ('' for none). xy in EPSG:5070."""
        out = np.full(len(xy5070), "", dtype=object)
        if len(xy5070):
            p, g = self.tree.query(shapely.points(xy5070), predicate="within")
            out[p] = self.names[g]
        return out

    def counties(self, county_fips, tracts):
        """Island of each county: the island of its tracts, when every tract with residents is on an island ('' otherwise).
        tracts: a frame with tract, county_fips and pop55. A county spread over several islands takes the one with most residents."""
        t = tracts[tracts.pop55 > 0].assign(island=lambda d: self.tracts(d.tract.values))
        g = t.groupby("county_fips"); all_on = g.island.apply(lambda s: (s != "").all())
        top = t[t.island != ""].groupby(["county_fips", "island"]).pop55.sum().reset_index().sort_values("pop55", ascending=False).drop_duplicates("county_fips").set_index("county_fips").island
        return np.array([top.get(f, "") if bool(all_on.get(f, False)) else "" for f in county_fips], dtype=object)

    @staticmethod
    def same_island_pairs(src_xy, src_isl, dst_xy, dst_isl, max_mi):
        """(source index, destination index, miles) for every source and destination on the same island: straight line x ROAD_FACTOR."""
        s_i, d_i, mi = [], [], []
        for isl in sorted(set(src_isl[src_isl != ""]) & set(dst_isl[dst_isl != ""])):
            s = np.where(src_isl == isl)[0]; d = np.where(dst_isl == isl)[0]
            m = np.hypot(src_xy[s, None, 0] - dst_xy[None, d, 0], src_xy[s, None, 1] - dst_xy[None, d, 1]) * M2MI * config.ROAD_FACTOR
            a, b = np.where(m <= max_mi); s_i.append(s[a]); d_i.append(d[b]); mi.append(m[a, b])
        if not s_i: return np.zeros(0, np.int32), np.zeros(0, np.int32), np.zeros(0, np.float32)
        return np.concatenate(s_i).astype(np.int32), np.concatenate(d_i).astype(np.int32), np.concatenate(mi).astype(np.float32)
