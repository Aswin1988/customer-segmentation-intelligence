# Customer Segmentation Intelligence

An educational, reproducible Python project for moving from transactional and event-level
customer data to interpretable segments and testable marketing decisions.

**Current milestone: M0 — repository foundation.** No data generator or segmentation model
has been implemented yet. All planned data will be synthetic; never use employer data,
PII, or credentials in this repository.

## Quick start

Requires Python 3.12 or 3.13. From the repository root:

```console
python -m pip install -e .
python -m customer_segmentation --customers 20000 --seed 42
python -m unittest discover -s tests -v
```

The CLI only validates and displays the planned experiment configuration at M0.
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
