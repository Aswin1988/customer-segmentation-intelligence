# Architecture

Data generator -> validation -> point-in-time feature snapshots -> rule baseline ->
preprocessing and unsupervised models -> evaluation -> profiling and migration -> dashboard.

M0 provides the experiment configuration and CLI. M1 adds the generator, CSV schemas, and
bundle validator under src/customer_segmentation. M1.1 adds an effective-dated order history
and a cutoff projection for order status and recognized value. Monthly audits reconcile the
projection with the signed settlement and refund journal. M2 projects cumulative features
from the validated bundle at exclusive cutoffs and applies one reusable set of RFM cutpoints
and ordered segment rules. M2 reconciles customer balances against the signed journal and
segment totals before publishing the CSV bundle. M3 verifies the M2 feature and RFM
inputs, creates independent fitted discovery and temporal preprocessing pipelines,
fits six clustering algorithms, and stages metrics, reconciled profiles and PCA
artifacts in a reproducibility bundle. The clustering CLI keeps experiment orchestration
in `segmentation.py`, feature transformations in `preprocessing.py`, model construction
in `modeling.py` and scores and profiles in `evaluation.py`.

M4 adds held-out and temporal candidate evidence. M5 verifies and replays that
evidence for business profiles and experiment design. M6 starts from the validated
synthetic export. `rolling.py` projects event-time activity and the order lifecycle,
and independently reconciles signed journal movements to recognized balances.
`migration_models.py` fits the two rolling specifications at one declared
calibration cutoff and applies them unchanged from then on. The optional cumulative
GMM uses the M4/M5 replay path and verified M2 features. `migration_metrics.py`
reconciles model histories and consecutive UTC periods. `migration.py` streams
CSV outputs and stages them with aggregate SVGs and a deterministic manifest.

M7 adds a read-only Streamlit dashboard under `src/customer_segmentation/dashboard/` with
entry point `app/streamlit_app.py`. The dashboard never invokes the analytical pipeline on
interaction or startup. `dashboard/data.py` verifies bundle manifest schema versions, SHA-256
checksums, sizes, headers, and cross-bundle lineage before serving cached, column-projected
CSV slices. `dashboard/analytics.py` performs integer-paise balance and bridge reconciliation
plus calibration-cutoff filtering. `dashboard/marketing_pages.py` calls M5's
`ExperimentDesign` and `Scenario` directly for sample-size and break-even calculations.
`dashboard_demo.py` is an explicit, separate command for generating a bounded 100-customer
local demo bundle under `reports/dashboard-demo`.

## Reproducibility and evaluation

- Use seeded independent random generators and a reproducible data manifest.
- Split by as-of time for temporal validation; fit preprocessing on discovery data only.
- Compare models on consistent populations and feature sets. Report cluster sizes, noise,
  runtime, stability and sensitivity to preprocessing and hyperparameters.
- Do not assume six segments, or maximize silhouette without business checks.
- Use PCA/UMAP for visualization, not as automatic evidence that clusters are meaningful.
- Address GMM uncertainty, density-based noise, and lack of native out-of-sample assignment
  for some clustering methods explicitly before deployment.
- Evaluate marketing hypotheses with holdouts; avoid claiming causal gains from profiles.
- Protect customer privacy and do not use segments for eligibility, employment or lending.

## Decisions intentionally deferred

ML/data dependencies will be added and locked in M1/M3 when actually used. License and public
release require owner approval. No external services, agents, credentials or real data needed.
