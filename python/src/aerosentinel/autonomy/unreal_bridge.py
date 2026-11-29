"""Synchronous Python control for the Unreal simulation's file-based agent bridge."""
from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4


@dataclass(frozen=True)
class UnrealAgentObservation:
    session: str
    step: int
    state: int
    episode_seconds: float
    goal_radius_cm: float
    position: tuple[float, ...]
    velocity: tuple[float, ...]
    yaw: float
    step_duration_seconds: float
    values: tuple[float, ...]
    reward: float
    terminated: bool
    truncated: bool

    @property
    def done(self) -> bool:
        return self.terminated or self.truncated


class UnrealAgentBridge:
    """Exchange sequenced actions and observations with a running Unreal simulation.

    Commands use Unreal's local body frame and centimeters per second. The Unreal pawn
    independently clamps commands and expires control when its lease is not renewed.
    """

    def __init__(
        self,
        bridge_directory: str | Path,
        *,
        timeout_seconds: float = 5.0,
        poll_interval_seconds: float = 0.02,
        max_speed_cm_s: float = 3000.0,
        max_yaw_rate_deg_s: float = 120.0,
    ) -> None:
        limits = (timeout_seconds, poll_interval_seconds, max_speed_cm_s, max_yaw_rate_deg_s)
        if any(not math.isfinite(value) or value <= 0 for value in limits):
            raise ValueError("timeout, poll interval, and command limits must be finite and positive")
        self.directory = Path(bridge_directory)
        self.action_path = self.directory / "action.json"
        self.observation_path = self.directory / "observation.json"
        self.timeout_seconds = timeout_seconds
        self.poll_interval_seconds = poll_interval_seconds
        self.max_speed_cm_s = max_speed_cm_s
        self.max_yaw_rate_deg_s = max_yaw_rate_deg_s
        self.session: str | None = None
        self.step_index = 0
        self._done = True

    @property
    def done(self) -> bool:
        return self._done

    def reset(self, *, seed: int | None = None) -> UnrealAgentObservation:
        if seed is not None and (
            not isinstance(seed, int) or isinstance(seed, bool) or seed < 0 or seed > 2_147_483_647
        ):
            raise ValueError("scenario seed must be an integer from 0 to 2147483647")
        self.session = uuid4().hex
        self.step_index = 0
        self._done = False
        action: dict[str, Any] = {"session": self.session, "step": 0, "reset": True}
        if seed is not None:
            action["scenario_seed"] = seed
        try:
            return self._exchange(action)
        except (OSError, TimeoutError, ValueError):
            self._done = True
            raise

    def step(
        self,
        vx: float,
        vy: float,
        vz: float,
        yaw_rate: float = 0.0,
    ) -> UnrealAgentObservation:
        if self.session is None or self._done:
            raise RuntimeError("reset the Unreal bridge before sending a step")
        values = (vx, vy, vz, yaw_rate)
        if any(
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
            for value in values
        ):
            raise ValueError("flight commands must be finite")
        if math.sqrt(vx * vx + vy * vy + vz * vz) > self.max_speed_cm_s:
            raise ValueError(f"velocity magnitude exceeds {self.max_speed_cm_s} cm/s")
        if abs(yaw_rate) > self.max_yaw_rate_deg_s:
            raise ValueError(f"yaw rate exceeds {self.max_yaw_rate_deg_s} degrees/s")

        self.step_index += 1
        try:
            observation = self._exchange({
                "session": self.session,
                "step": self.step_index,
                "vx": vx,
                "vy": vy,
                "vz": vz,
                "yaw_rate": yaw_rate,
            })
        except (OSError, TimeoutError, ValueError):
            self._done = True
            raise
        self._done = observation.done
        return observation

    def stop(self) -> UnrealAgentObservation:
        """Send a zero-velocity step before ending a control loop."""
        observation = self.step(0.0, 0.0, 0.0, 0.0)
        self._done = True
        return observation

    def _exchange(self, action: dict[str, Any]) -> UnrealAgentObservation:
        self.directory.mkdir(parents=True, exist_ok=True)
        temporary_path = self.action_path.with_name(self.action_path.name + ".tmp")
        deadline = time.monotonic() + self.timeout_seconds
        try:
            temporary_path.write_text(
                json.dumps(action, allow_nan=False, separators=(",", ":")),
                encoding="utf-8",
            )
            while True:
                try:
                    temporary_path.replace(self.action_path)
                    break
                except PermissionError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(
                            f"Unreal kept the action file locked for session {action['session']} "
                            f"step {action['step']}"
                        )
                    time.sleep(self.poll_interval_seconds)
        except OSError:
            temporary_path.unlink(missing_ok=True)
            raise

        while time.monotonic() < deadline:
            try:
                payload = json.loads(self.observation_path.read_text(encoding="utf-8"))
            except (FileNotFoundError, PermissionError, json.JSONDecodeError):
                payload = None

            if (
                isinstance(payload, dict)
                and payload.get("session") == action["session"]
                and payload.get("step") == action["step"]
            ):
                return _parse_observation(payload)
            time.sleep(self.poll_interval_seconds)

        raise TimeoutError(
            f"Unreal did not acknowledge session {action['session']} step {action['step']} "
            f"within {self.timeout_seconds:g} seconds"
        )


def _parse_observation(payload: dict[str, Any]) -> UnrealAgentObservation:
    def number(name: str) -> float:
        value = payload.get(name)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
            raise ValueError(f"Unreal observation field {name!r} must be a finite number")
        return float(value)

    def vector(name: str, expected_length: int) -> tuple[float, ...]:
        value = payload.get(name)
        if not isinstance(value, list) or len(value) != expected_length:
            raise ValueError(f"Unreal observation field {name!r} must contain {expected_length} numbers")
        parsed = tuple(
            float(item)
            for item in value
            if isinstance(item, (int, float)) and not isinstance(item, bool) and math.isfinite(item)
        )
        if len(parsed) != expected_length:
            raise ValueError(f"Unreal observation field {name!r} contains a non-finite or non-numeric value")
        return parsed

    session = payload.get("session")
    step = payload.get("step")
    state = payload.get("state")
    terminated = payload.get("terminated")
    truncated = payload.get("truncated")
    if not isinstance(session, str) or not session:
        raise ValueError("Unreal observation is missing its session identifier")
    if not isinstance(step, int) or isinstance(step, bool) or step < 0:
        raise ValueError("Unreal observation step must be a non-negative integer")
    if not isinstance(state, int) or isinstance(state, bool):
        raise ValueError("Unreal observation state must be an integer")
    if not isinstance(terminated, bool) or not isinstance(truncated, bool):
        raise ValueError("Unreal observation must include boolean terminated and truncated fields")
    observation_values = payload.get("obs")
    if not isinstance(observation_values, list) or not observation_values:
        raise ValueError("Unreal observation field 'obs' must be a non-empty number list")

    step_duration_seconds = number("step_duration_seconds")
    goal_radius_cm = number("goal_radius_cm")
    if step_duration_seconds <= 0 or goal_radius_cm <= 0:
        raise ValueError("Unreal step duration and goal radius must be positive")

    return UnrealAgentObservation(
        session=session,
        step=step,
        state=state,
        episode_seconds=number("episode_seconds"),
        goal_radius_cm=goal_radius_cm,
        position=vector("pos", 3),
        velocity=vector("vel", 3),
        yaw=number("yaw"),
        step_duration_seconds=step_duration_seconds,
        values=vector("obs", len(observation_values)),
        reward=number("reward"),
        terminated=terminated,
        truncated=truncated,
    )
