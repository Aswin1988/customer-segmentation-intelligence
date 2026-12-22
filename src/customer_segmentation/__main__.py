"""Generate, validate and segment synthetic customer datasets."""
import argparse
import json
from dataclasses import asdict
from datetime import date
from pathlib import Path

from customer_segmentation import __version__
from customer_segmentation.config import ExperimentConfig
from customer_segmentation.generator import generate
from customer_segmentation.pipeline import run_snapshots
from customer_segmentation.validation import validate


def config_flags(parser, *, subcommand=False):
    defaults = ExperimentConfig()
    default = argparse.SUPPRESS if subcommand else None
    parser.add_argument("--customers", type=int, default=default)
    parser.add_argument("--seed", type=int, default=argparse.SUPPRESS if subcommand else defaults.seed)
    parser.add_argument("--start", type=date.fromisoformat,
                        default=argparse.SUPPRESS if subcommand else defaults.observation_start)
    parser.add_argument("--end", type=date.fromisoformat,
                        default=argparse.SUPPRESS if subcommand else defaults.observation_end)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    config_flags(parser)
    commands = parser.add_subparsers(dest="command")
    generation = commands.add_parser("generate", help="generate a synthetic CSV bundle")
    config_flags(generation, subcommand=True)
    generation.add_argument("--small-fixture", action="store_true", help="default to 100 customers")
    generation.add_argument("--output-dir", type=Path, default=Path("data/synthetic/m1"))
    validation = commands.add_parser("validate", help="validate a synthetic CSV bundle")
    validation.add_argument("--output-dir", type=Path, default=Path("data/synthetic/m1"))
    snapshots = commands.add_parser("snapshot", help="build point-in-time customer features and RFM")
    snapshots.add_argument("--input-dir", type=Path, default=Path("data/synthetic/m1"))
    snapshots.add_argument("--output-dir", type=Path, default=Path("data/processed/m2"))
    snapshots.add_argument("--cutoff", action="append", default=[], metavar="UTC_TIMESTAMP")
    snapshots.add_argument("--monthly", action="store_true", help="include monthly and final cutoffs")
    snapshots.add_argument("--thresholds", type=Path, help="threshold JSON or earlier M2 manifest")
    args = parser.parse_args()
    try:
        if args.command == "validate":
            result = validate(args.output_dir)
        elif args.command == "snapshot":
            result = run_snapshots(args.input_dir, args.output_dir, cutoffs=args.cutoff,
                                   monthly=args.monthly, thresholds_path=args.thresholds)
        else:
            count = args.customers
            if count is None:
                count = 100 if args.command == "generate" and args.small_fixture else 20_000
            config = ExperimentConfig(count, args.seed, args.start, args.end)
            if args.command == "generate":
                result = generate(config, args.output_dir)
            else:
                result = {"milestone": "M0", **asdict(config)}
    except (OSError, ValueError, OverflowError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, default=str, indent=2))


if __name__ == "__main__":
    main()
