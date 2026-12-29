"""Build the Gangtok training world from OpenStreetMap and Copernicus heights.

    blender -b --factory-startup --python Blender/scripts/build_gangtok_world.py

Writes FBX meshes, textures and world.json to Blender/exports/Gangtok and the assembled scene to
Blender/sources/Gangtok/GangtokWorld.blend. Content/Python/import_gangtok_world.py takes it from there.

Roads and streams are painted on the terrain from a distance map, so they add no geometry and cannot
flicker or float when the terrain changes detail. Footprints, routes and heights are real. The map holds no
storeys, colours or individual trees: those are plausible inventions from a fixed seed.
"""
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.geometry import convex_hull_2d, tessellate_polygon

sys.path.insert(0, str(Path(__file__).parent))
import gangtok_data as gd  # noqa: E402
from gangtok_data import CELL, HALF, ORIGIN_ALT, TILE, TILES, Raster  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "exports/Gangtok"
OUT.mkdir(parents=True, exist_ok=True)
RNG = np.random.default_rng(271)
PLAIN, TIN, FACADE = 0.1, 0.5, 0.9      # UV1.x picks the surface pattern in the building material
BAY, FLOOR = 3.2, 3.1
NEAR = 1050.0                           # dense, solid trees inside this distance of the dock
WALLS = [(.72, .62, .46), (.62, .66, .60), (.75, .70, .62), (.45, .60, .62), (.70, .45, .36), (.55, .62, .42), (.78, .74, .70), (.66, .52, .56)]
ROOFS = [(.10, .24, .16), (.34, .09, .06), (.10, .19, .32), (.30, .20, .14), (.36, .37, .37)]
CONCRETE, ASPHALT, DARK, GOLD, RED = (.42, .41, .39), (.07, .07, .075), (.05, .05, .055), (.62, .40, .08), (.40, .05, .04)

for block in (bpy.data.objects, bpy.data.meshes, bpy.data.materials):
    for item in list(block): block.remove(item)
bpy.context.scene.unit_settings.system = "METRIC"


def collection(name):
    c = bpy.data.collections.new(name); bpy.context.scene.collection.children.link(c); return c


COL = {n: collection("COL_" + n) for n in ("Terrain", "Far", "Buildings", "Kit", "Collision", "LODs", "Scatter")}


class Geo:
    """Faces with per-corner UVs, pattern and colour."""
    def __init__(self): self.v, self.f, self.uv, self.kind, self.col, self.hulls = [], [], [], [], [], []

    def face(self, pts, colour, uv=None, kind=PLAIN):
        n = len(self.v); self.v += [tuple(p) for p in pts]; self.f.append(tuple(range(n, n + len(pts))))
        self.uv += uv or [(0.0, 0.0)] * len(pts); self.kind += [kind] * len(pts)
        self.col += (colour if isinstance(colour, list) else [colour] * len(pts))

    def prism(self, ring, z0, z1, colour, top=None, bottom=False, kind=PLAIN, u0=0.0, vbase=None):
        n, u = len(ring), u0; z0 = np.broadcast_to(z0, n); vb = z1 if vbase is None else vbase
        for i in range(n):
            p, q, j = ring[i], ring[(i + 1) % n], (i + 1) % n; w = math.dist(p, q)
            bays = max(1, round(w / BAY)) / 4                       # whole bays on every wall
            self.face([(*p, z0[i]), (*q, z0[j]), (*q, z1), (*p, z1)], colour,
                      [(u, (z0[i] - vb) / (4 * FLOOR)), (u + bays, (z0[j] - vb) / (4 * FLOOR)), (u + bays, (z1 - vb) / (4 * FLOOR)), (u, (z1 - vb) / (4 * FLOOR))], kind)
            u += math.ceil(bays * 4) / 4
        if top is not None: self.face([(*p, z1) for p in ring], top)
        if bottom: self.face([(*p, z0[0]) for p in ring[::-1]], colour)

    def box(self, c, size, z0, z1, colour, yaw=0.0, top=None):
        self.prism(rect(c, size, yaw), z0, z1, colour, top or colour, True)

    def hip(self, corners, z, rise, colour, over=0.6):
        a, b, c, d = [np.array(p) for p in corners]
        if math.dist(a, b) < math.dist(b, c): a, b, c, d = b, c, d, a
        m = (a + b + c + d) / 4; ex, ey = (b - a) / math.dist(a, b), (d - a) / math.dist(a, d); L, W = math.dist(a, b) / 2 + over, math.dist(a, d) / 2 + over
        P = [m - ex * L - ey * W, m + ex * L - ey * W, m + ex * L + ey * W, m - ex * L + ey * W]
        r = max(L - W, 0.01); r1, r2 = (*(m - ex * r), z + rise), (*(m + ex * r), z + rise)
        q = [(*p, z - 0.1) for p in P]; s = math.hypot(W, rise)
        self.face([q[0], q[1], r2, r1], colour, [(0, 0), (2 * L, 0), (L + r, s), (L - r, s)], TIN)
        self.face([q[2], q[3], r1, r2], colour, [(0, 0), (2 * L, 0), (L + r, s), (L - r, s)], TIN)
        self.face([q[1], q[2], r2], colour, [(0, 0), (2 * W, 0), (W, s)], TIN); self.face([q[3], q[0], r1], colour, [(0, 0), (2 * W, 0), (W, s)], TIN)
        self.face(q[::-1], tuple(x * 0.4 for x in colour))

    def tris(self): return sum(len(f) - 2 for f in self.f)

    def object(self, name, col, origin=(0, 0, 0), smooth_from=None):
        me = bpy.data.meshes.new(name); me.from_pydata([tuple(np.subtract(p, origin)) for p in self.v], [], self.f)
        finish(me, np.array(self.uv), np.array(self.col), np.array(self.kind))
        if smooth_from is not None:
            N = np.array(self.v) - smooth_from; N /= np.linalg.norm(N, axis=1)[:, None] + 1e-9
            me.normals_split_custom_set_from_vertices(N)
        ob = bpy.data.objects.new(name, me); ob.location = origin; COL[col].objects.link(ob); return ob


def finish(me, uv, col, kind=None):
    me.uv_layers.new(name="UVMap").data.foreach_set("uv", uv.astype(np.float32).ravel())
    if kind is not None: me.uv_layers.new(name="Pattern").data.foreach_set("uv", np.stack([kind, kind * 0], 1).astype(np.float32).ravel())
    a = me.color_attributes.new("Col", "FLOAT_COLOR", "CORNER")
    a.data.foreach_set("color", np.c_[col, np.ones(len(col))].astype(np.float32).ravel()); me.color_attributes.active_color = a


def rect(c, size, yaw=0.0):
    co, si = math.cos(yaw), math.sin(yaw); a, b = size[0] / 2, size[1] / 2
    return [(c[0] + x * co - y * si, c[1] + x * si + y * co) for x, y in ((-a, -b), (a, -b), (a, b), (-a, b))]


def offset(ring, d):
    P = np.array(ring); E = np.roll(P, -1, 0) - P; E /= np.linalg.norm(E, axis=1)[:, None] + 1e-9; N = np.stack([E[:, 1], -E[:, 0]], 1)
    M = N + np.roll(N, 1, 0); M /= np.maximum((M * N).sum(1), 0.7)[:, None]
    return [tuple(p) for p in P + M * d]


def min_rect(P):
    best = None
    for i in range(len(P)):
        e = P[(i + 1) % len(P)] - P[i]
        if np.hypot(*e) < 0.5: continue
        e = e / np.hypot(*e); n = np.array([-e[1], e[0]]); a, b = P @ e, P @ n; area = np.ptp(a) * np.ptp(b)
        if best is None or area < best[0]: best = (area, [e * x + n * y for x, y in ((a.min(), b.min()), (a.max(), b.min()), (a.max(), b.max()), (a.min(), b.max()))])
    return best


print("GK ground model"); w = gd.build(); ground = gd.make_ground(w); dock = w["dock"]; H = w["H"]
near = lambda x, y: math.hypot(x - dock[0], y - dock[1])

# ---------------------------------------------------------------- land cover
X, Y = w["X"], w["Y"]; slope = np.hypot(*np.gradient(gd.blur(H, 1.6), CELL)); cover = gd.noise(H.shape, 90, 7)
rock = np.clip((slope + 0.12 * gd.noise(H.shape, 12, 9) - 1.05) / 0.35, 0, 1)
clear = np.clip((w["build_d"] - 9) / 26, 0, 1) * np.clip((w["dd"] - 42) / 30, 0, 1)
farm = np.clip((60 - np.minimum(w["build_d"], 60)) / 40, 0, 1)
forest = np.where(w["wood"], 1.0, np.clip(0.62 + 0.75 * cover, 0.04, 1)) * clear * (1 - rock) * np.where(w["settled"], 0.35, 1)
forest_soft = np.clip(gd.blur(forest, 2.0), 0, 1); farm = np.clip(gd.blur(np.maximum(farm, w["settled"] * 0.8), 2), 0, 1)

# ---------------------------------------------------------------- distance map: R paved, G footpath, B water
def distance_map(n=4096, reach=8.0):
    px = 2 * HALF / n; out = np.full((3, n, n), -reach, np.float32); ax = (np.arange(n) + 0.5) * px - HALF; m = int(reach / px) + 2
    def paint(ch, run, half):
        for x, y in gd.resample(run, 1.0):
            i, j = int((y + HALF) / px), int((x + HALF) / px); s = np.s_[max(i - m, 0):i + m + 1, max(j - m, 0):j + m + 1]
            np.maximum(out[ch][s], half - np.hypot(ax[s[0]][:, None] - y, ax[s[1]][None] - x), out=out[ch][s])
    for run, z, width, kind, bridge, surface in w["roads"]:
        if not bridge: paint(0 if width > 3.5 else 1, run, width / 2)
    for run, z, half in w["streams"]: paint(2, run, half)
    return np.clip(out / (2 * reach) + 0.5, 0, 1)


def save_image(name, rgb):
    n = rgb.shape[-1]; im = bpy.data.images.new(name, n, n, alpha=False, float_buffer=False); im.colorspace_settings.name = "Non-Color"
    px = np.ones((n, n, 4), np.float32); px[..., :3] = np.moveaxis(rgb, 0, -1); im.pixels.foreach_set(px.ravel())
    im.filepath_raw = str(OUT / f"{name}.png"); im.file_format = "PNG"; im.save(); return im


def tile_noise(n, period, seed, octaves):
    g = np.random.default_rng(seed); r, c = np.mgrid[0:n, 0:n] / n; out = 0
    for o in range(octaves):
        k = period * 2**o; L = g.uniform(-1, 1, (k, k)); L = np.pad(L, 3, mode="wrap"); out = out + gd.cubic(L, r * k + 3, c * k + 3) * 0.55**o
    return (out - out.min()) / np.ptp(out)


def facade():
    n = 1024; c = n // 4; glass, trim, shade = np.zeros((n, n)), np.zeros((n, n)), np.ones((n, n)); g = np.random.default_rng(5)
    for f in range(4):
        for b in range(4):
            o = np.s_[f * c:(f + 1) * c, b * c:(b + 1) * c]; G, T, S = glass[o], trim[o], shade[o]; yy, xx = np.mgrid[0:c, 0:c] / c
            door = (f * 3 + b) % 7 == 3; x0, x1 = (0.32, 0.62) if door else ((0.2, 0.8) if (b + f) % 3 else (0.28, 0.72)); y0, y1 = (0.03, 0.70) if door else (0.31, 0.74)
            fr = (xx > x0 - .025) & (xx < x1 + .025) & (yy > y0 - .025) & (yy < y1 + .025); T[fr] = 1
            for k in range(2):
                a, d = x0 + (x1 - x0) * k / 2 + .012, x0 + (x1 - x0) * (k + 1) / 2 - .012; pane = (xx > a) & (xx < d) & (yy > y0 + .01) & (yy < y1 - .01); G[pane] = g.uniform(.75, 1); T[pane] = 0
            S *= 1 - 0.35 * np.exp(-((yy - 0.97) / 0.05) ** 2) - 0.22 * np.exp(-((1 - yy) / 0.22) ** 2); S[(yy < y0 - .025) & (yy > y0 - .2) & (xx > x0) & (xx < x1)] *= 0.86
    return np.stack([glass, trim, np.clip(shade * (0.88 + 0.12 * tile_noise(n, 6, 3, 5)), 0, 1)])


mask = distance_map(); IMG = {"T_Gangtok_Ways": save_image("T_Gangtok_Ways", mask), "T_Gangtok_Facade": save_image("T_Gangtok_Facade", facade()),
       "T_Gangtok_Noise": save_image("T_Gangtok_Noise", np.stack([tile_noise(512, 4, 11, 6), tile_noise(512, 16, 12, 5), tile_noise(512, 48, 13, 4)]))}

# ---------------------------------------------------------------- terrain tiles
def terrain_tile(i, j, lod):
    """One tile. Every detail level of every tile shares the same 10 m border, so neighbours always meet."""
    x0, y0 = gd.tile_origin(i, j); step = gd.tile_step(i, j, dock) * 2**lod; n = int(round(TILE / step)) + 1; ax = np.arange(n) * step; B = 10.0
    def normals(xs, ys, e):
        N = np.stack([Raster.sample(H, xs - e, ys) - Raster.sample(H, xs + e, ys), Raster.sample(H, xs, ys - e) - Raster.sample(H, xs, ys + e), np.full_like(xs, 2 * e)], -1); return N / np.linalg.norm(N, axis=-1)[..., None]
    if step <= B:
        xs, ys = np.meshgrid(x0 + ax, y0 + ax); z = Raster.sample(H, xs, ys); idx = np.arange(n * n).reshape(n, n); rim = np.zeros((n, n), bool); rim[[0, -1]] = rim[:, [0, -1]] = True
        if step < B:
            for q in (z[0], z[-1], z[:, 0], z[:, -1]): q[1::2] = (q[:-1:2] + q[2::2]) / 2
        V = np.stack([xs, ys, z], -1).reshape(-1, 3); N = np.where(rim[..., None], normals(xs, ys, B), normals(xs, ys, step)).reshape(-1, 3); strips = []
    else:
        ax = ax[1:-1]; n = len(ax); xs, ys = np.meshgrid(x0 + ax, y0 + ax); z = Raster.sample(H, xs, ys); idx = np.arange(n * n).reshape(n, n); m = int(TILE / B); t = np.arange(m) * B
        px = np.concatenate([t, np.full(m, TILE), TILE - t, np.zeros(m)]) + x0; py = np.concatenate([np.zeros(m), t, np.full(m, TILE), TILE - t]) + y0; pz = Raster.sample(H, px, py); base = n * n
        V = np.concatenate([np.stack([xs, ys, z], -1).reshape(-1, 3), np.stack([px, py, pz], 1)]); N = np.concatenate([normals(xs, ys, step).reshape(-1, 3), normals(px, py, B)]); strips = []
        for side, inner in enumerate((idx[0], idx[:, -1], idx[-1, ::-1], idx[::-1, 0])):
            outer = base + (side * m + np.arange(m + 1)) % (4 * m); a, b = 0, 0         # stitch the fine border to the coarse interior
            while a < m or b < n - 1:
                if b == n - 1 or (a < m and (a + 1) * B <= step * (b + 1.5)): strips.append((outer[a], outer[a + 1], inner[b])); a += 1
                else: strips.append((outer[a], inner[b + 1], inner[b])); b += 1
    a, b, c, d = idx[:-1, :-1].ravel(), idx[:-1, 1:].ravel(), idx[1:, :-1].ravel(), idx[1:, 1:].ravel(); T = np.concatenate([np.stack([a, b, d], 1), np.stack([a, d, c], 1)] + ([np.array(strips)] if strips else []))
    cz = float(z.mean()); o = (x0 + TILE / 2, y0 + TILE / 2, cz); name = f"SM_Gangtok_Terrain_{i}{j}" + (f"_LOD{lod}" if lod else "")
    me = bpy.data.meshes.new(name); me.vertices.add(len(V)); me.vertices.foreach_set("co", (V - o).astype(np.float32).ravel())
    me.loops.add(T.size); me.loops.foreach_set("vertex_index", T.ravel().astype(np.int32)); me.polygons.add(len(T)); me.polygons.foreach_set("loop_start", np.arange(0, T.size, 3, dtype=np.int32))
    me.update(); L = T.ravel(); cx, cy = V[:, 0], V[:, 1]
    col = np.stack([Raster.sample(forest_soft, cx, cy), Raster.sample(farm, cx, cy), Raster.sample(rock, cx, cy)], 1)
    finish(me, np.stack([(cx + HALF) / (2 * HALF), (cy + HALF) / (2 * HALF)], 1)[L], col[L]); me.normals_split_custom_set_from_vertices(N)
    ob = bpy.data.objects.new(name, me); ob.location = o; COL["LODs" if lod else "Terrain"].objects.link(ob); return ob


print("GK terrain"); terrain = {(i, j): [terrain_tile(i, j, k) for k in range(4)] for i in range(TILES) for j in range(TILES)}


def far_ridges():
    """The surrounding Himalaya to the edge of the elevation tile, Kangchenjunga included. Scenery only."""
    S = 176; radii = np.r_[1.0, 1.06, 1.15, 1.3, 1.5, 1.75, 2.05, 2.4, 2.9, 3.5, 4.2, 5, 6, 7.2, 8.6, 10.2, 12, 14, 16.4, 19, 22, 25] ; V, C = [], []
    for k, r in enumerate(radii):
        a = 2 * math.pi * np.arange(S) / S; ray = np.stack([np.cos(a), np.sin(a)], 1); q = min(1, (r - 1) / 2.2); edge = 1 / np.abs(ray).max(1)
        p = ray * (HALF * r * (edge * (1 - q) + 1.15 * q))[:, None]; la, lo = gd.geographic(p[:, 0], p[:, 1]); lim = (la > 27.02) & (la < 27.98) & (lo > 88.02) & (lo < 88.98)
        z = np.where(lim, gd.heights(p[:, 0], p[:, 1], far=k > 9), np.nan) if k <= 5 else gd.heights(p[:, 0], p[:, 1], far=True)
        z = np.nan_to_num(z, nan=0.0) - (14 if k == 0 else 0); V += list(np.c_[p, z]); alt = z + ORIGIN_ALT
        t = np.clip((alt - 3500) / 700, 0, 1)[:, None]; s = np.clip((alt - 4700 + 250 * np.sin(a * 37 + k)) / 500, 0, 1)[:, None]
        C += list(((1 - t) * (.055, .072, .034) + t * (.16, .13, .09)) * (1 - s) + s * np.array((.82, .85, .9)))
    F = [(k * S + s, k * S + (s + 1) % S, (k + 1) * S + (s + 1) % S, (k + 1) * S + s) for k in range(len(radii) - 1) for s in range(S)]; F = [f[::-1] for f in F]
    me = bpy.data.meshes.new("SM_Gangtok_Far"); me.from_pydata([tuple(v) for v in V], [], F); L = np.zeros(len(me.loops), np.int32); me.loops.foreach_get("vertex_index", L)
    finish(me, np.array(V)[L][:, :2] / 1000, np.array(C)[L]); me.polygons.foreach_set("use_smooth", [True] * len(F))
    ob = bpy.data.objects.new(me.name, me); COL["Far"].objects.link(ob); return ob


far = far_ridges()

# ---------------------------------------------------------------- buildings
tiles = {}
def tile_of(x, y): return min(int((x + HALF) / TILE), TILES - 1), min(int((y + HALF) / TILE), TILES - 1)
def geos(x, y): return tiles.setdefault(tile_of(x, y), [Geo(), Geo(), Geo()])


def hull(g, ring, z0, z1): g.hulls.append([(*p, z) for z in (z0, z1) for p in ring])


def building(P, area, sacred):
    P = np.array([p for i, p in enumerate(P) if math.dist(p, P[i - 1]) > 0.4]);
    if len(P) < 3: return
    P = P.astype(float); c = P.mean(0); G = geos(*c); g0, g1, g2 = G; ring = [tuple(p) for p in P]; outline = gd.resample(np.vstack([P, P[:1]]), 2.5)
    z = ground(outline[:, 0], outline[:, 1]); lo, hi = float(z.min()), float(z.max()); r = RNG.random()
    floors = 1 if sacred or area < 32 else int(np.clip((1.2 if area < 70 else 2.2 if area < 140 else 3.3) + 2.2 * r, 1, 5))
    base = min(hi, lo + 5.5) + 0.25; top = base + floors * FLOOR; foot = ground(P[:, 0], P[:, 1]) - 1.5; colour = WALLS[RNG.integers(len(WALLS))]
    if sacred: colour = (.74, .60, .40)
    box = min_rect(P); pitched = sacred or (area / box[0] > 0.8 and area < 260 and RNG.random() < 0.62); roof = ROOFS[RNG.choice(len(ROOFS), p=[.3, .22, .16, .18, .14])]
    for g in G:
        g.prism(ring, foot, base, tuple(.8 * x for x in CONCRETE)); g.prism(ring, base, top, colour, None if pitched else CONCRETE, kind=FACADE, vbase=base)
    if pitched:
        short = min(math.dist(box[1][0], box[1][1]), math.dist(box[1][1], box[1][2])); rise = np.clip(short * 0.24, 0.9, 2.6)
        for g in G: g.hip(box[1], top, rise, RED if sacred else roof)
        if sacred:      # tiered hill-shrine roof with a gilded finial
            m = np.mean(box[1], 0); inner = [tuple(m + (np.array(p) - m) * 0.5) for p in box[1]]
            for g in G[:2]: g.prism(inner, top + rise * .45, top + rise + 1.3, colour); g.hip(inner, top + rise + 1.3, rise * 1.1, RED, 0.9); g.box(m, (.5, .5), top + 2.05 * rise + 1.2, top + 2.05 * rise + 2.6, GOLD, .78)
        roof_top = top + rise
    else:
        for g in G[:2]:     # parapet
            inner = offset(ring, -0.22); n = len(ring); g.prism(ring, top, top + 0.9, colour)
            for i in range(n):
                j = (i + 1) % n; g.face([(*ring[i], top + .9), (*ring[j], top + .9), (*inner[j], top + .9), (*inner[i], top + .9)], CONCRETE); g.face([(*inner[j], top), (*inner[i], top), (*inner[i], top + .9), (*inner[j], top + .9)], CONCRETE)
        a = P[0] + (c - P[0]) * 0.45
        if area > 60: g0.box(a, (2.6, 2.2), top, top + 2.3, colour, math.atan2(*(P[1] - P[0])[::-1]), CONCRETE)
        k = P[len(P) // 2] + (c - P[len(P) // 2]) * 0.5; g0.prism([(k[0] + .65 * math.cos(t), k[1] + .65 * math.sin(t)) for t in np.arange(8) * math.pi / 4], top + .4, top + 1.8, DARK, DARK)
        roof_top = top + 0.9
    if not sacred:
        slab = offset(ring, 0.35); n = len(ring)
        for f in range(1, floors + (0 if pitched else 1)):
            zf = base + f * FLOOR
            for i in range(n):
                j = (i + 1) % n; o, p, q, s = slab[i], slab[j], ring[j], ring[i]
                g0.face([(*o, zf - .12), (*p, zf - .12), (*p, zf), (*o, zf)], CONCRETE); g0.face([(*o, zf), (*p, zf), (*q, zf), (*s, zf)], CONCRETE); g0.face([(*s, zf - .12), (*q, zf - .12), (*p, zf - .12), (*o, zf - .12)], tuple(.6 * x for x in CONCRETE))
        i = int(np.argmax([math.dist(P[k], P[(k + 1) % n]) for k in range(n)])); a, b = P[i], P[(i + 1) % n]; e = (b - a) / math.dist(a, b); out = np.array([e[1], -e[0]]); L = math.dist(a, b)
        if L > 5:
            yaw = math.atan2(e[1], e[0]); m = (a + b) / 2
            for f in range(1, floors): zf = base + f * FLOOR; g0.box(m + out * .6, (L * .7, 1.2), zf - .16, zf + .02, CONCRETE, yaw); g0.box(m + out * 1.17, (L * .7, .06), zf, zf + 1.0, tuple(.75 * x for x in colour), yaw)
    h = [ring[k] for k in convex_hull_2d([Vector(p) for p in ring])]; Q = np.array(h); ha = abs(np.sum(Q[:, 0] * np.roll(Q[:, 1], -1) - np.roll(Q[:, 0], -1) * Q[:, 1])) / 2
    if ha / area < 1.22: hull(g0, h, lo - 1, roof_top)
    else:
        for t in tessellate_polygon([[Vector((*p, 0)) for p in ring]]): hull(g0, [ring[k] for k in t], lo - 1, roof_top)
    footprints.append((float(c[0]), float(c[1]), float(roof_top), round(float(area), 1), floors))


print("GK buildings"); footprints = []; shrines = [p for p, t in w["points"] if t.get("amenity") == "place_of_worship" and np.abs(p).max() < HALF - 20]; served = set()
centres = np.array([b[0].mean(0) for b in w["buildings"]])
for p in shrines:
    d = np.hypot(*(centres - p).T); served.add(int(d.argmin())) if d.min() < 22 else None
for k, (P, t, area) in enumerate(w["buildings"]): building(P, area, k in served or t.get("amenity") == "place_of_worship")
for p in shrines:
    if np.hypot(*(centres - p).T).min() >= 22: building(np.array(rect(p, (8, 7), .4)), 56, True)

# Working sites and structures the map names
def site_fuel(p):
    g = geos(*p); z = float(ground(*p)); yaw = .5; co, si = math.cos(yaw), math.sin(yaw); at = lambda x, y: (p[0] + x * co - y * si, p[1] + x * si + y * co)
    lo = min(float(ground(*at(x, y))) for x in (-9, 9) for y in (-6, 8)) - 1; z = max(float(ground(*at(x, y))) for x in (-9, 9) for y in (-6, 8)) + .1
    for q in g[:3]:
        q.box(p, (22, 17), lo, z, CONCRETE, yaw); q.box(at(0, -2), (15, 8), z + 4.6, z + 5.4, (.75, .30, .05), yaw, (.6, .6, .6)); q.box(at(0, 6), (12, 3.6), z, z + 3.4, (.7, .7, .68), yaw)
    for x in (-6, 6): g[0].box(at(x, -2), (.4, .4), z, z + 4.6, (.6, .6, .6), yaw); g[0].box(at(x * .5, -2), (.7, 1.4), z, z + 1.7, RED, yaw)
    for x in (-8.5, 8.5):
        for q in g[:2]: q.prism([(at(x, 6)[0] + 1.6 * math.cos(t), at(x, 6)[1] + 1.6 * math.sin(t)) for t in np.arange(12) * math.pi / 6], z, z + 5.2, (.72, .72, .70), (.6, .6, .6))
        hull(g[0], rect(at(x, 6), (3, 3), yaw), z, z + 5.2)
    hull(g[0], rect(p, (22, 17), yaw), lo, z); hull(g[0], rect(at(0, -2), (15, 8), yaw), z + 4.6, z + 5.4); hull(g[0], rect(at(0, 6), (12, 3.6), yaw), z, z + 3.4)


def site_tower(p):
    g = geos(*p); z = float(ground(*p))
    for q in g[:2]:
        for x in (-2, 2):
            for y in (-2, 2): q.box((p[0] + x, p[1] + y), (.35, .35), z - 1.5, z + 13, (.35, .37, .36))
    for q in g: q.box(p, (5.4, 5.4), z + 9.6, z + 10, CONCRETE); q.hip(rect(p, (5, 5)), z + 13, 1.8, ROOFS[0])
    for k in range(4): a = k * math.pi / 2; g[0].box((p[0] + 2.6 * math.cos(a), p[1] + 2.6 * math.sin(a)), (.08, 5.2), z + 10, z + 11.1, (.45, .3, .2), a)
    hull(g[0], rect(p, (5, 5)), z - 1, z + 14)


def bridge(run, z, width):
    g = geos(*run.mean(0)); T = np.gradient(run, axis=0); T /= np.linalg.norm(T, axis=1)[:, None]; N = np.stack([-T[:, 1], T[:, 0]], 1); L, R = run + N * (width / 2 + .4), run - N * (width / 2 + .4); z = z + .12
    for i in range(len(run) - 1):
        for q in g:
            q.face([(*R[i], z[i]), (*R[i + 1], z[i + 1]), (*L[i + 1], z[i + 1]), (*L[i], z[i])], ASPHALT); q.face([(*L[i], z[i] - .8), (*L[i + 1], z[i + 1] - .8), (*R[i + 1], z[i + 1] - .8), (*R[i], z[i] - .8)], CONCRETE)
            for A, s in ((L, 1), (R, -1)):
                f = [(*A[i], z[i] - .8), (*A[i], z[i] + 1), (*A[i + 1], z[i + 1] + 1), (*A[i + 1], z[i + 1] - .8)]; q.face(f if s > 0 else f[::-1], CONCRETE); q.face((f if s < 0 else f[::-1]), CONCRETE)
        g[0].hulls.append([(*p, zz + dz) for dz in (-.8, .05) for p, zz in ((R[i], z[i]), (R[i + 1], z[i + 1]), (L[i + 1], z[i + 1]), (L[i], z[i]))])


fuel = next(p for p, t in w["points"] if t.get("amenity") == "fuel"); tower = next(p for p, t in w["points"] if t.get("name") == "Watch tower"); site_fuel(fuel); site_tower(tower)
for p, t in w["works"]:
    if t.get("man_made") and np.abs(p).max() < HALF - 5:
        for k in range(3):
            c = p + (k * 14 - 14, 0); q = [(c[0] + 5.5 * math.cos(a), c[1] + 5.5 * math.sin(a)) for a in np.arange(16) * math.pi / 8]; z = float(ground(*c)); [g.prism(q, z - 3, z + 2.5, CONCRETE, (.10, .13, .10)) for g in geos(*p)]; hull(geos(*p)[0], q[::2], z - 3, z + 2.5)
bridges = [r for r in w["roads"] if r[4]]
for run, z, width, *_ in bridges: bridge(run, z, width)

built = {}
for (i, j), G in sorted(tiles.items()):
    V = np.array(G[0].v); o = tuple((V.min(0) + V.max(0)) / 2); n = f"SM_Gangtok_Built_{i}{j}"
    obs = [g.object(n + (f"_LOD{k}" if k else ""), "LODs" if k else "Buildings", o) for k, g in enumerate(G)]; cols = []
    for k, h in enumerate(G[0].hulls):
        me = bpy.data.meshes.new(f"UCX_{n}_{k:02d}"); import bmesh; b = bmesh.new(); [b.verts.new(np.subtract(p, o)) for p in h]; bmesh.ops.convex_hull(b, input=b.verts); b.to_mesh(me); b.free()
        ob = bpy.data.objects.new(me.name, me); ob.location = o; COL["Collision"].objects.link(ob); cols.append(ob)
    built[i, j] = (obs, cols)

# ---------------------------------------------------------------- kit: instanced plants, rock, pole
def ico(sub):
    import bmesh; b = bmesh.new(); bmesh.ops.create_icosphere(b, subdivisions=sub, radius=1); V = np.array([v.co for v in b.verts]); F = [[v.index for v in f.verts] for f in b.faces]; b.free(); return V, F


def blob(g, c, r, sub, seed, colour, squash=.8, rough=.22, zlo=0, zhi=1):
    V, F = ico(sub); q = np.random.default_rng(seed); K = q.normal(size=(5, 3)) * 2.2; ph = q.uniform(0, 6, 5); V = V * (1 + rough * np.sin(V @ K.T + ph).mean(1) * 2)[:, None] * (r, r, r * squash) + c
    sh = np.clip((V[:, 2] - zlo) / (zhi - zlo), 0, 1) * .75 + .32
    for f in F: g.face(V[f], [tuple(np.array(colour) * sh[i]) for i in f])


def trunk(g, h, r, n, colour=(.11, .075, .05)): g.prism([(r * math.cos(a), r * math.sin(a)) for a in np.arange(n) * 2 * math.pi / n], -1.5, h, colour)


def conifer(lod):
    g = Geo(); T, n = ((8, 9), (5, 6), (2, 5))[lod]; q = np.random.default_rng(4)
    if lod < 2: trunk(g, 6, .32, 6 - lod)
    for t in range(T):
        f = t / T; zt, zb = 3.2 + 18 * min(1, f + 1.65 / T), 2.6 + 17 * f; R = 3.9 * (1 - f) ** .8 + .25; spin = q.uniform(0, 6); ring = []
        for k in range(2 * n): a = spin + math.pi * k / n; rr = R * ((1.08 if k % 2 else .66) + q.uniform(-.09, .09)); ring.append((rr * math.cos(a), rr * math.sin(a), zb - (.7 if k % 2 else -.1) * (1 - f)))
        tip = (0, 0, zt); base = np.array((.030, .056, .029)) * (1 + .5 * f)
        for k in range(2 * n):
            a, b = ring[k], ring[(k + 1) % (2 * n)]; g.face([a, b, tip], [tuple(base * 1.35), tuple(base * 1.35), tuple(base * .45)])
            if lod == 0: g.face([b, a, (0, 0, zb + .5)], tuple(base * .3))
    return g, (0, 0, 5), [([(3 * math.cos(a), 3 * math.sin(a), 3) for a in np.arange(6) * math.pi / 3] + [(.4 * math.cos(a), .4 * math.sin(a), 20.5) for a in np.arange(4) * math.pi / 2])]


def broadleaf(lod, seed):
    g = Geo(); q = np.random.default_rng(seed); c = ((.056, .076, .025), (.038, .058, .023))[seed % 2]; h = 9 if seed % 2 else 7.6; lo, hi = h - 5, h + 4; B = [((0, 0, h - .3), 3.4)]
    for k in range(9):      # crown of clumps: a wide lower ring and a narrower upper one
        a = k * 2.4 + q.uniform(0, .5); low = k < 5; r = q.uniform(2.6, 3.5) if low else q.uniform(1.0, 2.0)
        B.append(((r * math.cos(a), r * math.sin(a), h + (q.uniform(-2.9, -1.3) if low else q.uniform(.7, 2))), q.uniform(1.9, 2.6) if low else q.uniform(1.4, 2.0)))
    if lod < 2: trunk(g, h - 2, .38, 6 - lod)
    if lod == 0: [blob(g, p, r, 2, seed * 9 + k, c, rough=.3, zlo=lo, zhi=hi) for k, (p, r) in enumerate(B)]
    elif lod == 1: [blob(g, p, r * 1.15, 1, seed * 9 + k, c, zlo=lo, zhi=hi) for k, (p, r) in enumerate(B[:7])]
    else: blob(g, (0, 0, h - .7), 5.0, 1, seed, c, .8, .3, lo, hi)
    return g, (0, 0, h - 3.5), [[(4.2 * math.cos(a), 4.2 * math.sin(a), z) for a in np.arange(6) * math.pi / 3 for z in (h - 3, h)] + [(0, 0, h + 3), (.4, .4, 0), (-.4, -.4, 0)]]


def shrub(lod):
    g = Geo(); [blob(g, p, r, 1 if lod == 0 else 0 + 1, 40 + k, (.060, .078, .028), .7, .3, -.3, 1.6) for k, (p, r) in enumerate([((0, 0, .5), 1.1), ((.9, .3, .35), .8), ((-.6, .7, .3), .75)][:3 - 2 * (lod > 0)])]; return g, (0, 0, -.5), []


def boulder(lod): g = Geo(); blob(g, (0, 0, .25), 1.5, 2 - lod, 77, (.30, .29, .27), .7, .42, -1.2, 1.2); return g, None, []


def pole(lod):
    g = Geo(); trunk(g, 8.4, .13, 6 if lod == 0 else 4, (.30, .29, .27)); g.box((0, 0), (1.8, .1), 7.7, 7.85, (.2, .2, .2)); return g, None, [[(x, y, z) for x in (-.16, .16) for y in (-.16, .16) for z in (0, 8.4)]]


KIT = {"Conifer": [conifer(k) for k in range(3)], "BroadleafA": [broadleaf(k, 2) for k in range(3)], "BroadleafB": [broadleaf(k, 3) for k in range(3)],
       "Shrub": [shrub(k) for k in range(2)], "Boulder": [boulder(k) for k in range(2)], "Pole": [pole(k) for k in range(2)]}
kit = {}
for n, (name, L) in enumerate(KIT.items()):
    obs = [g.object(f"SM_Gangtok_{name}" + (f"_LOD{k}" if k else ""), "LODs" if k else "Kit", smooth_from=s) for k, (g, s, _) in enumerate(L)]; cols = []
    for k, h in enumerate(L[0][2]):
        import bmesh; me = bpy.data.meshes.new(f"UCX_SM_Gangtok_{name}_{k:02d}"); b = bmesh.new(); [b.verts.new(p) for p in h]; bmesh.ops.convex_hull(b, input=b.verts); b.to_mesh(me); b.free(); ob = bpy.data.objects.new(me.name, me); COL["Collision"].objects.link(ob); cols.append(ob)
    kit[name] = (obs, cols)

# ---------------------------------------------------------------- scatter: [x, y, z, yaw degrees, scale]
print("GK scatter"); scatter = {k: [] for k in KIT}
def grid(cell, keep):
    a = np.arange(-HALF + 12, HALF - 12, cell); x, y = np.meshgrid(a, a); x, y = [q.ravel() + RNG.uniform(-.42, .42, q.size) * cell for q in (x, y)]; k = keep(np.hypot(x - dock[0], y - dock[1])); return x[k], y[k]
def add(name, x, y, sink, lo, hi):
    if len(x): scatter[name] += np.c_[x, y, ground(x, y) - sink, RNG.uniform(0, 360, len(x)), RNG.uniform(lo, hi, len(x))].tolist()
free = lambda x, y: (Raster.sample(np.minimum(w["road_d"], 99), x, y) > 7) & (Raster.sample(np.minimum(w["path_d"], 99), x, y) > 2.5) & (Raster.sample(np.minimum(w["water_d"], 99), x, y) > 4.5) & (Raster.sample(np.minimum(w["build_d"], 99), x, y) > 7)
for cell, keep, grow in ((8.6, lambda d: d < NEAR, 1.0), (15.5, lambda d: d >= NEAR, 1.3)):
    x, y = grid(cell, keep); k = free(x, y) & (RNG.random(len(x)) < Raster.sample(forest, x, y) * .9); x, y = x[k], y[k]
    alt = ground(x, y) + ORIGIN_ALT; con = RNG.random(len(x)) < np.clip((alt - 1500) / 900, .08, .85) * (.5 + .7 * (Raster.sample(cover, x, y) > 0)); b = RNG.random(len(x)) < .5
    add("Conifer", x[con], y[con], .3, .62 * grow, 1.15 * grow); add("BroadleafA", x[~con & b], y[~con & b], .3, .7 * grow, 1.3 * grow); add("BroadleafB", x[~con & ~b], y[~con & ~b], .3, .7 * grow, 1.25 * grow)
x, y = grid(9.0, lambda d: d < 700); k = free(x, y) & (Raster.sample(w["dd"], x, y) > 16) & (RNG.random(len(x)) < .34); add("Shrub", x[k], y[k], .15, .6, 1.5)
x, y = grid(14.0, lambda d: d < 1000); k = free(x, y) & (RNG.random(len(x)) < .05 + .4 * Raster.sample(rock, x, y)); add("Boulder", x[k], y[k], .4, .5, 1.7)
for run, z, width, kind, br, _ in w["roads"]:
    if width < 4.4 or br: continue
    P = gd.resample(run, 34.0)
    if len(P) < 3: continue
    T = np.gradient(P, axis=0); T /= np.linalg.norm(T, axis=1)[:, None]; Q = P + np.stack([-T[:, 1], T[:, 0]], 1) * (width / 2 + 1.6)
    for q, t in zip(Q, T):
        b = float(Raster.sample(np.minimum(w["build_d"], 99), *q))
        if 5 < b < 44 and near(*q) > 45: scatter["Pole"].append([*map(float, q), float(ground(*q)), math.degrees(math.atan2(t[1], t[0])) + 90, 1.0])

# ---------------------------------------------------------------- zones the simulator places hazards in
def pick(score, lo=280, hi=560): score = score - 1.5 * np.clip(np.abs(H - w["dock_z"]) / 300 - .5, 0, 9); s = np.where((w["dd"] > lo) & (w["dd"] < hi) & (np.abs(X) < HALF - 190) & (np.abs(Y) < HALF - 190), score, -1e9); i, j = np.unravel_index(s.argmax(), s.shape); return [float(X[i, j]), float(Y[i, j])]
wet = np.zeros_like(H); [wet.__setitem__((np.round((r[:, 1] + HALF) / CELL).astype(int), np.round((r[:, 0] + HALF) / CELL).astype(int)), 1) for r, _, _ in w["streams"]]
near_b = [f for f in footprints if near(f[0], f[1]) < 420]; village = np.mean([f[:2] for f in near_b], 0).tolist()
apart = lambda pts, r=300: np.clip(np.min([np.hypot(X - p[0], Y - p[1]) for p in pts], 0) / r, 0, 1)
industrial = [float(np.clip(fuel[0], -HALF + 160, None)), float(fuel[1])]
river = pick(np.where(wet > 0, 1 - .4 * np.clip(slope, 0, 1.5), -9) + 1.2 * apart([village, industrial])); hilly = pick(gd.blur(slope, 24) * 1.4 + apart([village, industrial, river], 350)); woods = pick(gd.blur(forest, 24) + apart([village, industrial, river, hilly], 350))
zones = {k: dict(centre=[*c, float(ground(*c))], half=h) for k, c, h in (("Forest", woods, 150), ("RiverFloodplain", river, 130), ("Village", village, 170), ("Hilly", hilly, 150), ("Industrial", industrial, 110))}
for k, z in zones.items(): print("GK zone", k, np.round(z["centre"]), "from dock", round(near(*z["centre"][:2])))

# ---------------------------------------------------------------- export
def fbx(name, objects):
    bpy.ops.object.select_all(action="DESELECT"); keep = [(o, o.location.copy()) for o in objects]
    for o, _ in keep: o.location = (0, 0, 0); o.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]
    bpy.ops.export_scene.fbx(filepath=str(OUT / f"{name}.fbx"), use_selection=True, apply_scale_options="FBX_SCALE_ALL", axis_forward="-Z", axis_up="Y", object_types={"MESH"},
                             use_mesh_modifiers=False, mesh_smooth_type="FACE", colors_type="LINEAR", add_leaf_bones=False, bake_anim=False, use_custom_props=False)
    for o, l in keep: o.location = l


print("GK export"); meshes = {}
def export(obs, cols, kind):
    for k, o in enumerate(obs): fbx(o.name, [o] + (cols if k == 0 else []))
    meshes[obs[0].name] = dict(kind=kind, lods=len(obs), hulls=len(cols), at=[round(v, 4) for v in obs[0].location], tris=[sum(len(p.vertices) - 2 for p in o.data.polygons) for o in obs])
for obs in terrain.values(): export(obs, [], "terrain")
for obs, cols in built.values(): export(obs, cols, "built")
for obs, cols in kit.values(): export(obs, cols, "kit")
export([far], [], "far")
lat, lon = gd.geographic(*dock)
json.dump(dict(origin=dict(lat=gd.ORIGIN[0], lon=gd.ORIGIN[1], alt=ORIGIN_ALT), half=HALF, near=NEAR, dock=dict(at=[*map(float, dock), float(ground(*dock))], lat=float(lat), lon=float(lon)), zones=zones, meshes=meshes,
               scatter={k: [[round(v, 2) for v in r] for r in s] for k, s in scatter.items()}, buildings=[[round(v, 2) for v in f] for f in footprints]), open(OUT / "world.json", "w"), separators=(",", ":"))
print("GK counts", {k: len(v) for k, v in scatter.items()}, "kit tris", {k: v["tris"] for k, v in meshes.items() if v["kind"] == "kit"}); print("GK built tris", np.sum([v["tris"] for v in meshes.values() if v["kind"] == "built"], 0), "terrain", np.sum([v["tris"] for v in meshes.values() if v["kind"] == "terrain"], 0), "far", meshes["SM_Gangtok_Far"]["tris"], "hulls", sum(v["hulls"] for v in meshes.values()))

# ---------------------------------------------------------------- materials and instances, for the .blend and review renders
def material(name, build):
    m = bpy.data.materials.new(name); m.use_nodes = True; nt = m.node_tree; b = nt.nodes["Principled BSDF"]; b.inputs["Roughness"].default_value = .85; at = nt.nodes.new("ShaderNodeAttribute"); at.attribute_name = "Col"; nt.links.new(build(nt, at), b.inputs["Base Color"]); return m
def mix(nt, a, b, f):
    n = nt.nodes.new("ShaderNodeMix"); n.data_type = "RGBA"; 
    for s, v in ((n.inputs[6], a), (n.inputs[7], b)):
        if isinstance(v, tuple): s.default_value = (*v, 1)
        else: nt.links.new(v, s)
    nt.links.new(f, n.inputs[0]); return n.outputs[2]
def ramp(nt, s, lo, hi): n = nt.nodes.new("ShaderNodeMapRange"); n.inputs[1].default_value, n.inputs[2].default_value = lo, hi; nt.links.new(s, n.inputs[0]); return n.outputs[0]
def tex(nt, image, uv="UVMap", scale=1):
    n = nt.nodes.new("ShaderNodeTexImage"); n.image = IMG[image]; u = nt.nodes.new("ShaderNodeUVMap"); u.uv_map = uv; mp = nt.nodes.new("ShaderNodeMapping"); mp.inputs[3].default_value = (scale,) * 3; nt.links.new(u.outputs[0], mp.inputs[0]); nt.links.new(mp.outputs[0], n.inputs[0]); s = nt.nodes.new("ShaderNodeSeparateColor"); nt.links.new(n.outputs[0], s.inputs[0]); return s.outputs
def m_terrain(nt, at):
    s = nt.nodes.new("ShaderNodeSeparateColor"); nt.links.new(at.outputs[0], s.inputs[0]); n = tex(nt, "T_Gangtok_Noise", scale=70); d = tex(nt, "T_Gangtok_Ways"); c = mix(nt, (.075, .10, .035), (.15, .15, .06), n[0]); c = mix(nt, c, (.05, .065, .028), s.outputs[0]); c = mix(nt, c, (.20, .17, .075), ramp(nt, s.outputs[1], .3, 1.6)); c = mix(nt, c, (.22, .20, .175), s.outputs[2]); c = mix(nt, c, (.20, .15, .10), ramp(nt, d[1], .49, .505)); c = mix(nt, c, (.10, .14, .14), ramp(nt, d[2], .49, .51)); c = mix(nt, c, (.24, .21, .17), ramp(nt, d[0], .42, .47)); return mix(nt, c, (.055, .055, .058), ramp(nt, d[0], .495, .505))
def m_built(nt, at):
    u = nt.nodes.new("ShaderNodeUVMap"); u.uv_map = "Pattern"; s = nt.nodes.new("ShaderNodeSeparateXYZ"); nt.links.new(u.outputs[0], s.inputs[0]); f = tex(nt, "T_Gangtok_Facade"); k = ramp(nt, s.outputs[0], .7, .75); c = mix(nt, at.outputs[0], (.8, .8, .78), f[1]); c = mix(nt, c, (.03, .045, .055), f[0]); return mix(nt, at.outputs[0], c, k)
plain = lambda nt, at: at.outputs[0]; M = dict(terrain=material("MAT_Gangtok_Terrain", m_terrain), built=material("MAT_Gangtok_Built", m_built), kit=material("MAT_Gangtok_Foliage", plain), far=material("MAT_Gangtok_Far", plain))
for o in bpy.data.objects:
    for key, tag in (("terrain", "_Terrain"), ("built", "_Built"), ("far", "_Far")):
        if tag in o.name and not o.name.startswith("UCX"): o.data.materials.append(M[key]); break
    else:
        if not o.name.startswith("UCX"): o.data.materials.append(M["kit"])
for name, rows in scatter.items():
    A = np.array(rows, np.float32); me = bpy.data.meshes.new(f"PTS_{name}"); me.vertices.add(len(A)); me.vertices.foreach_set("co", A[:, :3].ravel())
    for key, col in (("yaw", np.radians(A[:, 3])), ("size", A[:, 4])): me.attributes.new(key, "FLOAT", "POINT").data.foreach_set("value", col)
    ob = bpy.data.objects.new(f"GN_Scatter_{name}", me); COL["Scatter"].objects.link(ob); t = bpy.data.node_groups.new(f"GN_Scatter_{name}", "GeometryNodeTree"); t.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"); t.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"); N = t.nodes.new
    gi, go, io, oi, ya, si, cx = N("NodeGroupInput"), N("NodeGroupOutput"), N("GeometryNodeInstanceOnPoints"), N("GeometryNodeObjectInfo"), N("GeometryNodeInputNamedAttribute"), N("GeometryNodeInputNamedAttribute"), N("ShaderNodeCombineXYZ")
    ya.data_type = si.data_type = "FLOAT"; ya.inputs[0].default_value, si.inputs[0].default_value = "yaw", "size"; oi.inputs[0].default_value = bpy.data.objects[f"SM_Gangtok_{name}"]
    for a, b in ((gi.outputs[0], io.inputs["Points"]), (oi.outputs["Geometry"], io.inputs["Instance"]), (ya.outputs[0], cx.inputs[2]), (cx.outputs[0], io.inputs["Rotation"]), (si.outputs[0], io.inputs["Scale"]), (io.outputs[0], go.inputs[0])): t.links.new(a, b)
    ob.modifiers.new("Scatter", "NODES").node_group = t
for c in ("LODs", "Collision", "Kit"): COL[c].hide_render = COL[c].hide_viewport = True
bpy.ops.wm.save_as_mainfile(filepath=str(ROOT / "sources/Gangtok/GangtokWorld.blend"), compress=True); print("GK done")
