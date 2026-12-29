"""Import the survey drone built by Blender/scripts/build_survey_drone.py.

    UnrealEditor-Cmd AeroSentineal.uproject -ExecutePythonScript=<path to this file> -unattended -nullrhi
        -EnablePlugins=PythonScriptPlugin,EditorScriptingUtilities

Meshes and textures are replaced on every run. Materials are only created when missing; delete them first
to pick up a changed palette.
"""
import json
import os

import unreal

SOURCE = os.path.join(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()), "Blender/exports/SurveyDrone")
TARGET = "/Game/AeroSentinel/Drone/SurveyDrone"
PARTS = ("Body", "Gimbal", "PropCCW", "PropCW")
LOD_SCREEN_SIZES = [1.0, 0.35, 0.12, 0.04]

assets = unreal.EditorAssetLibrary
tools = unreal.AssetToolsHelpers.get_asset_tools()
mel = unreal.MaterialEditingLibrary
meshes = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)


def run_import(filename, options=None):
    task = unreal.AssetImportTask()
    task.filename = os.path.join(SOURCE, filename)
    task.destination_path = TARGET
    task.automated = task.replace_existing = task.replace_existing_settings = True
    task.options = options
    tools.import_asset_tasks([task])
    path = f"{TARGET}/{os.path.splitext(filename)[0]}"
    asset = assets.load_asset(path)
    if asset is None:
        raise RuntimeError(f"Import produced no asset at {path}")
    return asset


def texture(suffix, compression, srgb):
    tex = run_import(f"T_SurveyDrone_{suffix}.png")
    tex.set_editor_property("compression_settings", compression)
    tex.set_editor_property("srgb", srgb)
    assets.save_loaded_asset(tex)
    return tex


def existing(name):
    """Materials already in the project are kept: they may be hand-tuned, and are in use by the drone."""
    path = f"{TARGET}/{name}"
    return assets.load_asset(path) if assets.does_asset_exist(path) else None


def new_material(name):
    return tools.create_asset(name, TARGET, unreal.Material, unreal.MaterialFactoryNew())


def custom(mat, code, inputs, output, y):
    node = mel.create_material_expression(mat, unreal.MaterialExpressionCustom, -500, y)
    pins = []
    for name in inputs:
        pin = unreal.CustomInput()
        pin.set_editor_property("input_name", name)
        pins.append(pin)
    node.set_editor_property("inputs", pins)
    node.set_editor_property("output_type", getattr(unreal.CustomMaterialOutputType, output))
    node.set_editor_property("code", code)
    return node


def airframe_material():
    c, s, p = unreal.TextureCompressionSettings, unreal.MaterialSamplerType, unreal.MaterialProperty
    maps = {"N": (texture("N", c.TC_NORMALMAP, False), s.SAMPLERTYPE_NORMAL),
            "Detail": (texture("Detail", c.TC_MASKS, False), s.SAMPLERTYPE_MASKS)}
    if existing("M_SurveyDrone"):
        return existing("M_SurveyDrone")
    mat = new_material("M_SurveyDrone")
    node = {}
    for i, (key, (tex, sampler)) in enumerate(maps.items()):
        node[key] = mel.create_material_expression(mat, unreal.MaterialExpressionTextureSample, -900, i * 280)
        node[key].set_editor_property("texture", tex)
        node[key].set_editor_property("sampler_type", sampler)
    # Colour, metalness and glow are constant per surface; UV1 says which surface a face belongs to.
    with open(os.path.join(SOURCE, "palette.json"), encoding="utf-8") as handle:
        palette = json.load(handle)
    rows = palette["surfaces"]
    pick = f"int i = clamp((int)floor(UV1.x * {len(rows)}), 0, {len(rows) - 1});\n"
    colours = ", ".join("float3({}, {}, {})".format(*r["colour"]) for r in rows)
    finish = ", ".join(f"float3({r['metallic']}, {r['roughness']}, {r['glow']})" for r in rows)
    colour = custom(mat, f"static const float3 C[{len(rows)}] = {{{colours}}};\n{pick}"
                         f"return C[i] * Shade * {palette['shade_range']};", ("UV1", "Shade"), "CMOT_FLOAT3", 0)
    surface = custom(mat, f"static const float3 F[{len(rows)}] = {{{finish}}};\n{pick}return F[i];", ("UV1",), "CMOT_FLOAT3", 220)
    rough = custom(mat, "return saturate(Finish.y + (Variation - 0.5) * 0.1);", ("Finish", "Variation"), "CMOT_FLOAT1", 420)
    metal = custom(mat, "return Finish.x;", ("Finish",), "CMOT_FLOAT1", 560)
    glow = custom(mat, "return Colour * Finish.z * Strength;", ("Colour", "Finish", "Strength"), "CMOT_FLOAT3", 700)
    uv1 = mel.create_material_expression(mat, unreal.MaterialExpressionTextureCoordinate, -900, 600)
    uv1.set_editor_property("coordinate_index", 1)
    strength = mel.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, -900, 760)
    strength.set_editor_property("parameter_name", "LedStrength")
    strength.set_editor_property("default_value", 12.0)
    wire, out = mel.connect_material_expressions, mel.connect_material_property
    if not all([wire(uv1, "", colour, "UV1"), wire(node["Detail"], "B", colour, "Shade"), wire(uv1, "", surface, "UV1"),
                wire(surface, "", rough, "Finish"), wire(node["Detail"], "G", rough, "Variation"),
                wire(surface, "", metal, "Finish"), wire(colour, "", glow, "Colour"), wire(surface, "", glow, "Finish"),
                wire(strength, "", glow, "Strength"), out(colour, "", p.MP_BASE_COLOR), out(glow, "", p.MP_EMISSIVE_COLOR),
                out(rough, "", p.MP_ROUGHNESS), out(metal, "", p.MP_METALLIC), out(node["N"], "RGB", p.MP_NORMAL),
                out(node["Detail"], "R", p.MP_AMBIENT_OCCLUSION)]):
        raise RuntimeError("Airframe material graph link failed")
    mel.recompile_material(mat)
    assets.save_loaded_asset(mat)
    return mat


def rotor_disc_material():
    """A spinning propeller is a faint disc; whole blades at 5,000 rpm only alias against the frame rate."""
    if existing("M_SurveyDrone_RotorDisc"):
        return
    mat = new_material("M_SurveyDrone_RotorDisc")
    mat.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
    mat.set_editor_property("two_sided", True)
    uv = mel.create_material_expression(mat, unreal.MaterialExpressionTextureCoordinate, -700, 0)
    disc = custom(mat, "float r = length(UV - 0.5) * 2;\n"
                       "return (1 - smoothstep(0.97, 1.0, r)) * lerp(0.45, 0.20, saturate(r));", ("UV",), "CMOT_FLOAT1", 0)
    colour = mel.create_material_expression(mat, unreal.MaterialExpressionConstant3Vector, -450, -200)
    colour.set_editor_property("constant", unreal.LinearColor(0.03, 0.03, 0.033, 1))
    p = unreal.MaterialProperty
    if not all([mel.connect_material_expressions(uv, "", disc, "UV"),
                mel.connect_material_property(disc, "", p.MP_OPACITY),
                mel.connect_material_property(colour, "", p.MP_BASE_COLOR)]):
        raise RuntimeError("Rotor disc graph link failed")
    mel.recompile_material(mat)
    assets.save_loaded_asset(mat)


def mesh(part, material):
    ui = unreal.FbxImportUI()
    ui.import_mesh, ui.import_as_skeletal, ui.import_animations = True, False, False
    ui.import_materials = ui.import_textures = False
    ui.mesh_type_to_import = unreal.FBXImportType.FBXIT_STATIC_MESH
    data = ui.static_mesh_import_data
    # Without auto_generate_collision the importer also ignores the authored UCX_ hulls.
    data.combine_meshes, data.auto_generate_collision, data.generate_lightmap_u_vs = True, part == "Body", False
    data.normal_import_method = unreal.FBXNormalImportMethod.FBXNIM_IMPORT_NORMALS
    name = f"SM_SurveyDrone_{part}"
    asset = run_import(name + ".fbx", ui)
    for lod in (1, 2, 3):
        if meshes.import_lod(asset, lod, os.path.join(SOURCE, f"{name}_LOD{lod}.fbx")) != lod:
            raise RuntimeError(f"{name}: LOD{lod} did not import")
    asset.set_material(0, material)
    meshes.set_lod_screen_sizes(asset, LOD_SCREEN_SIZES)
    assets.save_loaded_asset(asset, False)
    if part == "Body" and meshes.get_convex_collision_count(asset) != 6:
        raise RuntimeError("The six authored collision hulls did not import")
    box = asset.get_bounding_box()
    unreal.log(f"DRONE {name} min={box.min} max={box.max} lods={meshes.get_lod_count(asset)} "
               f"tris={[asset.get_num_triangles(i) for i in range(meshes.get_lod_count(asset))]} "
               f"slots={len(asset.static_materials)} hulls={meshes.get_convex_collision_count(asset)}")


airframe = airframe_material()
rotor_disc_material()
for item in PARTS:
    mesh(item, airframe)
unreal.log("DRONE import complete")
