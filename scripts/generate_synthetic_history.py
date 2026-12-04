"""Generate an offline, labeled dataset in the AeroSentinel observation schema."""
from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path
from time import perf_counter

from aerosentinel.datagen.history_dataset import export_history


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New dataset directory")
    parser.add_argument("--days", type=int, default=180, help="Days simulated per scenario")
    parser.add_argument("--seeds", type=int, default=12, help="Number of independent scenarios")
    parser.add_argument("--zones-per-seed", type=int, default=5)
    parser.add_argument("--seed", type=int, default=42, help="Starting scenario seed and split seed")
    parser.add_argument("--start", type=date.fromisoformat, default=date(2026, 1, 1), metavar="YYYY-MM-DD")
    args = parser.parse_args()
    begin = perf_counter()
    try:
        manifest = export_history(
            args.output, days=args.days, seeds=args.seeds, zones_per_seed=args.zones_per_seed,
            seed=args.seed, start=args.start,
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    for split, stats in manifest.splits.items():
        print(f"{split}: {len(stats.seeds)} scenarios, {stats.observation_count:,} observations, {stats.label_count:,} label rows")
    print(f"{manifest.days_per_scenario} days per scenario generated in {perf_counter() - begin:.2f} seconds")
    print(args.output.resolve() / "manifest.json")


if __name__ == "__main__":
    main()
