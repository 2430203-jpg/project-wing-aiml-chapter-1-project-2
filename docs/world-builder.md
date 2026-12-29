# B3 · Gangtok world

**L_Gangtok** in `unreal/AeroSentineal 5.8 - 5` is the default map for flying and training. It is a
5.12 km square of hillside around Hanuman Tok, east of Gangtok in Sikkim, at its true latitude and
longitude. Heights run from 1,144 m to 2,859 m.

| Part | Source |
|---|---|
| Terrain, and the far ridges beyond the map edge | Copernicus DEM GLO-30 (30 m survey). Bumps smaller than about 60 m are added noise. |
| Building footprints, roads, paths, streams, bridges, woodland, place names | OpenStreetMap extract, `Blender/sources/Gangtok/map.osm` |
| Storeys, roof types, paint, windows, individual trees, power poles | Invented from a fixed seed. The map does not record them. |

Credit **© OpenStreetMap contributors** and **Copernicus DEM** when you publish images or data made with
this world. The full notices are in `Blender/sources/Gangtok/ATTRIBUTION.md`.

## Rebuild it

Blender builds the meshes and writes `world.json`; Unreal imports them and assembles the level. Close the
project in Unreal Editor before the second command, because it rewrites the level.

```powershell
cd 'unreal/AeroSentineal 5.8 - 5'
blender -b --factory-startup --python Blender/scripts/build_gangtok_world.py
```

```powershell
UnrealEditor-Cmd.exe "$PWD/AeroSentineal.uproject" "-ExecutePythonScript=$PWD/Content/Python/import_gangtok_world.py" '-EnablePlugins=PythonScriptPlugin,EditorScriptingUtilities' -unattended -nullrhi
```

Set `GANGTOK_LEVEL_ONLY=1` before the second command to skip the mesh imports and only lay out the level
again. Anything placed in the level by hand is removed by a rebuild, so make lasting changes in the scripts:

| To change | Edit |
|---|---|
| Map area or elevation | Replace the files in `Blender/sources/Gangtok`, then `ORIGIN` in `gangtok_data.py` and the origin in `Config/DefaultGame.ini` |
| Dock position | `DOCK_SEARCH` in `gangtok_data.py`. The flattest clear spot in that box is chosen and levelled. |
| Tree density, building style, hazard zones | `build_gangtok_world.py` |
| Materials | Delete the `M_Gangtok_*` asset and re-import, or edit it in Unreal; existing materials are kept |
| Draw distances, detail switching, shadows | The tables at the top of `import_gangtok_world.py` |

`Blender/sources/Gangtok/GangtokWorld.blend` is the assembled scene for viewing.
`Blender/scripts/render_gangtok_world.py` renders review pictures of it.

## How it stays fast

- Roads, paths and streams are drawn on the terrain from one distance texture. They cost no triangles.
- Terrain and buildings are cut into 640 m tiles with up to four detail levels. Ground within 1 km of the
  dock has 5 m spacing, the rest 10 m.
- Trees are instanced, with a 20-triangle version for distance. Only trees within 1,050 m of the dock have
  collision and shadows, which is beyond the drone's 800 m range.
- Buildings use convex hulls for collision. Only the terrain collides per triangle.

## What this terrain means for flight

- The ground drops more than 500 m below the dock and rises more than 300 m above it. The flight envelope
  is 400 m above **and below** the dock.
- Training goals are 40–140 m above the ground beneath them, not above the dock.
- The autopilot keeps 15 m above ground, trees and roofs. A mission waypoint that would be inside a hillside
  is raised to clear it. A learned policy gets no such help.
- C++ that needs the ground calls `AAeroHighlandLandscape::TraceTerrain`. Any mesh component tagged
  `AeroTerrain` counts as ground.

## Measured speed

Flight profile, off-screen, Radeon 780M integrated graphics, 29 December 2026. Median, with the 95th
percentile in brackets.

| Run | Frame time | GPU time | Draw calls |
|---|---|---|---|
| Previous level (since removed), at the dock | 11.8 ms (15.9) | 9.0 ms | 459 |
| L_Gangtok, at the dock | 10.1 ms (11.5) | 8.4 ms | 426 |
| L_Gangtok, flying the patrol | 10.9 ms (13.2) | 9.2 ms | 464 |

Headless training takes about 52 ms per 0.1 s step (18 steps/s), down from 58 ms. The world is no longer
the limit: most of a step is spent creating and exchanging the bridge's JSON files.
