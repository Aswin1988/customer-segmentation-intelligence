"""Explicitly build a bounded synthetic demo. The dashboard never invokes this module."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from customer_segmentation.config import ExperimentConfig
from customer_segmentation.generator import generate
from customer_segmentation.m4 import fixture_settings, run_evaluation
from customer_segmentation.marketing import run_marketing
from customer_segmentation.migration import run_migration
from customer_segmentation.pipeline import run_snapshots
from customer_segmentation.segmentation import Experiment, run_segmentation

TRAIN = "2025-10-01T00:00:00Z"


def build_demo(output_dir):
    output = Path(output_dir)
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"demo output already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".dashboard-demo-", dir=output.parent) as staging:
        bundle = Path(staging) / "bundle"
        bundle.mkdir()
        raw, m2, m3, m4, m5, m6 = (bundle / kind for kind in ("raw", "m2", "m3", "m4", "m5", "m6"))
        generate(ExperimentConfig(n_customers=100), raw)
        run_snapshots(raw, m2, monthly=True)
        run_segmentation(m2, m3, Experiment(cluster_counts=(3, 4), sample_limit=80),
                         train_cutoff=TRAIN)
        run_evaluation(m2, m4, fixture_settings(), train_cutoff=TRAIN)
        run_marketing(m2, m5, m4_dir=m4)
        run_migration(raw, m6, m2_dir=m2, m4_dir=m4)
        bundle.rename(output)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("reports/dashboard-demo"))
    args = parser.parse_args()
    try:
        print(build_demo(args.output_dir))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
