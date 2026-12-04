"""Build the X-Plane 12 scenery pack "CH_Hospital_Helipads" from hospitals/*.json.

Per hospital it generates:
  - an apt.dat heliport entry (transparent helipads; decks and ground pad slabs are OBJs)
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
    h, w, ch = rgb.shape
    raw = b"".join(b"\x00" + rgb[r].tobytes() for r in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6 if ch == 4 else 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


DECK_MARGIN = 1.0  # meters of grating around the pad in the deck quadrant
WALL_V0, WALL_V1 = 0.01, 0.49
FACADE_Y0, FACADE_SPAN = -15.0, 90.0  # facade band covers -15 m .. +75 m above ground
STYLE_U = (0.25, 0.75)                # two facade styles: left / right half of the band
ROOF_UV = (0.75, 0.875)               # flat roof colour (upper half of the roof quadrant)
NET_U, NET_V = (0.5, 1.0), (0.5, 0.75)  # safety-net tile (lower half of the roof quadrant)
NET_WIDTH, NET_SEG = 1.5, 2.0         # helideck perimeter net: width, panel length (m)
NET_MIN_GAP = 1.0                     # draw the net only if the deck is this far above the roof
GROUND_PAD_CLEAR = 0.10               # ground pad slab: top above the highest X-Plane ground under it


def facade_height(v):
    return FACADE_Y0 + (v - WALL_V0) / (WALL_V1 - WALL_V0) * FACADE_SPAN


def deck_span(deck_len, deck_wid):
    """Meters shown by the deck quadrant: the pad plus a margin, so small pads stay sharp."""
    return max(deck_len, deck_wid) + 2 * DECK_MARGIN


def deck_marking(deck_len, deck_wid, half):
    """Deck quadrant (half x half px): steel grating, white edge, red circle with a white
    Swiss cross and a red H. Rendered at 2x and averaged for smooth edges."""
    n = 2 * half
    ppm = n / deck_span(deck_len, deck_wid)
    yy, xx = np.mgrid[0:n, 0:n]
    a = (xx + 0.5 - n / 2) / ppm              # along (u), meters from the pad centre
    c = -(yy + 0.5 - n / 2) / ppm             # across (v)
    # grating: blue-grey with fine bars along u, panel seams every 2 m
    deck = np.empty((n, n, 3), float)
    deck[:] = (112, 122, 134)
    deck[np.mod(c, 0.25) < 0.06] *= 0.82
    deck[(np.abs(np.mod(a + 1.0, 2.0) - 1.0) < 0.03) | (np.abs(np.mod(c + 1.0, 2.0) - 1.0) < 0.03)] *= 0.7
    deck *= 1 + np.random.default_rng(1).normal(0, 0.02, (n, n))[..., None]
    L, W = deck_len / 2, deck_wid / 2
    inside = (np.abs(a) <= L) & (np.abs(c) <= W)
    deck[~inside] *= 0.55                     # margin outside the pad (not mapped on the deck)
    deck[inside & ((np.abs(a) >= L - 0.45) | (np.abs(c) >= W - 0.45))] = (232, 232, 228)
    R = 0.38 * min(deck_len, deck_wid)        # red circle
    deck[np.hypot(a, c) <= R] = (190, 38, 34)
    S = 1.45 * R; aw = S * 6 / 20             # Swiss cross: span S, arm width 6/20 of the span
    cross = ((np.abs(a) <= S / 2) & (np.abs(c) <= aw / 2)) | ((np.abs(c) <= S / 2) & (np.abs(a) <= aw / 2))
    deck[cross] = (246, 246, 244)
    hh, hw, bw = 0.40 * aw, 0.27 * aw, 0.16 * aw  # red H in the centre square of the cross
    hmask = (((np.abs(np.abs(a) - hw) <= bw / 2) & (np.abs(c) <= hh))
             | ((np.abs(a) <= hw) & (np.abs(c) <= bw / 2)))
    deck[hmask] = (190, 38, 34)
    deck = deck.reshape(half, 2, half, 2, 3).mean(axis=(1, 3))
    return np.clip(deck, 0, 255).astype(np.uint8)


def ground_marking(deck_len, deck_wid, half, style):
    """Deck quadrant of a ground pad: grey concrete, white edge, white H; style "cross" adds
    the red cross behind the H (most Swiss hospital ground pads), "h" is the plain H."""
    n = 2 * half
    ppm = n / deck_span(deck_len, deck_wid)
    yy, xx = np.mgrid[0:n, 0:n]
    a = (xx + 0.5 - n / 2) / ppm
    c = -(yy + 0.5 - n / 2) / ppm
    deck = np.empty((n, n, 3), float)
    deck[:] = (132, 132, 128)
    deck *= 1 + np.random.default_rng(2).normal(0, 0.03, (n, n))[..., None]
    L, W = deck_len / 2, deck_wid / 2
    inside = (np.abs(a) <= L) & (np.abs(c) <= W)
    deck[~inside] *= 0.7
    deck[inside & ((np.abs(a) >= L - 0.4) | (np.abs(c) >= W - 0.4))] = (232, 232, 228)
    m = min(deck_len, deck_wid)
    if style == "cross":
        S = 0.62 * m; aw = S / 3                  # cross: span S, arms a third of it
        cross = (((np.abs(a) <= S / 2) & (np.abs(c) <= aw / 2))
                 | ((np.abs(c) <= S / 2) & (np.abs(a) <= aw / 2)))
        deck[cross] = (188, 44, 40)
        hh = 0.42 * aw                            # H fits in the centre square of the cross
    else:
        hh = 0.16 * m
    hw, bw = 0.62 * hh, 0.36 * hh                 # half width, bar width
    hmask = (((np.abs(np.abs(a) - hw) <= bw / 2) & (np.abs(c) <= hh))
             | ((np.abs(a) <= hw) & (np.abs(c) <= bw / 2)))
    deck[hmask] = (240, 240, 236)
    deck = deck.reshape(half, 2, half, 2, 3).mean(axis=(1, 3))
    return np.clip(deck, 0, 255).astype(np.uint8)


def net_panel(h, w):
    """Safety-net panel (h x w px RGBA): light steel frame, see-through black mesh.
    Rows run from the deck edge (top, v 0.75) to the outer rail (bottom, v 0.5)."""
    img = np.zeros((h, w, 4), np.uint8)
    yy, xx = np.mgrid[0:h, 0:w]
    mesh = (np.mod(xx, 12) < 2) | (np.mod(yy, 12) < 2)
    img[mesh] = (35, 35, 38, 200)
    frame = (yy < 14) | (yy >= h - 18) | (xx < 10) | (xx >= w - 10)
    img[frame] = (205, 207, 210, 255)
    return img


def make_texture(path, deck_len, deck_wid, ground=None):
    """ground: None for a rooftop deck, else the ground pad marking style."""
    img = np.zeros((TEX, TEX, 4), np.uint8)
    img[..., 3] = 255
    half = TEX // 2
    # deck quadrant (u 0..0.5, v 0.5..1 -> image rows 0..511, cols 0..511)
    img[0:half, 0:half, :3] = (deck_marking(deck_len, deck_wid, half) if ground is None
                               else ground_marking(deck_len, deck_wid, half, ground))
    # roof quadrant (u 0.5..1, v 0.5..1): upper half flat roof, lower half safety-net panel
    img[0:half // 2, half:, :3] = (112, 112, 108)
    img[half // 2:half, half:] = net_panel(half // 2, half)
    # facade band (v 0..0.5 -> rows 512..1023), floors keyed to height above ground
    for row in range(half, TEX):
        hgt = facade_height(1 - (row + 0.5) / TEX)
        f = hgt % 3.8
        # style A (left): beige concrete with ribbon windows
        img[row, :half, :3] = (60, 72, 84) if f > 2.2 else (196, 192, 184)
        # style B (right): glass curtain wall with light floor slabs
        img[row, half:, :3] = (205, 208, 210) if f < 0.5 else (88, 104, 118)
        if 0 <= hgt < 4.2:  # ground floor: darker, taller glazing
            img[row, :half, :3] = (70, 78, 86) if f > 0.6 else (170, 166, 158)
            img[row, half:, :3] = (70, 82, 92) if f > 0.4 else (190, 192, 194)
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
    roof = [(e, y_top, -n, 0, 1, 0, *ROOF_UV) for e, n in poly]
    mesh.add(roof, [(a, c, b) for a, b, c in tris])
    if bottom:  # underside of bridges / canopies
        under = [(e, y_bot, -n, 0, -1, 0, *ROOF_UV) for e, n in poly]
        mesh.add(under, tris)


def safety_net(mesh, pad, y_deck):
    """Perimeter net around an elevated helideck: NET_WIDTH wide, from just below the deck
    edge rising slightly outward, split into NET_SEG panels (one texture tile each)."""
    m = len(pad)
    normals = []
    for i in range(m):
        (e1, n1), (e2, n2) = pad[i], pad[(i + 1) % m]
        d = math.dist(pad[i], pad[(i + 1) % m])
        normals.append(((n2 - n1) / d, -(e2 - e1) / d))  # outward for a CCW polygon
    outer = []
    for i in range(m):
        (ax, ay), (bx, by) = normals[i - 1], normals[i]
        k = NET_WIDTH / (1 + ax * bx + ay * by)               # miter
        outer.append((pad[i][0] + (ax + bx) * k, pad[i][1] + (ay + by) * k))
    y_in, y_out = y_deck - 0.25, y_deck - 0.05
    du = 1 / 512; dv = 1 / 1024                                # half-texel inset
    u0, u1 = NET_U[0] + du, NET_U[1] - du; v_out, v_in = NET_V[0] + dv, NET_V[1] - dv
    for i in range(m):
        p1, p2, q1, q2 = pad[i], pad[(i + 1) % m], outer[i], outer[(i + 1) % m]
        k = max(1, round(math.dist(p1, p2) / NET_SEG))
        for j in range(k):
            t0, t1 = j / k, (j + 1) / k
            lerp = lambda a, b, t: (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            a, b = lerp(p1, p2, t0), lerp(p1, p2, t1)
            c, d = lerp(q1, q2, t1), lerp(q1, q2, t0)
            mesh.add([(a[0], y_in, -a[1], 0, 1, 0, u0, v_in), (b[0], y_in, -b[1], 0, 1, 0, u1, v_in),
                      (c[0], y_out, -c[1], 0, 1, 0, u1, v_out), (d[0], y_out, -d[1], 0, 1, 0, u0, v_out)],
                     [(0, 2, 1), (0, 3, 2)])


def write_obj(path, tex_name, body, deck=None, net=None):
    deck = deck or Mesh(); net = net or Mesh()
    allv = body.vt + deck.vt + net.vt
    idx = (body.idx + [i + len(body.vt) for i in deck.idx]
           + [i + len(body.vt) + len(deck.vt) for i in net.idx])
    lines = ["I", "800", "OBJ", "", f"TEXTURE {tex_name}", f"POINT_COUNTS {len(allv)} 0 0 {len(idx)}", ""]
    lines += ["VT %.3f %.3f %.3f %.3f %.3f %.3f %.5f %.5f" % v for v in allv]
    for k in range(0, len(idx) - len(idx) % 10, 10):
        lines.append("IDX10 " + " ".join(map(str, idx[k:k + 10])))
    for k in range(len(idx) - len(idx) % 10, len(idx)):
        lines.append(f"IDX {idx[k]}")
    lines += ["", "ATTR_no_cull", f"TRIS 0 {len(body.idx)}"]
    if deck.idx:
        lines += ["ATTR_hard concrete", f"TRIS {len(body.idx)} {len(deck.idx)}"]
    if net.idx:  # translucent, not landable: drawn last, without hard surface
        lines += ["ATTR_no_hard", f"TRIS {len(body.idx) + len(deck.idx)} {len(net.idx)}"]
    lines.append("")
    path.write_text("\n".join(lines), encoding="ascii")


# ---------------------------------------------------------------- per hospital
def build_hospital(h, tiles, apt_lines):
    # "pad" is the rooftop pad H1. A hospital with ground pads only has no "pad": the first
    # ground pad is then the origin, the heliport elevation is the X-Plane ground there.
    pad_def = h.get("pad")
    pad_ll = pad_def["polygon"] if pad_def else h["ground_pads"][0]["polygon"]
    lat0 = sum(p[0] for p in pad_ll) / len(pad_ll)
    lon0 = sum(p[1] for p in pad_ll) / len(pad_ll)
    loc = Local(lat0, lon0)
    # Heights: the OBJ origin sits on the X-Plane terrain at the pad centre (plain
    # OBJECT placement). Real heights above ground come from swisstopo
    # (deck_msl - terrain_msl), so the building matches its X-Plane surroundings.
    # OBJECT_MSL is not used: X-Plane put such objects far below the terrain.
    terrain = pad_def["terrain_msl"] if pad_def else h["terrain_msl"]
    xp_g = xp_ground(lat0, lon0)
    # Ground pads: a hard textured slab on the X-Plane ground, its own OBJ at the pad centre
    # (gl = pad-local frame). The X-Plane ground under a pad is not flat: the top sits
    # GROUND_PAD_CLEAR above its highest point (corners, edge midpoints), the walls go down.
    gpads = []
    for gp in h.get("ground_pads", []):
        en = [loc.en(*p) for p in gp["polygon"]]
        (gx, gy), (gux, guy), glen, gwid = rect_frame(en)
        gl = Local(*loc.ll(gx, gy))
        g_en = [gl.en(*p) for p in gp["polygon"]]
        g0 = xp_ground(gl.lat0, gl.lon0)
        probe = [p for i, p in enumerate(g_en) for p in (p, ((p[0] + g_en[i - 1][0]) / 2, (p[1] + g_en[i - 1][1]) / 2))]
        top = max(0.0, max(xp_ground(*gl.ll(e, n)) - g0 for e, n in probe)) + GROUND_PAD_CLEAR
        gpads.append({**gp, "poly": Polygon(en), "cx": gx, "cy": gy, "len": glen, "wid": gwid,
                      "hdg": (math.degrees(math.atan2(gux, guy)) + 360) % 180,
                      "gl": gl, "en_l": g_en, "top": top})
    # deck height above the ground at the origin: rooftop H1, or the first ground pad's slab
    deck_agl = pad_def["deck_msl"] - terrain if pad_def else gpads[0]["top"]
    # apt.dat holds the elevation in whole feet and X-Plane spawns the aircraft there: put the
    # deck exactly on that height (shift <= 0.15 m, below the DSM accuracy), otherwise the
    # helicopter drops onto the deck or is pushed up at spawn (LUKS: +0.125 m, visible jolt)
    elev_ft = round((xp_g + deck_agl) * 3.28084)
    snap = elev_ft * 0.3048 - (xp_g + deck_agl)
    deck_agl += snap
    if not pad_def:
        gpads[0]["top"] += snap
    deck_msl = xp_g + deck_agl  # deck elevation as it ends up in X-Plane
    y_bot = -h["base_below_ground_m"]  # all y are meters above ground at the origin

    hid = h["id"]
    campus_file = ROOT / "hospitals" / f"{hid}.campus.json"
    campus = json.loads(campus_file.read_text(encoding="utf-8")) if campus_file.exists() else None
    obj_dir = OUT / "objects"; obj_dir.mkdir(parents=True, exist_ok=True)
    tile = (math.floor(lat0), math.floor(lon0))
    t = tiles[tile]
    olat, olon = loc.ll(0, 0)

    # Rooftop pads: H1 = "pad", further ones in "roof_pads". Every pad OBJ is placed at H1's
    # origin, so all decks share one ground reference and keep their measured height difference.
    if not pad_def and (h.get("roof_pads") or h["buildings"]):
        sys.exit(f"{h['id']}: roof_pads / buildings need a rooftop 'pad' (H1)")
    rpads = ([{"name": "H1", "polygon": pad_ll, "deck_msl": pad_def["deck_msl"]}] if pad_def else []) \
        + h.get("roof_pads", [])
    for rp in rpads:
        rp["en"] = [loc.en(*p) for p in rp["polygon"]]
        rp["poly"] = Polygon(rp["en"])
        rp["deck"] = rp["deck_msl"] - terrain + snap    # meters above the ground at the origin
        (rp["cx"], rp["cy"]), (rp["ux"], rp["uy"]), rp["len"], rp["wid"] = rect_frame(rp["en"])
        rp["hdg"] = (math.degrees(math.atan2(rp["ux"], rp["uy"])) + 360) % 180
    ref = rpads[0] if rpads else gpads[0]
    (cx, cy), plen, pwid, heading = (ref["cx"], ref["cy"]), ref["len"], ref["wid"], ref["hdg"]

    # Campus buildings sit on the X-Plane ground at their own centroid, the decks on the ground
    # at the origin. On a slope X-Plane's ground at the two points can differ from what we can
    # compute here by metres (SZBI: roof ended up above the deck, pad hidden inside the building).
    # So a campus building carrying a pad is placed at the pad origin instead: same ground
    # reference as the deck, heights straight from swisstopo relative to the pad terrain.
    under_pad = {}  # id(b) of a campus building under a pad -> pads it carries
    for b in (campus or {}).get("buildings", []):
        fpoly = Polygon([loc.en(*p) for p in b["footprint"]]).buffer(0)
        hit = [rp for rp in rpads if fpoly.intersects(rp["poly"])]
        if hit:
            under_pad[id(b)] = hit

    body = Mesh()
    for b in h["buildings"]:
        prism(body, [loc.en(*p) for p in b["footprint"]], b["roof_msl"] - terrain, y_bot)
    for i, rp in enumerate(rpads):
        mesh, deck, net = (body if i == 0 else Mesh()), Mesh(), Mesh()
        # pad block: walls + hard textured top at deck height
        pad = ccw(rp["en"])
        prism(mesh, pad, rp["deck"] - 0.05, y_bot)
        span = deck_span(rp["len"], rp["wid"])
        top = []
        for e, n in pad:
            a = (e - rp["cx"]) * rp["ux"] + (n - rp["cy"]) * rp["uy"]
            c = -(e - rp["cx"]) * rp["uy"] + (n - rp["cy"]) * rp["ux"]
            top.append((e, rp["deck"], -n, 0, 1, 0, 0.25 + a / span * 0.5, 0.75 + c / span * 0.5))
        deck.add(top, [(a, c, b) for a, b, c in triangulate(pad)])
        # safety net only around an elevated deck: highest roof under the pad well below the deck
        under = [b["roof_msl"] - terrain for b in h["buildings"]
                 if Polygon([loc.en(*p) for p in b["footprint"]]).buffer(0).intersects(rp["poly"])]
        under += [b["roof_msl"] - terrain
                  for b in (campus or {}).get("buildings", []) if id(b) in under_pad and any(rp is x for x in under_pad[id(b)])]
        gap = rp["deck"] - max(under, default=0.0)
        if gap >= NET_MIN_GAP:
            safety_net(net, pad, rp["deck"])
        print(f"{hid} {rp['name']}: deck {gap:.1f} m above the roof below -> safety net {'yes' if net.idx else 'no'}")
        suffix = "building" if i == 0 else rp["name"]
        tex = f"{hid}.png" if i == 0 else f"{hid}_{rp['name']}.png"
        make_texture(obj_dir / tex, rp["len"], rp["wid"])
        write_obj(obj_dir / f"{hid}_{suffix}.obj", tex, mesh, deck, net)
        t["objs"].append((f"objects/{hid}_{suffix}.obj", olon, olat))
    if not rpads:  # ground pads only: no rooftop OBJ, but the campus OBJs use the texture
        make_texture(obj_dir / f"{hid}.png", plen, pwid)
    for gp in gpads:
        (gcx, gcy), (gux, guy), glen, gwid = rect_frame(gp["en_l"])
        pad = ccw(clean(gp["en_l"]))
        mesh, deck = Mesh(), Mesh()
        for i in range(len(pad)):  # plinth walls, plain concrete
            (e1, n1), (e2, n2) = pad[i], pad[(i + 1) % len(pad)]
            d = math.dist(pad[i], pad[(i + 1) % len(pad)]) or 1
            nx, nz = (n2 - n1) / d, (e2 - e1) / d
            mesh.add([(e1, -2.0, -n1, nx, 0, nz, *ROOF_UV), (e2, -2.0, -n2, nx, 0, nz, *ROOF_UV),
                      (e2, gp["top"], -n2, nx, 0, nz, *ROOF_UV), (e1, gp["top"], -n1, nx, 0, nz, *ROOF_UV)],
                     [(0, 2, 1), (0, 3, 2)])
        span = deck_span(glen, gwid)
        top = []
        for e, n in pad:
            a = (e - gcx) * gux + (n - gcy) * guy
            c = -(e - gcx) * guy + (n - gcy) * gux
            top.append((e, gp["top"], -n, 0, 1, 0, 0.25 + a / span * 0.5, 0.75 + c / span * 0.5))
        deck.add(top, [(a, c, b) for a, b, c in triangulate(pad)])
        name = f"{hid}_{gp['name']}_ground"
        make_texture(obj_dir / f"{name}.png", glen, gwid, ground=gp.get("marking", "cross"))
        write_obj(obj_dir / f"{name}.obj", f"{name}.png", mesh, deck)
        t["objs"].append((f"objects/{name}.obj", gp["gl"].lon0, gp["gl"].lat0))
        print(f"{hid} {gp['name']}: ground pad slab {gp['top']:.2f} m above the X-Plane ground at its centre, "
              f"marking {gp.get('marking', 'cross')}")

    # whole campus: one object per OSM building, each sitting on the X-Plane terrain
    n_campus = 0; campus_fps = []; campus_areas = []
    if campus:
        campus_areas = campus.get("area", [])
        for b in campus["buildings"]:
            height = b["roof_msl"] - b["terrain_msl"]
            fp = b["footprint"]
            if id(b) in under_pad:
                # building (or roof tier) carrying a pad: placed at the pad origin like the deck,
                # all y relative to the ground there; roof stays 0.3 m below the deck
                if height < 2.5:
                    continue
                rise = b["terrain_msl"] - terrain   # its ground above the pad ground (swisstopo)
                height = min(b["roof_msl"] - terrain, min(rp["deck"] for rp in under_pad[id(b)]) - 0.3)
                blat, blon, bl = olat, olon, loc
            else:
                rise = 0.0
                if height < 2.5:
                    continue  # flat canopies at ground level, underground parts
                blat = sum(p[0] for p in fp) / len(fp); blon = sum(p[1] for p in fp) / len(fp)
                bl = Local(blat, blon)
            if "min_height_m" in b:            # bridges between buildings
                bot = min(rise + b["min_height_m"], height - 1.0)
            elif b["kind"] == "roof":          # canopy
                bot = height - 1.0
            else:
                bot = y_bot + min(0.0, rise)   # downhill of the pad: walls reach further down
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
    # approach pads: the rooftop pads, or the ground pads of a heliport without one
    apads = rpads or gpads
    shapes = [p["poly"] for p in rpads + gpads] + [Polygon([loc.en(*p) for p in b["footprint"]]) for b in h["buildings"]]
    shapes += [Polygon([loc.en(*p) for p in fp]) for fp in campus_fps]
    shapes += [Polygon([loc.en(*p) for p in a]) for a in campus_areas]
    keep_m = unary_union([s.buffer(0) for s in shapes]).buffer(mg)
    keep_f = unary_union([keep_m] + [Point(p["cx"], p["cy"]).buffer(tr) for p in apads])
    to_ll = lambda c: np.column_stack([loc.lon0 + c[:, 0] / loc.mlon, loc.lat0 + c[:, 1] / loc.mlat])
    keep_main = shapely.transform(keep_m, to_ll)
    keep_forest = shapely.transform(keep_f, to_ll)
    t["zones"].append({"rect_main": keep_main.bounds, "rect_forest": keep_forest.bounds,
                       "keep_main": keep_main, "keep_forest": keep_forest})

    plat, plon = loc.ll(cx, cy)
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
    for rp in rpads:
        rlat, rlon = loc.ll(rp["cx"], rp["cy"])
        apt_lines.append(f"102 {rp['name']} {rlat:.8f} {rlon:.8f} {rp['hdg']:.2f} {rp['len']:.2f} {rp['wid']:.2f} "
                         "15 0 0 0.25 0")
    # ground pads: transparent in apt.dat too, the slab OBJ carries the marking
    for gp in gpads:
        glat, glon = loc.ll(gp["cx"], gp["cy"])
        apt_lines.append(f"102 {gp['name']} {glat:.8f} {glon:.8f} {gp['hdg']:.2f} {gp['len']:.2f} {gp['wid']:.2f} "
                         "15 0 0 0.25 0")
    apt_lines.append("")
    print(f"{hid}: X-Plane ground {xp_g:.1f} m, deck {deck_agl:.1f} m AGL -> {deck_msl:.1f} m ({elev_ft} ft), "
          f"pad {plen:.1f} x {pwid:.1f} m, hdg {heading:.1f}, deck snapped {snap:+.3f} m to the apt.dat feet")
    return {"id": hid, "apt_id": apt.get("id", hid), "icao": apt.get("icao_code", ""),
            "gateway_status": apt.get("gateway_status", ""),
            "name": h["name"], "city": h["city"], "lat": plat, "lon": plon,
            "pads": [f"{rp['name']} rooftop {rp['len']:.0f} x {rp['wid']:.0f} m, deck {rp['deck']:.1f} m AGL "
                     f"({round((xp_g + rp['deck']) * 3.28084)} ft MSL)" for rp in rpads]
                    + [f"{gp['name']} ground" for gp in h.get("ground_pads", [])],
            "buildings": n_campus + len(h["buildings"])}


def write_readme(path, heliports):
    """Package README: what the pack contains, for whoever finds it in Custom Scenery."""
    rows = []
    for x in heliports:
        apt = f"`{x['apt_id']}`" + (f" / {x['icao']}" if x["icao"] else "")
        note = "new"
        if x["apt_id"] != x["id"]:
            note = f"replaces `{x['apt_id']}` from Global Airports"
            if x["gateway_status"]:
                note += f" ({x['gateway_status']})"
        rows.append(f"| {apt} | {x['name'][4:] if x['name'].startswith('[H] ') else x['name']} | {x['city']} "
                    f"| {x['lat']:.5f}, {x['lon']:.5f} | {'<br>'.join(x['pads'])} | {x['buildings']} | {note} |")
    path.write_text("\n".join([
        f"# {PACK}",
        "",
        "X-Plane 12 scenery: Swiss hospital helipads (incl. rooftop pads with a hard deck) and the",
        "surrounding hospital buildings, generated from OpenStreetMap and swisstopo data.",
        "",
        f"## Heliports ({len(heliports)})",
        "",
        "| Airport ID / ICAO | Hospital | City | Pad position | Pads | Buildings | Gateway |",
        "|---|---|---|---|---|---|---|",
        *rows,
        "",
        "Airport ID is what to enter in the X-Plane map / flight configuration; start at pad `H1`.",
        "\"Replaces\" means the heliport exists in X-Plane's Global Airports (Gateway), but at an old",
        "site or without the rooftop deck; the pack reuses its id, so only one heliport of that name",
        "appears, at the correct place.",
        "",
        "## Installation",
        "",
        "- Put this folder into `Custom Scenery` (or activate it in your scenery manager).",
        "- It must be listed **above** `*Global Airports*` and other overlay packs in",
        "  `scenery_packs.ini`, otherwise the exclusion zones and Gateway replacements do not work.",
        "",
        "## Data sources and licences",
        "",
        "- Building and pad outlines: © OpenStreetMap contributors, ODbL",
        "  (<https://www.openstreetmap.org/copyright>)",
        "- Heights: free geodata of the Swiss Confederation (OGD), source: Federal Office of",
        "  Topography swisstopo (swissSURFACE3D, swissALTI3D)",
        "",
        "Generated by `build_scenery.py` (xp_swiss_helipads).",
        "",
    ]), encoding="utf-8")


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "Earth nav data").mkdir(parents=True)
    tiles = defaultdict(lambda: {"zones": [], "objs": []})
    apt = ["I", "1200 Version - CH_Hospital_Helipads generated by build_scenery.py", ""]
    heliports = []
    for f in sorted((ROOT / "hospitals").glob("*.json")):
        if f.name.endswith(".campus.json"):
            continue  # campus data, loaded by its hospital
        heliports.append(build_hospital(json.loads(f.read_text(encoding="utf-8")), tiles, apt))
    apt.append("99")
    write_readme(OUT / "README.md", heliports)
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
