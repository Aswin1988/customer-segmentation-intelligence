# Customer Segmentation Intelligence

An educational, reproducible Python project for moving from transactional and event-level
customer data to interpretable segments and testable marketing decisions.

**Current milestone: M1.1 (point-in-time transaction history).** All data is fictional.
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

## Design

- Baseline: rule-based segmentation and RFM with explicit time windows.
- Models: K-Means, Gaussian mixtures, hierarchical clustering, density-based approaches.
- Evaluation: silhouette, Davies–Bouldin, stability under seed/resampling, population coverage,
  business interpretability and out-of-time validation.
- Intelligence: profiles, migration, targeting hypotheses and experiment design.
- Application: Streamlit explorer only after verified analysis.

See [roadmap](docs/ROADMAP.md), [data contract](docs/DATA_CONTRACT.md) and
[architecture and safeguards](docs/ARCHITECTURE.md).

This project is not a credit eligibility or underwriting system. Marketing actions
are hypotheses to validate in controlled experiments, not proven causal benefits.
