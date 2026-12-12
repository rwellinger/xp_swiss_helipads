"""Build the X-Plane 12 scenery pack "CH_Hospital_Helipads" from hospitals/*.json.

Per hospital it generates:
  - an apt.dat heliport entry (transparent helipads; decks and ground pad slabs are OBJs)
  - per pad a deck OBJ (hard helideck, green TLOF perimeter lights, floodlights, lit windsock)
    and a walls OBJ for the pad block, both on the pad texture / the shared facade texture
  - one OBJ per campus building (shared facade texture with lit windows at night)
  - DSF exclusion zones (buildings/autogen around the pad, trees in a radius)
  - OBJECT placements in the overlay DSF

Usage: python build_scenery.py [--install <X-Plane Custom Scenery dir>]
"""
import json, math, os, shutil, struct, subprocess, sys, zlib
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from xp_mesh_height import DSFTOOL, XPLANE_ROOT, xp_ground  # noqa: E402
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
# Two textures:
# 1. FACADE_TEX (TEX x TEX, + _LIT), shared by all walls (campus buildings, pad blocks).
#    Two styles: A = classic hospital block (concrete spandrels, window rows with louvre
#    blinds), B = newer glass curtain wall.
#    - far LOD ("zebra"): one u per wall, floors as horizontal bands keyed to the height above
#      ground; two narrow columns at u 0..1/16, v WALL_V0..WALL_V1 covering FACADE_SPAN metres;
#      above them (v 0.5..1) the flat roof colour
#    - near LOD: walls split into BAY_W bays x storeys, each quad maps one tile, u from TILE_U:
#      ground-floor tile v 0..0.25, storey tiles v 0.25..1 in STOREY_VARIANTS rows. The rows
#      look the same by day; at night (LIT) row 0 is dark, row 1 has some windows lit, row 2
#      most of them -> picked per quad, mirrored at random, no visible pattern.
# 2. per pad (TEX x TEX/2, + _LIT): deck quadrant u 0..0.5 (pad marking), u 0.5..1:
#    v 0.75..1 windsock stripes + mast, v 0.5..0.75 plain concrete, v 0..0.5 safety-net panel.
FACADE_TEX = "facade.png"
WALL_V0, WALL_V1 = 0.01, 0.49
FACADE_Y0, FACADE_SPAN = -15.0, 90.0  # zebra band covers -15 m .. +75 m above ground
STYLE_U = (1 / 64, 3 / 64)            # zebra columns, style A / B
TILE_U = ((1 / 16, 1 / 16 + 480 / 1024), (1 / 16 + 480 / 1024, 1.0))  # tile columns A / B
TILE_V_STOREY, TILE_V_GROUND = (0.25, 0.5), (0.0, 0.25)
STOREY_VARIANTS = (50, 35, 15)        # % of storey quads per LIT row (dark / some / most lit)
BAY_W = 6.0                           # tile width: two window bays (m)
FLOOR_H, GROUND_H = 3.8, 4.2          # storey / ground floor height (m)
LOD_NEAR, LOD_FAR = 1500, 20000       # campus OBJs: detailed facade up to LOD_NEAR, zebra beyond
ROOF_UV = (1 / 32, 0.75)              # facade texture: flat roof colour
PAD_ROOF_UV = (0.75, 0.625)           # pad texture: plain concrete (ground pad plinth)
NET_U, NET_V = (0.5, 1.0), (0.0, 0.5)   # pad texture: safety-net tile
SOCK_U, SOCK_V = (0.5, 0.75), (0.75, 1.0)   # pad texture: windsock stripes (u along the sock)
MAST_UV = (0.875, 0.875)              # pad texture: white mast
WARM, COOL = np.array((255, 205, 140)), np.array((215, 228, 255))  # lit window colours
NET_WIDTH, NET_SEG = 1.5, 2.0         # helideck perimeter net: width, panel length (m)
NET_MIN_GAP = 1.0                     # draw the net only if the deck is this far above the roof
GROUND_PAD_CLEAR = 0.10               # ground pad slab: top above the highest X-Plane ground under it
GROUND_CLEAR_M = 20.0                  # ground pad: no autogen within this radius (exclude.ground_clear_m)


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


def make_pad_texture(path, deck_len, deck_wid, ground=None):
    """Pad texture (TEX x TEX/2) + _LIT. ground: None for a rooftop deck, else the ground pad
    marking style. LIT: the deck at DECK_LIT of its colour (even floodlighting, BAZL 3.11.2:
    the whole TLOF lit; the spill lights alone leave dark patches) and the windsock."""
    half = TEX // 2
    img = np.zeros((half, TEX, 4), np.uint8)
    img[..., 3] = 255
    lit = np.zeros((half, TEX, 3), np.uint8)
    # deck quadrant (u 0..0.5, v 0..1)
    img[:, 0:half, :3] = (deck_marking(deck_len, deck_wid, half) if ground is None
                          else ground_marking(deck_len, deck_wid, half, ground))
    lit[:, 0:half] = (img[:, 0:half, :3] * DECK_LIT).astype(np.uint8)
    # u 0.5..1: windsock (v 0.75..1), concrete (v 0.5..0.75), safety net (v 0..0.5)
    q = half // 2
    img[q // 2:q, half:, :3] = (112, 112, 108)
    img[q:, half:] = net_panel(half - q, half)
    c0, c1 = half, half + half // 2                      # sock: 5 bands along u
    band = (np.arange(c1 - c0) * 5 // (c1 - c0)) % 2
    sock = np.where(band[:, None] == 0, (236, 96, 24), (240, 240, 236)).astype(np.uint8)
    img[0:q // 2, c0:c1, :3] = sock[None, :, :]
    lit[0:q // 2, c0:c1] = (sock * 0.55).astype(np.uint8)[None, :, :]
    img[0:q // 2, c1:, :3] = (226, 226, 222)              # mast
    write_png(path, img)
    write_png(path.with_name(path.stem + "_LIT.png"), lit)


def make_facade_texture(path):
    """Shared facade texture + _LIT (layout see FACADE_TEX)."""
    img = np.zeros((TEX, TEX, 4), np.uint8)
    img[..., 3] = 255
    lit = np.zeros((TEX, TEX, 3), np.uint8)
    half = TEX // 2
    img[0:half, 0:TEX // 16, :3] = (112, 112, 108)       # flat roof colour (ROOF_UV)
    # zebra columns (far LOD): floors keyed to the height above ground; at night the window
    # bands glow faintly, so the campus reads as a lit block from kilometres away
    za, zb = (0, TEX // 32), (TEX // 32, TEX // 16)   # around STYLE_U[0] / STYLE_U[1]
    for row in range(half, TEX):
        hgt = facade_height(1 - (row + 0.5) / TEX)
        f = (hgt - GROUND_H) % FLOOR_H if hgt >= GROUND_H else hgt
        img[row, za[0]:za[1], :3] = (60, 72, 84) if f > 1.0 else (196, 192, 184)
        img[row, zb[0]:zb[1], :3] = (205, 208, 210) if f < 0.45 else (88, 104, 118)
        if hgt >= GROUND_H:
            lit[row, za[0]:za[1]] = (WARM * 0.28).astype(np.uint8) if f > 1.0 else 0
            lit[row, zb[0]:zb[1]] = (COOL * 0.22).astype(np.uint8) if f >= 0.45 else 0
        if 0 <= hgt < GROUND_H:
            img[row, za[0]:za[1], :3] = (70, 78, 86) if 0.3 < hgt < 3.5 else (170, 166, 158)
            img[row, zb[0]:zb[1], :3] = (70, 82, 92) if hgt < 3.8 else (190, 192, 194)
            lit[row, za[0]:za[1]] = (WARM * 0.35).astype(np.uint8) if 0.3 < hgt < 3.5 else 0
            lit[row, zb[0]:zb[1]] = (WARM * 0.35).astype(np.uint8) if hgt < 3.8 else 0
    # tiles (near LOD): ground floor + one storey row per LIT variant
    for s, (u0, u1) in enumerate(TILE_U):
        c0, c1 = round(u0 * TEX), round(u1 * TEX)
        rows = [(True, 0, TILE_V_GROUND)] + [
            (False, k, (TILE_V_STOREY[0] + 0.25 * k, TILE_V_STOREY[1] + 0.25 * k))
            for k in range(len(STOREY_VARIANTS))]
        for ground, k, (v0, v1) in rows:
            r0, r1 = round((1 - v1) * TEX), round((1 - v0) * TEX)
            img[r0:r1, c0:c1, :3], lit[r0:r1, c0:c1] = facade_tile(s, ground, r1 - r0, c1 - c0, k)
    write_png(path, img)
    write_png(path.with_name(path.stem + "_LIT.png"), lit)


def facade_tile(style, ground, h, w, variant=0):
    """One facade tile (h x w px RGB) and its LIT image: BAY_W wide, one storey (FLOOR_H) or
    the ground floor (GROUND_H) high. Image row 0 = top of the storey. Rendered at 2x and
    averaged. variant (storeys): 0 = all windows dark at night, 1 = some lit, 2 = most lit;
    the ground floor (lobbies, corridors) is always partly lit."""
    H = GROUND_H if ground else FLOOR_H
    n, m = 2 * h, 2 * w
    yy, xx = np.mgrid[0:n, 0:m]
    x = (xx + 0.5) / m * BAY_W                 # metres from the left tile edge
    y = H - (yy + 0.5) / n * H                 # metres above the storey floor
    img = np.empty((n, m, 3), float)
    lit = np.zeros((n, m, 3), float)
    rng = np.random.default_rng(7 + 2 * style + ground)
    bay = (x // (BAY_W / 2)).astype(int)       # two bays per tile
    bx = x % (BAY_W / 2)                       # position within the bay
    if style == 0:
        # A: light concrete, punched windows in rows, white frames, louvre blinds
        img[:] = (200, 196, 188)
        img[np.abs(bx - BAY_W / 4) > BAY_W / 4 - 0.12] = (184, 180, 172)   # pilaster joint
        img[y < 0.12] = (150, 147, 140)                                   # slab shadow
        wy0, wy1 = (0.35, 3.45) if ground else (0.95, 2.95)
        ww = 2.5 if ground else 2.3
        win = (np.abs(bx - BAY_W / 4) <= ww / 2) & (y >= wy0) & (y <= wy1)
        frame = win & ((np.abs(np.abs(bx - BAY_W / 4) - ww / 2) < 0.07) | (y - wy0 < 0.07)
                       | (wy1 - y < 0.07) | (np.abs(bx - BAY_W / 4) < 0.04))
        glass = win & ~frame
        shade = 0.85 + 0.25 * (y - wy0) / (wy1 - wy0)                    # sky reflection
        img[glass] = np.array((52, 66, 80)) * shade[glass][:, None]
        img[frame] = (222, 222, 218)
        img[(y > wy0) & (y < wy0 + 0.05) & win] = (110, 108, 104)       # sill shadow
        blind = np.zeros_like(glass)
        if not ground:                                                    # blind in one bay
            blind = glass & (bay == 0) & (y > wy1 - 0.9)
            img[blind] = np.where((np.mod(y[blind], 0.12) < 0.05)[:, None], (150, 150, 140), (176, 174, 164))
        glow = 0.75 + 0.25 * (y - wy0) / (wy1 - wy0)                     # ceiling light
        if ground:
            on = {0: (WARM, 0.6), 1: (WARM, 0.6)}
        else:
            on = [{}, {1: (WARM, 0.85)}, {0: (COOL, 0.8), 1: (WARM, 0.85)}][variant]
        for b, (col, k) in on.items():
            sel = glass & (bay == b)
            lit[sel] = col * k * glow[sel][:, None]
            lit[sel & blind] *= np.where((np.mod(y[sel & blind], 0.12) < 0.05), 0.15, 0.45)[:, None]
    else:
        # B: glass curtain wall, light slab band, mullions every 1.5 m (ground floor 2 m)
        img[:] = (84, 102, 118)
        img *= 0.92 + 0.16 * ((y / H) ** 1.5)[..., None]                  # reflection gradient
        pw = 2.0 if ground else 1.5
        panel = (x // pw).astype(int)
        tint = rng.normal(0, 0.04, panel.max() + 1)
        img *= (1 + tint[panel])[..., None]
        blind = np.zeros(img.shape[:2], bool)
        if not ground:                                                    # inner blinds, 1 panel
            blind = (panel == 2) & (y > 1.6) & (y < H - 0.5)
            img[blind] = (128, 136, 140)
        mull = np.abs(np.mod(x + 0.04, pw) - 0.04) < 0.05
        slab = (y > H - 0.45) if not ground else (y > H - 0.35)
        glass = ~mull & ~slab & (y >= 0.06)
        if ground:
            on = {p: (WARM, 0.55) for p in range(3)}
        else:
            on = [{}, {0: (COOL, 0.75), 1: (COOL, 0.75)},
                  {0: (WARM, 0.8), 1: (WARM, 0.8), 2: (WARM, 0.8), 3: (COOL, 0.75)}][variant]
        glow = 0.7 + 0.3 * y / H
        for p, (col, k) in on.items():
            sel = glass & (panel == p)
            lit[sel] = col * k * glow[sel][:, None]
            lit[sel & blind] *= 0.45
        img[mull] = (190, 195, 200)
        img[slab] = (210, 212, 214)
        img[y < 0.06] = (170, 172, 174)
        if ground:
            tr = (y > 2.8) & (y < 2.86)                                   # transom
            img[tr] = (190, 195, 200)
            lit[tr] = 0
    img *= 1 + rng.normal(0, 0.015, (n, m))[..., None]
    img = img.reshape(h, 2, w, 2, 3).mean(axis=(1, 3))
    lit = lit.reshape(h, 2, w, 2, 3).mean(axis=(1, 3))
    return np.clip(img, 0, 255).astype(np.uint8), np.clip(lit, 0, 255).astype(np.uint8)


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


def storey_slices(y_bot, y_top):
    """Split a wall's height into (y0, y1, v0, v1, ground) pieces: below ground a plain plinth
    (v None), above it the ground floor and the storeys, v within their tile (storeys: the
    first LIT variant row)."""
    out = []
    if y_bot < 0:
        out.append((y_bot, min(0.0, y_top), None, None, False))
    lo, f0, gnd = max(0.0, y_bot), 0.0, True
    while f0 < y_top:
        f1 = f0 + (GROUND_H if gnd else FLOOR_H)
        a, b = max(f0, lo), min(f1, y_top)
        if b - a > 0.01:
            tv0, tv1 = TILE_V_GROUND if gnd else TILE_V_STOREY
            dv = 1.5 / TEX
            t = lambda yy: tv0 + dv + (yy - f0) / (f1 - f0) * (tv1 - tv0 - 2 * dv)
            out.append((a, b, t(a), t(b), gnd))
        f0, gnd = f1, False
    return out


def wall_detail(mesh, p1, p2, y_bot, y_top, style, seed):
    """Near-LOD wall: BAY_W bays x storeys, each quad one facade tile (mirrored at random,
    storeys in a random LIT variant)."""
    (e1, n1), (e2, n2) = p1, p2
    d = math.dist(p1, p2) or 1
    nx, nz = (n2 - n1) / d, (e2 - e1) / d
    k = max(1, round(d / BAY_W))
    frac = min(1.0, d / BAY_W) if k == 1 else 1.0   # short wall: part of a tile, not squeezed
    U0, U1 = TILE_U[style]; du = 1.5 / TEX
    ua, ub = U0 + du, U0 + (U1 - U0) * frac - du
    slices = storey_slices(y_bot, y_top)
    for j in range(k):
        t0, t1 = j / k, (j + 1) / k
        a = (e1 + (e2 - e1) * t0, n1 + (n2 - n1) * t0)
        b = (e1 + (e2 - e1) * t1, n1 + (n2 - n1) * t1)
        for si, (y0, y1, v0, v1, gnd) in enumerate(slices):
            if v0 is not None and not gnd:   # storey: LIT variant row, weighted
                r, var = hash((seed, j, si, 7)) % 100, 0
                while r >= STOREY_VARIANTS[var]:
                    r -= STOREY_VARIANTS[var]; var += 1
                v0, v1 = v0 + 0.25 * var, v1 + 0.25 * var
            if v0 is None:   # plinth below ground
                uv0 = uv1 = ROOF_UV
                verts = [(a[0], y0, -a[1], nx, 0, nz, *uv0), (b[0], y0, -b[1], nx, 0, nz, *uv0),
                         (b[0], y1, -b[1], nx, 0, nz, *uv1), (a[0], y1, -a[1], nx, 0, nz, *uv1)]
            else:
                l, r = (ub, ua) if hash((seed, j, si)) % 3 == 0 else (ua, ub)
                verts = [(a[0], y0, -a[1], nx, 0, nz, l, v0), (b[0], y0, -b[1], nx, 0, nz, r, v0),
                         (b[0], y1, -b[1], nx, 0, nz, r, v1), (a[0], y1, -a[1], nx, 0, nz, l, v1)]
            mesh.add(verts, [(0, 2, 1), (0, 3, 2)])


def prism(mesh, poly_en, y_top, y_bot, style=0, bottom=False, holes=(), detail=True, seed=0):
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
    style_u = STYLE_U[style]
    for ring in [poly, *holes]:
        for i in range(len(ring)):
            if detail:
                wall_detail(mesh, ring[i], ring[(i + 1) % len(ring)], y_bot, y_top, style, seed + i)
                continue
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


# ---------------------------------------------------------------- night lighting
# BAZL "Richtlinie Spitallandeplaetze" 3.11: TLOF perimeter lights green, omnidirectional,
# steady, at most 3 m apart on an elevated TLOF (5 m on the ground), one in every corner;
# floodlights at the corners, low, not blinding; lit windsock; heliport beacon (white
# flashes, Morse "H") only where needed -> per hospital "beacon": true.
EDGE_SPACING_ROOF, EDGE_SPACING_GROUND = 3.0, 5.0
EDGE_OUT = 0.15                       # perimeter lights just outside the deck edge (m)
FLOOD_SIZE_MIN = 14.0                 # helipad_flood_sp throw (m), as in Laminar's rooftop pads
FLOOD_WIDTH = 0.8                     # cone (cos of the half angle, ~37 deg): two per corner cover its 90 deg
DECK_LIT = 0.2                        # deck texture glow at night (base for the floodlit look)
SOCK_LEN, SOCK_R0, SOCK_R1, SOCK_DROOP = 2.0, 0.25, 0.12, 12.0   # windsock (m, deg)
# Windsock mast outside the safety area (BAZL 3.6: >= 0.5 D beside an elevated FATO, ~7 m for
# EC135/H145, then the 45 deg side surface): SOCK_EDGE_DIST from the pad edge, on a roof
# (rooftop pad: roof between SOCK_ROOF_BELOW below and SOCK_ROOF_ABOVE above the deck) or
# on open ground (ground pad); no such spot -> no windsock.
SOCK_EDGE_DIST, SOCK_ROOF_BELOW, SOCK_ROOF_ABOVE = 10.0, 12.0, 1.5
SOCK_MAST_ROOF, SOCK_MAST_GROUND = 3.5, 4.5
OBST_RADIUS, OBST_ABOVE, OBST_MIN_H, OBST_TALL = 150.0, 2.0, 15.0, 60.0
OBST_SPACING = 45.0                   # red obstacle lights on the roof outline at most this far apart
OBST_TURN = 30.0                      # ... and on hull corners turning at least this much (deg)


def rect_corners(cx, cy, ux, uy, plen, pwid):
    """Corners (CCW) of the pad rectangle in its local east/north frame."""
    a, c = plen / 2, pwid / 2
    vx, vy = -uy, ux                                  # across axis
    return [(cx + sa * a * ux + sc * c * vx, cy + sa * a * uy + sc * c * vy)
            for sa, sc in ((-1, -1), (1, -1), (1, 1), (-1, 1))]


def pad_lights(cx, cy, ux, uy, plen, pwid, y, spacing):
    """LIGHT lines: green perimeter lights (every corner, <= spacing apart) and two
    floodlights per corner aimed across the deck."""
    corners = rect_corners(cx, cy, ux, uy, plen, pwid)
    out = []
    for i in range(4):
        (x1, y1), (x2, y2) = corners[i], corners[(i + 1) % 4]
        k = max(1, math.ceil(math.dist((x1, y1), (x2, y2)) / spacing))
        for j in range(k):
            t = j / k
            e, n = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
            d = math.hypot(e - cx, n - cy) or 1
            e += (e - cx) / d * EDGE_OUT; n += (n - cy) / d * EDGE_OUT
            out.append(f"LIGHT_NAMED heli_g {e:.3f} {y + 0.08:.3f} {-n:.3f}")
    size = max(FLOOD_SIZE_MIN, 0.8 * math.hypot(plen, pwid))
    for e, n in corners:
        d = math.hypot(cx - e, cy - n) or 1
        be, bn = (e - cx) / d, (n - cy) / d               # outward bisector
        ang0 = math.atan2(cy - n, cx - e)
        for da in (-25, 25):
            a = ang0 + math.radians(da)
            dx, dz, dy = math.cos(a), -math.sin(a), -0.18
            k = math.sqrt(dx * dx + dy * dy + dz * dz)
            out.append(f"LIGHT_PARAM helipad_flood_sp {e + be * 0.4:.3f} {y + 0.2:.3f} {-(n + bn * 0.4):.3f} "
                       f"1 {size:.1f} {dx / k:.3f} {dy / k:.3f} {dz / k:.3f} {FLOOD_WIDTH}")
    return out


def sock_candidates(cx, cy, ux, uy, plen, pwid):
    """Mast positions SOCK_EDGE_DIST from the pad edge, every metre, north first."""
    ring = Polygon(rect_corners(cx, cy, ux, uy, plen, pwid)).buffer(SOCK_EDGE_DIST).exterior
    pts = [ring.interpolate(d).coords[0] for d in np.arange(0.0, ring.length, 1.0)]
    return sorted(pts, key=lambda p: -p[1])


def windsock(e, n, y_base, y_top, beacon=False):
    """Lit windsock, mast at (e, n): static mast + sock turning with the wind
    (sim/graphics/animation/windsock_psi, as in Laminar's windsock: modelled along +z, rotated
    about -y). Returns (mast mesh, sock mesh, pivot (x, y, z), LIGHT lines)."""
    mx, mz = e, -n
    mast, sock = Mesh(), Mesh()
    hw = 0.05
    for (ax, az), (bx, bz) in (((-hw, -hw), (hw, -hw)), ((hw, -hw), (hw, hw)),
                               ((hw, hw), (-hw, hw)), ((-hw, hw), (-hw, -hw))):
        nx, nz = (bz - az) / (2 * hw), -(bx - ax) / (2 * hw)
        mast.add([(mx + ax, y_base, mz + az, nx, 0, nz, *MAST_UV), (mx + bx, y_base, mz + bz, nx, 0, nz, *MAST_UV),
                  (mx + bx, y_top, mz + bz, nx, 0, nz, *MAST_UV), (mx + ax, y_top, mz + az, nx, 0, nz, *MAST_UV)],
                 [(0, 1, 2), (0, 2, 3)])
    py = y_top - 0.05
    s, c = math.sin(math.radians(SOCK_DROOP)), math.cos(math.radians(SOCK_DROOP))
    seg = 10
    du, dv = 1.5 / TEX, 1.5 / (TEX // 2)
    verts = []
    for t, r in ((0.0, SOCK_R0), (SOCK_LEN, SOCK_R1)):
        u = SOCK_U[0] + du + (t / SOCK_LEN) * (SOCK_U[1] - SOCK_U[0] - 2 * du)
        for k in range(seg + 1):
            ph = 2 * math.pi * k / seg
            n1, n2 = math.cos(ph), math.sin(ph)          # radial: n1 * x + n2 * (0, c, s)
            nrm = (n1, n2 * c, n2 * s)
            verts.append((mx + r * nrm[0], py - s * t + r * nrm[1], mz + 0.12 + c * t + r * nrm[2],
                          *nrm, u, SOCK_V[0] + dv + (k / seg) * (SOCK_V[1] - SOCK_V[0] - 2 * dv)))
    sock.add(verts, [(k, k + 1, seg + 2 + k) for k in range(seg)] + [(k, seg + 2 + k, seg + 1 + k) for k in range(seg)])
    lights = [f"LIGHT_NAMED {'heli_morse_beacon' if beacon else 'obs_red_night_sml'} {mx:.3f} {y_top + 0.2:.3f} {mz:.3f}"]
    return mast, sock, (mx, py, mz), lights


def obstacle_lights(poly_en, y):
    """Red obstacle lights on the roof outline: real corners of its convex hull (turn >=
    OBST_TURN deg), more along edges longer than OBST_SPACING. Low-intensity lights
    (obs_red_night_sml, 500 cd): 16 of the 3000 cd obs_red_night on one roof (SUST) washed
    the whole campus red with their spill."""
    hull = Polygon(poly_en).buffer(0).convex_hull.simplify(1.0)
    pts = list(hull.exterior.coords)[:-1] if hull.geom_type == "Polygon" else []
    def turn(i):
        (ax, ay), (bx, by), (cx, cy) = pts[i - 1], pts[i], pts[(i + 1) % len(pts)]
        a1, a2 = math.atan2(by - ay, bx - ax), math.atan2(cy - by, cx - bx)
        return abs(math.degrees((a2 - a1 + math.pi) % (2 * math.pi) - math.pi))
    pts = [p for i, p in enumerate(pts) if turn(i) >= OBST_TURN] or pts
    out = []
    for i in range(len(pts)):
        (e1, n1), (e2, n2) = pts[i], pts[(i + 1) % len(pts)]
        k = max(1, math.ceil(math.dist(pts[i], pts[(i + 1) % len(pts)]) / OBST_SPACING))
        for j in range(k):
            e, n = e1 + (e2 - e1) * j / k, n1 + (n2 - n1) * j / k
            out.append(f"LIGHT_NAMED obs_red_night_sml {e:.3f} {y + 0.3:.3f} {-n:.3f}")
    return out


def write_obj(path, tex_name, body, deck=None, net=None, far=None, lights=(), sock=None):
    """far: low-detail body (zebra facade) -> body is drawn up to LOD_NEAR, far beyond (walls
    only). A deck OBJ keeps one LOD at every distance (the hard deck must always exist).
    sock: (mast, sock, pivot) of an animated windsock. Every texture has a _LIT companion."""
    deck = deck or Mesh(); net = net or Mesh(); far = far or Mesh()
    mast, wsock, pivot = sock or (Mesh(), Mesh(), None)
    parts = [body, deck, net, mast, wsock, far]
    allv, idx, start = [], [], []
    for m in parts:
        start.append(len(idx))
        idx += [i + len(allv) for i in m.idx]
        allv += m.vt
    tris = lambda k: f"TRIS {start[k]} {len(parts[k].idx)}"
    lit = Path(tex_name).stem + "_LIT.png"
    lines = ["I", "800", "OBJ", "", f"TEXTURE {tex_name}", f"TEXTURE_LIT {lit}",
             f"POINT_COUNTS {len(allv)} 0 0 {len(idx)}", ""]
    lines += ["VT %.3f %.3f %.3f %.3f %.3f %.3f %.5f %.5f" % v for v in allv]
    for k in range(0, len(idx) - len(idx) % 10, 10):
        lines.append("IDX10 " + " ".join(map(str, idx[k:k + 10])))
    for k in range(len(idx) - len(idx) % 10, len(idx)):
        lines.append(f"IDX {idx[k]}")
    lines.append("")
    if far.idx:
        lines += [f"ATTR_LOD 0 {LOD_NEAR}", "ATTR_no_cull", tris(0), *lights,
                  f"ATTR_LOD {LOD_NEAR} {LOD_FAR}", "ATTR_no_cull", tris(5), *lights, ""]
        path.write_text("\n".join(lines), encoding="ascii")
        return
    lines += ["ATTR_no_cull"]
    if body.idx:
        lines.append(tris(0))
    if deck.idx:
        lines += ["ATTR_hard concrete", tris(1)]
    lines.append("ATTR_no_hard")
    if net.idx:  # see-through, not landable: drawn after the deck, without hard surface.
        # Alpha cut-out, not blending: a blended net writes depth, and the roof below (another
        # OBJ, drawn later - X-Plane does not sort objects) then fails the depth test, so the
        # terrain showed through the mesh holes instead of the roof.
        lines += ["ATTR_no_blend 0.5", tris(2)]
    if mast.idx:
        px, py, pz = pivot
        lines += [tris(3), "ANIM_begin",
                  f"ANIM_trans {px:.3f} {py:.3f} {pz:.3f} {px:.3f} {py:.3f} {pz:.3f} 0 0 none",
                  "ANIM_rotate 0 -1 0 0 90 0 90 sim/graphics/animation/windsock_psi",
                  f"ANIM_trans {-px:.3f} {-py:.3f} {-pz:.3f} {-px:.3f} {-py:.3f} {-pz:.3f} 0 0 none",
                  tris(4), "ANIM_end"]
    lines += [*lights, ""]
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
    # GROUND_PAD_CLEAR above its highest point, the walls reach below its lowest point (BSSO
    # on a hill top: 5.6 m across the pad in the X-Plane mesh, the slab floated on one side).
    gpads = []
    for gp in h.get("ground_pads", []):
        en = [loc.en(*p) for p in gp["polygon"]]
        (gx, gy), (gux, guy), glen, gwid = rect_frame(en)
        gl = Local(*loc.ll(gx, gy))
        g_en = [gl.en(*p) for p in gp["polygon"]]
        g0 = xp_ground(gl.lat0, gl.lon0)
        # probes: outline every ~1 m plus an inner 1 m grid (mesh kinks can lie inside the pad)
        gpoly = Polygon(g_en).buffer(0)
        ring = gpoly.exterior
        probe = list(g_en) + [ring.interpolate(d).coords[0] for d in np.arange(0.0, ring.length, 1.0)]
        x0, y0, x1, y1 = gpoly.bounds
        probe += [(e, n) for e in np.arange(math.floor(x0), x1, 1.0) for n in np.arange(math.floor(y0), y1, 1.0)
                  if gpoly.contains(Point(e, n))]
        rel = [xp_ground(*gl.ll(e, n)) - g0 for e, n in probe]
        top = max(0.0, max(rel)) + GROUND_PAD_CLEAR
        bottom = min(0.0, min(rel)) - 1.0
        gpads.append({**gp, "poly": Polygon(en), "cx": gx, "cy": gy, "len": glen, "wid": gwid,
                      "hdg": (math.degrees(math.atan2(gux, guy)) + 360) % 180,
                      "gl": gl, "en_l": g_en, "top": top, "bottom": bottom})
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

    # walls (pad blocks + hand-drawn buildings) on the shared facade texture, near + far LOD;
    # decks in their own OBJ on the pad texture, with the night lighting
    body, bodyf = Mesh(), Mesh()
    for b in h["buildings"]:
        fp_en = [loc.en(*p) for p in b["footprint"]]
        prism(body, fp_en, b["roof_msl"] - terrain, y_bot)
        prism(bodyf, fp_en, b["roof_msl"] - terrain, y_bot, detail=False)
    # windsock site: rooftop pads first (mast on a roof), else beside a ground pad
    sock_site = None   # (pad name, e, n in that pad OBJ's frame, y_base, y_top)
    if h.get("windsock", True):
        supports = [(Polygon([loc.en(*p) for p in b["footprint"]]).buffer(0), b["roof_msl"] - terrain + snap)
                    for b in h["buildings"]]
        for b in (campus or {}).get("buildings", []):
            if b["kind"] == "roof" or "min_height_m" in b:
                continue
            fpoly = Polygon([loc.en(*p) for p in b["footprint"]]).buffer(0)
            if id(b) in under_pad:   # placed at the pad origin, roof capped below the deck
                r = min(b["roof_msl"] - terrain, min(x["deck"] for x in under_pad[id(b)]) - 0.3)
            else:                    # on the X-Plane ground at its own centroid
                blat = sum(p[0] for p in b["footprint"]) / len(b["footprint"])
                blon = sum(p[1] for p in b["footprint"]) / len(b["footprint"])
                r = xp_ground(blat, blon) + b["roof_msl"] - b["terrain_msl"] - xp_g
            supports.append((fpoly.buffer(-1.0), r))
        pads_all = [p["poly"] for p in rpads + gpads]
        best = None
        for rp in rpads:
            for e, n in sock_candidates(rp["cx"], rp["cy"], rp["ux"], rp["uy"], rp["len"], rp["wid"]):
                pt = Point(e, n)
                if min(pp.distance(pt) for pp in pads_all) < SOCK_EDGE_DIST - 0.1:
                    continue
                roofs = [r for poly, r in supports if poly.contains(pt)]
                if not roofs or not rp["deck"] - SOCK_ROOF_BELOW <= max(roofs) <= rp["deck"] + SOCK_ROOF_ABOVE:
                    continue
                score = abs(max(roofs) - rp["deck"])
                if best is None or score < best[0] - 0.01:
                    best = (score, rp["name"], e, n, max(roofs) - 1.0, max(roofs) + SOCK_MAST_ROOF)
        if best:
            sock_site = best[1:]
        elif not rpads:
            blocked = [Polygon([loc.en(*p) for p in b["footprint"]]).buffer(0).buffer(2.0)
                       for b in (campus or {}).get("buildings", [])]
            for gp in gpads:
                gl = gp["gl"]
                g0 = xp_ground(gl.lat0, gl.lon0)
                (gcx, gcy), (gux, guy), glen, gwid = rect_frame(gp["en_l"])
                for e, n in sock_candidates(gcx, gcy, gux, guy, glen, gwid):
                    pt = Point(loc.en(*gl.ll(e, n)))
                    if (any(bp.contains(pt) for bp in blocked)
                            or min(pp.distance(pt) for pp in pads_all) < SOCK_EDGE_DIST - 0.1):
                        continue
                    z = xp_ground(*gl.ll(e, n)) - g0
                    sock_site = (gp["name"], e, n, z - 0.5, z + SOCK_MAST_GROUND)
                    break
                if sock_site:
                    break
    print(f"{hid}: windsock " + (f"beside {sock_site[0]}, mast {sock_site[4] - sock_site[3]:.1f} m"
                                 if sock_site else "left out (no roof / open ground 10 m from the pad edge)"))
    beacon = h.get("beacon", False)
    for i, rp in enumerate(rpads):
        mesh, meshf = (body, bodyf) if i == 0 else (Mesh(), Mesh())
        deck, net = Mesh(), Mesh()
        # pad block: walls + hard textured top at deck height
        pad = ccw(rp["en"])
        prism(mesh, pad, rp["deck"] - 0.05, y_bot)
        prism(meshf, pad, rp["deck"] - 0.05, y_bot, detail=False)
        span = deck_span(rp["len"], rp["wid"])
        top = []
        for e, n in pad:
            a = (e - rp["cx"]) * rp["ux"] + (n - rp["cy"]) * rp["uy"]
            c = -(e - rp["cx"]) * rp["uy"] + (n - rp["cy"]) * rp["ux"]
            top.append((e, rp["deck"], -n, 0, 1, 0, 0.25 + a / span * 0.5, 0.5 + c / span))
        deck.add(top, [(a, c, b) for a, b, c in triangulate(pad)])
        # safety net only around an elevated deck: highest roof under the pad well below the deck
        under = [b["roof_msl"] - terrain for b in h["buildings"]
                 if Polygon([loc.en(*p) for p in b["footprint"]]).buffer(0).intersects(rp["poly"])]
        under += [b["roof_msl"] - terrain
                  for b in (campus or {}).get("buildings", []) if id(b) in under_pad and any(rp is x for x in under_pad[id(b)])]
        gap = rp["deck"] - max(under, default=0.0)
        if gap >= NET_MIN_GAP:
            safety_net(net, pad, rp["deck"])
        frame = (rp["cx"], rp["cy"], rp["ux"], rp["uy"], rp["len"], rp["wid"])
        lights = pad_lights(*frame, rp["deck"], EDGE_SPACING_ROOF)
        sock = None
        if sock_site and sock_site[0] == rp["name"]:
            mast, wsock, pivot, sl = windsock(*sock_site[1:], beacon)
            sock = (mast, wsock, pivot)
            lights += sl
        elif beacon and not sock_site and i == 0:   # beacon without a windsock mast: deck corner
            e, n = max(rect_corners(*frame), key=lambda p: p[1])
            lights.append(f"LIGHT_NAMED heli_morse_beacon {e:.3f} {rp['deck'] + 0.5:.3f} {-n:.3f}")
        print(f"{hid} {rp['name']}: deck {gap:.1f} m above the roof below -> safety net {'yes' if net.idx else 'no'}, "
              f"{sum(l.startswith('LIGHT_NAMED heli_g') for l in lights)} perimeter lights")
        suffix = "building" if i == 0 else rp["name"]
        tex = f"{hid}_{rp['name']}.png"
        make_pad_texture(obj_dir / tex, rp["len"], rp["wid"])
        write_obj(obj_dir / f"{hid}_{suffix}.obj", FACADE_TEX, mesh, far=meshf)
        write_obj(obj_dir / f"{hid}_{rp['name']}_deck.obj", tex, Mesh(), deck, net, lights=lights, sock=sock)
        t["objs"].append((f"objects/{hid}_{suffix}.obj", olon, olat))
        t["objs"].append((f"objects/{hid}_{rp['name']}_deck.obj", olon, olat))
    for gp in gpads:
        (gcx, gcy), (gux, guy), glen, gwid = rect_frame(gp["en_l"])
        pad = ccw(clean(gp["en_l"]))
        mesh, deck = Mesh(), Mesh()
        for i in range(len(pad)):  # plinth walls, plain concrete
            (e1, n1), (e2, n2) = pad[i], pad[(i + 1) % len(pad)]
            d = math.dist(pad[i], pad[(i + 1) % len(pad)]) or 1
            nx, nz = (n2 - n1) / d, (e2 - e1) / d
            mesh.add([(e1, gp["bottom"], -n1, nx, 0, nz, *PAD_ROOF_UV), (e2, gp["bottom"], -n2, nx, 0, nz, *PAD_ROOF_UV),
                      (e2, gp["top"], -n2, nx, 0, nz, *PAD_ROOF_UV), (e1, gp["top"], -n1, nx, 0, nz, *PAD_ROOF_UV)],
                     [(0, 2, 1), (0, 3, 2)])
        span = deck_span(glen, gwid)
        top = []
        for e, n in pad:
            a = (e - gcx) * gux + (n - gcy) * guy
            c = -(e - gcx) * guy + (n - gcy) * gux
            top.append((e, gp["top"], -n, 0, 1, 0, 0.25 + a / span * 0.5, 0.5 + c / span))
        deck.add(top, [(a, c, b) for a, b, c in triangulate(pad)])
        frame = (gcx, gcy, gux, guy, glen, gwid)
        lights = pad_lights(*frame, gp["top"], EDGE_SPACING_GROUND)
        sock = None
        if sock_site and sock_site[0] == gp["name"] and not rpads:
            mast, wsock, pivot, sl = windsock(*sock_site[1:], beacon)
            sock = (mast, wsock, pivot)
            lights += sl
        elif beacon and not sock_site and not rpads and gp is gpads[0]:
            e, n = max(rect_corners(*frame), key=lambda p: p[1])
            lights.append(f"LIGHT_NAMED heli_morse_beacon {e:.3f} {gp['top'] + 0.5:.3f} {-n:.3f}")
        name = f"{hid}_{gp['name']}_ground"
        make_pad_texture(obj_dir / f"{name}.png", glen, gwid, ground=gp.get("marking", "cross"))
        write_obj(obj_dir / f"{name}.obj", f"{name}.png", mesh, deck, lights=lights, sock=sock)
        t["objs"].append((f"objects/{name}.obj", gp["gl"].lon0, gp["gl"].lat0))
        print(f"{hid} {gp['name']}: ground pad slab {gp['top']:.2f} m above the X-Plane ground at its centre "
              f"(walls down to {gp['bottom']:.2f} m), "
              f"marking {gp.get('marking', 'cross')}")
    # obstacle lights: campus buildings near a pad rising above the deck, and tall ones anyway
    ref_msl = terrain + (min(rp["deck"] for rp in rpads) if rpads else gpads[0]["top"])
    pad_centres = [(p["cx"], p["cy"]) for p in rpads + gpads]

    # whole campus: one object per OSM building, each sitting on the X-Plane terrain
    n_campus = n_obst = 0; campus_fps = []; campus_areas = []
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
            m, mf = Mesh(), Mesh()   # near: facade tiles; far: zebra
            args = dict(style=b["osm"] % 2, bottom=bot > 0, seed=b["osm"],
                        holes=[[bl.en(*p) for p in hole] for hole in b.get("holes", [])])
            try:
                prism(m, [bl.en(*p) for p in fp], height, bot, detail=b["kind"] != "roof", **args)
                prism(mf, [bl.en(*p) for p in fp], height, bot, detail=False, **args)
            except RuntimeError:
                print(f"  skip {b['osm']} {b['name']}: footprint not triangulable")
                continue
            name = (f"objects/{hid}_r{b['osm']}_{b['rel_ring']}" if "rel_ring" in b
                    else f"objects/{hid}_b{b['osm']}")
            name += f"_p{b['part']}.obj" if "part" in b else ".obj"
            fen = [loc.en(*p) for p in fp]
            near = min(math.dist(Polygon(fen).centroid.coords[0], c) for c in pad_centres)
            obst = id(b) not in under_pad and b["kind"] != "roof" and (
                height >= OBST_TALL or (near <= OBST_RADIUS and height >= OBST_MIN_H
                                        and b["roof_msl"] > ref_msl + OBST_ABOVE))
            lights = obstacle_lights([bl.en(*p) for p in fp], height) if obst else []
            n_obst += bool(lights)
            write_obj(OUT / name, FACADE_TEX, m, far=mf, lights=lights)
            t["objs"].append((name, blon, blat))
            campus_fps.append(fp)
            n_campus += 1
    print(f"{hid}: {n_campus} campus buildings, {n_obst} with obstacle lights")

    # keep-out areas (local meters): hospital grounds + our buildings, and for trees
    # additionally a circle around the pad for a clear approach
    mg = h["exclude"]["buildings_margin_m"]; tr = h["exclude"]["trees_radius_m"]
    # approach pads: the rooftop pads, or the ground pads of a heliport without one
    apads = rpads or gpads
    shapes = [p["poly"] for p in rpads + gpads] + [Polygon([loc.en(*p) for p in b["footprint"]]) for b in h["buildings"]]
    shapes += [Polygon([loc.en(*p) for p in fp]) for fp in campus_fps]
    shapes += [Polygon([loc.en(*p) for p in a]) for a in campus_areas]
    keep_m = unary_union([s.buffer(0) for s in shapes]).buffer(mg)
    # ground pads: no autogen (its houses and trees) within ground_clear_m of the pad centre.
    # trees_radius_m only removes forest polygons; autogen blocks carry their own trees, and
    # a ground pad outside the hospital area (SLAU) otherwise sits in restored autogen.
    gc = h["exclude"].get("ground_clear_m", GROUND_CLEAR_M)
    keep_m = unary_union([keep_m] + [Point(g["cx"], g["cy"]).buffer(gc) for g in gpads])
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
    # replaced Gateway heliport without an ICAO code (STRI = XLS000O): our id as local code.
    # The X-Plane map search finds neither local_code nor an id appended to the name (tried);
    # users search by airport id or by a word of the name ("Triemli").
    nocode = apt.get("id", hid) != hid and "icao_code" not in apt
    apt_lines += [
        f"17 {elev_ft} 0 0 {apt.get('id', hid)} {h['name']}",
        f"1302 city {h['city']}",
        "1302 country CHE Switzerland",  # ISO 3166 alpha-3 + name, as in the Gateway apt.dat
        f"1302 datum_lat {plat:.8f}",
        f"1302 datum_lon {plon:.8f}",
        "1302 gui_label 3D",
        "1302 region_code LS",
    ]
    if "icao_code" in apt:
        apt_lines.append(f"1302 icao_code {apt['icao_code']}")
    elif nocode:  # also as local code, for tools that read it (not the X-Plane map search)
        apt_lines.append(f"1302 local_code {hid}")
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
    # GTN user waypoints: one per pad at its centre (all pads, in apt.dat order)
    wpts = [(rp["name"], *loc.ll(rp["cx"], rp["cy"])) for rp in rpads] \
        + [(gp["name"], *loc.ll(gp["cx"], gp["cy"])) for gp in gpads]
    return {"id": hid, "apt_id": apt.get("id", hid), "wpts": wpts, "gtn_id": h.get("gtn_id", hid),
            "icao": apt.get("icao_code", "") or (hid if apt.get("id", hid) != hid else ""),
            "gateway_status": apt.get("gateway_status", ""),
            "name": h["name"], "city": h["city"], "lat": plat, "lon": plon,
            "pads": [f"{rp['name']} rooftop {rp['len']:.0f} x {rp['wid']:.0f} m, deck {rp['deck']:.1f} m AGL "
                     f"({round((xp_g + rp['deck']) * 3.28084)} ft MSL)" for rp in rpads]
                    + [f"{gp['name']} ground" for gp in h.get("ground_pads", [])],
            "buildings": n_campus + len(h["buildings"])}


GTN_TRANSLIT = str.maketrans({"Ä": "AE", "Ö": "OE", "Ü": "UE", "À": "A", "Â": "A", "Ç": "C",
                              "É": "E", "È": "E", "Ê": "E", "Ë": "E", "Î": "I", "Ï": "I", "Ô": "O",
                              "Û": "U", "Ù": "U", "-": " ", ".": " "})


def gtn_text(s, n):
    """Upper-case A-Z, 0-9, space; at most n characters (Garmin user waypoint comment rules)."""
    s = s.upper().translate(GTN_TRANSLIT)
    s = "".join(c for c in s if c.isascii() and (c.isalnum() or c == " "))
    return " ".join(s.split())[:n].rstrip()


def navdata_airports():
    """Airport idents of the installed Navigraph navdata ({ident: name}), {} if not installed.

    Custom Data/KLN90B_Navdata/airports.txt lists every airport and heliport of the cycle
    (`HP|LSHG|H GAMPEL|lat|lon|elev`); the GTN add-ons use the same Navigraph data.
    """
    f = XPLANE_ROOT / "Custom Data" / "KLN90B_Navdata" / "airports.txt"
    if not f.exists():
        print(f"WARNING: {f} not found, GTN waypoint names not checked against the navdata")
        return {}
    apts = {}
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split("|")
        if len(parts) >= 3:
            apts[parts[1]] = parts[2]
    return apts


def write_user_wpt(path, heliports):
    """Garmin GTN user waypoint file (TDS GTNXi, RealityXP GTN, real GTN via SD card).

    Garmin 190-01007-F0 ch. 3: CSV rows `name,comment,lat,lon` without header; name up to 6
    used characters (capitals, digits), comment up to 25 (capitals, digits, space, /), lat/lon
    decimal degrees. Name: the pack id for H1 (or a hospital's only pad), id + pad name for the
    others (LSHKH2). Our ids exist only in X-Plane's apt.dat, which the GTN does not read.
    A hospital's `gtn_id` replaces the pack id where that is a real airport elsewhere in the
    Garmin/Navigraph database (LSHG = Gampel heliport, so St. Gallen is KSSG in the GTN).
    """
    nav_apts = navdata_airports()
    rows, seen = [], set()
    for x in heliports:
        for i, (pad, lat, lon) in enumerate(x["wpts"]):
            name = x["gtn_id"] if i == 0 else f"{x['gtn_id']}{pad}"
            if len(name) > 6 or not name.isalnum() or name in seen:
                sys.exit(f"{x['id']}: GTN waypoint name {name!r} too long, invalid or duplicate")
            if name in nav_apts:
                sys.exit(f"{x['id']}: GTN waypoint name {name!r} is the airport {nav_apts[name]} in the "
                         "navdata, the GTN would offer both or pick that one: set \"gtn_id\" in the hospital json")
            seen.add(name)
            hosp = x["name"][4:] if x["name"].startswith("[H] ") else x["name"]
            suffix = f" {pad}" if len(x["wpts"]) > 1 else ""
            rows.append(f"{name},{gtn_text(hosp, 25 - len(suffix))}{suffix},{lat:.6f},{lon:.6f}")
    # the GTN expects a carriage return after each row; the units run on Windows
    path.write_text("\r\n".join(rows) + "\r\n", encoding="ascii", newline="")
    return len(rows)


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
        "| Airport ID / code | Hospital | City | Pad position | Pads | Buildings | Gateway |",
        "|---|---|---|---|---|---|---|",
        *rows,
        "",
        "To find a heliport in the X-Plane map / location search, enter its airport id or ICAO",
        "code, or simply a word of the hospital name (e.g. \"Triemli\", \"Insel\"); start at pad `H1`.",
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
        "Tested only with the X-Plane default scenery and simHeaven, not with the many payware or",
        "freeware sceneries available worldwide. The pack is free; using it is your own choice.",
        "",
        "## Finding the heliports in the GPS",
        "",
        "Ids without an official ICAO code (e.g. `SEBU`) are made up for this pack. X-Plane's own",
        "GPS units, FMS and map read the pack's apt.dat and find every heliport by its airport id.",
        "A GTN 750/650 add-on (TDS GTNXi, RealityXP GTN) uses its own Garmin/Navigraph database",
        "instead and does not know these ids; import `user.wpt` from this folder as user waypoints:",
        "",
        "- TDS GTNXi: copy `user.wpt` to `C:\\ProgramData\\TDS\\GTNXi\\`, then on the unit",
        "  Home > Waypoints > Import Waypoints.",
        "- RealityXP GTN: copy it into the Garmin trainer's user waypoint folder (depends on the",
        "  trainer version, see the RealityXP manual) and import it on the unit.",
        "",
        "One waypoint per pad at its centre: the pack id for the first pad (`LSHI`), the id plus",
        "the pad name for further pads (`LSHKH2`). Exception: Kantonsspital St. Gallen is `KSSG`",
        "(`KSSGH2`) in the GTN, because `LSHG` is the Gampel heliport in the Garmin/Navigraph",
        "database. A waypoint within ~100 m of an existing user waypoint is not imported again:",
        "the GTN keeps the existing one with its name, so delete old user waypoints at a hospital",
        "before importing.",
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
    (OUT / "objects").mkdir()
    make_facade_texture(OUT / "objects" / FACADE_TEX)   # shared by all walls
    tiles = defaultdict(lambda: {"zones": [], "objs": []})
    apt = ["I", "1200 Version - CH_Hospital_Helipads generated by build_scenery.py", ""]
    heliports = []
    for f in sorted((ROOT / "hospitals").glob("*.json")):
        if f.name.endswith(".campus.json"):
            continue  # campus data, loaded by its hospital
        heliports.append(build_hospital(json.loads(f.read_text(encoding="utf-8")), tiles, apt))
    apt.append("99")
    write_readme(OUT / "README.md", heliports)
    print(f"user.wpt: {write_user_wpt(OUT / 'user.wpt', heliports)} GTN user waypoints")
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
