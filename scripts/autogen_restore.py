"""Give back the X-Plane autogen/forests that our exclusion zones would wipe out.

X-Plane drops every autogen string (.ags, often 300-600 m large), autogen block,
facade or forest polygon that touches an exclusion rectangle - so a small zone
around a hospital leaves a big meadow. We therefore read those polygons from the
global scenery tile, cut the hospital "keep-out" area out of them and emit the
remainder in our own overlay DSF (our own exclusions do not affect our own DSF).

Polygons that only have lon/lat per point are clipped. Polygons with extra
per-point coordinates (e.g. facades) and autogen blocks (.agb) are re-emitted
unchanged when they stay clear of the keep-out area, otherwise dropped.

.ags windings are NOT outer ring + holes: they are consecutive open pieces of one
outer boundary (the low byte of the param = number of "active" pieces, i.e. street
fronts). We chain them into one ring, clip, and emit each result as one closed
winding with one active piece (holes are removed by splitting the polygon).
"""
import subprocess
from pathlib import Path

import shapely
from shapely.geometry import MultiPolygon, Polygon, box
from shapely.geometry.polygon import orient

from xp_mesh_height import DSFTOOL, tile_dsf

MAIN_EXT = (".ags", ".agb", ".agp", ".fac", ".pol", ".for")  # removed by obj/fac/for/str/pol exclusions
MIN_AREA_DEG2 = 50 / (111000.0 * 76000.0)  # ~50 m2
# Clipping leaves vertices centimetres apart; DSFTool quantizes overlay points to
# ~2e-6 deg, so they collapse into duplicate nodes. Snap clipped polygons to a
# coarser grid (~0.4-0.55 m) first: drops such vertices and keeps the rings valid.
SNAP_DEG = 5e-6


def read_polygons(lat, lon, window):
    """Yield (def, param, ncoords, windings) for polygons whose bbox touches window (w,s,e,n)."""
    w0, s0, e0, n0 = window
    proc = subprocess.Popen([str(DSFTOOL), "--dsf2text", str(tile_dsf(lat + 0.5, lon + 0.5)), "-"],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1 << 20)
    defs, cur, windings = [], None, []
    for line in proc.stdout:
        c = line[:9]
        if c == "POLYGON_P":                       # POLYGON_POINT
            if cur is not None:
                windings[-1].append(tuple(float(x) for x in line.split()[1:]))
        elif c == "BEGIN_WIN":
            if cur is not None:
                windings.append([])
        elif c == "BEGIN_POL":
            p = line.split()
            cur = (int(p[1]), int(p[2]), int(p[3])); windings = []
        elif c == "END_POLYG":
            if cur is not None and windings and windings[0]:
                xs = [pt[0] for pt in windings[0]]; ys = [pt[1] for pt in windings[0]]
                if max(xs) >= w0 and min(xs) <= e0 and max(ys) >= s0 and min(ys) <= n0:
                    yield defs[cur[0]], cur[1], cur[2], windings
            cur = None
        elif c == "POLYGON_D":                     # POLYGON_DEF
            defs.append(line.split(None, 1)[1].strip())
    proc.wait()


def _shape(windings):
    rings = [[pt[:2] for pt in wd] for wd in windings if len(wd) >= 3]
    if not rings:
        return None
    p = Polygon(rings[0], rings[1:])
    return p if p.is_valid else p.buffer(0)


def _ags_shape(windings):
    """Chain the open boundary pieces of an .ags polygon into one ring."""
    pieces = [list(w) for w in windings if w]
    ring = pieces.pop(0)
    while pieces:
        nxt = next((i for i, w in enumerate(pieces) if w[0][:2] == ring[-1][:2]), None)
        if nxt is None:
            nxt = min(range(len(pieces)),
                      key=lambda i: (pieces[i][0][0] - ring[-1][0]) ** 2 + (pieces[i][0][1] - ring[-1][1]) ** 2)
        w = pieces.pop(nxt)
        ring += w[1:] if w[0][:2] == ring[-1][:2] else w
    pts = [pt[:2] for pt in ring]
    if pts[0] == pts[-1]:
        pts = pts[:-1]
    if len(pts) < 3:
        return None
    p = Polygon(pts)
    return p if p.is_valid else p.buffer(0)


def _no_holes(shp):
    """Split polygons with holes (an .ags winding cannot be a hole) into hole-free parts."""
    out, todo = [], list(getattr(shp, "geoms", [shp]))
    while todo:
        g = todo.pop()
        if g.geom_type != "Polygon" or g.is_empty:
            continue
        if not g.interiors:
            out.append(g); continue
        cx = g.interiors[0].centroid.x
        x0, y0, x1, y1 = g.bounds
        for half in (box(x0 - 1e-6, y0 - 1e-6, cx, y1 + 1e-6), box(cx, y0 - 1e-6, x1 + 1e-6, y1 + 1e-6)):
            todo.extend(getattr(g.intersection(half), "geoms", [g.intersection(half)]))
    return MultiPolygon(out) if out else Polygon()


def restore(lat, lon, zones):
    """zones: list of dicts with rect_main, rect_forest (w,s,e,n), keep_main, keep_forest (shapely, lon/lat).

    Returns (polygon_defs, polygon_lines) for the DSF text."""
    ws = [z["rect_forest"] for z in zones] + [z["rect_main"] for z in zones]
    window = (min(r[0] for r in ws), min(r[1] for r in ws), max(r[2] for r in ws), max(r[3] for r in ws))
    defs, lines = [], []
    stats = {"clipped": 0, "kept": 0, "dropped": 0}

    def emit(d, param, shp):
        if d not in defs:
            defs.append(d)
        shp = shapely.set_precision(shp, SNAP_DEG)
        geoms = getattr(shp, "geoms", [shp])
        for g in geoms:
            if g.geom_type != "Polygon" or g.area < MIN_AREA_DEG2:
                continue
            g = orient(g, 1.0)  # outer CCW, holes CW
            lines.append(f"BEGIN_POLYGON {defs.index(d)} {param} 2")
            for ring in [g.exterior] + list(g.interiors):
                lines.append("BEGIN_WINDING")
                lines.extend(f"POLYGON_POINT {x:.9f} {y:.9f}" for x, y in list(ring.coords)[:-1])
                lines.append("END_WINDING")
            lines.append("END_POLYGON")

    for d, param, ncoord, windings in read_polygons(lat, lon, window):
        ext = d[d.rfind("."):].lower()
        if ext not in MAIN_EXT:
            continue
        shp = _ags_shape(windings) if ext == ".ags" else _shape(windings)
        if shp is None or shp.is_empty:
            continue
        hit = [z for z in zones if shp.intersects(box(*(z["rect_forest"] if ext == ".for" else z["rect_main"])))]
        if not hit:
            continue  # untouched by our exclusions -> X-Plane keeps the original
        keep = None
        for z in hit:
            k = z["keep_forest"] if ext == ".for" else z["keep_main"]
            keep = k if keep is None else keep.union(k)
        if ncoord == 2 and ext != ".agb":
            rest = shp.difference(keep)
            if ext == ".ags":
                rest = _no_holes(rest)
                param = (param & ~0xFF) | 1  # one closed winding, all of it street front
            if not rest.is_empty:
                emit(d, param, rest); stats["clipped"] += 1
        elif not shp.intersects(keep):
            if d not in defs:
                defs.append(d)
            lines.append(f"BEGIN_POLYGON {defs.index(d)} {param} {ncoord}")
            for wd in windings:
                lines.append("BEGIN_WINDING")
                lines += ["POLYGON_POINT " + " ".join(f"{v:.9f}" for v in pt) for pt in wd]
                lines.append("END_WINDING")
            lines.append("END_POLYGON")
            stats["kept"] += 1
        else:
            stats["dropped"] += 1
            c = shp.centroid
            print(f"  dropped {d} at {c.y:.6f},{c.x:.6f} "
                  f"(~{shp.area * 111000 * 111000 * 0.68:.0f} m2): crosses the keep-out area")
    print(f"  autogen/forest restore: {stats['clipped']} clipped, {stats['kept']} kept as is, "
          f"{stats['dropped']} dropped, {len(defs)} polygon types")
    return defs, lines
