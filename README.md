# Customer Segmentation Intelligence

A reproducible, manifest-verified Python framework and read-only Streamlit dashboard for
turning transactional and event-level customer data into interpretable segments, migration
diagnostics, and testable marketing experiments.

**Release target: `v1.0.0` (M8 Release Readiness).** All data is fictional and synthetically
generated. Never use employer data, real customer PII, or credentials in this repository.

## Business problem

Retail and digital teams often struggle to connect raw orders, refunds, anonymous web
events, and campaign exposures to reliable customer segments. Naive pipelines leak future
order statuses or backfilled identity links into history, hide non-purchasers and
unassigned customers, treat clustering labels as stable across time, or claim causal lift
without controlled experiments.

This project demonstrates a disciplined end-to-end alternative on deterministic synthetic
data: strict point-in-time accounting in integer INR paise, side-by-side rule and ML
segmentation with explicit stability/drift gating, reconciled monthly migration bridges,
and an assumption-driven experiment planner that surfaces when an audience is too small to
power a test.

## Architecture

```mermaid
flowchart LR
    M1["M1/M1.1 Generator & Validator (schema 2.0)"] --> M2["M2 Point-in-Time Features & RFM"]
    M2 --> M3["M3 6 Clustering Benchmarks"]
    M2 --> M4["M4 Stability, Drift & Ablation"]
    M4 --> M5["M5 Eligibility, Profiles & Experiment Design"]
    M2 --> M5
    M1 --> M6["M6 Rolling 90/180d & Migration Bridges"]
    M2 --> M6
    M4 --> M6
    M1 --> M7["M7 Read-Only Streamlit Dashboard (10 views)"]
    M2 --> M7
    M3 --> M7
    M4 --> M7
    M5 --> M7
    M6 --> M7
```

- **Strict artifact contracts:** Every stage emits UTF-8 LF CSVs plus a `manifest.json`
  with schema version, row counts, byte sizes, and SHA-256 checksums.
- **Read-only presentation layer:** `app/streamlit_app.py` verifies manifests, checksums,
  headers, and cross-bundle lineage before serving cached, column-projected CSV slices. It
  never reruns the analytical pipeline on page interaction or startup.
- **Reproducibility:** Primary locked dependencies in `uv.lock` (natively supported and
  prioritized by Streamlit Community Cloud), `requirements.txt` exported for pip-only
  environments, Python `3.12`/`3.13`, seeded RNG streams, and CI across Windows and Ubuntu.

## Key capabilities

- **Synthetic temporal lifecycle (M1/M1.1):** Deterministic generation and validation of
  customers, orders, effective-dated status transitions (`created → settled → refunded` or
  `created → cancelled`), event-time identity links, digital sessions, and campaign
  exposures.
- **Point-in-time features & RFM (M2):** Exclusive UTC cutoffs preserving zero-purchase
  customers, missing recency, anonymous events, exact integer-paise balances, and frozen
  quintile RFM rules.
- **ML segmentation & comparison (M3):** Train-only preprocessing (`log1p`, quantile cap,
  correlation pruning, scaling) across K-Means, MiniBatch K-Means, GMM, Agglomerative Ward,
  DBSCAN, and HDBSCAN with explicit `noise` (`-1`) and `unassigned` (`-2`) tracking.
- **Stability, drift & Pareto screening (M4):** Multi-seed, bootstrap, and subsample ARI
  and NMI; Hungarian label alignment; chronological cohort drift (PSI, Jensen–Shannon
  divergence, centroid shift); feature ablation; and Pareto comparison.
- **Marketing intelligence & experiment planning (M5):** Reconciled profiles, eligibility
  gating, audience-overlap warnings, two-sided binary sample-size estimation, and
  break-even order economics (`ExperimentDesign`, `Scenario`).
- **Dynamic migration & financial bridges (M6):** Frozen 90- and 180-day rolling models,
  cumulative GMM replay, `absent`/`unassigned` transition matrices, cohort migration,
  descriptive warning signals, and reconciled opening/settlement/refund/closing bridges.
- **Interactive Streamlit dashboard (M7/M8):** Ten verified views, single-read manifest
  hashing, single-pass CSV checksum/header checks, path-redacted error messages, disabled
  telemetry, and explicit synthetic-data and non-causal notices.

## Mathematical methods

- **Exact revenue accounting:** Order net value in integer paise is
  `net = gross - discount`. Recognized balance sums currently settled orders strictly
  before the UTC cutoff. Period bridges satisfy:
  `period_journal_net = period_settled - period_refunded` and
  `closing = opening + period_journal_net - exit_balance_removed`.
- **Internal separation:** Euclidean silhouette (higher better), Davies–Bouldin (lower
  better), and Calinski–Harabasz (higher better) evaluated on inliers in the transformed
  feature space (excluding noise and unassigned rows).
- **Partition agreement & stability:** Adjusted Rand Index (ARI), arithmetic-mean
  normalized mutual information (NMI), and cluster-level Jaccard after Hungarian
  maximum-overlap assignment.
- **Distribution drift:** Feature Population Stability Index
  `PSI = sum((q - p) * ln(q / p))` and base-2 Jensen–Shannon divergence with `0.5`
  per-bin pseudo-count smoothing (preserving explicit missingness buckets).
- **Experiment power & economics:** Equal-arm two-sided normal approximation for binary
  conversion lift (`ExperimentDesign.per_arm()`), plus incremental revenue, contact and
  incentive cost, contribution after costs, ROI, and break-even response
  (`Scenario.simulate()`).

## Full benchmark results (20,000 synthetic customers, seed 42)

| Milestone | Highlight | Key measured values |
| --- | --- | --- |
| **M1/M1.1** | Schema 2.0 synthetic export | 20,000 customers, 1,174,095+ rows across lifecycle tables, deterministic SHA-256 manifest |
| **M2** | Final cutoff `2026-01-01T00:00:00Z` | 20,000 eligible customers, `₹409,284,699.75` (`40,928,469,975` paise), 15,382 purchasers, 59.4% resolved engagement |
| **M3** | Exposure discovery (k=4 reference) | K-Means k=4: silhouette `0.377`, DB `1.047`, CH `762.4`, coverage `100%`, seed ARI `1.000` (`0.127 s` fit) |
| **M4** | Temporal & resampling shortlist | 33.93 s / 146.92 MiB peak. GMM k=3 passed all default gates (ref sil `0.246`, bootstrap ARI `0.990`, subsample ARI `0.995`, min share `8.27%`). K-Means k=4 had highest ref sil (`0.367`) but min cohort share `1.92%` (< 3% screen) |
| **M5** | Eligibility & marketing replay | Reconciled `40,928,469,975` paise across `rfm`, `exposure/kmeans/k4` (exploratory), and `exposure/gmm/k3` (eligible candidate; `18,973` / `20,000` targetable) |
| **M6** | 12 monthly cutoffs & 27 bridges | 60.68 s / 513.55 MiB peak (166.31 MiB output). All 27 model-period bridges reconciled: Dec→Jan existing `35,160,497,325` + net `5,698,648,745` + entrants `69,323,905` = `40,928,469,975` paise |
| **M7** | Dashboard (20,000-customer bundle) | First verified load `4.402 s`, cached page median `0.005 s`–`0.243 s`, peak working set `263.10 MiB` |

Full methodology and tables are in [M1](docs/M1_DATA_GENERATION.md),
[M1.1](docs/M1_1_VALIDATION.md), [M2](docs/M2_FEATURE_ENGINEERING.md),
[M2 RFM](docs/M2_RFM_SEGMENTATION.md), [M3](docs/M3_ML_SEGMENTATION.md),
[M4](docs/M4_MODEL_EVALUATION.md), [M5](docs/M5_MARKETING_INTELLIGENCE.md),
[M6](docs/M6_DYNAMIC_SEGMENTATION.md), and [M7](docs/M7_INTERACTIVE_DASHBOARD.md).

## Dashboard screenshots

Authentic captures from the live Streamlit app against the bounded 100-customer demo
(`1440×1000` desktop, `390×844` mobile):

| Executive Overview | Customer Migration |
| --- | --- |
| ![Executive Overview](docs/assets/m7-executive-overview.png) | ![Customer Migration](docs/assets/m7-customer-migration.png) |

| RFM Segmentation | Machine Learning Segmentation |
| --- | --- |
| ![RFM Segmentation](docs/assets/m7-rfm-segmentation.png) | ![Machine Learning Segmentation](docs/assets/m7-ml-segmentation.png) |

| Model Evaluation | Marketing Intelligence |
| --- | --- |
| ![Model Evaluation](docs/assets/m7-model-evaluation.png) | ![Marketing Intelligence](docs/assets/m7-marketing-intelligence.png) |

| Experiment Planner | Mobile Executive Overview |
| --- | --- |
| ![Experiment Planner](docs/assets/m7-experiment-planner.png) | ![Mobile Executive Overview](docs/assets/m7-mobile-overview.png) |


## Live Interactive Demo

Explore the Customer Segmentation Intelligence dashboard
without installing Python or downloading any datasets.

**[Launch the live application](https://customer-segmentation-intelligence-lab.streamlit.app/)**

The interactive dashboard includes:

- Executive customer intelligence overview
- RFM and machine learning segmentation
- Model stability and evaluation
- Customer migration analysis
- Marketing campaign opportunities
- Experiment planning and scenario analysis
- Individual customer exploration

The hosted demo uses 100 synthetic customers.
The full 20,000-customer benchmark is reproducible locally.


## Installation and execution

Requires **Python 3.12 or 3.13** and [`uv`](https://docs.astral.sh/uv/).

```console
git clone https://github.com/Aswin1988/customer-segmentation-intelligence.git
cd customer-segmentation-intelligence
uv sync --locked
```

### Launch the interactive dashboard (packaged 100-customer demo)

The repository includes an approved, bounded 100-customer synthetic demo fixture at
`deployment/demo-bundle/` (`3.70 MiB`, SHA-256 verified), so the dashboard opens directly
with working data on a clean checkout — no separate generation command or startup training
is required:

```console
uv sync --locked
uv run --locked streamlit run app/streamlit_app.py
```

To rebuild a fresh local demo under `reports/dashboard-demo/` or point at custom verified
report directories (such as a full 20,000-customer run), run `dashboard_demo` or set
`CSI_DASHBOARD_CONFIG` to a JSON catalog file. See
[docs/M8_DEPLOYMENT.md](docs/M8_DEPLOYMENT.md) for Streamlit Community Cloud deployment
(`uv.lock` primary, `requirements.txt` for pip-only hosts) and fixture provenance.

### Run the full M1–M6 analytical pipeline

```console
uv run --locked python -m customer_segmentation generate --output-dir data/synthetic/m1
uv run --locked python -m customer_segmentation validate --output-dir data/synthetic/m1
uv run --locked python -m customer_segmentation snapshot --input-dir data/synthetic/m1 --output-dir data/processed/m2 --monthly
uv run --locked python -m customer_segmentation cluster --input-dir data/processed/m2 --output-dir reports/m3 --train-cutoff 2025-10-01T00:00:00Z
uv run --locked python -m customer_segmentation evaluate --input-dir data/processed/m2 --output-dir reports/m4 --train-cutoff 2025-10-01T00:00:00Z
uv run --locked python -m customer_segmentation marketing --input-dir data/processed/m2 --m4-dir reports/m4 --output-dir reports/m5
uv run --locked python -m customer_segmentation migrate --input-dir data/synthetic/m1 --m2-dir data/processed/m2 --m4-dir reports/m4 --output-dir reports/m6
```

### Verification

```console
uv run --locked python -m unittest discover -s tests -v
uv lock --check
git diff --check
```

## Limitations

- **Synthetic data only:** All customers, orders, events, and exposures are generated from
  seeded distributions; results do not describe real consumers or validate causal ROI.
- **No underwriting or eligibility use:** This repository is not a credit, lending,
  employment, or eligibility system.
- **Retrospective evaluation:** Cumulative model eligibility and the January 2026
  snapshot were explored iteratively; real deployment requires untouched out-of-time
  validation.
- **No audience-overlap export:** M5 bundles report per-opportunity eligible counts
  without customer-level membership lists.
- **License:** Released under the [MIT License](LICENSE) (`Copyright (c) 2026 Aswini Kumar Palo`).
- **Hosted demo fixture:** Only the approved 100-customer synthetic fixture under `deployment/demo-bundle/` (`3.70 MiB`) is packaged; full 20,000-customer datasets and local reports remain Git-ignored. See [docs/M8_DEPLOYMENT.md](docs/M8_DEPLOYMENT.md).

## Documentation index

- [Roadmap and acceptance gates](docs/ROADMAP.md)
- [Data contract](docs/DATA_CONTRACT.md)
- [Architecture and safeguards](docs/ARCHITECTURE.md)
- [M7 interactive dashboard guide](docs/M7_INTERACTIVE_DASHBOARD.md)
- [M8 deployment and release readiness](docs/M8_DEPLOYMENT.md)
- [Changelog](CHANGELOG.md)

## Citation

Machine-readable citation metadata is provided in [CITATION.cff](CITATION.cff):

```bibtex
@software{customer_segmentation_intelligence,
  title   = {Customer Segmentation Intelligence},
  author  = {Aswini Kumar Palo},
  version = {1.0.0},
  year    = {2026},
  url     = {https://github.com/Aswin1988/customer-segmentation-intelligence}
}
```
