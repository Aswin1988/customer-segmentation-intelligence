# Architecture

Data generator -> validation -> point-in-time feature snapshots -> rule baseline ->
preprocessing and unsupervised models -> evaluation -> profiling and migration -> dashboard.

M0 includes only the reusable experiment config and CLI. Extend src/customer_segmentation
with generator, features, models, evaluation and intelligence packages as each milestone begins.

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
