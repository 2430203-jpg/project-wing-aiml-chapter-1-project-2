"""Recreate missing Darjeeling materials in Unreal Editor with the Python Script plugin."""

import unreal


ROOT = "/Game/AeroSentinel/World/Highlands"
EDIT = unreal.MaterialEditingLibrary


def new_material(name):
    if unreal.EditorAssetLibrary.does_asset_exist(f"{ROOT}/{name}"):
        return None
    return unreal.AssetToolsHelpers.get_asset_tools().create_asset(
        name, ROOT, unreal.Material, unreal.MaterialFactoryNew()
    )


def node(material, kind, x, y):
    return EDIT.create_material_expression(material, kind, x, y)


def output(expression, pin, prop):
    if not EDIT.connect_material_property(expression, pin, prop):
        raise RuntimeError(f"Could not connect {prop}")


def save(material):
    EDIT.recompile_material(material)
    if not unreal.EditorAssetLibrary.save_loaded_asset(material, only_if_is_dirty=False):
        raise RuntimeError(f"Could not save {material.get_name()}")


def ridge_material():
    material = new_material("M_HighlandRidgeStrata")
    if not material:
        return
    color = node(material, unreal.MaterialExpressionVertexColor, -540, 0)
    position = node(material, unreal.MaterialExpressionWorldPosition, -540, 120)
    normal = node(material, unreal.MaterialExpressionPixelNormalWS, -540, 240)
    strata = node(material, unreal.MaterialExpressionCustom, -240, 0)
    strata.set_editor_property("description", "Slope-dependent vegetation and exposed strata")
    strata.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT3)
    sources = [("Forest", color), ("PosCm", position), ("NormalWS", normal)]
    inputs = []
    for name, _ in sources:
        entry = unreal.CustomInput()
        entry.set_editor_property("input_name", name)
        inputs.append(entry)
    strata.set_editor_property("inputs", inputs)
    # The mesh supplies distance haze. Modulate it with warm exposed faces and
    # broad rock strata; fade the layering as it approaches the pixel footprint.
    strata.set_editor_property("code", """
float3 m = PosCm.xyz * 0.01;
float folds = m.z * 0.31 + dot(m.xy, float2(0.018, -0.027)) + 2.0 * sin(m.x * 0.009);
float band = cos(folds) * (1.0 - smoothstep(0.6, 2.8, fwidth(folds)));
float cliff = 1.0 - smoothstep(0.60, 0.93, saturate(NormalWS.z));
float3 stone = Forest.rgb * float3(1.64, 1.16, 0.96) + float3(0.042, 0.026, 0.019);
return lerp(Forest.rgb, stone * (1.0 + 0.14 * band), cliff);
""")
    for name, expression in sources:
        if not EDIT.connect_material_expressions(expression, "", strata, name):
            raise RuntimeError(f"Could not connect ridge input {name}")
    output(strata, "", unreal.MaterialProperty.MP_BASE_COLOR)
    roughness = node(material, unreal.MaterialExpressionConstant, -240, 230)
    roughness.set_editor_property("r", 0.88)
    output(roughness, "", unreal.MaterialProperty.MP_ROUGHNESS)
    save(material)


def rain_material():
    material = new_material("M_MonsoonImpacts")
    if not material:
        return
    material.set_editor_property("material_domain", unreal.MaterialDomain.MD_DEFERRED_DECAL)
    material.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
    world = node(material, unreal.MaterialExpressionWorldPosition, -780, 0)
    time = node(material, unreal.MaterialExpressionTime, -780, 150)
    uv = node(material, unreal.MaterialExpressionTextureCoordinate, -780, 300)
    amount = node(material, unreal.MaterialExpressionScalarParameter, -780, 450)
    amount.set_editor_property("parameter_name", "RainAmount")
    amount.set_editor_property("default_value", 0.5)
    ripple = node(material, unreal.MaterialExpressionCustom, -440, 0)
    ripple.set_editor_property("description", "World-anchored raindrop impacts")
    ripple.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT1)
    pins = [("Position", world), ("Seconds", time), ("PatchUV", uv), ("Rain", amount)]
    inputs = []
    for name, _ in pins:
        entry = unreal.CustomInput()
        entry.set_editor_property("input_name", name)
        inputs.append(entry)
    ripple.set_editor_property("inputs", inputs)
    # Each 32 cm ground cell gets a different landing point and an independent splash clock.
    # Derivative filtering fades rings once they become smaller than a screen pixel.
    ripple.set_editor_property("code", """
float2 grid = Position.xy / 32.0;
float2 cell = floor(grid);
float3 h = frac(float3(cell.xyx) * float3(0.1031, 0.1030, 0.0973));
h += dot(h, h.yxz + 33.33);
float3 seed = frac((h.xxy + h.yzz) * h.zyx);
float phase = frac(Seconds * (0.75 + seed.z * 1.1) + seed.y);
float2 local = frac(grid) - lerp(0.32, 0.68, seed.xy);
float dist = length(local);
float footprint = max(fwidth(grid.x), fwidth(grid.y));
float width = max(0.018, footprint);
float ring = 1.0 - smoothstep(0.0, width, abs(dist - phase * 0.29));
float crown = (1.0 - smoothstep(0.0, 0.08, dist)) * saturate(1.0 - phase * 7.0);
float edge = 1.0 - smoothstep(0.65, 1.0, length(PatchUV * 2.0 - 1.0));
float density = smoothstep(seed.z - 0.12, seed.z + 0.12, Rain);
float filtered = 1.0 - smoothstep(0.08, 0.35, footprint);
return edge * density * filtered * saturate(crown + ring * (1.0-phase)) * 0.75;
""")
    for name, expression in pins:
        if not EDIT.connect_material_expressions(expression, "", ripple, name):
            raise RuntimeError(f"Could not connect splash input {name}")
    output(ripple, "", unreal.MaterialProperty.MP_OPACITY)
    color = node(material, unreal.MaterialExpressionConstant3Vector, -200, 200)
    color.set_editor_property("constant", unreal.LinearColor(0.42, 0.56, 0.63, 1.0))
    output(color, "", unreal.MaterialProperty.MP_BASE_COLOR)
    roughness = node(material, unreal.MaterialExpressionConstant, -200, 300)
    roughness.set_editor_property("r", 0.14)
    output(roughness, "", unreal.MaterialProperty.MP_ROUGHNESS)
    save(material)


def wet_ground_material():
    material = new_material("M_HighlandWetSoil")
    if not material:
        return
    material.set_editor_property("material_domain", unreal.MaterialDomain.MD_DEFERRED_DECAL)
    material.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
    position = node(material, unreal.MaterialExpressionWorldPosition, -720, 0)
    inputs = [("Position", position)]
    for index, name in enumerate(("PlotCentre", "Uphill", "SlopeWet", "GullyWet", "PlotIndex")):
        kind = unreal.MaterialExpressionVectorParameter if index < 2 else unreal.MaterialExpressionScalarParameter
        parameter = node(material, kind, -720, 140 * (index + 1))
        parameter.set_editor_property("parameter_name", name)
        inputs.append((name, parameter))
    mask = node(material, unreal.MaterialExpressionCustom, -350, 40)
    mask.set_editor_property("description", "Retained water along the planted contour rows and drain")
    mask.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT1)
    pins = []
    for name, _ in inputs:
        pin = unreal.CustomInput()
        pin.set_editor_property("input_name", name)
        pins.append(pin)
    mask.set_editor_property("inputs", pins)
    mask.set_editor_property("code", """
float2 delta = Position.xy - PlotCentre.xy;
float lane = dot(delta, float2(-Uphill.y, Uphill.x));
float offset = dot(delta, Uphill.xy) - 240 * sin(lane / 2000 + PlotIndex);
float gully = 450 * sin((offset / 365 + 7) * 0.3);
float edge = (1-smoothstep(3200,3550,abs(lane))) * (1-smoothstep(2350,2700,abs(offset)));
float pooled = 1-smoothstep(160,280,abs(lane-gully));
return edge * lerp(SlopeWet,GullyWet,pooled) * 0.8;
""")
    for name, expr in inputs:
        if not EDIT.connect_material_expressions(expr, "", mask, name):
            raise RuntimeError(f"Could not connect soil input {name}")
    output(mask, "", unreal.MaterialProperty.MP_OPACITY)
    color = node(material, unreal.MaterialExpressionConstant3Vector, -200, 220)
    color.set_editor_property("constant", unreal.LinearColor(0.035, 0.049, 0.027, 1))
    output(color, "", unreal.MaterialProperty.MP_BASE_COLOR)
    rough = node(material, unreal.MaterialExpressionConstant, -200, 360)
    rough.set_editor_property("r", 0.23)
    output(rough, "", unreal.MaterialProperty.MP_ROUGHNESS)
    save(material)


ridge_material()
rain_material()
wet_ground_material()
