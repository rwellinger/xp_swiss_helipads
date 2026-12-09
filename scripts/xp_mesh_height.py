"""Ground elevation of the X-Plane 12 terrain at given points.

X-Plane 12 global scenery stores terrain heights in an "elevation" raster
(1201x1201 int16, post-centric) inside each tile DSF; mesh vertices carry -32768
and take their height from that raster. X-Plane draws the triangle mesh, i.e. the
ground between the vertices is linear in each triangle, not the bilinear raster: on a
hill top (BSSO) the two differ by up to 5 m and can even slope the other way. So this
extracts raster and mesh via DSFTool and interpolates inside the mesh triangle.

Usage: python xp_mesh_height.py lat,lon [lat,lon ...]
"""
import math, os, subprocess, sys, tempfile
from collections import defaultdict
from pathlib import Path

import numpy as np

# Paths: override with environment variables XPLANE_ROOT and DSFTOOL (e.g. on macOS)
_ROOT = Path(__file__).resolve().parent.parent
DSFTOOL = Path(os.environ.get("DSFTOOL") or
               _ROOT / "tools" / "xptools" / "tools" / ("DSFTool.exe" if os.name == "nt" else "DSFTool"))
XPLANE_ROOT = Path(os.environ.get("XPLANE_ROOT", r"C:\flightsim\xp12"))
GLOBAL = XPLANE_ROOT / "Global Scenery" / "X-Plane 12 Global Scenery" / "Earth nav data"
CELL = 1 / 256  # triangle bucket size, degrees


def tile_dsf(lat, lon):
    la, lo = math.floor(lat), math.floor(lon)
    return GLOBAL / f"{math.floor(la / 10) * 10:+03d}{math.floor(lo / 10) * 10:+04d}" / f"{la:+03d}{lo:+04d}.dsf"


def height_at(grid, lat, lon):
    h, w = grid.shape
    fx = (lon - math.floor(lon)) * (w - 1)
    fy = (lat - math.floor(lat)) * (h - 1)  # row 0 = southern edge
    x0, y0 = min(int(fx), w - 2), min(int(fy), h - 2); dx, dy = fx - x0, fy - y0
    g = grid
    return (g[y0, x0] * (1 - dx) * (1 - dy) + g[y0, x0 + 1] * dx * (1 - dy)
            + g[y0 + 1, x0] * (1 - dx) * dy + g[y0 + 1, x0 + 1] * dx * dy)


def _triangles(kind, vs):
    if kind == 0:    # triangles
        return [vs[i:i + 3] for i in range(0, len(vs) - 2, 3)]
    if kind == 1:    # strip
        return [vs[i:i + 3] if i % 2 == 0 else [vs[i + 1], vs[i], vs[i + 2]] for i in range(len(vs) - 2)]
    return [[vs[0], vs[i], vs[i + 1]] for i in range(1, len(vs) - 1)]  # fan


def load_tile(dsf):
    """-> (elevation raster, {bucket: [(lon/lat corners 3x2, heights 3)]})"""
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "t.txt"
        subprocess.run([str(DSFTOOL), "--dsf2text", str(dsf), str(out)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        meta = None; tris = []; kind = None; vs = []
        with open(out, encoding="ascii", errors="replace") as f:
            for line in f:
                if line.startswith("PATCH_VERTEX"):
                    if kind is not None:
                        a = line.split(None, 4)
                        vs.append((float(a[1]), float(a[2]), float(a[3])))
                elif line.startswith("BEGIN_PRIMITIVE"):
                    kind = int(line.split()[1]); vs = []
                elif line.startswith("END_PRIMITIVE"):
                    tris += _triangles(kind, vs); kind = None
                elif line.startswith("RASTER_DATA") and meta is None:
                    meta = line
        kv = dict(t.split("=") for t in meta.split() if "=" in t)
        w, h = int(kv["width"]), int(kv["height"])
        raw = np.fromfile(str(out) + ".elevation.raw", dtype="<i2")
        grid = raw.reshape(h, w).astype(np.float64) * float(kv["scale"]) + float(kv["offset"])
    # the overlay patches repeat the base mesh triangles: keep each triangle once
    tris = list({tuple(t): t for t in tris}.values())
    zcache = {}
    buckets = defaultdict(list)
    for t in tris:
        xy = np.array([(v[0], v[1]) for v in t])
        z = np.array([v[2] if v[2] > -30000 else zcache.setdefault(v[:2], height_at(grid, v[1], v[0]))
                      for v in t])
        x0, y0 = xy.min(axis=0); x1, y1 = xy.max(axis=0)
        for i in range(math.floor(x0 / CELL), math.floor(x1 / CELL) + 1):
            for j in range(math.floor(y0 / CELL), math.floor(y1 / CELL) + 1):
                buckets[(i, j)].append((xy, z))
    return grid, buckets


_cache = {}


def _tile(lat, lon):
    key = (math.floor(lat), math.floor(lon))
    if key not in _cache:
        _cache[key] = load_tile(tile_dsf(lat, lon))
    return _cache[key]


def xp_ground(lat, lon):
    """Height of the drawn X-Plane ground (mesh triangle) at lat/lon; raster if no triangle."""
    grid, buckets = _tile(lat, lon)
    for xy, z in buckets.get((math.floor(lon / CELL), math.floor(lat / CELL)), ()):
        (x1, y1), (x2, y2), (x3, y3) = xy
        d = (y2 - y3) * (x1 - x3) + (x3 - x2) * (y1 - y3)
        if d == 0:
            continue
        a = ((y2 - y3) * (lon - x3) + (x3 - x2) * (lat - y3)) / d
        b = ((y3 - y1) * (lon - x3) + (x1 - x3) * (lat - y3)) / d
        if min(a, b, 1 - a - b) >= -1e-9:
            return float(a * z[0] + b * z[1] + (1 - a - b) * z[2])
    return float(height_at(grid, lat, lon))


def xp_raster(lat, lon):
    """Bilinear height from the elevation raster (not what X-Plane draws; for comparison)."""
    return float(height_at(_tile(lat, lon)[0], lat, lon))


if __name__ == "__main__":
    for a in sys.argv[1:]:
        lat, lon = map(float, a.split(","))
        print(f"{lat:.7f},{lon:.7f}: mesh {xp_ground(lat, lon):.2f} m, raster {xp_raster(lat, lon):.2f} m")
