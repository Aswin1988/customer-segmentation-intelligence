# M3 unsupervised customer segmentation

M3 compares six clustering algorithms on synthetic M2 customer snapshots. K-Means is
the reference. The full run covered 20,000 eligible customers and reconciled to
40,928,469,975 paise of recognized revenue for every candidate. The exposure-adjusted
four-cluster K-Means reference combined full coverage, near-identical assignments across
three seeds and similar internal scores at the chronological holdout. The choice of
cluster count remains open because the three internal indices favor different counts.

## Modeling inputs and exposure

The allowlist is ordered as shown. The cumulative and exposure representations use the
same four behaviors. Each feature is in modeling units before any fitted transformation.

| M2 source | Cumulative representation | Exposure representation |
| --- | --- | --- |
| `observed_frequency` | Current settled orders since export start | Settled orders per modeled 30 days |
| `resolved_sessions` | Cumulative resolved sessions | Resolved sessions per modeled 30 days |
| `observed_recency_days` | Elapsed days since latest qualifying order | Recency divided by observed exposure, floored at one day in the denominator |
| `observed_aov_paise` | Customer AOV in INR | Customer AOV in INR |

Observed exposure is the lesser of tenure and elapsed days from export start to cutoff.
Rate denominators default to at least 30 days to temper extreme estimates for recent
acquisitions. Older pre-export activity remains left-censored. Cutoff and tenure only
determine the exposure adjustment and the censoring proxy for raw recency. Customer
IDs and timestamps serve as keys or exposure bookkeeping. RFM scores, RFM labels and
latent generator archetypes never enter the modeling matrix. Frequency represents
purchase volume, AOV represents ticket size, and recency represents timing. Total
spend would reintroduce frequency through frequency × AOV. Duplicate order counts,
category totals, event counts, active days and activity flags are also excluded.
Monetary revenue is preserved in reporting in integer paise.

Observed zeros in counts and defined zero-net AOVs stay zero. For a customer without a
qualifying purchase, cumulative recency uses the observed exposure as a censoring proxy
and normalized recency takes 1. This encodes no observed purchase during available
exposure. Undefined customer AOV and other missing modeled numeric values use the
training-defined median, with a zero fallback when the entire training column is missing.
The original blanks remain intact in M2 and raw profile means exclude them.

Each fit estimates upper caps at the 99th percentile of defined training values,
applies `log1p` to compress long tails, removes constant columns, prunes later columns
with absolute Pearson correlation greater than 0.90 against a retained column, and
standardizes using learned means and standard deviations. All four columns survived
pruning in the full benchmark. Quantile clipping, correlation threshold, exposure
floor, log transform and scaling are configurable. Preprocessing and PCA are fitted
separately for discovery and temporal evaluation. The latter applies its earlier
transforms unchanged to the final snapshot.

## Models and evaluation

Discovery fits on the final snapshot. The first seed determines both model initialization
and a uniform sample of 1,500 customers after sorting the final population by customer
ID. Every candidate uses that same sample for internal scores. K-Means, MiniBatch
K-Means and GMM fit the full snapshot. Hierarchical and density fits use only the sample,
which is capped at 3,000 by the CLI. A 1,500 × 1,500 dense float64 matrix is approximately
17 MiB before estimator workspace. DBSCAN can use quadratic memory for broad
neighborhoods and therefore uses the same cap. [scikit-learn DBSCAN reference](https://scikit-learn.org/stable/modules/generated/sklearn.cluster.DBSCAN.html)

| Algorithm | Discovery grid | New snapshot assignment |
| --- | --- | --- |
| K-Means | k=2–10, ten initializations | Native nearest-center prediction |
| MiniBatch K-Means | k=2–10, five initializations, batch size 1,024 | Native nearest-center prediction |
| Gaussian Mixture | k=2–10, full covariance, two initializations, covariance regularization 0.0001 | Native maximum-posterior component and posterior probabilities |
| Agglomerative | k=2–10, Ward linkage with Euclidean distance | Separate strategy required, such as a validated nearest-centroid surrogate |
| DBSCAN | Minimum neighborhood 5 or 10, epsilon at the 70th or 90th percentile of the corresponding neighbor radius, counting self | Separate strategy required, such as a validated radius rule against fitted core points with explicit noise and tie rules |
| HDBSCAN | Minimum cluster size 1%, 3% or 5% of the fit sample, rounded with a floor of 5, crossed with minimum neighborhood 5 or 10 | Separate strategy required, such as a separately evaluated assignment implementation that can reject points |

The DBSCAN quantiles probe stricter and broader radii on the actual transformed sample.
The HDBSCAN grid varies minimum group size separately from local density smoothing,
deduplicating coincident sizes for small samples. The implementation uses scikit-learn
HDBSCAN, whose minimum neighborhood convention includes the point itself. No surrogate
assignment is implemented for the three sample-only models. [scikit-learn HDBSCAN reference](https://scikit-learn.org/stable/modules/generated/sklearn.cluster.HDBSCAN.html)

Temporal models use a fixed k=4 specified independently of discovery performance. The
benchmark fits on October 1, 2025 and predicts at January 1, 2026, both at midnight UTC.
The training population is 18,497, and the final population includes 1,503 additional
customers. If the CLI receives a single snapshot, it runs discovery only. With multiple
populated cutoffs and no explicit training cutoff, it uses the earlier middle cutoff.

Silhouette (higher), Davies–Bouldin (lower) and Calinski–Harabasz (higher) use Euclidean
geometry in the transformed feature space and require at least two inlier clusters and fewer
clusters than inlier customers. Undefined metrics are blank. For density fits,
noise is excluded from all three metrics and denoted by `-1`. Customers outside a
sample-only fit are unassigned and denoted by `-2`. Noise percentage uses the scored
population, including noise, as its denominator. Coverage uses the entire eligible
snapshot. `reference_*` compares K-Means k=4 on the exact candidate inliers within the
same stage and representation. If k=4 is unavailable in the configured grid, the closest
configured count is used, preferring the lower count on ties. Compare indices within
the same feature space and population. Changing representation changes the geometry.

Training time records the first seed's estimator fit. Each native candidate is also
fitted with seeds 43 and 44 by default. Pairwise ARI on the fixed evaluation sample
compares labels independent of cluster numbering. Seed ARI measures initialization
sensitivity. The other algorithms are deterministic on the fixed fit sample and have
blank seed ARI. Resampling, month-to-month label alignment and broader validation are
future work. GMM AIC and BIC use training rows and are comparable only for models fit
to the same data and transformation. GMM uncertainty means one minus the largest
component posterior. It measures ambiguity under the fitted mixture.

RFM counts in each cluster and ARI against M2 labels are descriptive. Agreement reflects
shared purchase signals and differences in digital engagement and exposure adjustment.
PCA is fitted in the corresponding training feature space and projected on evaluation
rows. The two components explain 67.8% of cumulative and 67.6% of exposure discovery
variance. Use the plots to inspect geometry and overlap.

## Full benchmark results

The table shows each algorithm at k=4 where applicable and one illustrative setting
per density algorithm for exposure discovery. The complete sweep has 98 rows across
both stages and representations.

| Exposure discovery | Inliers in metric sample | Silhouette | Davies–Bouldin | Calinski–Harabasz | Coverage | Mean seed ARI | Fit s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| K-Means k=4 | 1,500 | 0.377 | 1.047 | 762.4 | 100% | 1.000 | 0.127 |
| MiniBatch k=4 | 1,500 | 0.376 | 1.057 | 760.4 | 100% | 0.821 | 0.014 |
| GMM k=4 | 1,500 | 0.231 | 1.803 | 378.7 | 100% | 0.685 | 0.313 |
| Agglomerative k=4 | 1,500 | 0.330 | 1.208 | 636.8 | 7.50% | | 0.044 |
| DBSCAN m=5, q=0.90 | 1,413 | 0.264 | 0.814 | 20.8 | 7.07% | | 0.008 |
| HDBSCAN minimum size=45, m=10 | 707 | 0.549 | 0.804 | 1,038.4 | 3.54% | | 0.021 |

DBSCAN flagged 5.8% of its fit sample as noise in that setting. Its matched K-Means
silhouette was 0.377. The illustrated HDBSCAN setting flagged 52.9% of its fit sample
as noise. Its matched K-Means silhouette was 0.524. Three DBSCAN runs across the two
representations produced only one cluster. The 18,500 customers outside each sample-only
fit are tracked independently of noise, so revenue and population remain reconciled.

Exposure K-Means favored k=3 by silhouette, k=7 by Davies–Bouldin and k=6 by
Calinski–Harabasz. The corresponding cumulative choices were k=3, k=10 and k=2.
Exposure K-Means at k=4 had stronger values on all three discovery indices in its own
space than cumulative k=4 (0.344, 1.088, 708.2). Its chronological scores were
0.374, 1.045 and 736.4, with mean seed ARI 0.999. Cumulative chronological K-Means
scored 0.323, 1.025 and 638.8 with mean seed ARI 0.996. Chronological exposure MiniBatch
and GMM at k=4 yielded silhouettes of 0.334 and 0.232 and mean seed ARIs of 0.632 and
0.994, respectively. MiniBatch cut fit time substantially and showed greater seed
sensitivity. K-Means k=4 remains the reference for subsequent analysis.

Exposure GMM k=4 had training AIC 37,945.6 and BIC 38,411.9. Its mean and 90th
percentile uncertainty were 0.040 and 0.139 in discovery and 0.110 and 0.376 in
chronological evaluation. Both information criteria favored k=10 within exposure
discovery and k=9 within cumulative discovery. Exposure GMM's internal indices
favored k=2. Point masses from structural zeros and the censored recency proxy affect
the plausibility of Gaussian components and help explain why density fit and
geometric separation favor different candidates.

### Exposure discovery K-Means profiles at k=4

Cluster IDs are local to this fit. Rates are means of customer-level adjusted rates.
The RFM column shows the most common rule segment.

| Cluster | Customers | Recognized paise | Orders per 30 days | Sessions per 30 days | Order-weighted AOV (INR) | Most common RFM segment |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 0 | 5,076 | 10,208,796,550 | 0.45 | 2.07 | 4,176 | Loyal customers (3,031) |
| 1 | 6,815 | 2,038,707,995 | 0.07 | 0.46 | 4,637 | Non-purchasers (4,481) |
| 2 | 6,781 | 28,270,744,155 | 1.01 | 0.26 | 4,102 | Loyal customers (4,015) |
| 3 | 1,328 | 410,221,275 | 0.25 | 0.61 | 1,633 | Loyal customers (385) |
| Total | 20,000 | 40,928,469,975 | | | | |

Clusters 0 and 2 both contain many M2 Loyal customers, with substantially different
digital session and order rates. Cluster 3 has lower ticket size and a mixed RFM
distribution. Cluster 1 includes 1,489 Dormant customers alongside 4,481 of the 4,618
Non-purchasers. Exposure and cumulative k=4 RFM ARIs were 0.331 and 0.315. The synthetic
generator, resolved-identity coverage and amount of observed history shape these
patterns. The chronological split uses overlapping customer populations and cumulative
windows, so it measures future-snapshot assignment for this export. It provides no
evidence of causal impact or generalization to another dataset.

## Reproduction and outputs

Run from the repository root in PowerShell. Use fresh directories for each generation,
snapshot and cluster command. The benchmark reused the monthly M2 bundles reproduced
by the generation and snapshot commands below.

```powershell
$env:UV_CACHE_DIR = 'reports/uv-cache-m3'
uv sync --locked --python 3.13
uv run --locked python -m unittest discover -s tests -v
uv lock --check
git diff --check
uv run --locked python -m customer_segmentation generate --small-fixture --output-dir data/synthetic/m11-final-fixture
uv run --locked python -m customer_segmentation generate --output-dir data/synthetic/m11-final-full
uv run --locked python -m customer_segmentation snapshot --input-dir data/synthetic/m11-final-fixture --output-dir data/processed/m2-demo-fixture --monthly
uv run --locked python -m customer_segmentation snapshot --input-dir data/synthetic/m11-final-full --output-dir data/processed/m2-demo-full --monthly
uv run --locked python -m customer_segmentation cluster --input-dir data/processed/m2-demo-fixture --output-dir reports/m3-fixture-verified --train-cutoff 2025-10-01T00:00:00Z
uv run --locked python -m customer_segmentation cluster --input-dir data/processed/m2-demo-full --output-dir reports/m3-full --train-cutoff 2025-10-01T00:00:00Z
$env:UV_PROJECT_ENVIRONMENT = '.venv/verify312'
uv sync --locked --python 3.12
uv run --locked --python 3.12 python -m unittest discover -s tests -v
```

Use repeatable `--algorithm`, `--representation`, `--cluster-count` and
`--stability-seed` to restrict the sweep. Use `--seed` for the primary fit and common
sample, `--temporal-k` for the chronological demonstration and `--algorithm-options`
with a JSON object such as `{"gmm":{"covariance_type":"diag"},"dbscan":{"eps":0.2,"min_samples":8}}`.
Run `cluster --help` for the transform and resource settings.

| Output | Contents |
| --- | --- |
| `model_metrics.csv` | Fit settings and runtime, metrics on the common sample or its inlier subset, coverage, cluster-size JSON, paired K-Means metrics, GMM uncertainty and seed ARI |
| `cluster_assignments.csv` | One row per candidate per evaluation customer, including noise and unassigned, with M2 label and optional GMM posterior |
| `cluster_profiles.csv` | Counts, recognized revenue, order totals, weighted AOV, raw and pre-transform modeling feature means, and M2 label counts by cluster or assignment status |
| `pca_projections.csv` and `pca_*.svg` | Per-customer PCA coordinates and sample plots colored by the K-Means reference |
| `preprocessing_metadata.json` | Per-stage fit cutoff, input columns, fitted caps, medians, scaling parameters, retained/dropped columns and PCA variance |
| `manifest.json` | Experiment configuration, seeds, input and output checksums, package versions, numerical backends and elapsed time |

The locked dependencies use NumPy for arrays and numerical transforms, scikit-learn
for the six estimators, scores and PCA, and threadpoolctl to keep BLAS and OpenMP within
the experiment's thread limit. There is no model serialization. Results can be
reproduced from the bundle and manifest. Seeded results are expected to repeat within
the same pinned environment. Timings and numerical backend differences can vary.

The Windows benchmark used Python 3.13.15, one numerical thread and seeds 42, 43 and 44.
All 30 tests passed on Python 3.12.12 and 3.13.15, including the 25 pre-M3 tests.
`uv lock --check` and `git diff --check` passed.
The fixture completed in 4.09 s across 90 candidates and 9,000 assignments. The full
run completed in 100.05 s across 98 candidates and 1,960,000 assignments, including
data checks, seed reruns, metrics, profiles and output hashing. The largest process
peak working set observed during polling was about 219 MiB. Output artifacts totaled
175.7 MB, of which 167.8 MB were assignments. All benchmark assignments were checked
against profile counts. Outputs live under Git-ignored `reports/`, and generated
inputs live under Git-ignored `data/synthetic/` and `data/processed/`.
