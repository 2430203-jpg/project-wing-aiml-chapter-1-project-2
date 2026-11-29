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

## Train

Install the optional ML dependencies from the repository root:

```powershell
python -m pip install -e "python[ml]"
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
