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

The available Unreal export does not contain usable bounding-box labels or enough complete
multi-hazard sequences for honest held-out evaluation. For repeatable pipeline checks, generate
separate synthetic datasets and train non-deployable baselines:

```powershell
python scripts/train_synthetic_risk.py `
  --output models/aerosentinel-risk-synthetic.pt

python scripts/train_synthetic_yolo.py `
  --output models/aerosentinel-yolo-synthetic.pt
```

The risk script splits entire simulator seeds between training and validation. The YOLO script
generates geometric hazard scenes with generated boxes, trains `yolov8n` from random initialization,
and validates on separately seeded scenes. Both save a `.metrics.json` report and explicitly mark
their artifacts `deployable: false`. These metrics only show that the synthetic pipelines execute;
they are not estimates of performance on Unreal camera output, aerial imagery, or real disasters.

The current 16-seed risk run held out 3 seeds and scored 6,282 windows. At a fixed 0.5 threshold,
flood precision/recall/F1 were 0.289/0.898/0.437 (Brier 0.182), and fire metrics were
0.290/0.963/0.445 (Brier 0.123). The low precision indicates substantial false alarms even in this
synthetic experiment; do not use these probabilities for operational alerting.

The current YOLO run used 600 generated training images and 200 separately seeded validation
images. Its synthetic validation precision/recall were 0.992/1.000, mAP50 was 0.995, and mAP50-95
was 0.783. The generated scenes and labels are intentionally simple, so these high scores must not
be interpreted as real-image detection performance.
