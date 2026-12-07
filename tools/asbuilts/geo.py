"""Small geometry helpers shared by the as-built tools (feet, EPSG:2278)."""
import bisect
import math

from pyproj import Transformer

FWD = Transformer.from_crs(4326, 2278, always_xy=True)  # lon/lat -> Texas South Central ft
INV = Transformer.from_crs(2278, 4326, always_xy=True)


def to_ft(lonlat):
    xs, ys = FWD.transform([p[0] for p in lonlat], [p[1] for p in lonlat])
    return list(zip(xs, ys))


def to_ll(pts):
    xs, ys = INV.transform([p[0] for p in pts], [p[1] for p in pts])
    return list(zip(xs, ys))


class Corridor:
    def __init__(self, lonlat):
        self.pts = to_ft(lonlat)
        self.cum = [0.0]
        for a, b in zip(self.pts, self.pts[1:]):
            self.cum.append(self.cum[-1] + math.dist(a, b))
        self.length = self.cum[-1]

    def project(self, p):
        """point (ft) -> (distance along, signed offset left of +direction, segment idx)"""
        best = (float('inf'), 0, 0, 0)
        for i, (a, b) in enumerate(zip(self.pts, self.pts[1:])):
            dx, dy = b[0] - a[0], b[1] - a[1]
            L2 = dx * dx + dy * dy or 1e-9
            t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
            qx, qy = a[0] + t * dx, a[1] + t * dy
            d2 = (p[0] - qx) ** 2 + (p[1] - qy) ** 2
            if d2 < best[0]:
                side = 1 if (dx * (p[1] - a[1]) - dy * (p[0] - a[0])) > 0 else -1
                best = (d2, self.cum[i] + t * math.sqrt(L2), side * math.sqrt(d2), i)
        return best[1], best[2], best[3]

    def point(self, d):
        """distance along (ft, clamped) -> (x, y, unit tangent)"""
        d = max(0.0, min(self.length, d))
        i = min(bisect.bisect_right(self.cum, d) - 1, len(self.pts) - 2)
        a, b = self.pts[i], self.pts[i + 1]
        L = (self.cum[i + 1] - self.cum[i]) or 1e-9
        t = (d - self.cum[i]) / L
        return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]),
                ((b[0] - a[0]) / L, (b[1] - a[1]) / L))

    def ground(self, d, v):
        """distance along + left offset -> point (ft)"""
        x, y, (tx, ty) = self.point(d)
        return x - ty * v, y + tx * v

    def slice(self, d0, d1, step=50.0):
        """polyline (ft) between two distances"""
        if d1 < d0:
            d0, d1 = d1, d0
        n = max(2, int((d1 - d0) / step) + 1)
        return [self.point(d0 + (d1 - d0) * k / (n - 1))[:2] for k in range(n)]
