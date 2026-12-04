# AeroSentinel

### Autonomous Drone-Based Disaster Monitoring & Early Warning System

AeroSentinel is an autonomous, simulation-first disaster-monitoring system. A drone permanently stationed at a docking station patrols a disaster-prone region, learns how the environment is changing, and reports risks before they become severe.

## The Problem

Disaster monitoring is often reactive:

- Floods are identified after water has already spread.
- Forest fires are identified after smoke or flames become visible.
- Infrastructure damage is identified after it becomes significant.

Environmental conditions are dynamic, but monitoring is frequently periodic, manual, or dependent on people reaching the affected location. AeroSentinel addresses this gap by building a continuous historical record of the environment instead of relying only on isolated snapshots.

## The AeroSentinel Flow

At fixed intervals, the drone automatically:

```text
Deploys -> Patrols -> Senses -> Analyzes -> Reports
    ^                                           |
    |                                           v
Recharges <- Returns <------------------- Investigation
```

During each patrol, it collects:

- RGB imagery
- Thermal data
- Environmental sensor data
- Location and movement data
- Infrastructure condition data

The observations are ingested, stored, analyzed, and exposed through the API and dashboard:

```text
Drone / Unreal Engine simulation
        |
        v
Observation -> Ingestion -> Historical storage
                              |
                 +------------+------------+
                 |                         |
                 v                         v
          Disaster detection       Trend and risk prediction
                 |                         |
                 +------------+------------+
                              v
                     Alert and investigation
                              |
                              v
                       API -> Dashboard
```

## Where the Intelligence Comes In

### 1. Disaster Detection

When the drone discovers an event that has already happened, AeroSentinel can detect and investigate:

- Floods
- Fires
- Landslides
- Structural damage
- Other environmental anomalies

The system can move the drone closer, collect additional imagery and sensor readings, verify the anomaly, estimate its severity, record its GPS location, and generate an alert.

### 2. Disaster Risk Prediction

AeroSentinel also looks for changes that may indicate an emerging disaster.

For example, a sequence of water-level observations:

```text
Day 1 -> 2.1 m
Day 2 -> 2.3 m
Day 3 -> 2.6 m
Day 4 -> 2.9 m
Day 5 -> 3.3 m
```

is not treated as unrelated readings. The system identifies the trend and combines it with rainfall, soil moisture, terrain, and visual information to produce an early warning such as:

> Flood risk is increasing in this region.

The same architecture can support forest-fire risk, landslide risk, infrastructure deterioration, and other environmental threats.

## The Unique Part

AeroSentinel does not only ask:

> What is happening?

It also asks:

> How is the environment changing?

And eventually:

> Where should the drone investigate next?

Routine patrols can switch to investigation mode when an anomaly is detected. This closes the loop between sensing, verification, planning, and reporting.

## Simulation-First Development

The system is being developed simulation-first so dangerous scenarios can be tested without putting people or real aircraft at risk. The simulation includes:

- Disaster zones
- Roads and buildings
- Rivers and terrain
- Time-evolving flood, fire, landslide, and structural-damage scenarios with ground-truth labels
- Autonomous drones
- Virtual RGB, thermal, water-level, rainfall, soil-moisture, and weather sensors with configurable noise
- Docking stations

The current software stack supports a 2D geospatial simulation and Unreal Engine integration. Simulated observations can also generate long historical sequences for training and evaluating prediction models.

## Technology

The planned and implemented components include:

- **Simulation:** Unreal Engine 5, with an extensible path toward AirSim / ROS 2 / PX4
- **Flight and autonomy:** Python autonomy modules, with a path toward ROS 2 + PX4
- **Perception:** Python, PyTorch, YOLO, and OpenCV
- **Prediction:** Scikit-learn, XGBoost, pandas, and LSTM-based models
- **Backend:** FastAPI, PostgreSQL/PostGIS, and TimescaleDB
- **Dashboard:** React with Mapbox or Cesium
- **Contracts:** Versioned Pydantic schemas shared across the Python services

## Architecture

```text
                +-----------------------------------------------+
  Unreal 5  --> | DroneInterface (MockDrone | UnrealDrone | ...) | <-- RealDrone
                +----------------------+------------------------+
                                       |
                         Scheduler -> Planner -> Investigation
                                       |
                 Ingestion -> Storage -> Detection -> Measurement
                                       |             |
                                       |       Trend -> Risk
                                       |             |
                                       +---------> Alerts -> API -> Dashboard
```

## Quick Start

For scenario authoring, mission control, incident evidence, replay, and reports, start with the
[experiment platform walkthrough](docs/experiments.md). It includes PowerShell setup and a repeatable
end-to-end demo.

For a dashboard-controlled Unreal flight, start the API and dashboard, then run
`& .\scripts\start_valley.ps1` in PowerShell. Save the L_AeroValley starter in
Scenario Studio, select **Unreal** in Missions and start the route. Replay keeps
the recorded flight path, measured sensor health, command receipts and camera
frames after Unreal exits. [Windows mission setup](docs/experiments.md#fly-a-saved-scenario-in-l_aerovalley)

For the 3D drone, rain controls and anomaly exercises, use the [Windows Darjeeling walkthrough](#play-the-darjeeling-highlands-on-windows).

```bash
python -m venv .venv

# Windows
.venv\Scripts\activate

# Linux/macOS
source .venv/bin/activate

make install            # schemas, Python package, and development tools
make test               # unit tests and end-to-end smoke test
make demo               # simulated patrol in the 2D geo-sim
make api                # FastAPI on http://localhost:8000
make install-ml         # optional heavy ML dependencies
```

API documentation is available at `http://localhost:8000/docs` after starting the API. For Unreal setup, see [`unreal/AeroSentineal/Documentation/PHASE_1_REPORT.md`](unreal/AeroSentineal/Documentation/PHASE_1_REPORT.md). To start the database, object storage, and API services together:

```bash
docker compose up
```

For the local simulation MVP, use separate terminals:

```bash
make api
make demo                 # or: make demo-fire
```

The demo writes observations, baseline risk scores, and alerts to the same repository used by the
API (SQLite by default; PostgreSQL when `DATABASE_URL` is configured). Open another terminal to
run `npm ci --prefix dashboard` once, then `make dashboard` to open the operator console at
`http://localhost:5173`.

To stream a running Unreal session's exported sensor records into the same local API, start
`make ingest-unreal` in another terminal and then run `L_AeroValley` in Unreal. The watcher reads
`unreal/AeroSentineal/Simulation/Datasets`, forwards only measured sensor fields, and checkpoints
successfully ingested files. For kinematic simulation control, use
`aerosentinel.autonomy.unreal_bridge.UnrealAgentBridge` with Unreal's
`Simulation/AgentBridge` directory. It exchanges session-scoped actions and observations; the pawn
clamps commands and returns to its mission if the two-second command lease expires. This is a
simulation-only bridge. For a short command-line check while Unreal is running, use
`python scripts/control_unreal_sim.py --vx 100 --steps 10`. ROS 2/PX4 SITL and real-flight control
remain unvalidated and deferred.

## Play the Darjeeling highlands on Windows

To edit the village, terrain, river, or roads and check the patrol map after edits, use the
[AeroValley World Builder guide](docs/world-builder.md).

### 1. Find the project and build the editor

Open **Windows Terminal → PowerShell**. A tab with a `PS …>` prompt accepts Windows commands. Use the **+** button for another tab. Start **every tab** in the repository. On the machine used for this project, run the following command.

~~~powershell
Set-Location "$env:USERPROFILE\project-wing-aiml-chapter-1-project-2"
~~~

Use the project under `unreal\AeroSentineal`. The similarly named `AeroSentineal 5.8` directory is a separate copy. After editing C++, save your changes and close this project in Unreal Editor before building.

~~~powershell
$project = (Resolve-Path .\unreal\AeroSentineal\AeroSentineal.uproject).Path
$ue = 'C:\Program Files\Epic Games\UE_5.8'
& "$ue\Engine\Build\BatchFiles\Build.bat" AeroSentinealEditor Win64 Development "-Project=$project" -WaitMutex
~~~

Look for `Result: Succeeded` or an up-to-date target and exit code `0`. If the editor reports that it cannot load the game module, look for `UnrealEditor-AeroSentineal.dll` in the newest project log under `unreal\AeroSentineal\Saved\Logs`. Windows error **4551** means Application Control blocked the DLL. Give that path and the matching event from **Event Viewer → Applications and Services Logs → Microsoft → Windows → CodeIntegrity → Operational** to the device administrator so they can approve the module or provide an approved signed build.

### 2. Open the map and see the landscape

Run this in the build tab to open the same map with the faster Flight graphics profile. The
launcher saves raw sensors in `Saved\DarjeelingLab` and uses the bridge that the API reads.

~~~powershell
& .\scripts\start_valley.ps1 -Profile Flight -InEditor
~~~

Once the map opens, choose **Play → Selected Viewport** and click inside it. The dock launches the patrol. Look for tea rows and a winding, stone-lined drainage strip near the dock and in the Hilly zone. The rows appear as landscape collision streams in. Look toward the horizon for the two forest-coloured ridgelines. **V** switches drone views, **T** opens the weather panel, **H** hides the HUD and **Esc** ends Play.

The profile anchors the playable valley at **27.05° N, 88.26° E, 1,800 m** in UTM zone 45N. The terrain is an artistic training landscape. The row planting, drainage gaps and distant spurs interpret the district's tea slopes and its ridges dissected by streams. The Tea Board gives a 600–2,000 m elevation range for Darjeeling tea. The district administration describes heavy monsoon rain as a frequent contributor to slope failure. [Tea Board India](https://www.teaboard.gov.in/TEABOARDCSM/NQ==) · [Darjeeling District geography and climate](https://darjeeling.gov.in/economy/)

### 3. Run a storm and trigger a hazard in Unreal

Click the **playing viewport**, press the **tilde/backtick key** below Esc, type one command, and press **Enter**. Press the same key to close the console. To read a long response, open **Window → Output Log** or expand the viewport console.

| Unreal console command | What to look for |
|---|---|
| `aero.Weather clear` | A dry baseline. Allow about 30 simulation seconds in one zone for several five-second rain samples. |
| `aero.Weather rain` | A two-second blend towards 6 mm/h with rain streaks and a rain gauge response. |
| `aero.Weather storm` | The default preset reaches 25 mm/h with stronger mist, lightning, and denser rain. Within 45 m of a receiving surface, look down for expanding splash rings. |
| `aero.Anomaly landslide zone` | Loads the Hilly terrain if needed, starts a slide there and queues a drone investigation. Watch the debris front and the gas sensor's particulate reading near the slide. |
| `aero.Anomaly flood here` | Places a peak flood on the landscape beneath the drone. The water sensor measures depth while the drone is within the footprint. |
| `aero.Anomaly fire here` | Places a simulated forest fire. Nearby gas and weather sensors respond. |
| `aero.Anomaly damage zone` | Places structural damage in the Village zone and queues an investigation. |
| `aero.Anomaly status` | Prints the run ID, seed, hazard phases, severity and world positions. |
| `aero.Anomaly clear` | Removes the current manually triggered event. The seeded hazards continue their own lifecycles. |

Use `here` or `zone` for any of the four hazards. A remote zone can take a moment to stream in. `status` reports a pending load, and `clear` cancels it. Each new manual event replaces the previous manual event once the new site is ready. The trainer starts the event at peak so you can test its sensors immediately. The weather command changes precipitation and the atmosphere. Use the hazard command when you want an actual slide or flood footprint in the scene.

### 4. Connect the API, sensor watcher and dashboard

Unreal can play by itself. To see the flight on the operator dashboard, keep three additional PowerShell tabs open. In a fresh checkout, create the Python environment and install the dashboard dependencies once.

~~~powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .\packages\schemas -e .\python
npm.cmd ci --prefix dashboard
~~~

**Tab A — API.** Start this first. The launcher connects regional sensor readings from `darjeeling-lab.sqlite3` and saved scenarios and missions from `aerosentinel-missions.sqlite3`. Wait for `Application startup complete`.

~~~powershell
& .\scripts\start_local_api.ps1
~~~

**Tab B — sensor watcher.** Point it at the directory from step 2. Leave it running while you fly. The checkpoint lets you stop and restart it against the same database.

~~~powershell
New-Item -ItemType Directory -Force .\unreal\AeroSentineal\Saved\DarjeelingLab | Out-Null
.\.venv\Scripts\python.exe .\scripts\ingest_unreal_records.py --watch --data .\unreal\AeroSentineal\Saved\DarjeelingLab --region-id darjeeling-live --state-file .\data\darjeeling-lab-checkpoint.json
~~~

**Tab C — dashboard.** Start Vite and open [the operator dashboard](http://127.0.0.1:5173). In **Overview → Monitoring region**, enter `darjeeling-live` and submit. The first accepted measurement creates the region. The API also has an [interactive endpoint explorer](http://127.0.0.1:8000/docs).

~~~powershell
npm.cmd --prefix dashboard run dev -- --host 127.0.0.1 --strictPort --config vite.config.ts
~~~

**Tab D — inspect a flight.** Use a free prompt while the other tabs run. The first request checks the server. The second shows measured rainfall and its timestamp. The third shows statistical anomalies calculated from recent readings in each zone.

~~~powershell
Invoke-RestMethod 'http://127.0.0.1:8000/health'
Invoke-RestMethod 'http://127.0.0.1:8000/regions/darjeeling-live/observations?sensor=rainfall&limit=5' | ConvertTo-Json -Depth 6
Invoke-RestMethod 'http://127.0.0.1:8000/regions/darjeeling-live/anomalies' | ConvertTo-Json -Depth 5
~~~

If a tab is printing service logs, **Ctrl+C** stops that service and returns the prompt. **Up Arrow** recalls its last command. If the Unreal watcher shows zero files after several samples, check whether you launched the editor with the step 2 switch. A regular double-click writes to `Simulation\Datasets`. A new play session also restarts the simulation clock at June 1, 2026. For an isolated comparison across sessions, use a new dataset directory, database and matching checkpoint together.

### 5. Trigger a measurable anomaly entirely from PowerShell

Keep Tab A running and enter these in Tab D. Each drill posts eight timestamped observations into a fresh training zone, then prints the API's actual anomaly methods and scores. The rain drill moves from roughly 1 mm/h to 32 mm/h. The flood drill moves from roughly 0.10 m of water to 0.90 m.

~~~powershell
.\.venv\Scripts\python.exe .\scripts\simulate_anomaly.py rain
.\.venv\Scripts\python.exe .\scripts\simulate_anomaly.py flood
~~~

Use `darjeeling-drill` in the dashboard to inspect these synthetic readings. Use `darjeeling-live` for the drone. An Unreal hazard is a scene event. A dashboard anomaly is a statistical change in sensors that sampled a zone. For instance, a flood on the far side of the map may be visible well before the drone measures it.

### 6. Measure lag and tune one feature at a time

In the **Unreal console**, run `stat unit` and `stat unitgraph`. Fly the same stretch in the same weather for each comparison. Compare **Game** (game-thread milliseconds), **Draw** (render-thread milliseconds) and **GPU**. A 30 FPS budget is about 33 ms per frame. A 60 FPS budget is about 16.7 ms. [Epic's stat command reference](https://dev.epicgames.com/documentation/en-us/unreal-engine/stat-commands-in-unreal-engine?application_version=5.8)

| Unreal command | Experiment |
|---|---|
| `aero.CameraFrames 0` | Removes both camera scene renders and PNG writes. Scalar readings and enabled camera metadata continue. Compare with `aero.CameraFrames 1` on the same route. |
| `aero.RainDetail 0` | Measures the cost of the ground splashes during a storm. Restore them with `aero.RainDetail 1`. |
| `r.ScreenPercentage 70` | Reduces the number of pixels drawn when GPU time is high. Compare with `r.ScreenPercentage 100` at the same window size. |
| `sg.ShadowQuality 1` | Selects the medium shadow scalability tier for a GPU comparison. Typing `sg.ShadowQuality` alone shows the current value so you can restore it. |

For smoother flight, start the standalone game from PowerShell with `& .\scripts\start_valley.ps1`.
Add `-InEditor` to use the Flight graphics profile in the editor, or `-NoCameraFrames` for a
telemetry session without camera image exports. [Rendering profiles and frame tests](docs/experiments.md#rendering-and-frame-pacing)

For the flight performance report and soil-water exercise, see [Test a flight and a wet hillside in Unreal](#test-a-flight-and-a-wet-hillside-in-unreal).

### 7. Make your own change and prove it worked

Try changing the rain preset first. In `unreal/AeroSentineal/Source/AeroSentineal/World/AeroWeatherDirector.cpp`, find the `EAeroWeatherPreset::Rain` entry in `BuildDefaultPresets` and change the precipitation argument from `6.0f` to `12.0f`. If the placed Weather Director has a saved **Presets** override, edit its Rain entry in **Details**. Rebuild C++ using step 1, reopen the level, and enter `aero.Weather rain`. The console reports the target, and the Tab D rainfall query shows noisy measurements around it after the blend.

To reshape the scenery, edit `BuildRidges` or `PlantRows` in `World/AeroHighlandLandscape.cpp`. For shorter or longer raindrops, open `/Game/AeroSentinel/VFX/M_AeroRainStreak` in the Material Editor and change the default value of `MonsoonStreakLength` (currently `0.085`). Ground splashes have their own material at `/Game/AeroSentinel/World/Highlands/M_MonsoonImpacts`. After a material edit, click **Apply** and **Save**, then replay the same storm.

To add a hazard command, start in `UAeroDisasterSubsystem::RunAnomalyCommand` and follow the actor through `GetGroundTruthAtLocation` or `GetEnvironmentalDeltaAt` into its sensor. Verify the scene, the exported reading and the API response for the same flight.

## Test a flight and a wet hillside in Unreal

### 1. Open the training map

Use the Win64 build and map launch commands in [steps 1 and 2 above](#play-the-darjeeling-highlands-on-windows). The map is **L_AeroValley** in the project under `unreal\AeroSentineal`. Choose **Play → Selected Viewport** and let the drone take off. The API and dashboard are optional for both exercises. In the playing viewport, press the backtick key below Esc, type one command, then press Enter. **Window → Output Log** keeps console responses visible.

### 2. Compare two flights on the same route

1. Before pressing Play for the first comparison flight, enter `aero.CameraFrames 1` in the editor's Output Log command box. Start Play, enter `aero.Weather storm` at takeoff, and keep the same drone view for about a minute. For timing across flights, use the simulation seconds shown by `aero.Soil status`. Keep window size, scalability, and route the same.
2. Enter `aero.FlightReport` while airborne. The console shows mean and p95 frame time, both cameras' saved and skipped images, and the JSON path. Press **Esc** at your chosen simulation time to finish. A natural landing also closes the report, and the next takeoff creates a new file.
3. Before the next Play, enter `aero.CameraFrames 0` in the editor command box. Repeat the same storm, route, and duration. Press **Esc**, then restore `aero.CameraFrames 1` for future sessions.
4. Open **PowerShell** in the repository root and run the following. Choose rows by start time and end reason if several flights have landed.

~~~powershell
$reports = Get-ChildItem .\unreal\AeroSentineal\Saved\FlightReports\*.json |
    ForEach-Object { Get-Content -Raw $_.FullName | ConvertFrom-Json } |
    Sort-Object started_utc -Descending
$reports | Select-Object -First 4 started_utc, end_reason, status, frame_intervals, mean_frame_ms, p95_frame_ms
$reports[0].cameras | ConvertTo-Json -Depth 4
$reports[0].sensor_samples
~~~

`p95_frame_ms` is the frame interval at the 95th percentile of elapsed play-world frame times. A smaller value means smoother delivery on that run. It includes game, rendering and editor delays. Frame statistics need at least two observed frames. Compare the same hardware and settings after shaders have warmed up. Each camera's `requested` count equals `png_saved + failed + pending + all skipped counts`. The `skipped` object records reasons such as disabled frames, backpressure, or multiple captures due in one frame. `sensor_samples` counts samples taken, including camera annotations when enabled. With cameras off, scalar sensor counts should still rise. An active snapshot can have pending images. A closed report marked `draining` updates after the last outstanding export completes.

### 3. Watch rain accumulate and the hillside dry

1. Start a fresh Play session. Run `aero.Weather clear`, then `aero.Soil status`. Read the simulation time and the slope and gully stores in millimetres. A fresh dry flight starts near zero.
2. Enter `aero.Weather storm`. Check `aero.Soil status` after roughly 30 and 90 **simulation seconds**. Both stores should rise. Look down at the planted slopes near the dock or in the Hilly zone. In Selected Viewport, **F8** releases the editor camera. Hold the right mouse button and use **W/A/S/D** to move toward the tea rows. Leave the simulation playing to see the soil darken along the rows and their drainage channel.
3. Enter `aero.Weather clear`. Wait about 5 simulation seconds for the weather blend, then read the stores. Check again 30 and 60 simulation seconds later. The slope drains first. The gully also receives water draining from the slope, so it can keep filling briefly after the rain stops. The ground stays visibly wet while stored water remains.
4. For a landslide drill, start a fresh session and enter `aero.Soil slide on` **before** the storm. Hold the default storm for about 90 simulation seconds. Once the slope holds at least 0.25 mm for 12 continuous simulation seconds and the Hilly plot has loaded terrain, the Output Log records **Sustained soil wetness triggered a hillside landslide**. Use `aero.Anomaly status` to inspect the hazard. The soil trigger starts off in each play world. `aero.Soil slide off` stops further soil-triggered slides. Seeded and manual hazards can also be present.
5. To inspect drone measurements, fly over a tea plot or the Hilly zone. The exported `soil_moisture` block records `surface_store`, `retained_water_mm`, ground truth and the noisy measurement when available. `aero.Soil status` lets you check both fixed locations even when the drone is elsewhere. The stores represent a shallow surface layer with accelerated drainage for training.

## Per-mission CSV reports

Each Unreal flight creates a CSV in `unreal\AeroSentineal\Saved\Mission_Reports`. This works in
Play in Editor and for dashboard missions launched with the Unreal simulator. A report closes
when the drone lands, the mission controller releases it, or you stop Play. The next flight
gets another number. A filename like `miss_0001_2026-12-03.csv` uses the machine's local date.

1. Build the Unreal Editor target using the [Windows build steps](#play-the-darjeeling-highlands-on-windows).
2. Open **L_AeroValley**, press **Play**, and let it run for at least 10 simulation seconds.
3. Press **Esc** or let the drone land. Look for `Mission CSV saved` in the Output Log for
   the full file path. Open the CSV in Excel or import it in PowerShell from the repository root.

```powershell
$report = Get-ChildItem .\unreal\AeroSentineal\Saved\Mission_Reports\miss_*.csv |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
Import-Csv -LiteralPath $report.FullName | Select-Object -Last 8 `
    mission_second, mission_elapsed_s, drone_state, battery_pct, water_depth_cm_measured, end_reason
```

`mission_second` counts simulated seconds from zero. The recorder samples the first simulation
slice at or after each second. `mission_elapsed_s` and `sim_utc` give the actual sample time.
The last row has `row_type=finish` and the reason the report closed, even between whole seconds.

Columns include WGS84 coordinates, local position, velocity, attitude, battery, zone, hazard
state, weather, rainfall, soil moisture, water level, gas, thermal readings, and camera capture
counts. Each sensor keeps its configured sampling interval. Its `*_sample_age_s` column shows
how long ago the value was captured. Unavailable readings are blank, including measured
values during a dropout. Camera images continue to be saved separately by Unreal.

## Repository Layout

| Path | Responsibility |
|---|---|
| [`packages/schemas/`](packages/schemas/) | Versioned contracts and `DroneInterface` |
| [`python/src/aerosentinel/storage/`](python/src/aerosentinel/storage/) | Storage repository and PostGIS/Timescale migrations |
| [`python/src/aerosentinel/ingestion/`](python/src/aerosentinel/ingestion/) | Observation ingestion |
| [`python/src/aerosentinel/api/`](python/src/aerosentinel/api/) | FastAPI service |
| [`python/src/aerosentinel/geosim/`](python/src/aerosentinel/geosim/) | Geospatial simulation |
| [`python/src/aerosentinel/autonomy/`](python/src/aerosentinel/autonomy/) | Scheduling, planning, docking, and investigation |
| [`python/src/aerosentinel/perception/`](python/src/aerosentinel/perception/) | Detection and measurement |
| [`python/src/aerosentinel/intelligence/`](python/src/aerosentinel/intelligence/) | Trends, risk prediction, and alerts |
| [`unreal/AeroSentineal/`](unreal/AeroSentineal/) | Unreal Engine simulation project |
| [`dashboard/`](dashboard/) | Dashboard scaffold |
| [`integration/`](integration/) | End-to-end tests |

See [`docs/architecture.md`](docs/architecture.md), [`docs/contracts.md`](docs/contracts.md), [`docs/modules.md`](docs/modules.md), and [`docs/ml-training.md`](docs/ml-training.md) for more detail. Ownership and review responsibilities are documented in [`OWNERS.md`](OWNERS.md).

## Working Principles

1. **Contracts first.** Shared schemas are versioned before dependent implementations change.
2. **One boundary to the drone.** Only `DroneInterface` communicates with a drone; switching from simulation to a real vehicle is an integration/configuration change.
3. **Build against mocks.** Modules can run with `MockDrone`, `FloodWorld`, and `InMemoryRepository` without Unreal or a database.
4. **Investigate before alerting.** Detection can trigger an evidence-gathering mission rather than relying on a single observation.
5. **Track change over time.** Historical observations are first-class data for trend analysis and risk prediction.
6. **Use consistent geography and time.** The system uses WGS84, UTC-aware timestamps, and `region-xxx` / `region-xxx/z-yy` identifiers.

## Vision

AeroSentinel can evolve from one drone into a network of autonomous disaster-monitoring stations. Each station continuously observes its region, AI detects abnormal changes, historical data estimates emerging risks, and the system investigates and reports important events automatically.

**From disaster response to continuous disaster intelligence.**
