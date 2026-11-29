"""Train or evaluate PPO against a running Unreal simulation (simulation only)."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any


def _load_ppo() -> Any:
    try:
        from stable_baselines3 import PPO
    except ImportError as exc:
        raise RuntimeError(
            'PPO dependencies are missing; install with: '
            'python -m pip install -e packages/schemas -e "python[rl]"'
        ) from exc
    return PPO


def _load_environment() -> Any:
    try:
        from aerosentinel.autonomy.rl_env import UnrealDroneEnv
    except ImportError as exc:
        raise RuntimeError(
            'Gymnasium dependencies are missing; install with: '
            'python -m pip install -e packages/schemas -e "python[rl]"'
        ) from exc
    return UnrealDroneEnv


def _evaluate(
    model: Any,
    bridge_directory: Path,
    *,
    episodes: int,
    seed: int,
    bridge_timeout_seconds: float,
) -> dict[str, Any]:
    Environment = _load_environment()
    environment = Environment(
        bridge_directory,
        bridge_timeout_seconds=bridge_timeout_seconds,
    )
    returns: list[float] = []
    lengths: list[int] = []
    successes: list[bool] = []
    scenario_seeds: list[int] = []
    try:
        for episode in range(episodes):
            observation, reset_info = environment.reset(seed=seed + episode)
            scenario_seeds.append(int(reset_info["scenario_seed"]))
            total_reward = 0.0
            length = 0
            while True:
                action, _ = model.predict(observation, deterministic=True)
                observation, reward, terminated, truncated, info = environment.step(action)
                total_reward += reward
                length += 1
                if terminated or truncated:
                    returns.append(total_reward)
                    lengths.append(length)
                    successes.append(bool(info["is_success"]))
                    break
    finally:
        environment.close()

    mean_return = sum(returns) / len(returns)
    variance = sum((value - mean_return) ** 2 for value in returns) / len(returns)
    return {
        "episodes": len(returns),
        "mean_return": mean_return,
        "std_return": math.sqrt(variance),
        "mean_episode_length": sum(lengths) / len(lengths),
        "successes": sum(successes),
        "success_rate": sum(successes) / len(successes),
        "scenario_seeds": scenario_seeds,
        "episode_returns": returns,
        "episode_lengths": lengths,
        "simulation_only": True,
        "deployable": False,
    }


def _write_metrics(path: Path, metrics: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(metrics, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _train(args: argparse.Namespace) -> None:
    PPO = _load_ppo()
    from stable_baselines3.common.callbacks import CheckpointCallback

    Environment = _load_environment()
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    environment = Environment(
        args.bridge_directory,
        bridge_timeout_seconds=args.bridge_timeout,
    )
    checkpoint = CheckpointCallback(
        save_freq=args.checkpoint_every,
        save_path=str(output.parent / (output.stem + "-checkpoints")),
        name_prefix=output.stem,
        save_replay_buffer=False,
        save_vecnormalize=False,
    )
    try:
        model = PPO(
            "MlpPolicy",
            environment,
            verbose=1,
            seed=args.seed,
            device=args.device,
            n_steps=args.rollout_steps,
            batch_size=args.batch_size,
        )
        model.learn(total_timesteps=args.timesteps, callback=checkpoint)
        model.save(str(output))
    finally:
        environment.close()

    metrics = _evaluate(
        PPO.load(str(output), device=args.device),
        args.bridge_directory,
        episodes=args.eval_episodes,
        seed=args.seed + 1,
        bridge_timeout_seconds=args.bridge_timeout,
    )
    metrics["model_path"] = str(output.with_suffix(".zip"))
    metrics["training_timesteps"] = model.num_timesteps
    metrics["training_seed"] = args.seed
    metrics["scenario"] = "Unreal simulation; not real-flight validated"
    metrics_path = output.with_suffix(".metrics.json")
    _write_metrics(metrics_path, metrics)
    print(json.dumps(metrics, indent=2))
    print(f"Saved evaluation report: {metrics_path}")


def _evaluate_saved(args: argparse.Namespace) -> None:
    PPO = _load_ppo()
    metrics = _evaluate(
        PPO.load(str(args.model), device=args.device),
        args.bridge_directory,
        episodes=args.episodes,
        seed=args.seed,
        bridge_timeout_seconds=args.bridge_timeout,
    )
    metrics["model_path"] = str(args.model.resolve())
    metrics["scenario"] = "Unreal simulation; not real-flight validated"
    metrics_path = args.metrics or args.model.with_suffix(".evaluation.json")
    _write_metrics(metrics_path, metrics)
    print(json.dumps(metrics, indent=2))
    print(f"Saved evaluation report: {metrics_path}")


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return parsed


def _nonnegative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be a non-negative integer")
    return parsed


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Simulation-only PPO training/evaluation for the Unreal drone bridge."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    train = commands.add_parser("train", help="train PPO and evaluate the saved policy")
    train.add_argument("--bridge-directory", type=Path, default=Path("unreal/AeroSentineal/Simulation/AgentBridge"))
    train.add_argument("--output", type=Path, default=Path("models/aerosentinel-unreal-ppo"))
    train.add_argument("--timesteps", type=_positive_int, default=1_000_000)
    train.add_argument("--eval-episodes", type=_positive_int, default=10)
    train.add_argument("--seed", type=_nonnegative_int, default=42)
    train.add_argument("--rollout-steps", type=_positive_int, default=2048)
    train.add_argument("--batch-size", type=_positive_int, default=64)
    train.add_argument("--checkpoint-every", type=_positive_int, default=100_000)
    train.add_argument("--bridge-timeout", type=float, default=5.0)
    train.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    train.set_defaults(handler=_train)

    evaluate = commands.add_parser("evaluate", help="evaluate an existing PPO checkpoint")
    evaluate.add_argument("model", type=Path)
    evaluate.add_argument("--bridge-directory", type=Path, default=Path("unreal/AeroSentineal/Simulation/AgentBridge"))
    evaluate.add_argument("--episodes", type=_positive_int, default=20)
    evaluate.add_argument("--seed", type=_nonnegative_int, default=10_000)
    evaluate.add_argument("--bridge-timeout", type=float, default=5.0)
    evaluate.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    evaluate.add_argument("--metrics", type=Path)
    evaluate.set_defaults(handler=_evaluate_saved)
    return parser


def main() -> None:
    args = _parser().parse_args()
    if args.command == "train" and args.rollout_steps % args.batch_size:
        raise SystemExit("--rollout-steps must be divisible by --batch-size")
    if args.bridge_timeout <= 0 or not math.isfinite(args.bridge_timeout):
        raise SystemExit("--bridge-timeout must be finite and positive")
    args.handler(args)


if __name__ == "__main__":
    main()
