from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pytest

pytest.importorskip("gymnasium")

from aerosentinel.autonomy import rl_env


@dataclass(frozen=True)
class _Observation:
    session: str
    step: int
    state: int
    episode_seconds: float
    goal_radius_cm: float
    position: tuple[float, float, float]
    velocity: tuple[float, float, float]
    yaw: float
    step_duration_seconds: float
    values: tuple[float, ...]
    reward: float
    terminated: bool
    truncated: bool

    @property
    def done(self) -> bool:
        return self.terminated or self.truncated


class _FakeBridge:
    def __init__(self, *_args, **_kwargs):
        self.seed = None
        self.command = None
        self.done = False

    def reset(self, *, seed=None):
        self.seed = seed
        self.done = False
        return _observation(step=0)

    def step(self, vx, vy, vz, yaw_rate):
        self.command = (vx, vy, vz, yaw_rate)
        self.done = True
        return _observation(step=1, values=_policy_values(0.0, 0.0, 0.0), terminated=True)

    def stop(self):
        self.done = True


def _policy_values(goal_x: float, goal_y: float, goal_z: float) -> tuple[float, ...]:
    return (80_000.0, 0.0, 20_000.0, 0.0, 0.0, 0.0, 0.0, 20_000.0, 1.0,
            goal_x, goal_y, goal_z, 0.0, 0.0)


def _observation(
    *,
    step: int,
    values: tuple[float, ...] | None = None,
    terminated: bool = False,
) -> _Observation:
    return _Observation(
        session="test",
        step=step,
        state=0,
        episode_seconds=step / 10,
        goal_radius_cm=500.0,
        position=(0.0, 0.0, 0.0),
        velocity=(0.0, 0.0, 0.0),
        yaw=0.0,
        step_duration_seconds=0.1,
        values=values or _policy_values(40_000.0, 0.0, 0.0),
        reward=1.0,
        terminated=terminated,
        truncated=False,
    )


def test_unreal_rl_env_normalizes_observation_and_sends_bounded_seeded_action(monkeypatch, tmp_path):
    monkeypatch.setattr(rl_env, "UnrealAgentBridge", _FakeBridge)
    environment = rl_env.UnrealDroneEnv(tmp_path)

    observation, info = environment.reset(seed=17)
    assert observation.shape == (14,)
    assert observation[0] == 1.0
    assert observation[9] == 0.5
    assert info["scenario_seed"] == 17
    assert environment.bridge.seed == 17

    _, reward, terminated, truncated, info = environment.step(np.ones(4, dtype=np.float32))
    vx, vy, vz, yaw_rate = environment.bridge.command
    assert np.isclose(np.linalg.norm((vx, vy, vz)), 3_000.0)
    assert yaw_rate == 120.0
    assert reward == 1.0
    assert terminated and not truncated
    assert info["is_success"]
    with pytest.raises(RuntimeError, match="reset the Unreal environment"):
        environment.step(np.zeros(4, dtype=np.float32))
    environment.close()
