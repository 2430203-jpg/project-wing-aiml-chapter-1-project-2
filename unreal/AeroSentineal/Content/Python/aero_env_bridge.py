"""Gym-style client for the AeroSentinel drone.

The simulation runs inside Unreal and exposes UAeroAgentBridgeSubsystem, which polls one action
file and publishes one observation file. This module is the trainer side of that contract: it
writes an action, waits for the step id to come back, and returns (observation, reward, done).

Action space (continuous, body frame of the airframe):
    vx, vy, vz   commanded velocity in cm/s   (X forward, Y right, Z up)
    yaw_rate     commanded yaw rate in deg/s
Both are clamped inside the simulation by MaxCommandedSpeed and TurnRate.

Observation space (16 floats, fixed layout, from AAeroDronePawn::GetObservationVector):
    [0..2]  position relative to home, cm
    [3..5]  velocity, cm/s
    [6]     yaw, degrees
    [7]     altitude above home, cm
    [8]     battery fraction
    [9]     distance to active waypoint, cm
    [10]    distance to nearest live hazard, cm
    [11]    hazard severity at the airframe
    [12]    local temperature delta from hazards, C
    [13]    local PM2.5 delta from hazards, ug/m3

Usage:
    from aero_env_bridge import AeroEnv
    env = AeroEnv()
    obs = env.reset()
    while True:
        obs, reward, done, info = env.step([600.0, 0.0, 0.0, 10.0])
        if done:
            obs = env.reset()

The module needs no Unreal Python API: it only touches the two files, so it runs in any Python
process (a separate training script, a notebook, a Linux box reading a shared folder) as long as
it points at the project directory. That is deliberate: the policy lives outside the engine.
"""

import json
import os
import time

DEFAULT_PROJECT_DIR = r"D:/RandomShit/unreal/AeroSentineal"
BRIDGE_SUBDIR = os.path.join("Simulation", "AgentBridge")


class AeroEnv:
    """File-contract client for one drone episode."""

    def __init__(self, project_dir=DEFAULT_PROJECT_DIR, timeout_seconds=30.0, poll_seconds=0.002):
        self.bridge_dir = os.path.join(project_dir, BRIDGE_SUBDIR)
        self.action_path = os.path.join(self.bridge_dir, "action.json")
        self.observation_path = os.path.join(self.bridge_dir, "observation.json")
        self.timeout_seconds = timeout_seconds
        self.poll_seconds = poll_seconds
        self.step_index = 0
        os.makedirs(self.bridge_dir, exist_ok=True)

    # -- internals ---------------------------------------------------------------------------

    def _write_action(self, payload):
        """Write atomically: the simulation skips a half-written file, but never apply a torn one."""
        temporary = self.action_path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        os.replace(temporary, self.action_path)

    def _read_observation(self, expected_step):
        deadline = time.time() + self.timeout_seconds
        while time.time() < deadline:
            try:
                with open(self.observation_path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                if int(data.get("step", -1)) == expected_step:
                    return data
            except (OSError, ValueError):
                pass
            time.sleep(self.poll_seconds)
        raise TimeoutError(
            "No observation for step {} within {:.0f}s. Is PIE running with the agent bridge "
            "enabled?".format(expected_step, self.timeout_seconds)
        )

    @staticmethod
    def _unpack(data):
        observation = data.get("obs", [])
        reward = float(data.get("reward", 0.0))
        done = bool(data.get("done", False))
        info = {
            "terminated": bool(data.get("terminated", False)),
            "truncated": bool(data.get("truncated", False)),
            "state": data.get("state"),
            "position": data.get("pos"),
            "velocity": data.get("vel"),
            "yaw": data.get("yaw"),
            "episode_seconds": data.get("episode_seconds"),
        }
        return observation, reward, done, info

    # -- gym-like surface --------------------------------------------------------------------

    def reset(self):
        """Return the airframe to the pad, full pack, cleared command. Returns the first observation."""
        self.step_index = 0
        self._write_action({"step": 0, "reset": True})
        data = self._read_observation(0)
        observation, _reward, _done, _info = self._unpack(data)
        return observation

    def step(self, action):
        """Apply one action [vx, vy, vz, yaw_rate] and return (obs, reward, done, info)."""
        if len(action) != 4:
            raise ValueError("action must be [vx, vy, vz, yaw_rate]")
        self.step_index += 1
        self._write_action({
            "step": self.step_index,
            "vx": float(action[0]),
            "vy": float(action[1]),
            "vz": float(action[2]),
            "yaw_rate": float(action[3]),
        })
        data = self._read_observation(self.step_index)
        return self._unpack(data)

    def close(self):
        """Hold station without leaving external control: a zero command is a safe idle."""
        self._write_action({
            "step": self.step_index,
            "vx": 0.0,
            "vy": 0.0,
            "vz": 0.0,
            "yaw_rate": 0.0,
        })


if __name__ == "__main__":
    # Smoke test: one reset, then ten small forward steps. Run it with PIE already playing.
    env = AeroEnv()
    observation = env.reset()
    print("reset obs:", [round(v, 3) for v in observation])
    for index in range(10):
        observation, reward, done, info = env.step([400.0, 0.0, 0.0, 5.0])
        print("step {} reward {:.4f} done {} alt {:.0f}".format(
            index + 1, reward, done, observation[7] if len(observation) > 7 else 0.0))
        if done:
            observation = env.reset()
