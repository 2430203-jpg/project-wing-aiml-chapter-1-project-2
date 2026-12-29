"""Check the Unreal drone's flight model against closed-form physics, without Unreal.

The model is a header with no engine dependency, so any C++14 compiler can build the probe.
"""
from __future__ import annotations

import math
import os
import shutil
import subprocess
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
INCLUDE = TESTS.parents[1] / "unreal" / "AeroSentineal 5.8 - 5" / "Source" / "AeroSentineal"
G, RHO = 9.80665, 1.225


def _compile(output: Path) -> bool:
    source = TESTS / "flight_model_probe.cpp"
    for name in ("g++", "clang++"):
        if compiler := shutil.which(name):
            command = [compiler, "-std=c++14", "-O2", "-I", str(INCLUDE), str(source), "-o", str(output)]
            if subprocess.run(command, capture_output=True).returncode == 0:
                return True
    vswhere = Path(os.getenv("ProgramFiles(x86)", "")) / "Microsoft Visual Studio/Installer/vswhere.exe"
    if os.name != "nt" or not vswhere.is_file():
        return False
    root = subprocess.run(
        [str(vswhere), "-latest", "-products", "*", "-property", "installationPath"], capture_output=True, text=True,
    ).stdout.strip()
    script = output.with_suffix(".bat")
    script.write_text(
        f'@call "{root}\\VC\\Auxiliary\\Build\\vcvars64.bat" >nul 2>&1\n'
        f'@cl /nologo /std:c++14 /O2 /EHsc /I "{INCLUDE}" "{source}" /Fe:"{output}" /Fo:"{output}.obj"\n'
    )
    return subprocess.run(["cmd", "/c", str(script)], capture_output=True).returncode == 0


@pytest.fixture(scope="module")
def flight(tmp_path_factory) -> dict[str, float]:
    binary = tmp_path_factory.mktemp("flight") / "probe.exe"
    if not _compile(binary):
        pytest.skip("no working C++ compiler")
    output = subprocess.run([str(binary)], capture_output=True, text=True, check=True).stdout
    return {name: float(value) for name, value in (line.split() for line in output.splitlines())}


def test_unpowered_fall_matches_gravity_and_drag(flight):
    assert flight["vacuum_fall_m"] == pytest.approx(G / 2, rel=1e-6)
    assert flight["terminal_speed"] == pytest.approx(math.sqrt(2 * flight["mass"] * G / (RHO * flight["drag_area_z"])), rel=0.01)


def test_hover_balances_weight_at_momentum_theory_power(flight):
    area = 4 * math.pi * flight["rotor_radius"] ** 2
    ideal = (flight["mass"] * G) ** 1.5 / math.sqrt(2 * RHO * area)
    assert flight["hover_thrust_ratio"] == pytest.approx(1, abs=1e-4)
    assert flight["hover_watts"] == pytest.approx(ideal / 0.65 + 10, rel=0.01)
    thin_air = (flight["hover_watts_4000m"] - 10) / (flight["hover_watts"] - 10)
    assert thin_air == pytest.approx(flight["density_ratio_4000m"] ** -0.5, rel=0.01)
    assert flight["ground_effect_rotor_ratio"] < 0.95


def test_flight_power_and_speed_are_limited(flight):
    assert flight["cruise_12"] == pytest.approx(12, abs=0.05)
    # Translational lift makes gentle forward flight cheaper than hover; drag makes fast flight dearer.
    assert flight["watts_5"] < flight["hover_watts"] < flight["watts_15"]
    assert flight["climb_watts"] > 1.5 * flight["hover_watts"]
    assert 18 < flight["top_speed"] < 28
    assert abs(flight["top_speed_sink"]) < 0.1


def test_commands_are_tracked_with_inertia(flight):
    assert flight["step_after_100ms"] < 1
    assert flight["step_peak"] < 11.5
    assert flight["climb"] == pytest.approx(6, abs=0.05)
    assert flight["descent"] == pytest.approx(-4, abs=0.05)
    assert abs(flight["yaw_after_10s"]) < 0.05
    assert (flight["turning_vx"], flight["turning_vy"]) == pytest.approx((3, -4), abs=0.05)


def test_wind_statistics_follow_dryden_and_push_the_airframe(flight):
    shape = 0.177 + 0.000823 * 100 * 3.28084
    assert flight["wind_mean"] == pytest.approx(flight["wind_mean_expected"], rel=0.02)
    assert flight["wind_sigma_u"] == pytest.approx(0.8 / shape**0.4, rel=0.08)
    assert flight["wind_sigma_w"] == pytest.approx(0.8, rel=0.08)
    assert 0.05 < flight["gust_speed_error_max"] < 2.5
    assert flight["dead_wind_push"] > 3


def test_pad_contact_takeoff_and_impact(flight):
    assert flight["pad_height"] == 0 and flight["pad_on_floor"] == 1
    assert flight["takeoff_height"] > 8
    assert flight["dropped_height"] == 0 and flight["dropped_speed"] == 0
    assert (flight["impact_speed"], flight["after_impact_vz"]) == pytest.approx((4, 0.8))
    assert flight["after_impact_vx"] < 3


def test_randomised_airframes_stay_controllable_and_replay(flight):
    assert flight["random_worst_settle"] < 1.5
    assert flight["random_least_upright"] > 0.5
    assert flight["replay_difference"] == 0
