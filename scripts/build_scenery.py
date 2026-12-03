"""Build the X-Plane 12 scenery pack "CH_Hospital_Helipads" from hospitals/*.json.

Per hospital it generates:
  - an apt.dat heliport entry (transparent helipad, hidden inside the building)
  - an OBJ with the building block(s) + a hard helideck at deck_msl, textured
  - DSF exclusion zones (buildings/autogen around the pad, trees in a radius)
  - an OBJECT_MSL placement in the overlay DSF

Usage: python build_scenery.py [--install <X-Plane Custom Scenery dir>]
"""
import json, math, os, shutil, struct, subprocess, sys, zlib
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from xp_mesh_height import DSFTOOL, xp_ground  # noqa: E402
from autogen_restore import restore  # noqa: E402
import shapely  # noqa: E402
from shapely.geometry import Point, Polygon  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PACK = "CH_Hospital_Helipads"
OUT = ROOT / "build" / PACK
TEX = 1024


# ---------------------------------------------------------------- geometry
def m_per_deg(lat):
    p = math.radians(lat)
    return (111132.92 - 559.82 * math.cos(2 * p) + 1.175 * math.cos(4 * p),
            111412.84 * math.cos(p) - 93.5 * math.cos(3 * p))


class Local:
    def __init__(self, lat0, lon0):
        self.lat0, self.lon0 = lat0, lon0
        self.mlat, self.mlon = m_per_deg(lat0)

    def en(self, lat, lon):  # east, north meters
        return ((lon - self.lon0) * self.mlon, (lat - self.lat0) * self.mlat)

    def ll(self, e, n):
        return (self.lat0 + n / self.mlat, self.lon0 + e / self.mlon)


def area2(poly):
    return sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1]
               for i in range(len(poly)))


def ccw(poly):
    return poly if area2(poly) > 0 else poly[::-1]


def triangulate(poly):
    """Ear clipping for a simple CCW polygon -> list of index triples."""
    idx = list(range(len(poly)))
    tris = []

    def inside(p, a, b, c):
        def s(p1, p2, p3):
            return (p1[0] - p3[0]) * (p2[1] - p3[1]) - (p2[0] - p3[0]) * (p1[1] - p3[1])
        d1, d2, d3 = s(p, a, b), s(p, b, c), s(p, c, a)
        return not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0))

    guard = 0
    while len(idx) > 3 and guard < 10000:
        guard += 1
        for k in range(len(idx)):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            a, b, c = poly[i0], poly[i1], poly[i2]
            if (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) <= 1e-9:
                continue  # reflex
            if any(inside(poly[j], a, b, c) for j in idx if j not in (i0, i1, i2)):
                continue
            tris.append((i0, i1, i2))
            idx.pop(k)
            break
        else:
            raise RuntimeError("triangulation failed")
    tris.append(tuple(idx))
    return tris


def rect_frame(pts):
    """Center, long-axis unit vector, length, width of a (roughly) rectangular quad."""
    cx = sum(p[0] for p in pts) / len(pts); cy = sum(p[1] for p in pts) / len(pts)
    edges = [(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts))]
    lens = [math.dist(a, b) for a, b in edges]
    k = max(range(len(edges)), key=lambda i: lens[i])
    a, b = edges[k]
    ux, uy = (b[0] - a[0]) / lens[k], (b[1] - a[1]) / lens[k]
    along = [(p[0] - cx) * ux + (p[1] - cy) * uy for p in pts]
    across = [-(p[0] - cx) * uy + (p[1] - cy) * ux for p in pts]
    return (cx, cy), (ux, uy), max(along) - min(along), max(across) - min(across)


# ---------------------------------------------------------------- texture
def write_png(path, rgb):
    h, w, _ = rgb.shape
    raw = b"".join(b"\x00" + rgb[r].tobytes() for r in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


DECK_SPAN = 44.0  # meters represented by the deck quadrant of the texture
WALL_V0, WALL_V1 = 0.01, 0.49
FACADE_Y0, FACADE_SPAN = -15.0, 90.0  # facade band covers -15 m .. +75 m above ground
STYLE_U = (0.25, 0.75)                # two facade styles: left / right half of the band


def facade_height(v):
    return FACADE_Y0 + (v - WALL_V0) / (WALL_V1 - WALL_V0) * FACADE_SPAN


def make_texture(path, deck_len, deck_wid):
    img = np.zeros((TEX, TEX, 3), np.uint8)
    half = TEX // 2
    # deck quadrant (u 0..0.5, v 0.5..1 -> image rows 0..511, cols 0..511)
    ppm = half / DECK_SPAN
    yy, xx = np.mgrid[0:half, 0:half]
    a = (xx + 0.5 - half / 2) / ppm          # along (u)
    c = -(yy + 0.5 - half / 2) / ppm         # across (v)
    deck = np.full((half, half, 3), (78, 80, 84), np.uint8)
    noise = (np.random.default_rng(1).normal(0, 3, (half, half))).astype(int)
    deck = np.clip(deck.astype(int) + noise[..., None], 0, 255).astype(np.uint8)
    L, W = deck_len / 2, deck_wid / 2
    edge = (np.abs(a) <= L - 0.3) & (np.abs(c) <= W - 0.3) & ((np.abs(a) >= L - 0.9) | (np.abs(c) >= W - 0.9))
    deck[edge] = (235, 235, 235)
    r = np.hypot(a, c); R = min(W, L) - 2.5
    deck[(r <= R) & (r >= R - 0.9)] = (240, 200, 30)
    # "H": two bars along v, crossbar along u  (4 m wide, 6 m tall)
    hw, hh, bw = 2.0, 3.0, 0.75
    hmask = ((np.abs(c) <= hh) & (np.abs(np.abs(a) - hw) <= bw / 2)) | ((np.abs(a) <= hw) & (np.abs(c) <= bw / 2))
    deck[hmask] = (245, 245, 245)
    img[0:half, 0:half] = deck
    # roof quadrant (u 0.5..1, v 0.5..1)
    img[0:half, half:] = (112, 112, 108)
    # facade band (v 0..0.5 -> rows 512..1023), floors keyed to height above ground
    for row in range(half, TEX):
        hgt = facade_height(1 - (row + 0.5) / TEX)
        f = hgt % 3.8
        # style A (left): beige concrete with ribbon windows
        img[row, :half] = (60, 72, 84) if f > 2.2 else (196, 192, 184)
        # style B (right): glass curtain wall with light floor slabs
        img[row, half:] = (205, 208, 210) if f < 0.5 else (88, 104, 118)
        if 0 <= hgt < 4.2:  # ground floor: darker, taller glazing
            img[row, :half] = (70, 78, 86) if f > 0.6 else (170, 166, 158)
            img[row, half:] = (70, 82, 92) if f > 0.4 else (190, 192, 194)
    write_png(path, img)


# ---------------------------------------------------------------- OBJ
class Mesh:
    def __init__(self):
        self.vt, self.idx = [], []

    def add(self, verts, tris):
        base = len(self.vt)
        self.vt += verts
        self.idx += [base + i for t in tris for i in t]


def wall_v(y):
    """y = meters above ground at the object origin."""
    return WALL_V0 + (y - FACADE_Y0) / FACADE_SPAN * (WALL_V1 - WALL_V0)


def clean(poly):
    out = []
    for p in poly:
        if not out or math.dist(p, out[-1]) > 0.05:
            out.append(p)
    if len(out) > 1 and math.dist(out[0], out[-1]) <= 0.05:
        out.pop()
    return out


def prism(mesh, poly_en, y_top, y_bot, style_u=STYLE_U[0], bottom=False, holes=()):
    poly = ccw(clean(poly_en))
    if holes:  # courtyards: constrained triangulation of the polygon with holes
        holes = [ccw(clean(h))[::-1] for h in holes]  # clockwise -> walls face the courtyard
        cdt = shapely.constrained_delaunay_triangles(Polygon(poly, holes))
        roof_pts, tris = [], []
        for t in cdt.geoms:
            p = ccw(list(t.exterior.coords)[:3])
            tris.append((len(roof_pts), len(roof_pts) + 1, len(roof_pts) + 2))
            roof_pts += p
        if not tris:
            raise RuntimeError("empty triangulation")
    else:
        roof_pts, tris = poly, triangulate(poly)  # raises on broken footprints before anything is added
    vb, vt = wall_v(y_bot), wall_v(y_top)
    for ring in [poly, *holes]:
        for i in range(len(ring)):
            (e1, n1), (e2, n2) = ring[i], ring[(i + 1) % len(ring)]
            d = math.dist(ring[i], ring[(i + 1) % len(ring)]) or 1
            nx, nz = (n2 - n1) / d, (e2 - e1) / d   # outward normal (east, south)
            verts = [(e1, y_bot, -n1, nx, 0, nz, style_u, vb), (e2, y_bot, -n2, nx, 0, nz, style_u, vb),
                     (e2, y_top, -n2, nx, 0, nz, style_u, vt), (e1, y_top, -n1, nx, 0, nz, style_u, vt)]
            mesh.add(verts, [(0, 2, 1), (0, 3, 2)])
    poly = roof_pts
    roof = [(e, y_top, -n, 0, 1, 0, 0.75, 0.75) for e, n in poly]
    mesh.add(roof, [(a, c, b) for a, b, c in tris])
    if bottom:  # underside of bridges / canopies
        under = [(e, y_bot, -n, 0, -1, 0, 0.75, 0.75) for e, n in poly]
        mesh.add(under, tris)


def write_obj(path, tex_name, body, deck=None):
    deck = deck or Mesh()
    allv = body.vt + deck.vt
    idx = body.idx + [i + len(body.vt) for i in deck.idx]
    lines = ["I", "800", "OBJ", "", f"TEXTURE {tex_name}", f"POINT_COUNTS {len(allv)} 0 0 {len(idx)}", ""]
    lines += ["VT %.3f %.3f %.3f %.3f %.3f %.3f %.5f %.5f" % v for v in allv]
    for k in range(0, len(idx) - len(idx) % 10, 10):
        lines.append("IDX10 " + " ".join(map(str, idx[k:k + 10])))
    for k in range(len(idx) - len(idx) % 10, len(idx)):
        lines.append(f"IDX {idx[k]}")
    lines += ["", "ATTR_no_cull", f"TRIS 0 {len(body.idx)}"]
    if deck.idx:
        lines += ["ATTR_hard concrete", f"TRIS {len(body.idx)} {len(deck.idx)}"]
    lines.append("")
    path.write_text("\n".join(lines), encoding="ascii")


# ---------------------------------------------------------------- per hospital
def build_hospital(h, tiles, apt_lines):
    pad_ll = h["pad"]["polygon"]
    lat0 = sum(p[0] for p in pad_ll) / len(pad_ll)
    lon0 = sum(p[1] for p in pad_ll) / len(pad_ll)
    loc = Local(lat0, lon0)
    # Heights: the OBJ origin sits on the X-Plane terrain at the pad centre (plain
    # OBJECT placement). Real heights above ground come from swisstopo
    # (deck_msl - terrain_msl), so the building matches its X-Plane surroundings.
    # OBJECT_MSL is not used: X-Plane put such objects far below the terrain.
    terrain = h["pad"]["terrain_msl"]
    deck_agl = h["pad"]["deck_msl"] - terrain
    xp_g = xp_ground(lat0, lon0)
    deck_msl = xp_g + deck_agl  # deck elevation as it ends up in X-Plane
    y_bot = -h["base_below_ground_m"]  # all y are meters above ground at the origin

    pad_en = [loc.en(*p) for p in pad_ll]
    (cx, cy), (ux, uy), plen, pwid = rect_frame(pad_en)
    heading = (math.degrees(math.atan2(ux, uy)) + 360) % 180

    body, deck = Mesh(), Mesh()
    for b in h["buildings"]:
        prism(body, [loc.en(*p) for p in b["footprint"]], b["roof_msl"] - terrain, y_bot)
    # pad block: walls + hard textured top at deck height
    pad = ccw(pad_en)
    prism(body, pad, deck_agl - 0.05, y_bot)
    top = []
    for e, n in pad:
        a = (e - cx) * ux + (n - cy) * uy
        c = -(e - cx) * uy + (n - cy) * ux
        top.append((e, deck_agl, -n, 0, 1, 0, 0.25 + a / DECK_SPAN * 0.5, 0.75 + c / DECK_SPAN * 0.5))
    deck.add(top, [(a, c, b) for a, b, c in triangulate(pad)])

    hid = h["id"]
    obj_dir = OUT / "objects"; obj_dir.mkdir(parents=True, exist_ok=True)
    make_texture(obj_dir / f"{hid}.png", plen, pwid)
    write_obj(obj_dir / f"{hid}_building.obj", f"{hid}.png", body, deck)
    tile = (math.floor(lat0), math.floor(lon0))
    t = tiles[tile]
    olat, olon = loc.ll(0, 0)
    t["objs"].append((f"objects/{hid}_building.obj", olon, olat))

    # whole campus: one object per OSM building, each sitting on the X-Plane terrain
    campus_file = ROOT / "hospitals" / f"{hid}.campus.json"
    n_campus = 0; campus_fps = []; campus_areas = []
    if campus_file.exists():
        campus = json.loads(campus_file.read_text(encoding="utf-8"))
        campus_areas = campus.get("area", [])
        pad_poly = Polygon(pad_en)
        for b in campus["buildings"]:
            height = b["roof_msl"] - b["terrain_msl"]
            if "part" not in b and Polygon([loc.en(*p) for p in b["footprint"]]).buffer(0).intersects(pad_poly):
                # building carrying the pad: its roof must stay below the deck
                height = min(height, deck_agl - 0.3)
            if height < 2.5:
                continue  # flat canopies at ground level, underground parts
            fp = b["footprint"]
            blat = sum(p[0] for p in fp) / len(fp); blon = sum(p[1] for p in fp) / len(fp)
            bl = Local(blat, blon)
            if "min_height_m" in b:            # bridges between buildings
                bot = min(b["min_height_m"], height - 1.0)
            elif b["kind"] == "roof":          # canopy
                bot = height - 1.0
            else:
                bot = y_bot
            m = Mesh()
            try:
                prism(m, [bl.en(*p) for p in fp], height, bot,
                      style_u=STYLE_U[b["osm"] % 2], bottom=bot > 0,
                      holes=[[bl.en(*p) for p in hole] for hole in b.get("holes", [])])
            except RuntimeError:
                print(f"  skip {b['osm']} {b['name']}: footprint not triangulable")
                continue
            name = (f"objects/{hid}_r{b['osm']}_{b['rel_ring']}" if "rel_ring" in b
                    else f"objects/{hid}_b{b['osm']}")
            name += f"_p{b['part']}.obj" if "part" in b else ".obj"
            write_obj(OUT / name, f"{hid}.png", m)
            t["objs"].append((name, blon, blat))
            campus_fps.append(fp)
            n_campus += 1
    print(f"{hid}: {n_campus} campus buildings")

    # keep-out areas (local meters): hospital grounds + our buildings, and for trees
    # additionally a circle around the pad for a clear approach
    mg = h["exclude"]["buildings_margin_m"]; tr = h["exclude"]["trees_radius_m"]
    shapes = [Polygon(pad_en)] + [Polygon([loc.en(*p) for p in b["footprint"]]) for b in h["buildings"]]
    shapes += [Polygon([loc.en(*p) for p in fp]) for fp in campus_fps]
    shapes += [Polygon([loc.en(*p) for p in a]) for a in campus_areas]
    keep_m = unary_union([s.buffer(0) for s in shapes]).buffer(mg)
    keep_f = keep_m.union(Point(cx, cy).buffer(tr))
    to_ll = lambda c: np.column_stack([loc.lon0 + c[:, 0] / loc.mlon, loc.lat0 + c[:, 1] / loc.mlat])
    keep_main = shapely.transform(keep_m, to_ll)
    keep_forest = shapely.transform(keep_f, to_ll)
    t["zones"].append({"rect_main": keep_main.bounds, "rect_forest": keep_forest.bounds,
                       "keep_main": keep_main, "keep_forest": keep_forest})

    plat, plon = loc.ll(cx, cy)
    elev_ft = round(deck_msl * 3.28084)
    # "apt": {"id": ...} reuses an existing Gateway heliport id, so this pack (higher in
    # scenery_packs.ini) replaces that heliport instead of adding a duplicate.
    apt = h.get("apt", {})
    apt_lines += [
        f"17 {elev_ft} 0 0 {apt.get('id', hid)} {h['name']}",
        f"1302 city {h['city']}",
        "1302 country Switzerland",
        f"1302 datum_lat {plat:.8f}",
        f"1302 datum_lon {plon:.8f}",
        "1302 gui_label 3D",
        "1302 region_code LS",
    ]
    if "icao_code" in apt:
        apt_lines.append(f"1302 icao_code {apt['icao_code']}")
    apt_lines.append(f"102 H1 {plat:.8f} {plon:.8f} {heading:.2f} {plen:.2f} {pwid:.2f} 15 0 0 0.25 0")
    # ground-level pads: drawn by X-Plane itself (apt.dat surface, e.g. 2 = concrete)
    for gp in h.get("ground_pads", []):
        g_en = [loc.en(*p) for p in gp["polygon"]]
        (gx, gy), (gux, guy), glen, gwid = rect_frame(g_en)
        ghdg = (math.degrees(math.atan2(gux, guy)) + 360) % 180
        glat, glon = loc.ll(gx, gy)
        apt_lines.append(f"102 {gp['name']} {glat:.8f} {glon:.8f} {ghdg:.2f} {glen:.2f} {gwid:.2f} "
                         f"{gp.get('surface', 2)} 0 0 0.25 0")
    apt_lines.append("")
    print(f"{hid}: X-Plane ground {xp_g:.1f} m, deck {deck_agl:.1f} m AGL -> {deck_msl:.1f} m ({elev_ft} ft), "
          f"pad {plen:.1f} x {pwid:.1f} m, hdg {heading:.1f}")


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "Earth nav data").mkdir(parents=True)
    tiles = defaultdict(lambda: {"zones": [], "objs": []})
    apt = ["I", "1200 Version - CH_Hospital_Helipads generated by build_scenery.py", ""]
    for f in sorted((ROOT / "hospitals").glob("*.json")):
        if f.name.endswith(".campus.json"):
            continue  # campus data, loaded by its hospital
        build_hospital(json.loads(f.read_text(encoding="utf-8")), tiles, apt)
    apt.append("99")
    (OUT / "Earth nav data" / "apt.dat").write_text("\n".join(apt) + "\n", encoding="utf-8")

    for (lat, lon), t in tiles.items():
        name = f"{lat:+03d}{lon:+04d}"
        folder = f"{math.floor(lat / 10) * 10:+03d}{math.floor(lon / 10) * 10:+04d}"
        defs = sorted({o[0] for o in t["objs"]})
        pdefs, plines = restore(lat, lon, t["zones"])
        txt = ["A", "800 CH_Hospital_Helipads", "DSF2TEXT", "",
               "PROPERTY sim/planet earth", "PROPERTY sim/overlay 1",
               # X-Plane loads only part of a DSF's objects at lower "number of objects"
               # settings; force all of ours (from def index 0) at every level - a missing
               # pad building leaves the helicopter without a deck.
               "PROPERTY sim/require_object 0/0",
               "PROPERTY sim/creation_agent CH_Hospital_Helipads build_scenery.py"]
        rect = lambda r: f"{r[0]:.7f}/{r[1]:.7f}/{r[2]:.7f}/{r[3]:.7f}"
        for z in t["zones"]:
            for kind in ("obj", "fac", "str", "pol"):
                txt.append(f"PROPERTY sim/exclude_{kind} {rect(z['rect_main'])}")
            txt.append(f"PROPERTY sim/exclude_for {rect(z['rect_forest'])}")
        txt += [f"PROPERTY sim/west {lon}", f"PROPERTY sim/east {lon + 1}",
                f"PROPERTY sim/north {lat + 1}", f"PROPERTY sim/south {lat}", ""]
        txt += [f"OBJECT_DEF {d}" for d in defs]
        txt += [f"POLYGON_DEF {d}" for d in pdefs]
        txt += [f"OBJECT {defs.index(o)} {lon_:.8f} {lat_:.8f} 0" for o, lon_, lat_ in t["objs"]]
        txt += plines
        src = ROOT / "build" / f"{name}.txt"
        src.write_text("\n".join(txt) + "\n", encoding="ascii")
        dst = OUT / "Earth nav data" / folder / f"{name}.dsf"
        dst.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run([str(DSFTOOL), "--text2dsf", str(src), str(dst)], capture_output=True, text=True)
        print(r.stdout.strip(), r.stderr.strip())
        if r.returncode != 0 or not dst.exists():
            sys.exit(f"DSFTool failed for {name}")
        print(f"DSF {dst.relative_to(OUT)} ({dst.stat().st_size} bytes)")

    if "--install" in sys.argv:
        target = Path(sys.argv[sys.argv.index("--install") + 1]) / PACK
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(OUT, target)
        print("installed to", target)


if __name__ == "__main__":
    main()
