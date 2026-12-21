"""Inspect the experiment configuration; no customer data is generated in M0."""
import argparse
import json
from dataclasses import asdict
from datetime import date

from customer_segmentation import __version__
from customer_segmentation.config import ExperimentConfig


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--customers", type=int, default=20_000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--start", type=date.fromisoformat, default=date(2025, 1, 1))
    parser.add_argument("--end", type=date.fromisoformat, default=date(2026, 1, 1))
    args = parser.parse_args()
    try:
        config = ExperimentConfig(args.customers, args.seed, args.start, args.end)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps({"milestone": "M0", **asdict(config)}, default=str, indent=2))


if __name__ == "__main__":
    main()
