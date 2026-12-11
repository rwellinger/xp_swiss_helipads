"""Fetch all OSM buildings of a hospital campus and attach real heights.

Reads hospitals/<id>*.json ("campus": {"osm_areas": [way ids], "skip_buildings": [way ids]}),
writes hospitals/<id>.campus.json with per-building footprint, terrain_msl, roof_msl.

Roof height  = median of swissSURFACE3D (DSM) inside the footprint
Terrain      = swisstopo height service (swissALTI3D) at the footprint centroid

Usage: python fetch_campus.py hospitals/LSHI_inselspital.json [--extent-only]
"""
import json, os, sys, time, urllib.parse, urllib.request
from pathlib import Path

import numpy as np
import shapely
from pyproj import Transformer

sys.path.insert(0, str(Path(__file__).resolve().parent))
from roof_height import load_dsm, sample, to_lv95  # noqa: E402

to_wgs = Transformer.from_crs("EPSG:2056", "EPSG:4326", always_xy=True)
ROOT = Path(__file__).resolve().parent.parent
UA = {"User-Agent": "xplane-helipad-builder/0.1"}


def get_json(url, data=None):
    req = urllib.request.Request(url, data=data, headers=UA)
    return json.load(urllib.request.urlopen(req, timeout=120))


# OVERPASS_URL (e.g. a local Overpass instance) is tried first; the public mirrors after
# overpass-api.de can lag weeks behind OSM.
OVERPASS = [u for u in [os.environ.get("OVERPASS_URL")] if u] + [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter"]


def overpass(q):
    err = None
    for url in OVERPASS * 2:
        try:
            r = get_json(url, urllib.parse.urlencode({"data": q}).encode())
            print(f"  overpass {url.split('/')[2]}: data as of {r.get('osm3s', {}).get('timestamp_osm_base', '?')}")
            return r
        except Exception as ex:  # server busy / down -> next mirror
            err = ex; print(f"  overpass {url.split('/')[2]}: {ex}"); time.sleep(2)
    raise err


def inside(lat, lon, poly):
    c = False
    for i in range(len(poly)):
        (y1, x1), (y2, x2) = poly[i], poly[i - 1]
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            c = not c
    return c


def rings(rel, role="outer"):
    """Stitch the member ways of a multipolygon relation with this role into closed rings."""
    segs = [[(p["lat"], p["lon"]) for p in m["geometry"]]
            for m in rel.get("members", []) if m.get("role") == role and m.get("geometry")]
    rings = []
    while segs:
        ring = segs.pop(0)
        while ring[0] != ring[-1]:
            for i, s in enumerate(segs):
                if s[0] == ring[-1]:
                    ring += s[1:]
                elif s[-1] == ring[-1]:
                    ring += s[::-1][1:]
                else:
                    continue
                segs.pop(i)
                break
            else:
                break  # cannot close: drop
        if ring[0] == ring[-1] and len(ring) >= 4:
            rings.append(ring)
    return rings


def as_ways(els):
    """Relations -> one pseudo way per outer ring (same id/tags, geometry in way format)."""
    out = []
    for el in els:
        if el["type"] == "way":
            out.append(el)
        else:
            inner = rings(el, "inner")
            for k, ring in enumerate(rings(el)):
                holes = [h[:-1] for h in inner if inside(*h[0], ring)]  # courtyards
                out.append({"type": "way", "id": el["id"], "rel_ring": k, "holes": holes,
                            "tags": el.get("tags", {}),
                            "geometry": [{"lat": a, "lon": b} for a, b in ring]})
    return out


def campus_buildings(area_ways, cache=None):
    """OSM buildings with centroid inside the campus area(s). The raw Overpass answers are
    cached (data/osm/, not in git) so height runs do not depend on busy Overpass servers;
    pass --refresh to query again."""
    if cache and cache.exists() and "--refresh" not in sys.argv:
        c = json.loads(cache.read_text(encoding="utf-8"))
        return c["buildings"], c["areas"]
    ids = ",".join(map(str, area_ways))
    areas = overpass(f"[out:json][timeout:60];way(id:{ids});out geom;")["elements"]
    # a multipolygon's outer ring can be split into several open ways (EHSL): stitch them
    polys = rings({"members": [{"role": "outer", "geometry": a["geometry"]} for a in areas]})
    if not polys or sum(len(q) - 1 for q in polys) != sum(len(a["geometry"]) - 1 for a in areas):
        sys.exit(f"campus.osm_areas {ids}: ways do not form closed rings")
    s = min(p[0] for q in polys for p in q); n = max(p[0] for q in polys for p in q)
    w = min(p[1] for q in polys for p in q); e = max(p[1] for q in polys for p in q)
    els = as_ways(overpass(f"""[out:json][timeout:60];
(way["building"]({s},{w},{n},{e});relation["building"]["type"="multipolygon"]({s},{w},{n},{e}););
out geom;""")["elements"])  # "out geom tags" would drop relation members
    res = []
    for el in els:
        g = el["geometry"]
        cy = sum(p["lat"] for p in g) / len(g); cx = sum(p["lon"] for p in g) / len(g)
        if any(inside(cy, cx, q) for q in polys):
            res.append(el)
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"buildings": res, "areas": polys}), encoding="utf-8")
    return res, polys


def roof_tiers(vals, gx, gy, min_step=6.0, min_area=40.0):
    """Split a roof with clearly different levels (e.g. a tower on a podium).
    Returns ([(footprint_wgs, roof_msl), ...] for the high parts, mask of the low pixels)."""
    low = np.ones(vals.size, bool)
    if vals.size * 0.25 < 600:  # small building: one roof
        return [], low
    lo, hi = np.percentile(vals, [30, 90])
    if hi - lo < min_step:
        return [], low
    high = vals > (lo + hi) / 2
    h = 0.26
    g = shapely.union_all(shapely.box(gx[high] - h, gy[high] - h, gx[high] + h, gy[high] + h))
    g = g.buffer(1.0).buffer(-1.5).buffer(0.5).simplify(0.5)  # close gaps, drop slivers
    parts = []
    for p in getattr(g, "geoms", [g]):
        if p.is_empty or p.area < min_area:
            continue
        inp = shapely.contains_xy(p, gx, gy) & high
        if inp.sum() < 20:
            continue
        low &= ~shapely.contains_xy(p, gx, gy)
        ring = [(lat, lon) for lon, lat in (to_wgs.transform(x, y) for x, y in p.exterior.coords[:-1])]
        parts.append((ring, float(np.percentile(vals[inp], 60))))
    if low.sum() < 8:
        return [], np.ones(vals.size, bool)
    return parts, low


BRIDGE_MAX_WIDTH_M = 8.0  # layer-tagged elements up to this width count as bridges


def footprint_width(poly):
    """Shorter side of the minimum rotated rectangle around a lat/lon footprint, metres."""
    r = shapely.Polygon([to_lv95.transform(lon, lat) for lat, lon in poly]).minimum_rotated_rectangle
    c = list(r.exterior.coords)
    return min(np.hypot(c[1][0] - c[0][0], c[1][1] - c[0][1]), np.hypot(c[2][0] - c[1][0], c[2][1] - c[1][1]))


def terrain(e, n):
    r = get_json(f"https://api3.geo.admin.ch/rest/services/height?easting={e:.2f}&northing={n:.2f}&sr=2056")
    return float(r["height"])


def main():
    cfg_path = Path(sys.argv[1])
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    camp = cfg["campus"]
    els, areas = campus_buildings(camp["osm_areas"], ROOT / "data" / "osm" / f"{cfg['id']}.json")
    els = [e for e in els if e["id"] not in set(camp.get("skip_buildings", []))]
    lv = [to_lv95.transform(p["lon"], p["lat"]) for e in els for p in e["geometry"]]
    E = [p[0] for p in lv]; N = [p[1] for p in lv]
    tiles = sorted({(int(x // 1000), int(y // 1000)) for x, y in lv})
    print(f"{len(els)} buildings, LV95 extent E {min(E):.0f}..{max(E):.0f} N {min(N):.0f}..{max(N):.0f}")
    print("swissSURFACE3D tiles needed:", [f"{a}-{b}" for a, b in tiles])
    if "--extent-only" in sys.argv:
        return

    dsms = {}
    for a, b in tiles:
        f = ROOT / "data" / "swisssurface3d" / f"{a}-{b}.tif"
        if not f.exists():
            sys.exit(f"missing DSM tile {f}")
        dsms[(a, b)] = load_dsm(f)

    out = []
    for e in els:
        tags = e.get("tags", {})
        poly = [(p["lat"], p["lon"]) for p in e["geometry"]]
        if poly[0] == poly[-1]:
            poly = poly[:-1]
        if len(poly) < 3:
            continue
        cx = sum(p[1] for p in poly) / len(poly); cy = sum(p[0] for p in poly) / len(poly)
        ce, cn = to_lv95.transform(cx, cy)
        smp = [sample(dsms[t], poly, e.get("holes", ()), xy=True) for t in dsms]
        vals, gx, gy = (np.concatenate([s[i] for s in smp]) for i in range(3))
        if vals.size < 8:
            continue
        kind = tags.get("building") or tags.get("building:part")
        # construction sites: cranes / partial floors in the DSM are not roof levels
        parts, low = roof_tiers(vals, gx, gy) if kind != "construction" else ([], np.ones(vals.size, bool))
        roof = float(np.percentile(vals[low], 60))
        ground = terrain(ce, cn)
        time.sleep(0.05)
        kind = tags.get("building") or tags.get("building:part")
        b = {"osm": e["id"], "name": tags.get("name", ""), "kind": kind,
             "terrain_msl": round(ground, 2), "roof_msl": round(roof, 2), "footprint": poly}
        if "rel_ring" in e:  # outer ring of a multipolygon relation
            b["rel_ring"] = e["rel_ring"]
            if e["holes"]:
                b["holes"] = e["holes"]
        # bridges between buildings: open below. layer=1/2 alone also marks whole buildings
        # standing on a slope or above a garage (BSSO Haus 1, HIAA Haus A): only narrow ones
        if kind == "bridge" or (tags.get("layer") in ("1", "2") and footprint_width(poly) <= BRIDGE_MAX_WIDTH_M):
            b["min_height_m"] = max(0.0, round(roof - ground - 4.0, 1))
        out.append(b)
        print(f"  {e['id']:>11} {b['name'][:28]:28} {kind:12} h={roof - ground:5.1f} m")
        for k, (fp, r) in enumerate(parts):  # higher roof sections as extra blocks
            out.append({**b, "kind": "part", "part": k, "roof_msl": round(r, 2), "footprint": fp})
            out[-1].pop("holes", None)
            print(f"  {'':>11} {'  + high part':28} {'part':12} h={r - ground:5.1f} m")
    dst = cfg_path.with_name(cfg["id"] + ".campus.json")
    dst.write_text(json.dumps({"area": areas, "buildings": out}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print("wrote", dst, len(out), "buildings")


if __name__ == "__main__":
    main()
