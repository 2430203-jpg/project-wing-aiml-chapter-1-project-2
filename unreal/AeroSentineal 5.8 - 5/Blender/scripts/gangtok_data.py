"""Turn the OpenStreetMap extract and Copernicus heights into the ground model the world is built from.

Metres throughout. X is east and Y is north of ORIGIN in UTM zone 45N, the projection Unreal's
GeoReferencingSystem uses, so a building stands at its real latitude and longitude in the simulator.
Z is metres above ORIGIN_ALT. Needs numpy only.
"""
import math
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

SOURCE = Path(__file__).resolve().parents[1] / "sources/Gangtok"
ORIGIN, ORIGIN_ALT = (27.34935, 88.64715), 1800.0
HALF, CELL = 2560.0, 2.5            # the world is a 5,120 m square; working raster spacing
TILES, TILE = 8, 640.0
FINE_RADIUS = 1000.0                # tiles this close to the dock get 5 m ground, the rest 10 m
DOCK_SEARCH = (-1900, -1200, -1500, -1000)
WIDTH = {"trunk": 8.0, "primary": 7.5, "tertiary": 6.0, "unclassified": 5.0, "residential": 4.5, "service": 4.0,
         "track": 3.2, "path": 1.6, "footway": 1.6, "steps": 1.8}
RNG = np.random.default_rng(88)


def utm(lat, lon):
    """WGS84 to UTM zone 45N, Krueger series (sub-millimetre here)."""
    a, f = 6378137.0, 1 / 298.257223563
    n = f / (2 - f)
    A = a / (1 + n) * (1 + n**2 / 4 + n**4 / 64)
    al = (n / 2 - 2 * n**2 / 3 + 5 * n**3 / 16, 13 * n**2 / 48 - 3 * n**3 / 5, 61 * n**3 / 240)
    la, dl = np.radians(lat), np.radians(np.asarray(lon) - 87.0)
    k = 2 * math.sqrt(n) / (1 + n)
    t = np.sinh(np.arctanh(np.sin(la)) - k * np.arctanh(k * np.sin(la)))
    xi, eta = np.arctan2(t, np.cos(dl)), np.arctanh(np.sin(dl) / np.sqrt(1 + t * t))
    e = eta + sum(c * np.cos(2 * j * xi) * np.sinh(2 * j * eta) for j, c in enumerate(al, 1))
    nn = xi + sum(c * np.sin(2 * j * xi) * np.cosh(2 * j * eta) for j, c in enumerate(al, 1))
    return 500000 + 0.9996 * A * e, 0.9996 * A * nn


E0, N0 = utm(*ORIGIN)


def local(lat, lon):
    e, n = utm(lat, lon)
    return e - E0, n - N0


_g = [(la, lo) for la in (27.0, 27.35, 28.0) for lo in (88.0, 88.65, 89.0)]
_xy = np.array([local(*p) for p in _g])
_B = lambda x, y: np.stack([np.ones_like(x), x, y, x * x, x * y, y * y, x**3 * 0 + x * x * y, x * y * y], -1)
_C = np.linalg.lstsq(_B(_xy[:, 0] / 1e5, _xy[:, 1] / 1e5), np.array(_g), rcond=None)[0]


def geographic(x, y):
    """Local metres to latitude and longitude: a fitted guess, corrected by Newton steps on the exact projection."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    g = _B(x / 1e5, y / 1e5) @ _C
    lat, lon = g[..., 0], g[..., 1]
    for _ in range(3):
        px, py = local(lat, lon)
        lat, lon = lat + (y - py) / 110800, lon + (x - px) / (111320 * np.cos(np.radians(lat)))
    return lat, lon


def cubic(img, r, c):
    """Catmull-Rom sample of img at fractional row and column."""
    i, j = np.floor(r).astype(int), np.floor(c).astype(int)
    w = lambda t: (((-t + 2) * t - 1) * t / 2, ((3 * t - 5) * t * t + 2) / 2, ((-3 * t + 4) * t + 1) * t / 2, (t - 1) * t * t / 2)
    wr, wc = w(r - i), w(c - j)
    pick = lambda a, b: img[np.clip(i + a - 1, 0, img.shape[0] - 1), np.clip(j + b - 1, 0, img.shape[1] - 1)]
    return sum(wr[a] * sum(wc[b] * pick(a, b) for b in range(4)) for a in range(4))


def blur(a, sigma):
    r = int(3 * sigma + 1); k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2); k /= k.sum()
    for ax in (0, 1):
        p = np.pad(a, [(r, r) if x == ax else (0, 0) for x in (0, 1)], mode="edge")
        c = np.zeros_like(a, dtype=float)
        for q, w in enumerate(k):
            c += w * (p[q:q + a.shape[0]] if ax == 0 else p[:, q:q + a.shape[1]])
        a = c
    return a


def noise(shape, period, seed, octaves=4):
    """Smooth fractal noise, roughly -1 to 1; period is in cells."""
    g = np.random.default_rng(seed); out = np.zeros(shape); amp = total = 0.0
    r, c = np.mgrid[0:shape[0], 0:shape[1]].astype(float)
    amp = 1.0
    for o in range(octaves):
        p = period / 2**o
        if p < 2: break
        n = (int(shape[0] / p) + 4, int(shape[1] / p) + 4)
        out += amp * cubic(g.uniform(-1, 1, n), r / p + 1, c / p + 1); total += amp; amp *= 0.5
    return out / total * 1.6


_elev = np.load(SOURCE / "elevation.npz")


def heights(x, y, far=False):
    """Surveyed height above the origin at local metres."""
    lat, lon = geographic(x, y)
    if far:
        s = int(_elev["far_step"]); return cubic(_elev["far"], ((28 - lat) * 3600 - (s - 1) / 2) / s, ((lon - 88) * 3600 - (s - 1) / 2) / s) - ORIGIN_ALT
    r0, c0 = _elev["near_rc"]
    return cubic(_near, (28 - lat) * 3600 - r0, (lon - 88) * 3600 - c0) - ORIGIN_ALT


_near = blur(_elev["near"].astype(float), 0.8)


def resample(P, step):
    P = np.asarray(P, float); d = np.r_[0, np.cumsum(np.hypot(*np.diff(P, axis=0).T))]
    keep = np.r_[True, np.diff(d) > 1e-6]; P, d = P[keep], d[keep]
    if len(P) < 2: return P
    s = np.linspace(0, d[-1], max(2, int(round(d[-1] / step)) + 1))
    return np.stack([np.interp(s, d, P[:, 0]), np.interp(s, d, P[:, 1])], 1)


def clip_runs(P, half=HALF - 6):
    inside = (np.abs(P) < half).all(1); runs, cur = [], []
    for p, k in zip(P, inside):
        if k: cur.append(p)
        elif cur: runs.append(np.array(cur)); cur = []
    if cur: runs.append(np.array(cur))
    return [r for r in runs if len(r) >= 3]


def smooth_line(z, n):
    if len(z) < 5: return z
    n = min(n, (len(z) - 1) // 2); k = np.hanning(2 * n + 3)[1:-1]; k /= k.sum()
    a, b = 2 * z[0] - z[1:n + 1][::-1], 2 * z[-1] - z[-n - 1:-1][::-1]
    return np.convolve(np.r_[a, z, b], k, "valid")


class Raster:
    n = int(2 * HALF / CELL) + 1
    ax = np.linspace(-HALF, HALF, n)

    @staticmethod
    def sample(img, x, y):
        c, r = (np.asarray(x) + HALF) / CELL, (np.asarray(y) + HALF) / CELL
        i, j = np.clip(r.astype(int), 0, Raster.n - 2), np.clip(c.astype(int), 0, Raster.n - 2)
        f, g = np.clip(r - i, 0, 1), np.clip(c - j, 0, 1)
        return (img[i, j] * (1 - g) + img[i, j + 1] * g) * (1 - f) + (img[i + 1, j] * (1 - g) + img[i + 1, j + 1] * g) * f

    @staticmethod
    def stamp(points, radius, values=None):
        """Distance to the nearest point, and the distance-weighted mean of values, out to radius."""
        dist = np.full((Raster.n, Raster.n), 1e6); acc = np.zeros_like(dist); wsum = np.zeros_like(dist)
        radius = np.broadcast_to(radius, len(points))
        for k, (x, y) in enumerate(points):
            m = int(radius[k] / CELL) + 1; ci, cj = int(round((y + HALF) / CELL)), int(round((x + HALF) / CELL))
            s = np.s_[max(ci - m, 0):ci + m + 1, max(cj - m, 0):cj + m + 1]
            d = np.hypot(Raster.ax[s[0]][:, None] - y, Raster.ax[s[1]][None, :] - x)
            np.minimum(dist[s], d, out=dist[s])
            if values is not None:
                w = np.clip(1 - d / radius[k], 0, 1) ** 4; acc[s] += w * values[k]; wsum[s] += w
        return dist, acc / np.maximum(wsum, 1e-9)


def polygon_mask(P):
    """Cells inside a closed ring, by even-odd crossing."""
    P = np.asarray(P); X, Y = np.meshgrid(Raster.ax, Raster.ax)
    lo, hi = P.min(0), P.max(0); box = (X >= lo[0]) & (X <= hi[0]) & (Y >= lo[1]) & (Y <= hi[1])
    x, y = X[box], Y[box]; ins = np.zeros(len(x), bool)
    for (x1, y1), (x2, y2) in zip(P, np.roll(P, -1, 0)):
        if y1 != y2: ins ^= ((y1 > y) != (y2 > y)) & (x < (x2 - x1) * (y - y1) / (y2 - y1) + x1)
    out = np.zeros_like(box); out[box] = ins
    return out


def load_osm():
    root = ET.parse(SOURCE / "map.osm").getroot()
    nodes = {n.get("id"): (float(n.get("lat")), float(n.get("lon"))) for n in root.iter("node")}
    tags = lambda e: {t.get("k"): t.get("v") for t in e.findall("tag")}
    ways = {}
    for w in root.findall("way"):
        P = np.array([nodes[n.get("ref")] for n in w.findall("nd") if n.get("ref") in nodes])
        if len(P) > 1: ways[w.get("id")] = (np.stack(local(P[:, 0], P[:, 1]), 1), tags(w))
    points = [(np.array(local(*nodes[n.get("id")])), tags(n)) for n in root.findall("node") if n.findall("tag")]
    return ways, points


def build():
    ways, points = load_osm()
    X, Y = np.meshgrid(Raster.ax, Raster.ax)
    H = heights(X, Y)
    gy, gx = np.gradient(blur(H, 6), CELL); steep = np.hypot(gx, gy)
    # The 30 m survey cannot hold gullies and hummocks; add plausible ones, stronger where it is steep.
    H += noise(H.shape, 26, 1) * (0.35 + 1.1 * np.clip(steep, 0, 1))
    base = H.copy()

    buildings = []
    for P, t in ways.values():
        if "building" in t and len(P) > 3 and (np.abs(P.mean(0)) < HALF - 20).all():
            ring = P[:-1] if np.allclose(P[0], P[-1]) else P
            area = 0.5 * np.sum(ring[:, 0] * np.roll(ring[:, 1], -1) - np.roll(ring[:, 0], -1) * ring[:, 1])
            buildings.append((ring if area > 0 else ring[::-1], t, abs(area)))

    # Streams: run downhill along a cut bed.
    streams, pts, zs, rad = [], [], [], []
    for P, t in ways.values():
        if t.get("waterway") not in ("stream", "river"): continue
        for run in clip_runs(resample(P, 4.0)):
            half = 4.5 if t["waterway"] == "river" else 2.2
            z = smooth_line(Raster.sample(base, *run.T), 8)
            if z[-1] > z[0]: run, z = run[::-1], z[::-1]
            z = np.maximum(np.minimum.accumulate(z), z - 9) - (2.4 if half > 3 else 1.5)
            streams.append((run, z, half)); pts += list(run); zs += list(z); rad += [half + 12] * len(run)
    d, target = Raster.stamp(np.array(pts), np.array(rad), np.array(zs)); water_d = d
    t = np.clip((d - 2.5) / 11, 0, 1); t = t * t * (3 - 2 * t)
    H = np.where(d < 13, np.minimum(H, target * (1 - t) + H * t), H)

    # Roads: bench a level carriageway into the slope.
    roads, pts, zs, rad, hw = [], [], [], [], []
    for P, t in ways.values():
        kind = t.get("highway")
        if kind not in WIDTH: continue
        for run in clip_runs(resample(P, 4.0 if WIDTH[kind] > 3 else 3.0)):
            bridge = "bridge" in t and kind not in ("path", "footway", "steps")
            z = smooth_line(Raster.sample(H, *run.T), 12 if WIDTH[kind] > 3 else 2)
            if bridge: z = np.linspace(z[0], z[-1], len(z)) + 0.8 * np.sin(np.linspace(0, math.pi, len(z)))
            roads.append((run, z, WIDTH[kind], kind, bridge, t.get("surface", "")))
            if WIDTH[kind] > 3 and not bridge:
                pts += list(run); zs += list(z); rad += [WIDTH[kind] / 2 + 13] * len(run); hw += [WIDTH[kind] / 2] * len(run)
    d, target = Raster.stamp(np.array(pts), np.array(rad), np.array(zs))
    t = np.clip((d - 5.5) / 9, 0, 1); t = t * t * (3 - 2 * t)
    H = np.where(d < 14.5, target * (1 - t) + H * t, H); road_d = d
    path_d, _ = Raster.stamp(np.concatenate([r[0] for r in roads if r[2] < 3]), 8.0)

    corners = np.concatenate([resample(np.vstack([b[0], b[0][:1]]), 4) for b in buildings] + [b[0].mean(0)[None] for b in buildings])
    build_d, _ = Raster.stamp(corners, 45.0)

    # Dock: the flattest clear spot in the main settlement.
    slope = np.hypot(*np.gradient(blur(H, 2.5), CELL)[::-1])
    x0, x1, y0, y1 = DOCK_SEARCH
    ok = (X > x0) & (X < x1) & (Y > y0) & (Y < y1) & (build_d > 34) & (build_d < 44) & (road_d > 14) & (water_d > 30) & (path_d > 6)
    i, j = np.unravel_index(np.argmin(np.where(ok, slope, 9)), slope.shape)
    dock = np.array([Raster.ax[j], Raster.ax[i]]); dd = np.hypot(X - dock[0], Y - dock[1])
    zd = float(H[dd < 7].max()); t = np.clip((dd - 8) / 14, 0, 1); t = t * t * (3 - 2 * t)
    H = np.where(dd < 22, zd * (1 - t) + H * t, H)

    wood = np.zeros(H.shape, bool); settled = np.zeros(H.shape, bool); works = []
    for P, tg in ways.values():
        if len(P) > 3 and (tg.get("landuse") == "forest" or tg.get("natural") == "wood"): wood |= polygon_mask(P)
        if tg.get("landuse") in ("residential", "recreation_ground") or tg.get("leisure") == "garden": settled |= polygon_mask(P)
        if tg.get("man_made") == "wastewater_plant" or tg.get("amenity") == "parking": works.append((P.mean(0), tg))
    return dict(H=H, slope=slope, water_d=water_d, road_d=road_d, path_d=path_d, build_d=build_d, dock=dock, dock_z=zd, wood=wood,
                settled=settled, works=works, buildings=buildings, streams=streams, roads=roads, points=points, ways=ways, X=X, Y=Y, dd=dd)


def tile_origin(i, j):
    return -HALF + i * TILE, -HALF + j * TILE


def tile_step(i, j, dock):
    x, y = tile_origin(i, j)
    dx, dy = max(x - dock[0], 0, dock[0] - x - TILE), max(y - dock[1], 0, dock[1] - y - TILE)
    return 5.0 if math.hypot(dx, dy) < FINE_RADIUS else 10.0


def make_ground(w):
    """Height of the triangulated terrain mesh itself, so that roads and trees sit on what is drawn."""
    grids = {(i, j): tile_step(i, j, w["dock"]) for i in range(TILES) for j in range(TILES)}
    step = np.array([[grids[i, j] for i in range(TILES)] for j in range(TILES)])

    def ground(x, y):
        x, y = np.asarray(x, float), np.asarray(y, float)
        s = step[np.clip(((y + HALF) / TILE).astype(int), 0, TILES - 1), np.clip(((x + HALF) / TILE).astype(int), 0, TILES - 1)]
        u, v = (x + HALF) / s, (y + HALF) / s; iu, iv = np.floor(u), np.floor(v); fu, fv = u - iu, v - iv
        h = lambda a, b: Raster.sample(w["H"], (iu + a) * s - HALF, (iv + b) * s - HALF)
        a, b, c, d = h(0, 0), h(1, 0), h(0, 1), h(1, 1)
        return np.where(fu >= fv, a + (b - a) * fu + (d - b) * fv, a + (d - c) * fu + (c - a) * fv)
    return ground


if __name__ == "__main__":
    import time
    t0 = time.time(); w = build(); g = make_ground(w)
    print("dock", w["dock"], w["dock_z"] + ORIGIN_ALT, geographic(*w["dock"]), "slope there", w["slope"][w["dd"] < 1])
    print("height", w["H"].min() + ORIGIN_ALT, w["H"].max() + ORIGIN_ALT, "buildings", len(w["buildings"]), "roads", len(w["roads"]),
          "road km", sum(len(r[0]) for r in w["roads"]) * 4 / 1000, "streams", len(w["streams"]), "wood", w["wood"].mean(), "settled", w["settled"].mean(),
          "works", [(p.round(), t) for p, t in w["works"]])
    near = w["dd"] < 800; print("relief within 800 m", w["H"][near].min() - w["dock_z"], w["H"][near].max() - w["dock_z"], "steep>45deg", (w["slope"][near] > 1).mean())
    print("buildings within 800 m", sum(np.hypot(*(b[0].mean(0) - w["dock"])) < 800 for b in w["buildings"]))
    la, lo = 27.341, 88.633; x, y = local(la, lo); print("roundtrip", np.array(geographic(x, y)) - (la, lo)); print(round(time.time() - t0, 1), "s")
