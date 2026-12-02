"""Fetch all OSM buildings of a hospital campus and attach real heights.

Reads hospitals/<id>*.json ("campus": {"osm_areas": [way ids], "skip_buildings": [way ids]}),
writes hospitals/<id>.campus.json with per-building footprint, terrain_msl, roof_msl.

Roof height  = median of swissSURFACE3D (DSM) inside the footprint
Terrain      = swisstopo height service (swissALTI3D) at the footprint centroid

Usage: python fetch_campus.py hospitals/LSHI_inselspital.json [--extent-only]
"""
import json, sys, time, urllib.parse, urllib.request
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from roof_height import load_dsm, sample, to_lv95  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
UA = {"User-Agent": "xplane-helipad-builder/0.1"}


def get_json(url, data=None):
    req = urllib.request.Request(url, data=data, headers=UA)
    return json.load(urllib.request.urlopen(req, timeout=120))


OVERPASS = ["https://overpass-api.de/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter",
            "https://overpass.private.coffee/api/interpreter"]


def overpass(q):
    err = None
    for url in OVERPASS * 2:
        try:
            return get_json(url, urllib.parse.urlencode({"data": q}).encode())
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


def campus_buildings(area_ways):
    ids = ",".join(map(str, area_ways))
    areas = overpass(f"[out:json][timeout:60];way(id:{ids});out geom;")["elements"]
    polys = [[(p["lat"], p["lon"]) for p in a["geometry"]] for a in areas]
    s = min(p[0] for q in polys for p in q); n = max(p[0] for q in polys for p in q)
    w = min(p[1] for q in polys for p in q); e = max(p[1] for q in polys for p in q)
    els = overpass(f"""[out:json][timeout:90];
(way["building"]({s},{w},{n},{e}););
out geom tags;""")["elements"]
    res = []
    for el in els:
        g = el["geometry"]
        cy = sum(p["lat"] for p in g) / len(g); cx = sum(p["lon"] for p in g) / len(g)
        if any(inside(cy, cx, q) for q in polys):
            res.append(el)
    return res, polys


def terrain(e, n):
    r = get_json(f"https://api3.geo.admin.ch/rest/services/height?easting={e:.2f}&northing={n:.2f}&sr=2056")
    return float(r["height"])


def main():
    cfg_path = Path(sys.argv[1])
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    camp = cfg["campus"]
    els, areas = campus_buildings(camp["osm_areas"])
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
        vals = np.concatenate([sample(dsms[t], poly) for t in dsms])
        if vals.size < 8:
            continue
        roof = float(np.percentile(vals, 60))
        ground = terrain(ce, cn)
        time.sleep(0.05)
        kind = tags.get("building") or tags.get("building:part")
        b = {"osm": e["id"], "name": tags.get("name", ""), "kind": kind,
             "terrain_msl": round(ground, 2), "roof_msl": round(roof, 2), "footprint": poly}
        if kind == "bridge" or tags.get("layer") in ("1", "2"):
            b["min_height_m"] = max(0.0, round(roof - ground - 4.0, 1))
        out.append(b)
        print(f"  {e['id']:>11} {b['name'][:28]:28} {kind:12} h={roof - ground:5.1f} m")
    dst = cfg_path.with_name(cfg["id"] + ".campus.json")
    dst.write_text(json.dumps({"area": areas, "buildings": out}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print("wrote", dst, len(out), "buildings")


if __name__ == "__main__":
    main()
