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
    clustering = commands.add_parser("cluster", help="compare ML models on M2 snapshots")
    clustering.add_argument("--input-dir", type=Path, default=Path("data/processed/m2"))
    clustering.add_argument("--output-dir", type=Path, default=Path("reports/m3"))
    clustering.add_argument("--train-cutoff", help="earlier UTC cutoff for temporal evaluation")
    clustering.add_argument("--seed", type=int, default=argparse.SUPPRESS)
    clustering.add_argument("--stability-seed", action="append", type=int)
    clustering.add_argument("--cluster-count", action="append", type=int)
    clustering.add_argument(
        "--algorithm", action="append",
        choices=("kmeans", "minibatch", "gmm", "agglomerative", "dbscan", "hdbscan"),
    )
    clustering.add_argument("--representation", action="append",
                            choices=("cumulative", "exposure"))
    clustering.add_argument("--sample-limit", type=int, default=1500)
    clustering.add_argument("--temporal-k", type=int, default=4)
    clustering.add_argument("--threads", type=int, default=1)
    clustering.add_argument("--upper-quantile", type=float, default=0.99)
    clustering.add_argument("--correlation-limit", type=float, default=0.90)
    clustering.add_argument("--min-exposure-days", type=float, default=30)
    clustering.add_argument("--no-log", action="store_true")
    clustering.add_argument("--no-scale", action="store_true")
    clustering.add_argument("--algorithm-options", type=Path, help="JSON overrides by algorithm")
    evaluation = commands.add_parser("evaluate", help="run the M4 model evaluation")
    evaluation.add_argument("--input-dir", type=Path, default=Path("data/processed/m2"))
    evaluation.add_argument("--output-dir", type=Path, default=Path("reports/m4"))
    evaluation.add_argument("--train-cutoff", help="populated UTC cutoff before evaluation months")
    evaluation.add_argument("--small-fixture", action="store_true")
    evaluation.add_argument("--settings", type=Path, help="JSON overrides for M4 settings")
    marketing = commands.add_parser("marketing", help="build M5 marketing intelligence",
                                    aliases=["marketing-intelligence"])
    marketing.add_argument("--input-dir", type=Path, default=Path("data/processed/m2"))
    marketing.add_argument("--output-dir", type=Path, default=Path("reports/m5"))
    marketing.add_argument("--m4-dir", type=Path, help="matching M4 evaluation bundle for ML")
    marketing.add_argument("--model", action="append",
                           choices=("rfm", "exposure/kmeans/k4", "exposure/gmm/k3"))
    marketing.add_argument("--settings", type=Path, help="JSON overrides for M5 settings")
    migration = commands.add_parser("migrate", help="build M6 monthly migration intelligence")
    migration.add_argument("--input-dir", type=Path, default=Path("data/synthetic/m1"))
    migration.add_argument("--output-dir", type=Path, default=Path("reports/m6"))
    migration.add_argument("--calibration-cutoff", help="monthly UTC cutoff with 180 export days")
    migration.add_argument("--m2-dir", type=Path, help="monthly cumulative features for GMM replay")
    migration.add_argument("--m4-dir", type=Path, help="matching M4 model evidence")
    migration.add_argument("--seed", type=int, default=argparse.SUPPRESS,
                           help="seed for the new rolling models")
    args = parser.parse_args()
    try:
        if args.command == "validate":
            result = validate(args.output_dir)
        elif args.command == "snapshot":
            result = run_snapshots(args.input_dir, args.output_dir, cutoffs=args.cutoff,
                                   monthly=args.monthly, thresholds_path=args.thresholds)
        elif args.command == "cluster":
            result = cluster(args)
        elif args.command == "evaluate":
            result = evaluate(args)
        elif args.command in ("marketing", "marketing-intelligence"):
            from customer_segmentation.marketing import MODELS, run_marketing

            settings = (json.loads(args.settings.read_text(encoding="utf-8"))
                        if args.settings is not None else {})
            result = run_marketing(args.input_dir, args.output_dir, m4_dir=args.m4_dir,
                                   models=args.model or MODELS, configuration=settings)
        elif args.command == "migrate":
            from customer_segmentation.migration import run_migration

            result = run_migration(args.input_dir, args.output_dir,
                                   calibration_cutoff=args.calibration_cutoff,
                                   m2_dir=args.m2_dir, m4_dir=args.m4_dir, seed=args.seed)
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


def cluster(args):
    from customer_segmentation.preprocessing import TransformConfig
    from customer_segmentation.segmentation import Experiment, run_segmentation

    defaults = Experiment()
    secondary = args.stability_seed
    if secondary is None:
        secondary = [(args.seed + offset) % 2**32 for offset in (1, 2)]
    experiment = Experiment(
        seeds=(args.seed, *secondary),
        cluster_counts=tuple(args.cluster_count or defaults.cluster_counts),
        algorithms=tuple(args.algorithm or defaults.algorithms),
        representations=tuple(args.representation or defaults.representations),
        sample_limit=args.sample_limit, temporal_k=args.temporal_k, threads=args.threads,
        transform=TransformConfig(
            log=not args.no_log, scale=not args.no_scale, upper_quantile=args.upper_quantile,
            correlation_limit=args.correlation_limit, min_exposure_days=args.min_exposure_days,
        ),
    )
    options = None
    if args.algorithm_options is not None:
        options = json.loads(args.algorithm_options.read_text(encoding="utf-8"))
    return run_segmentation(args.input_dir, args.output_dir, experiment,
                            train_cutoff=args.train_cutoff, options=options)


def evaluate(args):
    from customer_segmentation.m4 import Settings, fixture_settings, run_evaluation

    defaults = fixture_settings() if args.small_fixture else Settings()
    overrides = {} if args.settings is None else json.loads(args.settings.read_text(encoding="utf-8"))
    if not isinstance(overrides, dict) or overrides.keys() - asdict(defaults).keys():
        raise ValueError("expected a JSON object with supported M4 settings")
    try:
        settings = Settings(**(asdict(defaults) | overrides))
    except TypeError as exc:
        raise ValueError("invalid M4 setting types") from exc
    return run_evaluation(args.input_dir, args.output_dir, settings, train_cutoff=args.train_cutoff)


if __name__ == "__main__":
    main()
