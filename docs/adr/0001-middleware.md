# ADR-0001: Control & messaging middleware

Status: accepted for the Plan 1 local simulation MVP; hardware middleware remains open.
Date: 2026-11-29.

Decision: Unreal sensor exports are forwarded from local dataset files to the FastAPI
`/observations` endpoint by `scripts/ingest_unreal_records.py`. This avoids a runtime dependency
between Unreal and Python and works without external services beyond the local API/database.

The existing TCP JSON-lines `UnrealDrone` adapter remains an optional control boundary; the current
Unreal project does not expose its matching TCP server, so it is not the selected telemetry path.
For closed-loop control of the kinematic Unreal simulation, the project exposes a sequenced
file-based agent bridge under `Simulation/AgentBridge/`. Python writes bounded body-frame actions
and waits for matching session/step observations. Unreal expires external control after a short
command lease and hands the drone back to its return mission.

This bridge does not use ROS 2 or PX4 and is not a flight-control implementation. ROS 2/PX4 SITL
integration remains deferred until the flight stack and its supported runtime are available.
Only `DroneInterface` implementations may depend on that future middleware choice.
