"""Ground elevation of the X-Plane 12 terrain at given points.

X-Plane 12 global scenery stores terrain heights in an "elevation" raster
(1201x1201 int16, post-centric) inside each tile DSF; mesh vertices carry -32768.
This extracts that raster via DSFTool and interpolates bilinearly.

Usage: python xp_mesh_height.py <tile.dsf> lat,lon [lat,lon ...]
"""
import math, os, subprocess, sys, tempfile
from pathlib import Path

import numpy as np

# Paths: override with environment variables XPLANE_ROOT and DSFTOOL (e.g. on macOS)
_ROOT = Path(__file__).resolve().parent.parent
DSFTOOL = Path(os.environ.get("DSFTOOL") or
               _ROOT / "tools" / "xptools" / "tools" / ("DSFTool.exe" if os.name == "nt" else "DSFTool"))
XPLANE_ROOT = Path(os.environ.get("XPLANE_ROOT", r"C:\flightsim\xp12"))
GLOBAL = XPLANE_ROOT / "Global Scenery" / "X-Plane 12 Global Scenery" / "Earth nav data"


def tile_dsf(lat, lon):
    la, lo = math.floor(lat), math.floor(lon)
    return GLOBAL / f"{math.floor(la / 10) * 10:+03d}{math.floor(lo / 10) * 10:+04d}" / f"{la:+03d}{lo:+04d}.dsf"


def load_elevation(dsf):
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "t.txt"
        subprocess.run([str(DSFTOOL), "--dsf2text", str(dsf), str(out)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        meta = None
        with open(out, encoding="ascii", errors="replace") as f:
            for line in f:
                if line.startswith("RASTER_DATA"):
                    meta = line; break
        kv = dict(t.split("=") for t in meta.split() if "=" in t)
        w, h = int(kv["width"]), int(kv["height"])
        raw = np.fromfile(str(out) + ".elevation.raw", dtype="<i2")
        return raw.reshape(h, w).astype(np.float64) * float(kv["scale"]) + float(kv["offset"])


def height_at(grid, lat, lon):
    h, w = grid.shape
    fx = (lon - math.floor(lon)) * (w - 1)
    fy = (lat - math.floor(lat)) * (h - 1)  # row 0 = southern edge
    x0, y0 = int(fx), int(fy); dx, dy = fx - x0, fy - y0
    g = grid
    return (g[y0, x0] * (1 - dx) * (1 - dy) + g[y0, x0 + 1] * dx * (1 - dy)
            + g[y0 + 1, x0] * (1 - dx) * dy + g[y0 + 1, x0 + 1] * dx * dy)


_cache = {}


def xp_ground(lat, lon):
    key = (math.floor(lat), math.floor(lon))
    if key not in _cache:
        _cache[key] = load_elevation(tile_dsf(lat, lon))
    return height_at(_cache[key], lat, lon)


if __name__ == "__main__":
    for a in sys.argv[1:]:
        lat, lon = map(float, a.split(","))
        print(f"{lat:.7f},{lon:.7f}: {xp_ground(lat, lon):.2f} m")
