"""Sample swissSURFACE3D (DSM, LV95, 0.5 m) inside a WGS84 polygon and report height stats.

Usage: python roof_height.py <dsm.tif> "lat,lon;lat,lon;..."
"""
import sys
import numpy as np
import tifffile
from pyproj import Transformer

to_lv95 = Transformer.from_crs("EPSG:4326", "EPSG:2056", always_xy=True)


def load_dsm(path):
    with tifffile.TiffFile(path) as t:
        page = t.pages[0]
        arr = page.asarray().astype(np.float64)
        tie = page.tags["ModelTiepointTag"].value  # (i, j, k, X, Y, Z)
        scale = page.tags["ModelPixelScaleTag"].value  # (sx, sy, sz)
    return arr, tie[3], tie[4], scale[0], scale[1]


def point_in_poly(x, y, poly):
    inside = np.zeros_like(x, dtype=bool)
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        cond = ((y1 > y) != (y2 > y)) & (x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-12) + x1)
        inside ^= cond
    return inside


def sample(dsm, poly_wgs, holes=(), xy=False):
    """DSM values inside the polygon; with xy=True also their LV95 pixel centres."""
    arr, x0, y0, sx, sy = dsm
    poly = [to_lv95.transform(lon, lat) for lat, lon in poly_wgs]
    xs = [p[0] for p in poly]; ys = [p[1] for p in poly]
    c0 = int((min(xs) - x0) / sx); c1 = int((max(xs) - x0) / sx) + 1
    r0 = int((y0 - max(ys)) / sy); r1 = int((y0 - min(ys)) / sy) + 1
    h, w = arr.shape
    c0, c1 = max(c0, 0), min(c1, w); r0, r1 = max(r0, 0), min(r1, h)
    if c0 >= c1 or r0 >= r1:
        return (np.empty(0), np.empty(0), np.empty(0)) if xy else np.empty(0)
    sub = arr[r0:r1, c0:c1]
    cx = x0 + (np.arange(c0, c1) + 0.5) * sx
    cy = y0 - (np.arange(r0, r1) + 0.5) * sy
    gx, gy = np.meshgrid(cx, cy)
    m = point_in_poly(gx, gy, poly)
    for hole in holes:  # courtyards are not roof
        m &= ~point_in_poly(gx, gy, [to_lv95.transform(lon, lat) for lat, lon in hole])
    return (sub[m], gx[m], gy[m]) if xy else sub[m]


if __name__ == "__main__":
    dsm = load_dsm(sys.argv[1])
    for arg in sys.argv[2:]:
        pts = [tuple(map(float, p.split(","))) for p in arg.split(";")]
        v = sample(dsm, pts)
        q = np.percentile(v, [5, 25, 50, 75, 95])
        print(f"n={v.size} min={v.min():.2f} p5={q[0]:.2f} p25={q[1]:.2f} median={q[2]:.2f} "
              f"p75={q[3]:.2f} p95={q[4]:.2f} max={v.max():.2f}")
