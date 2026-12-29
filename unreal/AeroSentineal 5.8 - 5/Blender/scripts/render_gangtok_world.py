"""Review renders of GangtokWorld.blend: blender -b GangtokWorld.blend --python render_gangtok_world.py -- <output folder>"""
import json, math, sys
from pathlib import Path
import bpy
from mathutils import Vector
out = Path(sys.argv[-1]); out.mkdir(parents=True, exist_ok=True); sc = bpy.context.scene
d = Vector(json.load(open(Path(__file__).resolve().parents[1] / "exports/Gangtok/world.json"))["dock"]["at"])
sun = bpy.data.objects.new("LGT_Sun", bpy.data.lights.new("LGT_Sun", "SUN")); sun.data.energy = 4; sun.data.angle = .01; sun.rotation_euler = (math.radians(50), 0, math.radians(140)); sc.collection.objects.link(sun)
wd = bpy.data.worlds.new("World"); sc.world = wd; wd.use_nodes = True; wd.node_tree.nodes["Background"].inputs[0].default_value = (.45, .6, .85, 1); wd.node_tree.nodes["Background"].inputs[1].default_value = .7
cam = bpy.data.objects.new("CAM_Review", bpy.data.cameras.new("CAM_Review")); sc.collection.objects.link(cam); sc.camera = cam; cam.data.clip_end = 90000; cam.data.clip_start = .5
sc.render.engine = "BLENDER_EEVEE"; sc.render.resolution_x, sc.render.resolution_y = 1280, 720; sc.eevee.taa_render_samples = 12
SHOTS = {"dock": ((-60, -70, 45), (10, 20, 0), 28), "village": ((-260, -330, 240), (60, 60, 0), 32), "valley": ((-300, -900, 700), (1500, 1500, -200), 24), "plan": ((0, 1, 1500), (0, 0, 0), 28), "north": ((0, 0, 160), (-3500, 9000, 900), 22), "street": ((40, 60, 14), (120, 190, 0), 24)}
for n, (a, b, lens) in SHOTS.items():
    cam.location = d + Vector(a); cam.rotation_euler = (d + Vector(b) - cam.location).to_track_quat("-Z", "Y").to_euler(); cam.data.lens = lens; sc.render.filepath = str(out / f"{n}.png"); bpy.ops.render.render(write_still=True); print("GK shot", n)
