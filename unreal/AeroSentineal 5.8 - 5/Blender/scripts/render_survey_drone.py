"""Render review views of the drone. blender --background sources/SM_SurveyDrone.blend --python this -- OUTDIR"""
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

out = Path(sys.argv[-1])
s = bpy.context.scene
s.render.engine = "CYCLES"; s.cycles.samples = 24; s.cycles.use_denoising = True
s.render.resolution_x, s.render.resolution_y = 1100, 750
s.world = bpy.data.worlds.new("W"); s.world.use_nodes = True
s.world.node_tree.nodes["Background"].inputs[0].default_value = (0.42, 0.48, 0.56, 1)
s.world.node_tree.nodes["Background"].inputs[1].default_value = 0.6
bpy.ops.mesh.primitive_plane_add(size=8)
floor = bpy.data.materials.new("Floor"); floor.use_nodes = True
floor.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.25, 0.26, 0.27, 1)
bpy.context.object.data.materials.append(floor)
for loc, power, size in (((1.2, -1.2, 1.6), 40, 0.8), ((-1.3, 0.6, 1.0), 22, 0.6), ((0.5, 1.5, 0.8), 14, 0.8)):
    light = bpy.data.objects.new("LGT", bpy.data.lights.new("LGT", "AREA")); s.collection.objects.link(light)
    light.location, light.data.energy, light.data.size = loc, power, size
    light.rotation_euler = (Vector((0, 0, 0.15)) - light.location).to_track_quat("-Z", "Y").to_euler()
cam = bpy.data.objects.new("CAM", bpy.data.cameras.new("CAM")); s.collection.objects.link(cam); s.camera = cam
cam.data.lens = 60
for name, loc, aim in (("hero", (1.05, -0.95, 0.62), (0, 0, 0.12)), ("front", (0.62, -0.10, 0.16), (0.1, 0, 0.14)),
                       ("rear", (-0.95, 0.85, 0.55), (0, 0, 0.13)), ("motor", (0.46, -0.44, 0.33), (0.205, -0.205, 0.19)),
                       ("top", (0.001, 0, 1.75), (0, 0, 0)), ("under", (0.55, -0.55, 0.05), (0.0, 0, 0.14))):
    if name == "under": bpy.data.objects["Plane"].hide_render = True
    cam.location = loc
    cam.rotation_euler = (Vector(aim) - cam.location).to_track_quat("-Z", "Y").to_euler()
    s.render.filepath = str(out / f"{name}.png"); bpy.ops.render.render(write_still=True)
