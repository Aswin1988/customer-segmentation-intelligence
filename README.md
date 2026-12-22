# Customer Segmentation Intelligence

An educational, reproducible Python project for moving from transactional and event-level
customer data to interpretable segments and testable marketing decisions.

**Current milestone: M7 (interactive Streamlit dashboard).** All data is fictional.
Never use employer data, PII, or credentials in this repository.

## Quick start

Requires Python 3.12 or 3.13. From the repository root:

```console
python -m pip install -e .
python -m customer_segmentation --customers 20000 --seed 42
python -m unittest discover -s tests -v
```

With no subcommand, the CLI displays the original M0 configuration. To generate and validate
a 100-customer fixture:

```console
python -m customer_segmentation generate --small-fixture
python -m customer_segmentation validate
```

The default output is data/synthetic/m1. Choose a new directory with --output-dir for another run.
See [M1 data generation](docs/M1_DATA_GENERATION.md) for the full run, schema and validation report.
Optional uv workflow: `uv sync` and `uv run python -m unittest discover -s tests -v`.

Build monthly feature snapshots and RFM segments from the generated bundle:

```console
python -m customer_segmentation snapshot --monthly
```

The snapshot command writes to `data/processed/m2` by default. See the
[M2 feature report](docs/M2_FEATURE_ENGINEERING.md) and [RFM rules](docs/M2_RFM_SEGMENTATION.md)
for cutoff options, threshold reuse and validation results.

Compare the six clustering algorithms on the final snapshot and run a chronological
evaluation for models with native prediction:

```console
python -m customer_segmentation cluster --train-cutoff 2025-10-01T00:00:00Z
```

The cluster command writes to `reports/m3` by default. See the
[M3 implementation report](docs/M3_ML_SEGMENTATION.md) for the modeling inputs, metrics,
profile interpretation and benchmark reproduction commands.

Evaluate the M4 shortlist on the monthly snapshots:

```console
python -m customer_segmentation evaluate --train-cutoff 2025-10-01T00:00:00Z
```

Use `--small-fixture` with the 100-customer input. The evaluation writes to `reports/m4`.
See the [M4 evaluation report](docs/M4_MODEL_EVALUATION.md) for the stability tests,
temporal diagnostics, and model trade-offs.

Build reconciled profiles, opportunities, experiment plans and scenario analyses
using the matching M4 evidence bundle.

```console
python -m customer_segmentation marketing --m4-dir reports/m4
```

Use `--model rfm` for a rules-only run. The command writes to `reports/m5` by
default. See the [M5 marketing intelligence report](docs/M5_MARKETING_INTELLIGENCE.md)
for eligibility decisions, benchmark results and experiment assumptions.

Build monthly 90- and 180-day features, frozen rolling models, transition and
revenue bridges, warnings, and static charts. Supply matching M2 and M4 bundles
to include the cumulative GMM replay.

```console
python -m customer_segmentation migrate --input-dir data/synthetic/m1 --m2-dir data/processed/m2 --m4-dir reports/m4
```

The default output is `reports/m6`. The fixture and full benchmarks, calibration
options and artifact definitions are in the [M6 report](docs/M6_DYNAMIC_SEGMENTATION.md).

### Interactive dashboard (M7)

Prepare the bounded 100-customer demo bundle explicitly (the dashboard never generates data
or runs the analytical pipeline on startup), then launch the Streamlit app:

```console
uv sync --locked
uv run --locked python -m customer_segmentation.dashboard_demo
uv run --locked streamlit run app/streamlit_app.py
```

The dashboard reads verified M1–M6 manifests across ten pages (Executive Overview, Data
Explorer and Quality, RFM Segmentation, Machine Learning Segmentation, Model Evaluation,
Customer Migration, Marketing Intelligence, Experiment Planner, Customer Explorer, and
Methodology and Documentation). Supply a custom catalog JSON via `CSI_DASHBOARD_CONFIG` to
point at alternate verified report directories. See the
[M7 interactive dashboard guide](docs/M7_INTERACTIVE_DASHBOARD.md) for architecture,
screenshots, benchmarks, validation results, and deployment prerequisites.

## Design

- Baseline: rule-based segmentation and RFM with explicit time windows.
- Models: K-Means, Gaussian mixtures, hierarchical clustering, density-based approaches.
- Evaluation: silhouette, Davies–Bouldin, stability under seed/resampling, population coverage,
  business interpretability and out-of-time validation.
- Intelligence: profiles, migration, targeting hypotheses and experiment design.
- Application: read-only Streamlit explorer over verified manifests and cached CSV slices.

See [roadmap](docs/ROADMAP.md), [data contract](docs/DATA_CONTRACT.md) and
[architecture and safeguards](docs/ARCHITECTURE.md).

This project is not a credit eligibility or underwriting system. Marketing actions
are hypotheses to validate in controlled experiments, not proven causal benefits.
