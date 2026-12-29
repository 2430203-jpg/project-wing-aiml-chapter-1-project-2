"""Build the AeroSentinel survey quadrotor: meshes, LODs, collision, baked detail maps and mass properties.

    blender --background --factory-startup --python scripts/build_survey_drone.py -- [--draft]

Units are metres, nose along +X, up +Z, origin at the base of the skids. Rotor position and size come
first and the airframe is built around them, so the model and AeroFlightModel.h cannot disagree: this
script also writes AeroAirframeData.h with the mass, inertia and drag area of what it modelled.
--draft skips baking and export and only writes the .blend.
"""
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

bpy.context.preferences.filepaths.save_version = 0  # the script is the backup

ROOT = Path(__file__).resolve().parents[1]
EXPORTS = ROOT / "exports" / "SurveyDrone"
HEADER = ROOT.parent / "Source/AeroSentineal/Drone/AeroAirframeData.h"
DRAFT = "--draft" in sys.argv
ATLAS = 2048

ROTOR, PROP_R, PROP_PITCH = 0.212, 0.19, 0.14
ARM_Z, HUB_Z = 0.170, 0.212
GIMBAL = Vector((0.118, 0, 0.088))
# Props are laid out clear of the airframe while everything shares one mesh for UVs and baking.
PROP_AT = {"PropCCW": Vector((1, 0, 0)), "PropCW": Vector((1, 0.5, 0))}

# Part masses in kg. Battery follows from 99 Wh at 160 Wh/kg; the rest are typical for the class.
MASS = {"battery": 0.620, "motor": 0.400, "esc": 0.080, "prop": 0.052, "shell": 0.350,
        "arm": 0.140, "gear": 0.150, "gimbal": 0.300, "avionics": 0.308}
SOLID = {"battery", "motor", "esc", "gimbal", "avionics"}  # the others are thin-walled

MATS = {  # base colour, metallic, roughness
    "Shell": ((0.72, 0.74, 0.75), 0, 0.38), "Dark": ((0.022, 0.024, 0.027), 0, 0.55),
    "Carbon": ((0.018, 0.018, 0.020), 0, 0.34), "Metal": ((0.56, 0.57, 0.58), 1, 0.32),
    "Bell": ((0.045, 0.047, 0.052), 1, 0.36), "Copper": ((0.72, 0.29, 0.11), 1, 0.38),
    "Rubber": ((0.014, 0.014, 0.014), 0, 0.85), "Lens": ((0.004, 0.005, 0.010), 0, 0.04),
    "Accent": ((0.85, 0.16, 0.015), 0, 0.42), "LedRed": ((1.0, 0.02, 0.01), 0, 0.3),
    "LedGreen": ((0.02, 1.0, 0.08), 0, 0.3), "LedWhite": ((1.0, 0.95, 0.85), 0, 0.3)}
NAMES = list(MATS)
SHADE_RANGE = 1.5  # the baked shade multiplier is stored over this
GROUPS = list(MASS)
PARTS = ["Body", "Gimbal", "PropCCW", "PropCW"]


class Builder:
    """One bmesh in which every face remembers its part, mass group and whether it is micro detail."""

    def __init__(self):
        self.bm = bmesh.new()
        ints = self.bm.faces.layers.int
        self.part, self.mass, self.micro = ints.new("part"), ints.new("mass"), ints.new("micro")
        self.set("Body", "shell")

    def set(self, part, group):
        self.p, self.g = PARTS.index(part), GROUPS.index(group)

    def tag(self, faces, mat, micro=False, smooth=True):
        for f in faces:
            f.material_index, f.smooth = NAMES.index(mat), smooth
            f[self.part], f[self.mass], f[self.micro] = self.p, self.g, int(micro)

    def loft(self, rings, mat, cap=True, micro=False, closed=True):
        """Skin rings of equal length. `mat` may be a function of the quad's index around the ring."""
        vs = [[self.bm.verts.new(p) for p in r] for r in rings]
        n, faces = len(rings[0]), []
        for a, b in zip(vs, vs[1:]):
            for i in range(n if closed else n - 1):
                j = (i + 1) % n
                f = self.bm.faces.new((a[i], a[j], b[j], b[i]))
                self.tag([f], mat(i) if callable(mat) else mat, micro)
                faces.append(f)
        if cap:
            for ring in (vs[0], vs[-1]):
                f = self.bm.faces.new(ring)
                self.tag([f], mat(0) if callable(mat) else mat, micro)
                faces.append(f)
        bmesh.ops.recalc_face_normals(self.bm, faces=faces)
        return faces

    def lathe(self, profile, mat, at=(0, 0, 0), axis=(0, 0, 1), seg=24, micro=False):
        """Revolve (radius, height) pairs about an axis."""
        m = Matrix.Translation(at) @ Vector((0, 0, 1)).rotation_difference(Vector(axis)).to_matrix().to_4x4()
        return self.loft([[m @ Vector((r * math.cos(2 * math.pi * i / seg), r * math.sin(2 * math.pi * i / seg), z))
                           for i in range(seg)] for r, z in profile], mat, micro=micro)

    def cyl(self, r, z0, z1, mat, at=(0, 0, 0), axis=(0, 0, 1), seg=24, bevel=0.0008, micro=False):
        b = min(bevel, (z1 - z0) * 0.3, r * 0.4)
        return self.lathe([(r - b, z0), (r, z0 + b), (r, z1 - b), (r - b, z1)], mat, at, axis, seg, micro)

    def tube(self, a, b, r, mat, seg=20, micro=False):
        a, b = Vector(a), Vector(b)
        return self.cyl(r, 0, (b - a).length, mat, a, b - a, seg, 0.0006, micro)

    def box(self, size, at, mat, bevel=0.002, seg=2, rot=None, micro=False):
        m = Matrix.Translation(at) @ (rot.to_4x4() if rot else Matrix()) @ Matrix.Diagonal((*size, 1))
        known = set(self.bm.faces)
        cube = bmesh.ops.create_cube(self.bm, size=1, matrix=m)
        edges = list({e for v in cube["verts"] for e in v.link_edges})
        if bevel:
            bmesh.ops.bevel(self.bm, geom=edges, offset=bevel, segments=seg, profile=0.5, affect="EDGES")
        self.tag([f for f in self.bm.faces if f not in known], mat, micro)

    def screw(self, at, axis=(0, 0, 1), r=0.0017):
        self.lathe([(r, 0), (r, 0.0010), (r * 0.8, 0.0013), (r * 0.5, 0.0013), (r * 0.45, 0.0004)],
                   "Metal", at, axis, 10, micro=True)


SHELL_Z, HALF_LEN, HALF_W, TOP, BOTTOM, SEAM = 0.168, 0.158, 0.073, 0.034, 0.030, 0.0008


def shell_scale(x):
    t = x / HALF_LEN
    plan = max(0.0, 1 - abs(t) ** (4.0 if t > 0 else 3.0)) ** 0.42
    crown = max(0.0, 1 - abs(t) ** (3.0 if t > 0 else 2.6)) ** 0.5
    return plan, crown


def shell_point(x, theta, inset=0.0):
    """Point on the fuselage. theta 0 is +Y, 90 degrees is the top."""
    plan, crown = shell_scale(x)
    c, s = math.cos(theta), math.sin(theta)
    e = 2 / 2.9
    w = HALF_W * plan * (1 - 0.10 * (x / HALF_LEN)) - inset
    h = (TOP if s > 0 else BOTTOM) * crown - inset
    return Vector((x, max(w, 0) * math.copysign(abs(c) ** e, c),
                   SHELL_Z + max(h, 0) * math.copysign(abs(s) ** e, s)))


def fuselage(b):
    b.set("Body", "shell")
    half = 20
    rings = []
    for k in range(37):
        x = -HALF_LEN * 0.997 * math.cos(math.pi * k / 36)
        ring = []
        for side, sign in ((0.0, 1), (math.pi, -1)):  # upper half then lower half, with a sunk seam between
            pts = [shell_point(x, side + math.pi * i / half) for i in range(half + 1)]
            first, last = pts[0].copy(), pts[-1].copy()
            for p in (first, last): p.z += sign * SEAM
            deep_first, deep_last = first.copy(), last.copy()
            deep_first.y -= math.copysign(min(0.0018, abs(first.y) * 0.5), first.y)
            deep_last.y -= math.copysign(min(0.0018, abs(last.y) * 0.5), last.y)
            ring += [deep_first, first, *pts[1:-1], last, deep_last]
        rings.append(ring)
    n = half + 3
    b.loft(rings, lambda i: "Shell" if 0 < i < n - 1 else "Dark")
    # Battery: a slab that slides in from the tail, standing proud of the top shell.
    b.set("Body", "battery")
    b.box((0.168, 0.076, 0.036), (-0.050, 0, 0.196), "Dark", 0.007, 4)
    b.box((0.012, 0.050, 0.020), (-0.131, 0, 0.199), "Accent", 0.003, 3)
    for i in range(4):
        b.box((0.006, 0.0022, 0.0010), (-0.100, -0.0105 + 0.007 * i, 0.2140), "LedWhite", 0, micro=True)
    b.cyl(0.0050, 0, 0.0012, "Metal", (-0.085, 0, 0.2136), seg=20, micro=True)
    for i in range(6):
        b.box((0.0016, 0.052, 0.0012), (-0.045 + 0.010 * i, 0, 0.2142), "Dark", 0.0004, 1, micro=True)
    b.set("Body", "shell")
    b.cyl(0.0245, 0, 0.011, "Dark", (0.080, 0, 0.1985), seg=40, bevel=0.003)
    b.cyl(0.0170, 0, 0.0012, "Accent", (0.080, 0, 0.2093), seg=36, bevel=0.0004)
    # Forward visor with the stereo pair, tail vents, status light.
    b.box((0.016, 0.082, 0.021), (0.1535, 0, 0.169), "Dark", 0.005, 3)
    for y in (-0.028, 0.028):
        b.cyl(0.0072, 0, 0.0035, "Metal", (0.1603, y, 0.169), (1, 0, 0), 28)
        b.cyl(0.0058, 0, 0.0042, "Lens", (0.1603, y, 0.169), (1, 0, 0), 28)
    b.cyl(0.0032, 0, 0.0020, "LedWhite", (0.1608, 0, 0.169), (1, 0, 0), 16)
    for side in (-1, 1):
        for i in range(6):
            x = -0.100 + 0.011 * i
            p = shell_point(x, math.radians(24) if side > 0 else math.radians(156))
            q = shell_point(x, math.radians(30) if side > 0 else math.radians(150))
            tilt = Matrix.Rotation(math.atan2(-(q.y - p.y), q.z - p.z), 3, "X")
            b.box((0.0055, 0.0022, 0.014), p, "Dark", 0.0008, 1, tilt, micro=True)
        # Antennas hang clear of the rotor discs.
        rot = Matrix.Rotation(side * math.radians(16), 3, "X") @ Matrix.Rotation(math.radians(14), 3, "Y")
        b.box((0.011, 0.0035, 0.074), (-0.122, side * 0.046, 0.117), "Dark", 0.0016, 2, rot)
    b.box((0.050, 0.044, 0.004), (0.010, 0, 0.1375), "Dark", 0.0015, 2)
    for y in (-0.012, 0.012):
        b.cyl(0.0055, 0, 0.0030, "Lens", (0.018, y, 0.1358), (0, 0, -1), 24)


def arms(b):
    for sx in (1, -1):
        for sy in (1, -1):
            root, motor = Vector((sx * 0.082, sy * 0.050, ARM_Z)), Vector((sx * ROTOR, sy * ROTOR, ARM_Z))
            d = (motor - root).normalized()
            turn = Matrix.Rotation(math.atan2(d.y, d.x), 3, "Z")
            b.set("Body", "arm")
            hinge = root + d * 0.030
            b.box((0.052, 0.030, 0.026), root + d * 0.006, "Dark", 0.005, 3, turn)
            b.cyl(0.0165, -0.0165, 0.0165, "Dark", hinge, seg=32, bevel=0.002)
            b.cyl(0.0075, 0.0165, 0.0180, "Metal", hinge, seg=24, bevel=0.0005)
            b.cyl(0.0075, -0.0180, -0.0165, "Metal", hinge, seg=24, bevel=0.0005)
            b.tube(hinge + d * 0.010, motor - d * 0.012, 0.0110, "Carbon", 28)
            b.tube(hinge + d * 0.014, hinge + d * 0.036, 0.0140, "Dark", 28)
            b.tube(hinge + d * 0.030, hinge + d * 0.034, 0.0148, "Accent", 28)
            b.tube(motor - d * 0.046, motor - d * 0.012, 0.0135, "Dark", 28)
            b.set("Body", "esc")
            b.lathe([(0.012, -0.0165), (0.0205, -0.0135), (0.0245, -0.006), (0.0245, 0.0045), (0.0225, 0.0065)],
                    "Dark", motor, seg=40)
            led = "LedRed" if sx > 0 else "LedGreen"
            b.cyl(0.0095, 0, 0.0025, led, motor + Vector((0, 0, -0.0162)), (0, 0, -1), 28)
            b.set("Body", "motor")
            z = 0.0065
            b.lathe([(0.0195, z), (0.0205, z + 0.001), (0.0205, z + 0.004), (0.0180, z + 0.005)], "Metal", motor, seg=40)
            b.cyl(0.0172, z + 0.005, z + 0.0085, "Copper", motor, seg=36, bevel=0.0003)
            b.lathe([(0.0186, z + 0.0085), (0.0212, z + 0.0085), (0.0214, z + 0.0095), (0.0214, z + 0.0215),
                     (0.0200, z + 0.0245), (0.0085, z + 0.0265), (0.0070, z + 0.0290)], "Bell", motor, seg=48)
            b.lathe([(0.02155, z + 0.0125), (0.02165, z + 0.0127), (0.02165, z + 0.0137), (0.02155, z + 0.0139)],
                    "Accent", motor, seg=48)
            for i in range(9):
                a = 2 * math.pi * i / 9
                b.box((0.0066, 0.0030, 0.0010), motor + Vector((0.0142 * math.cos(a), 0.0142 * math.sin(a), z + 0.0256)),
                      "Dark", 0.0003, 1, Matrix.Rotation(a, 3, "Z") @ Matrix.Rotation(math.radians(10), 3, "Y"), True)
            b.cyl(0.0030, z + 0.028, HUB_Z - ARM_Z + 0.0075, "Metal", motor, seg=16, bevel=0.0004)
            for i in range(4):
                a = math.pi / 4 + i * math.pi / 2
                p = motor + Vector((0.0222 * math.cos(a), 0.0222 * math.sin(a), 0.0040))
                b.screw(p, (math.cos(a), math.sin(a), 0.35))


def gear(b):
    b.set("Body", "gear")
    for sy in (1, -1):
        y = sy * 0.142
        b.tube((-0.155, y, 0.0115), (0.150, y, 0.0115), 0.0080, "Carbon", 24)
        for x in (-0.152, 0.147):
            b.tube((x - 0.006, y, 0.0115), (x + 0.006, y, 0.0115), 0.0092, "Rubber", 24)
        for x in (-0.105, 0.100):
            b.tube((x - 0.016, y, 0.0115), (x + 0.016, y, 0.0115), 0.0115, "Rubber", 28)
        for sx in (1, -1):
            top, foot = Vector((sx * 0.050, sy * 0.046, 0.147)), Vector((sx * 0.066, y, 0.0140))
            b.tube(top, foot, 0.0068, "Carbon", 20)
            b.tube(top, top.lerp(foot, 0.16), 0.0098, "Dark", 24)
            b.tube(foot.lerp(top, 0.0), foot.lerp(top, 0.13), 0.0094, "Dark", 24)
            b.box((0.026, 0.022, 0.022), (foot.x, y, 0.0125), "Dark", 0.0045, 3)
            b.screw((foot.x, y + sy * 0.0105, 0.0125), (0, sy, 0))


def gimbal(b):
    b.set("Body", "gimbal")
    top = GIMBAL.z + 0.046
    b.box((0.062, 0.058, 0.0028), (GIMBAL.x - 0.014, 0, 0.1385), "Carbon", 0.0008, 1)
    b.box((0.062, 0.058, 0.0028), (GIMBAL.x - 0.014, 0, 0.1290 + 0.0008), "Carbon", 0.0008, 1)
    for x in (-0.036, 0.008):
        for y in (-0.023, 0.023):
            b.lathe([(0.0030, 0), (0.0046, 0.0022), (0.0046, 0.0048), (0.0030, 0.0070)], "Rubber",
                    (GIMBAL.x + x, y, 0.1308), seg=16)
    b.box((0.026, 0.100, 0.0085), (GIMBAL.x, 0, top - 0.0055), "Dark", 0.003, 3)
    for sy in (1, -1):
        b.box((0.026, 0.0075, 0.056), (GIMBAL.x, sy * 0.0462, GIMBAL.z + 0.018), "Dark", 0.003, 3)
        b.cyl(0.0170, 0, 0.0100, "Metal", (GIMBAL.x, sy * 0.0415, GIMBAL.z), (0, sy, 0), 36, 0.0015)
        b.cyl(0.0085, 0, 0.0009, "Accent", (GIMBAL.x, sy * 0.0514, GIMBAL.z), (0, sy, 0), 28, 0.0003)
    # The pod pitches about the axis through both ears, so its own origin is that axis.
    b.set("Gimbal", "gimbal")
    b.box((0.056, 0.080, 0.054), GIMBAL, "Shell", 0.012, 5)
    front = GIMBAL.x + 0.028
    b.box((0.0040, 0.068, 0.043), (front - 0.0005, 0, GIMBAL.z), "Dark", 0.0018, 2)
    b.lathe([(0.0165, 0), (0.0172, 0.001), (0.0172, 0.0100), (0.0160, 0.0112), (0.0140, 0.0112), (0.0132, 0.0060)],
            "Bell", (front, 0.0140, GIMBAL.z), (1, 0, 0), 48)
    b.lathe([(0.0131, 0.0040), (0.0131, 0.0062), (0.0090, 0.0080), (0.0040, 0.0088)], "Lens",
            (front, 0.0140, GIMBAL.z), (1, 0, 0), 40)
    b.lathe([(0.0100, 0), (0.0104, 0.001), (0.0104, 0.0062), (0.0094, 0.0070), (0.0080, 0.0070), (0.0076, 0.0040)],
            "Metal", (front, -0.0175, GIMBAL.z + 0.0075), (1, 0, 0), 36)
    b.lathe([(0.0075, 0.0030), (0.0075, 0.0042), (0.0030, 0.0054)], "Lens",
            (front, -0.0175, GIMBAL.z + 0.0075), (1, 0, 0), 32)
    b.cyl(0.0046, 0, 0.0030, "Lens", (front, -0.0175, GIMBAL.z - 0.0130), (1, 0, 0), 24)
    for i in range(7):
        b.box((0.0014, 0.050, 0.0030), (GIMBAL.x - 0.013 + i * 0.0040, 0, GIMBAL.z + 0.0275), "Dark", 0.0005, 1, micro=True)
    for y in (-0.030, 0.030):
        for z in (-0.017, 0.017):
            b.screw((front + 0.0012, y, GIMBAL.z + z), (1, 0, 0), 0.0014)


def airfoil(chord, thick, camber):
    """Closed section, leading edge first over the top, thickness kept printable at the trailing edge."""
    xs = [0.0, 0.03, 0.10, 0.25, 0.45, 0.70, 0.90, 1.0]
    half = [max(5 * thick * (0.2969 * math.sqrt(x) - 0.126 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1015 * x**4), 0.012)
            if x else 0 for x in xs]
    mean = [camber * 4 * x * (1 - x) for x in xs]
    top = [((0.3 - x) * chord, (m + h) * chord) for x, m, h in zip(xs, mean, half)]
    low = [((0.3 - x) * chord, (m - h) * chord) for x, m, h in zip(xs, mean, half)]
    return top + low[:0:-1]


def propeller(b, name, spin):
    """Two blades of constant geometric pitch. spin +1 turns anticlockwise seen from above."""
    b.set(name, "prop")
    at = PROP_AT[name]
    for blade in range(2):
        turn = Matrix.Rotation(math.pi * blade, 3, "Z")
        rings = []
        for k in range(22):
            f = k / 21
            r = 0.0085 + (PROP_R - 0.0085) * f
            chord = float(np.interp(f, [0, .08, .20, .38, .60, .80, .93, 1], [.013, .016, .029, .036, .031, .023, .016, .005]))
            thick = float(np.interp(f, [0, .12, .3, 1], [.50, .26, .14, .09]))
            pitch = min(math.atan(PROP_PITCH / (2 * math.pi * r)), math.radians(27 + 8 * f)) * min(1, 0.55 + 4 * f)
            sweep = -0.010 * max(0, f - 0.55) ** 2 / 0.2
            ring = [turn @ Vector((r, spin * (c * math.cos(pitch) - h * math.sin(pitch) + sweep),
                                   c * math.sin(pitch) + h * math.cos(pitch))) + at
                    for c, h in airfoil(chord, thick, 0.045 * min(1, f * 5))]
            rings.append(ring)
        b.loft(rings, "Carbon")
    b.lathe([(0.0105, -0.0045), (0.0115, -0.0035), (0.0115, 0.0035), (0.0105, 0.0045)], "Dark", at, seg=32)
    b.lathe([(0.0068, 0.0045), (0.0068, 0.0080), (0.0050, 0.0105), (0.0020, 0.0112)], "Metal", at, seg=6)


def principled(name):
    """Object-space detail, so nothing depends on where UV seams fall. DETAIL holds what gets baked."""
    colour, metallic, rough = MATS[name]
    mat = bpy.data.materials.new("MAT_" + name)
    mat.use_nodes = True
    n, l = mat.node_tree.nodes, mat.node_tree.links
    bsdf = next(x for x in n if x.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Metallic"].default_value = metallic
    if name.startswith("Led"):
        bsdf.inputs["Emission Color"].default_value = (*colour, 1)
        bsdf.inputs["Emission Strength"].default_value = 4
        bsdf.inputs["Base Color"].default_value = (*colour, 1)
        bsdf.inputs["Roughness"].default_value = rough
        detail = n.new("ShaderNodeCombineColor"); detail.name = "DETAIL"
        detail.inputs[1].default_value, detail.inputs[2].default_value = 0.5, 1 / SHADE_RANGE
        return mat

    def math_node(op, a, b=None):
        m = n.new("ShaderNodeMath"); m.operation = op
        for i, v in enumerate((a, b)):
            if v is None: continue
            if isinstance(v, (int, float)): m.inputs[i].default_value = v
            else: l.new(v, m.inputs[i])
        return m.outputs[0]

    pos = n.new("ShaderNodeNewGeometry").outputs["Position"]
    xyz = n.new("ShaderNodeSeparateXYZ"); l.new(pos, xyz.inputs[0])
    noise = n.new("ShaderNodeTexNoise"); l.new(pos, noise.inputs["Vector"])
    noise.inputs["Scale"].default_value = 38; noise.inputs["Detail"].default_value = 8
    fac = noise.outputs[0]
    shade = math_node("ADD", 0.90, math_node("MULTIPLY", fac, 0.2))
    height, strength = math_node("MULTIPLY", fac, 0.06), 0.10
    if name == "Carbon":  # 2x2 twill at a 2 mm tow
        u = math_node("MULTIPLY", math_node("ADD", xyz.outputs[0], xyz.outputs[1]), 350)
        v = math_node("MULTIPLY", math_node("ADD", math_node("SUBTRACT", xyz.outputs[0], xyz.outputs[1]),
                                            math_node("MULTIPLY", xyz.outputs[2], 1.4)), 350)
        weave = math_node("GREATER_THAN", math_node("PINGPONG", math_node("ADD", math_node("FLOOR", u),
                          math_node("FLOOR", v)), 2.0), 0.5)
        shade = math_node("ADD", 0.70, math_node("MULTIPLY", weave, 0.75))
        height, strength = math_node("MULTIPLY", weave, 0.4), 0.10
    if name == "Shell":  # panel breaks around the arm roots, and across the camera pod's back
        cut = None
        for x0 in (0.052, -0.138, GIMBAL.x - 0.016):
            d = math_node("ABSOLUTE", math_node("SUBTRACT", xyz.outputs[0], x0))
            line = math_node("LESS_THAN", d, 0.0006)
            cut = line if cut is None else math_node("MAXIMUM", cut, line)
        shade = math_node("SUBTRACT", shade, math_node("MULTIPLY", cut, 0.72))
        height, strength = math_node("SUBTRACT", height, cut), 0.6
    mix = n.new("ShaderNodeVectorMath"); mix.operation = "SCALE"
    mix.inputs[0].default_value = colour; l.new(shade, mix.inputs["Scale"])
    l.new(mix.outputs[0], bsdf.inputs["Base Color"])
    l.new(math_node("ADD", rough - 0.05, math_node("MULTIPLY", fac, 0.10)), bsdf.inputs["Roughness"])
    detail = n.new("ShaderNodeCombineColor"); detail.name = "DETAIL"
    l.new(fac, detail.inputs[1]); l.new(math_node("DIVIDE", shade, SHADE_RANGE), detail.inputs[2])
    bump = n.new("ShaderNodeBump"); bump.inputs["Distance"].default_value = 0.0004
    bump.inputs["Strength"].default_value = strength
    l.new(height, bump.inputs["Height"]); l.new(bump.outputs[0], bsdf.inputs["Normal"])
    return mat


def mass_properties(bm, layer):
    """Mass, centre of mass and inertia about it, with propellers counted at all four hubs."""
    clouds = []
    for group, mass in MASS.items():
        idx, weights, points = GROUPS.index(group), [], []
        for f in bm.faces:
            if f[layer] != idx: continue
            offsets = [Vector()]
            if group == "avionics": continue
            if group == "prop":
                part = PARTS[f[bm.faces.layers.int["part"]]]
                front = 1 if part == "PropCCW" else -1  # CCW sits front right and rear left
                offsets = [Vector((sx * ROTOR, -front * sx * ROTOR, HUB_Z)) - PROP_AT[part] for sx in (1, -1)]
            vs = [v.co for v in f.verts]
            for a, c in zip(vs[1:], vs[2:]):
                if group in SOLID:  # signed tetrahedra against a point inside the drone
                    apex = Vector((0, 0, 0.15))
                    w = (vs[0] - apex).dot((a - apex).cross(c - apex)) / 6
                    corners = (apex, vs[0], a, c)
                else:
                    w = (a - vs[0]).cross(c - vs[0]).length / 2
                    corners = (vs[0], a, c)
                mean = sum(corners, Vector()) / len(corners)
                for o in offsets:
                    # Exact second moments: corners plus the centroid with the simplex quadrature weights.
                    k = len(corners)
                    share = 1 / (k * (k + 1))
                    for q in corners:
                        points.append(q + o); weights.append(w * share)
                    points.append(mean + o); weights.append(w * (1 - k * share))
        if group == "avionics":  # hidden inside the shell, so stand in a uniform block for it
            for corner in np.ndindex(2, 2, 2):  # the eight Gauss points integrate a box exactly
                g = (np.array(corner) * 2 - 1) / math.sqrt(3)
                points.append(Vector(np.array((-0.005, 0, 0.163)) + g * np.array((0.055, 0.030, 0.012)))); weights.append(1)
        w = np.array(weights); assert w.sum() > 0, group
        clouds.append((np.array([tuple(p) for p in points]), w * mass / w.sum()))
    p, w = np.concatenate([c[0] for c in clouds]), np.concatenate([c[1] for c in clouds])
    com = (p * w[:, None]).sum(0) / w.sum()
    r = p - com
    inertia = [float((w * (r[:, (i + 1) % 3] ** 2 + r[:, (i + 2) % 3] ** 2)).sum()) for i in range(3)]
    return float(w.sum()), com, inertia


def silhouettes(bm, part_layer):
    """Projected area along each axis with the propellers removed; their drag is modelled separately."""
    hull = bm.copy()
    layer = hull.faces.layers.int["part"]
    bmesh.ops.delete(hull, geom=[f for f in hull.faces if f[layer] > 1], context="FACES")
    tree, step, out = BVHTree.FromBMesh(hull), 0.002, []
    for axis in range(3):
        d = Vector([-1.0 if i == axis else 0 for i in range(3)]); hits = 0
        u, v = [i for i in range(3) if i != axis]
        for a in np.arange(-0.45, 0.45, step):
            for c in np.arange(-0.45, 0.45, step):
                o = Vector((0, 0, 0)); o[axis], o[u], o[v] = 2, a, c
                hits += tree.ray_cast(o, d)[0] is not None
        out.append(hits * step * step)
    hull.free()
    return out


def mesh_object(name, bm, mats, coll):
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    for m in mats: me.materials.append(m)
    me.set_sharp_from_angle(angle=math.radians(38))
    ob = bpy.data.objects.new(name, me); coll.objects.link(ob)
    return ob


def activate(ob):
    bpy.ops.object.select_all(action="DESELECT")
    ob.select_set(True); bpy.context.view_layer.objects.active = ob


def bake(ob, mats):
    """Bake surface detail: a DirectX normal map, and ambient occlusion / roughness variation / shade.

    Colour, metalness and glow are not baked. They are constant per surface, and the many small islands
    here would bleed them into each other in the lower mips, so the second UV channel selects them from
    a palette in the shader instead.
    """
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.render.bake.margin = 8
    if scene.world is None: scene.world = bpy.data.worlds.new("World")
    activate(ob)

    def run(kind, samples, **options):
        img = bpy.data.images.new(kind, ATLAS, ATLAS, float_buffer=True, is_data=True)
        targets = []
        for m in mats:
            node = m.node_tree.nodes.new("ShaderNodeTexImage"); node.image = img
            m.node_tree.nodes.active = node; targets.append((m, node))
        scene.cycles.samples = samples
        bpy.ops.object.bake(type=kind, **options)
        a = np.empty(ATLAS * ATLAS * 4, np.float32); img.pixels.foreach_get(a)
        for m, node in targets: m.node_tree.nodes.remove(node)
        bpy.data.images.remove(img)
        return a.reshape(ATLAS, ATLAS, 4)

    normal, ao = run("NORMAL", 4, normal_g="NEG_Y"), run("AO", 48)
    for m in mats:
        n, l = m.node_tree.nodes, m.node_tree.links
        e = n.new("ShaderNodeEmission"); l.new(n["DETAIL"].outputs[0], e.inputs[0])
        l.new(e.outputs[0], next(x for x in n if x.type == "OUTPUT_MATERIAL").inputs["Surface"])
    detail = run("EMIT", 1)
    for m in mats:
        n, l = m.node_tree.nodes, m.node_tree.links
        l.new(next(x for x in n if x.type == "BSDF_PRINCIPLED").outputs[0],
              next(x for x in n if x.type == "OUTPUT_MATERIAL").inputs["Surface"])
        n.remove(next(x for x in n if x.type == "EMISSION"))
    detail[..., 0] = ao[..., 0]
    for name, a in (("N", normal), ("Detail", detail)):
        a[..., 3] = 1
        img = bpy.data.images.new(f"T_SurveyDrone_{name}", ATLAS, ATLAS, is_data=True)
        img.pixels.foreach_set(np.clip(a, 0, 1).astype(np.float32).ravel())
        img.filepath_raw = str(EXPORTS / f"T_SurveyDrone_{name}.png"); img.file_format = "PNG"; img.save()
        bpy.data.images.remove(img)
    palette = [{"name": k, "colour": c, "metallic": m, "roughness": q, "glow": int(k.startswith("Led"))}
               for k, (c, m, q) in MATS.items()]
    (EXPORTS / "palette.json").write_text(json.dumps({"shade_range": SHADE_RANGE, "surfaces": palette}, indent=1) + "\n",
                                          encoding="utf-8")


def export(ob, others=()):
    """Write one FBX with a single material slot, then put the viewing materials back."""
    activate(ob)
    for u in others: u.select_set(True)
    place, slots = ob.location.copy(), list(ob.data.materials)
    index = np.empty(len(ob.data.polygons), np.int32); ob.data.polygons.foreach_get("material_index", index)
    ob.location = (0, 0, 0)
    ob.data.materials.clear()
    ob.data.materials.append(bpy.data.materials.get("M_SurveyDrone") or bpy.data.materials.new("M_SurveyDrone"))
    ob.data.polygons.foreach_set("material_index", np.zeros_like(index))
    bpy.ops.export_scene.fbx(filepath=str(EXPORTS / f"{ob.name}.fbx"), use_selection=True, object_types={"MESH"},
                             apply_scale_options="FBX_SCALE_ALL", axis_forward="-Z", axis_up="Y",
                             mesh_smooth_type="FACE", use_tspace=False, bake_anim=False)
    ob.data.materials.clear()
    for m in slots: ob.data.materials.append(m)
    ob.data.polygons.foreach_set("material_index", index)
    ob.location = place


def collision(coll):
    """Convex pieces for the body: fuselage with battery, landing gear, and one slab per rotor."""
    pieces = [([shell_point(x, math.radians(a)) for x in (-0.15, -0.08, 0.08, 0.15) for a in range(0, 360, 45)]
               + [Vector((x, y, 0.215)) for x in (-0.13, 0.03) for y in (-0.036, 0.036)])]
    pieces.append([Vector((x, y, z)) for x in (-0.158, 0.153) for y, z in ((-0.153, 0), (0.153, 0), (-0.05, 0.15), (0.05, 0.15))])
    for sx in (1, -1):
        for sy in (1, -1):
            ring = [Vector((sx * ROTOR + PROP_R * math.cos(a), sy * ROTOR + PROP_R * math.sin(a), z))
                    for a in np.linspace(0, 2 * math.pi, 12, endpoint=False) for z in (0.153, HUB_Z + 0.011)]
            pieces.append(ring)
    for i, pts in enumerate(pieces, 1):
        bm = bmesh.new()
        for p in pts: bm.verts.new(p)
        hull = bmesh.ops.convex_hull(bm, input=bm.verts)
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
        mesh_object(f"UCX_SM_SurveyDrone_Body_{i:02d}", bm, [], coll).display_type = "WIRE"
        bm.free()


def write_data(mass, com, inertia, area):
    cd = 1.05  # bluff body with exposed tubes
    data = {"mass_kg": mass, "centre_of_mass_m": [float(c) for c in com], "inertia_kg_m2": inertia,
            "projected_area_m2": area, "drag_coefficient": cd, "drag_area_m2": [a * cd for a in area],
            "rotor_offset_m": ROTOR, "rotor_radius_m": PROP_R, "hub_height_m": HUB_Z,
            "gimbal_pivot_m": list(GIMBAL), "component_masses_kg": MASS}
    (EXPORTS / "airframe.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    vec = lambda v: ", ".join(f"{x:.6f}" for x in v)
    HEADER.write_text(f"""// Copyright AeroSentinel. All Rights Reserved.

// Generated by Blender/scripts/build_survey_drone.py from the drone model. Do not edit by hand.

#pragma once

namespace AeroAirframeData
{{
	constexpr double MassKg = {mass:.6f};
	constexpr double InertiaKgM2[3] = {{{vec(inertia)}}};
	constexpr double DragAreaM2[3] = {{{vec(a * cd for a in area)}}};	// Cd {cd} on the projected area
	constexpr double RotorOffsetM = {ROTOR};	// along X and Y from the centre of mass
	constexpr double RotorRadiusM = {PROP_R};
	constexpr double CentreOfMassHeightM = {com[2]:.6f};	// above the base of the skids
	constexpr double RotorHubHeightM = {HUB_Z};
	constexpr double GimbalPivotM[3] = {{{vec(GIMBAL)}}};
	constexpr double HalfExtentM[3] = {{{ROTOR + PROP_R:.4f}, {ROTOR + PROP_R:.4f}, {(HUB_Z + 0.0112) / 2:.4f}}};
}}
""", encoding="utf-8")
    return data


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    EXPORTS.mkdir(parents=True, exist_ok=True)
    colls = {}
    for name in ("COL_Drone", "COL_LODs", "COL_Collision"):
        colls[name] = bpy.data.collections.new(name); scene.collection.children.link(colls[name])

    b = Builder()
    for step in (fuselage, arms, gear, gimbal): step(b)
    propeller(b, "PropCCW", 1); propeller(b, "PropCW", -1)
    bmesh.ops.dissolve_degenerate(b.bm, edges=b.bm.edges, dist=1e-6)
    data = write_data(*mass_properties(b.bm, b.mass), silhouettes(b.bm, b.part))
    open_edges = sum(not e.is_manifold for e in b.bm.edges)

    mats = [principled(n) for n in NAMES]
    joined = mesh_object("SM_SurveyDrone_All", b.bm, mats, colls["COL_Drone"])
    activate(joined)
    bpy.ops.object.mode_set(mode="EDIT"); bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(60), island_margin=0.0, correct_aspect=True, scale_to_bounds=False)
    bpy.ops.uv.select_all(action="SELECT")
    bpy.ops.uv.average_islands_scale()
    bpy.ops.uv.pack_islands(rotate=True, margin_method="ADD", margin=0.003, shape_method="CONCAVE")
    bpy.ops.object.mode_set(mode="OBJECT")
    uv = joined.data.uv_layers.active.uv
    used = sum(abs(sum((uv[a].vector.cross(uv[c].vector)) for a, c in zip(p.loop_indices, [*p.loop_indices[1:], p.loop_indices[0]]))) / 2
               for p in joined.data.polygons)
    if not DRAFT:
        bake(joined, mats)
    choose = joined.data.uv_layers.new(name="Palette", do_init=False).uv
    for p in joined.data.polygons:
        for k in p.loop_indices: choose[k].vector = ((p.material_index + 0.5) / len(NAMES), 0.5)
    joined.data.uv_layers.active_index = 0

    report = {"uv_fill": used, "open_edges": open_edges, "tris": {}, **data}
    source = bmesh.new(); source.from_mesh(joined.data)
    for i, part in enumerate(PARTS):
        origin = {"Body": Vector(), "Gimbal": GIMBAL}.get(part) or PROP_AT.get(part, Vector())
        for lod, ratio in enumerate((1, 0.5, 0.2, 0.07)):
            bm = source.copy(); L = bm.faces.layers.int
            drop = [f for f in bm.faces if f[L["part"]] != i or (lod and f[L["micro"]])]
            bmesh.ops.delete(bm, geom=drop, context="FACES")
            bmesh.ops.translate(bm, verts=bm.verts, vec=-origin)
            name = f"SM_SurveyDrone_{part}" + (f"_LOD{lod}" if lod else "")
            ob = mesh_object(name, bm, mats, colls["COL_LODs" if lod else "COL_Drone"])
            bm.free(); activate(ob)
            if lod:
                d = ob.modifiers.new("Decimate", "DECIMATE"); d.ratio = ratio
            ob.modifiers.new("Triangulate", "TRIANGULATE").keep_custom_normals = True
            w = ob.modifiers.new("Weighted", "WEIGHTED_NORMAL"); w.keep_sharp = True
            for m in list(ob.modifiers): bpy.ops.object.modifier_apply(modifier=m.name)
            for attr in ("part", "mass", "micro"):
                if attr in ob.data.attributes: ob.data.attributes.remove(ob.data.attributes[attr])
            report["tris"][name] = len(ob.data.polygons)
            if part == "Gimbal": ob.location = GIMBAL
            if lod: ob.hide_render = True
    source.free(); b.bm.free()
    bpy.data.objects.remove(joined)
    collision(colls["COL_Collision"])
    for ob in colls["COL_Collision"].objects: ob.hide_render = True

    if not DRAFT:
        for ob in [o for c in ("COL_Drone", "COL_LODs") for o in colls[c].objects]:
            export(ob, colls["COL_Collision"].objects if ob.name == "SM_SurveyDrone_Body" else ())
    # Assemble a complete drone for viewing; linked duplicates keep the file small.
    show = bpy.data.collections.new("COL_Assembly"); scene.collection.children.link(show)
    for part, places in (("PropCCW", ((1, -1), (-1, 1))), ("PropCW", ((1, 1), (-1, -1)))):
        src = bpy.data.objects[f"SM_SurveyDrone_{part}"]; src.hide_render = True
        for k, (sx, sy) in enumerate(places):
            o = bpy.data.objects.new(f"VIEW_{part}_{k}", src.data); show.objects.link(o)
            o.location = (sx * ROTOR, sy * ROTOR, HUB_Z); o.rotation_euler.z = 0.6 * sx + 0.9 * sy
    bpy.ops.wm.save_as_mainfile(check_existing=False, filepath=str(ROOT / "sources" / "SM_SurveyDrone.blend"), compress=True)
    print("REPORT " + json.dumps(report))


main()
