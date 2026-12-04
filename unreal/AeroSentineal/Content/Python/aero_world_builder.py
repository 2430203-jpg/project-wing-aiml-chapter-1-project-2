"""Inspect and edit scenery in the AeroValley Unreal Editor world."""

import json
import math

import unreal

VALLEY_MAP = "/Game/AeroSentinel/World/Levels/L_AeroValley"
ROADS = ("Road_Main", "Road_Ridge", "Road_Forest")
LANDMARKS = {
    "dock": "DroneDockingStation_Village",
    "village": "Village_House_00024",
    "river": "River_Water_Surface_003",
    "main": "Road_Main_Bridge",
    "ridge": "Road_Ridge_Bridge",
    "forest": "Road_Forest_Surface",
}


def _editor():
    editor = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
    if editor.get_game_world():
        raise RuntimeError("Stop Play in Editor before using the World Builder.")
    world = editor.get_editor_world()
    if not world or world.get_path_name().partition(".")[0] != VALLEY_MAP:
        raise RuntimeError("Open L_AeroValley in Unreal Editor first.")
    return editor, world


def _actors():
    return unreal.get_editor_subsystem(unreal.EditorActorSubsystem)


def _has_mesh(actor):
    if not actor or actor.is_hidden_ed():
        return False
    return any(
        component.get_editor_property("static_mesh") and component.is_visible()
        for component in actor.get_components_by_class(unreal.StaticMeshComponent)
    ) or any(
        component.is_visible() and component.get_dynamic_mesh().get_triangle_count() > 0
        for component in actor.get_components_by_class(unreal.DynamicMeshComponent)
    )


def _landscape_height(world, x, y):
    # WorldStatic includes scenery. Select only Landscape hits so a roof or bridge cannot set the height.
    hits = unreal.SystemLibrary.line_trace_multi_for_objects(
        world, unreal.Vector(x, y, 300_000), unreal.Vector(x, y, -300_000),
        [unreal.ObjectTypeQuery.ECC_WORLD_STATIC], False, [],
        unreal.DrawDebugTrace.NONE, False,
    )
    for hit in hits or []:
        # HitResult's native break returns the impact point and resolved actor in this order.
        _, _, _, _, _, impact, _, _, _, actor, *_ = hit.to_tuple()
        if isinstance(actor, unreal.LandscapeProxy):
            return impact.z
    return None


def inspect_world():
    """Load the authored actor cells and report whether the map contains the scenery and gameplay anchors."""
    _, world = _editor()
    partition = unreal.WorldPartitionBlueprintLibrary
    descriptors = partition.get_actor_descs()
    if not descriptors:
        raise RuntimeError("No World Partition actors found in L_AeroValley.")
    loaded = _actors().get_all_level_actors()
    loaded_names = {actor.get_name() for actor in loaded}
    to_load = [desc.guid for desc in descriptors if str(desc.name) not in loaded_names]
    if to_load:
        partition.load_actors(to_load)
    try:
        return _inspect_loaded_world(world, len(descriptors))
    finally:
        if to_load:
            partition.unload_actors(to_load)


def _inspect_loaded_world(world, partition_count):
    actors = _actors().get_all_level_actors()
    by_label = {actor.get_actor_label(): actor for actor in actors}
    landscapes = [actor for actor in actors if isinstance(actor, unreal.LandscapeProxy)]
    houses = [actor for label, actor in by_label.items() if label.startswith("Village_House_") and _has_mesh(actor)]
    river = [actor for label, actor in by_label.items() if label.startswith("River_Water_Surface_") and _has_mesh(actor)]
    spline_lengths = {}
    for name in (*ROADS, "River_Centreline"):
        actor = by_label.get(name)
        splines = actor.get_components_by_class(unreal.SplineComponent) if actor else []
        spline_lengths[name] = round(splines[0].get_spline_length() / 100, 1) if splines else 0
    docks = [actor for actor in actors if isinstance(actor, unreal.AeroDockingStation)]
    drones = [actor for actor in actors if isinstance(actor, unreal.AeroDronePawn)]
    weather = [actor for actor in actors if isinstance(actor, unreal.AeroWeatherDirector)]
    zones = sorted(actor.get_actor_label() for actor in actors if isinstance(actor, unreal.AeroZoneVolume))

    problems = []
    if not landscapes:
        problems.append("Landscape is absent.")
    if not river or not spline_lengths["River_Centreline"]:
        problems.append("River needs a centreline and at least one visible water surface.")
    if not houses:
        problems.append("Village has no visible house meshes.")
    for road in ROADS:
        if spline_lengths[road] <= 0 or not _has_mesh(by_label.get(f"{road}_Surface")):
            problems.append(f"{road} needs a nonempty spline and a visible road surface.")
    for bridge in ("Road_Main_Bridge", "Road_Ridge_Bridge"):
        if not _has_mesh(by_label.get(bridge)):
            problems.append(f"{bridge} needs a visible bridge mesh.")
    if len(docks) != 1 or not _has_mesh(docks[0]):
        problems.append("Expected one docking station with a visible pad mesh.")
    if len(drones) > 1 or (not drones and len(docks) == 1 and not docks[0].spawn_drone_on_begin_play):
        problems.append("The map needs one authored drone or a dock that spawns it.")
    if not zones:
        problems.append("The map needs at least one patrol zone.")
    weather_always_loaded = len(weather) == 1 and not weather[0].get_editor_property("is_spatially_loaded")
    if not weather_always_loaded:
        problems.append("Expected one weather director with Is Spatially Loaded disabled.")

    dock_report = None
    if len(docks) == 1:
        pad = docks[0].get_actor_location()
        height = _landscape_height(world, pad.x, pad.y)
        if height is None:
            problems.append("No Landscape collision under the dock.")
        elif pad.z + 50 < height:
            problems.append("Dock is below the Landscape.")
        dock_report = {
            "actor": docks[0].get_actor_label(),
            "location_m": [round(c / 100, 2) for c in (pad.x, pad.y, pad.z)],
            "ground_height_m": round(height / 100, 2) if height is not None else None,
        }
    return {
        "map": VALLEY_MAP,
        "partition_actor_count": partition_count,
        "landscape_actor_count": len(landscapes),
        "river_surface_count": len(river),
        "village_house_count": len(houses),
        "spline_lengths_m": spline_lengths,
        "dock": dock_report,
        "authored_drone_count": len(drones),
        "weather_always_loaded": weather_always_loaded,
        "patrol_zones": zones,
        "problems": problems,
    }


def focus(landmark):
    """Frame a landmark in the active level viewport by name."""
    editor, _ = _editor()
    label = LANDMARKS.get(landmark)
    if label is None:
        raise ValueError(f"Choose a landmark from {', '.join(LANDMARKS)}.")
    actor = next((item for item in _actors().get_all_level_actors() if item.get_actor_label() == label), None)
    if not actor:
        partition = unreal.WorldPartitionBlueprintLibrary
        desc = next((item for item in partition.get_actor_descs() if str(item.label) == label), None)
        if desc:
            partition.load_actors([desc.guid])
            actor = next((item for item in _actors().get_all_level_actors() if item.get_actor_label() == label), None)
    if not actor:
        raise RuntimeError(f"Could not load {label}. Load its region in the World Partition Editor.")
    centre, extent = actor.get_actor_bounds(False)
    minimum = 5000.0 if landmark == "village" else 1300.0
    distance = max(minimum, extent.x, extent.y, extent.z) * 1.6
    offset = unreal.Vector(-distance, -distance, distance * 0.8)
    location = centre + offset
    rotation = unreal.MathLibrary.find_look_at_rotation(location, centre)
    editor.set_level_viewport_camera_info(location, rotation)
    return actor


def place_mesh(asset_path, x_m, y_m, *, yaw=0.0):
    """Place a static mesh upright on the loaded Landscape at local coordinates in metres."""
    _, world = _editor()
    if not all(math.isfinite(value) for value in (x_m, y_m, yaw)):
        raise ValueError("Coordinates and yaw must be finite.")
    mesh = unreal.load_asset(asset_path, type=unreal.StaticMesh)
    if mesh is None:
        raise ValueError(f"Static mesh could not be loaded from {asset_path}.")
    x, y = x_m * 100, y_m * 100
    height = _landscape_height(world, x, y)
    if height is None:
        raise ValueError("No loaded Landscape at that location. Load the region and try again.")
    base_z = mesh.get_bounding_box().min.z
    actors = _actors()
    with unreal.ScopedEditorTransaction("Place mesh on AeroValley Landscape"):
        actor = actors.spawn_actor_from_class(
            unreal.StaticMeshActor, unreal.Vector(x, y, height - base_z), unreal.Rotator(yaw=yaw),
        )
        if not actor:
            raise RuntimeError(f"Could not place {asset_path}.")
        component = actor.get_component_by_class(unreal.StaticMeshComponent)
        if not component.set_static_mesh(mesh):
            actors.destroy_actor(actor)
            raise RuntimeError(f"Could not assign {asset_path} to the new actor.")
        actor.set_actor_label(mesh.get_name())
    return actor


if __name__ == "__main__":
    if not unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).load_level(VALLEY_MAP):
        raise RuntimeError(f"Could not load {VALLEY_MAP}.")
    report = inspect_world()
    unreal.log(f"AeroValley world check\n{json.dumps(report, indent=2)}")
    if report["problems"]:
        raise RuntimeError("AeroValley world check failed. See the report above.")
