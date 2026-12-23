# Packaged Deployment Fixture

This directory contains **only** the owner-approved, bounded **100-customer** synthetic
deployment fixture under `deployment/demo-bundle/`, generated with seed `42` via:

```console
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 uv run --locked python -m customer_segmentation.dashboard_demo --output-dir deployment/demo-bundle
```

- All records are fictional synthetic data with no PII, employer data, or credentials.
- Every bundle (`raw`, `m2`, `m3`, `m4`, `m5`, `m6`) carries a SHA-256 `manifest.json`
  verified by `customer_segmentation.dashboard.data` before display.
- All full 20,000-customer datasets, intermediate outputs, local reports, and virtual
  environments remain strictly Git-ignored under `data/`, `reports/`, and `.venv/`.
