# Training the temporal risk model from Unreal data

The risk-training pipeline consumes the scalar sensor records and disaster timeline written by
`unreal/AeroSentineal`. By default it trains one multi-label LSTM to forecast floods, fires,
landslides, and structural damage at a sampled location.

## Generate a dataset

1. Open `unreal/AeroSentineal/AeroSentineal.uproject` in Unreal Engine and run `L_AeroValley`.
2. Keep the simulation running long enough to cover the input window and forecast horizon. Scalar
   sensor components write measured values by default; their ground-truth fields are used only as
   labels.
3. Generate multiple scenario seeds for a meaningful held-out evaluation. Call
   `UAeroDisasterSubsystem::ResetScenario(seed)` between episodes, or start separate play sessions.
   Each play session and seed is recorded in the dataset, so later runs do not overwrite earlier
   samples.

Records are written beneath `Simulation/Datasets/<Sensor>/<DroneId>/<RunId>/`, with the scenario
timeline beneath `Simulation/Datasets/GroundTruth/<DroneId>/<RunId>/`. Set `DatasetRootDirectory`
under **Project Settings -> Game -> AeroSentinel Simulation** to change the output root. A run must
contain continuous samples and at least one triggered event; windows without a complete future
label horizon are excluded.

For live local monitoring, start `make api` and `make ingest-unreal` in separate terminals before
running the Unreal level. The watcher forwards the exported observations to the API, which persists
them, runs the scalar detection and baseline-risk pipeline, and broadcasts any resulting alerts.
This telemetry path is one-way. To control the kinematic Unreal simulation, use
`aerosentinel.autonomy.unreal_bridge.UnrealAgentBridge` with the project
`Simulation/AgentBridge/` directory. It exchanges sequenced session/step actions and observations;
Unreal clamps the command envelope and returns control to its mission after two seconds without a
renewed command. Run a small test while the level is playing with
`python scripts/control_unreal_sim.py --vx 100 --steps 10`; command velocities are in cm/s in the
drone body frame. It is not a ROS 2/PX4 or real-flight bridge.

## Train a PPO policy in Unreal

The original action bridge was not a valid RL transition loop: it returned before the drone moved,
used the drone's current location as its own waypoint, exposed ground-truth hazard values in the
policy vector, and left externally controlled drones in the charging state. Those issues are
corrected in the bridge and pawn: each action now advances a fixed simulation interval before reward
and next observation are published; resets choose a real patrol goal and accept an explicit
scenario seed; the 14-value policy observation contains relative goal position and sensor/
proprioceptive values, not hazard labels or hazard locations; the battery drains during control;
and success/failure rewards are one-shot.

This is a kinematic navigation/avoidance training baseline, not a camera-perception policy, physics
flight model, ROS 2/PX4 controller, or flight-ready artifact. The Unreal C++ changes must be
compiled and run in PIE before training. Unreal Editor/build validation has not been completed in
this workspace, so do not treat the Python tests as proof that the Unreal project builds or runs.

Install the optional RL dependencies from the repository root (Python 3.11+):

```powershell
.\.venv\Scripts\python.exe -m pip install -e packages/schemas -e "python[rl]"
```

Open `unreal/AeroSentineal/AeroSentineal.uproject` in Unreal Engine, let it compile the C++ module,
and press **Play** in `L_AeroValley`. The agent bridge auto-starts in PIE and exchanges files under
`unreal/AeroSentineal/Simulation/AgentBridge/`. Keep PIE and the AeroSentinel simulation clock
unpaused while training. In another terminal from the repository root, start with a short smoke run:

```powershell
.\.venv\Scripts\python.exe -m aerosentinel.autonomy.train_unreal_rl train `
  --timesteps 100000 `
  --eval-episodes 2 `
  --seed 42 `
  --device cpu
```

Then increase `--timesteps` and evaluation episodes for experiments. The trainer saves PPO
checkpoints under `models/`, periodic checkpoints in a sibling checkpoint directory, and held-out
scenario seeds, episode returns, lengths, and goal success rate in a `.metrics.json` report. Evaluate an existing
checkpoint independently with:

```powershell
.\.venv\Scripts\python.exe -m aerosentinel.autonomy.train_unreal_rl evaluate `
  models/aerosentinel-unreal-ppo.zip `
  --episodes 20 `
  --seed 10000 `
  --device cpu
```

Use distinct scenario seeds for evaluation and never select a model solely from training return.
The trainer reports all outputs as `simulation_only: true` and `deployable: false`; Unreal PIE
execution and held-out-seed results are still required and are not claimed by this repository change.

## Train

Install the optional ML dependencies from the repository root:

```powershell
python -m pip install -e packages/schemas -e "python[ml]"
```

Train from the Unreal dataset:

```powershell
python -m aerosentinel.intelligence.train_risk `
  --data unreal/AeroSentineal/Simulation/Datasets `
  --output models/aerosentinel-risk.pt `
  --window-steps 12 `
  --horizon-seconds 300
```

The loader combines sensor records at each simulation instant and uses measured rainfall,
soil-moisture, water-depth, weather, gas, thermal, and location features. It uses future local
ground truth and the spatially resolved disaster timeline to label whether a hazard starts within
the requested horizon. Ground-truth sensor values are never model inputs. Sensor dropouts are
forward-filled only up to the configured staleness limit, with availability indicators supplied to
the model.

The command saves a PyTorch checkpoint and a sibling `.metrics.json` report. The checkpoint
contains the model weights, feature normalization, input/target names, forecast horizon, training
configuration, and validation metrics. Use `aerosentinel.intelligence.risk_lstm.load_predictor`
to load it and call `predict_proba` with the latest raw feature window.

Every selected hazard must have positive examples in the training split; otherwise training stops
instead of saving a model that can only learn to predict "no event" for that class. To train a
single-hazard prototype while collecting the other scenarios, pass for example `--hazards fire`.
Predictions from that checkpoint contain only the selected hazard(s).

Evaluation is split by `(run id, scenario seed)` when multiple scenarios are present. For one
scenario, the pipeline uses a chronological split and purges overlapping forecast windows. If the
run is too short to create that split, training stops with a specific data-coverage error instead
of reporting a misleading score.

This model is an offline simulation-trained prototype. Validate calibration and performance on
held-out scenarios and real sensor data before using its scores to drive operational alerts.

## Synthetic-only model smoke tests

### Generate six months of observations

Run these PowerShell commands from the repository root. The exporter works offline. The second
command uses the optional Python `ml` dependencies described above.

```powershell
.\.venv\Scripts\python.exe .\scripts\generate_synthetic_history.py `
  --output .\runs\b2-six-month --days 180 --seeds 12 --zones-per-seed 5 --seed 42

.\.venv\Scripts\python.exe .\scripts\train_synthetic_risk.py `
  --data .\runs\b2-six-month --output .\runs\b2-six-month-risk.pt --device cpu
```

Use a new output directory for each export. `manifest.json` records the date range, production
schema version, scenario seeds, and label counts. Each scenario has a production `Observation`
in every line of `observations.jsonl`, with matching daily flood and fire labels in
`ground_truth.jsonl`. Matching records share a region, zone, and timestamp.

Entire scenarios belong to `train`, `validation`, or `test`. The trainer uses validation to
select a checkpoint, then reports test metrics for that checkpoint in the `.metrics.json` file.
By default, each window uses 14 days of observations to predict the start of a hazard during the
next three days. Run the exporter with `--help` for date range and scenario options.

### Run the built-in generators

The available Unreal export does not contain usable bounding-box labels or enough complete
multi-hazard sequences for honest held-out evaluation. For repeatable pipeline checks, generate
separate synthetic datasets and train non-deployable baselines:

```powershell
python scripts/train_synthetic_risk.py `
  --output models/aerosentinel-risk-synthetic.pt `
  --seeds 16 `
  --zones-per-seed 6 `
  --days 365 `
  --window-steps 14 `
  --horizon-days 3 `
  --epochs 30 `
  --batch-size 128 `
  --seed 42 `
  --device cpu

python scripts/train_synthetic_yolo.py `
  --output models/aerosentinel-yolo-synthetic.pt `
  --train-per-class 120 `
  --validation-per-class 40 `
  --image-size 256 `
  --epochs 20 `
  --batch-size 16 `
  --seed 42 `
  --device cpu
```

The risk script splits entire simulator seeds between training and validation. The YOLO script
generates geometric hazard scenes with generated boxes, trains `yolov8n` from random initialization,
and validates on separately seeded scenes. Both save a `.metrics.json` report and explicitly mark
their artifacts `deployable: false`. These metrics only show that the synthetic pipelines execute;
they are not estimates of performance on Unreal camera output, aerial imagery, or real disasters.

### Recorded baseline results

| Model | Synthetic evaluation split | Results | Interpretation |
|---|---|---|---|
| LSTM risk | 13 train seeds, 3 held-out seeds; 6,282 validation windows; 3-day horizon | Flood precision/recall/F1 at 0.5: 0.289/0.898/0.437; Brier 0.182. Fire: 0.290/0.963/0.445; Brier 0.123. | Low precision means many false alarms, even on data from the same generator. Not suitable for operational alerting. |
| YOLOv8n | 600 generated train images; 200 independently seeded validation images; 5 geometric classes | Precision 0.992; recall 1.000; mAP50 0.995; mAP50-95 0.783. | Generated shapes and labels are intentionally simple. These scores say nothing about real-image detection quality. |

These are the recorded outputs from one seed/configuration, not stable performance guarantees.
The checkpoint and sidecar report are written to `models/`; the scripts above regenerate them.

## Refinement and promotion checklist

Do not tune or promote a model using these synthetic scores alone. A candidate is ready for a
separate validation review only after the following evidence is available:

1. **Dataset audit:** retain source/run identifiers, sensor coverage, label counts, image dimensions,
   missing-data rates, and the exact train/validation/test assignment. For YOLO, visually inspect
   sampled frames alongside their boxes and check label geometry.
2. **Leakage-resistant evaluation:** keep entire scenario runs or seeds together. Reserve a final
   test set that is not used for feature decisions, thresholds, or hyperparameter selection.
3. **Relevant baselines:** compare the risk model against prevalence and simple threshold/persistence
   baselines; compare YOLO against a no-detection baseline. Report per-hazard results and sample
   counts, not only aggregate metrics.
4. **Decision-quality analysis:** select alert thresholds on validation data for an explicitly
   agreed false-alarm/miss trade-off. Report precision-recall curves and calibration for risk;
   include per-class precision, recall, and mAP at stated IoU thresholds for detection.
5. **External validation:** evaluate on held-out Unreal runs and then independently labeled,
   representative aerial imagery and field sensor data. Document domain differences and failure
   cases before considering any operational use.
6. **Release controls:** version the dataset, code/configuration, checkpoint, and metrics together.
   Keep synthetic weights marked non-deployable and do not connect them to alert thresholds or
   flight behavior.
