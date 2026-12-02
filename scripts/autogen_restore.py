"""Give back the X-Plane autogen/forests that our exclusion zones would wipe out.

X-Plane drops every autogen string (.ags, often 300-600 m large), autogen block,
facade or forest polygon that touches an exclusion rectangle - so a small zone
around a hospital leaves a big meadow. We therefore read those polygons from the
global scenery tile, cut the hospital "keep-out" area out of them and emit the
remainder in our own overlay DSF (our own exclusions do not affect our own DSF).

Polygons that only have lon/lat per point are clipped. Polygons with extra
per-point coordinates (e.g. facades) are re-emitted unchanged when they stay
clear of the keep-out area, otherwise dropped.
"""
import subprocess
from pathlib import Path

from shapely.geometry import Polygon, box
from shapely.geometry.polygon import orient

from xp_mesh_height import DSFTOOL, tile_dsf

MAIN_EXT = (".ags", ".agb", ".agp", ".fac", ".pol", ".for")  # removed by obj/fac/for/str/pol exclusions
MIN_AREA_DEG2 = 50 / (111000.0 * 76000.0)  # ~50 m2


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
        shp = _shape(windings)
        if shp is None or shp.is_empty:
            continue
        hit = [z for z in zones if shp.intersects(box(*(z["rect_forest"] if ext == ".for" else z["rect_main"])))]
        if not hit:
            continue  # untouched by our exclusions -> X-Plane keeps the original
        keep = None
        for z in hit:
            k = z["keep_forest"] if ext == ".for" else z["keep_main"]
            keep = k if keep is None else keep.union(k)
        if ncoord == 2:
            rest = shp.difference(keep)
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
    print(f"  autogen/forest restore: {stats['clipped']} clipped, {stats['kept']} kept as is, "
          f"{stats['dropped']} dropped, {len(defs)} polygon types")
    return defs, lines
