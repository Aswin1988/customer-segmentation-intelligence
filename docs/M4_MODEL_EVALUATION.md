# M4 model evaluation and stability

M4 compares nine models with native prediction and three descriptive benchmarks on
synthetic monthly snapshots. The benchmark trains at **2025-10-01 00:00 UTC** and
evaluates the November, December and January cutoffs. The January 1, 2026 snapshot
was already examined in M3 and is labeled exploratory. These diagnostics support a
shortlist for review. A final model or cluster count remains open.

## Candidate and reference design

The native shortlist uses exposure-adjusted K-Means at k=3 through 7, MiniBatch K-Means at
k=3 and 5, and diagonal-covariance Gaussian mixtures at k=3 and 5. Diagonal mixtures
limit covariance parameters and computation. Each K-Means fit uses ten internal
initializations, MiniBatch uses five with batches of 1,024, and GMM uses two with
regularization 0.0001 and at most 200 EM iterations. Initialization repetitions vary
the estimator seed independently of these internal restarts. GMM convergence and mean
one-minus-maximum posterior on the reference set are reported.

The earlier snapshot is sorted by customer ID and split with one seeded permutation.
A uniform reference sample is removed first, then the fit pool is sampled and capped.
The full run reserves 1,000 customers from the 18,497 eligible on October 1, fits on
12,000, and leaves 5,497 outside both sets. All native candidates use this split.
The default reference fraction is 20%, subject to the reference cap and retaining
at least seven eligible fit rows. Initialization reruns use the same fit pool and
seeds 42–46. Bootstrap runs sample the entire fit-pool size with replacement.
Subsample runs draw 80% without replacement. Both use independent seeded sampling
streams and fix the model seed at 42. Every resample refits the imputation, clipping,
correlation filter and scaling, including multiplicities for bootstrap rows. Every
comparison predicts the same reference customers, who are outside every fit. This
separate reference set avoids comparing runs on different out-of-bag populations.

Agglomerative Ward, DBSCAN and HDBSCAN use fitted labels on a bounded subset of the
reference population, transformed by preprocessing fitted on the training pool.
DBSCAN uses five neighbors including self and the 90th percentile of their radii.
HDBSCAN uses five minimum samples and a minimum cluster size of 3%, floored at five
for the benchmark populations. Coverage for these rows uses the whole October
snapshot and separates noise from rows outside the fitted subset. Native comparison
coverage uses its prediction population, the October reference. The descriptive
benchmarks are absent from temporal, resampling and Pareto comparisons.

## Stability and label alignment

ARI and arithmetic-mean-normalized NMI compare partitions on customers assigned by
both runs. Initialization uses every seed pair. Bootstrap and subsample scores
compare each refit to the fixed base fit. For cluster-level Jaccard, every alternate
run is aligned to the base reference partition so its cluster summaries have a
consistent meaning. The Hungarian assignment maximizes total shared membership
across the contingency table. Zero-overlap matches are discarded. The alignment
CSV lists clusters with no positive match and includes expected cluster IDs with
zero membership. Each side's unmatched count is its actual population minus the
overlap with the matched cluster. Unassigned customers are counted separately and
excluded from the overlap matrix. The cross-candidate alignments expose splits and
merges when k differs. Their matched overlap is descriptive and leaves residual
members visible.

A Jaccard score uses overlap divided by union. A populated unmatched cluster gets
zero, and a zero union is undefined. ARI and NMI are undefined with fewer than two
jointly assigned clusters on either side or if every jointly assigned row is a
singleton on either side. This avoids turning trivial partitions into evidence of
stability. Summaries give valid and total counts, mean, median, population standard
deviation and the 5th and 95th percentiles, using linear interpolation. The
percentiles describe the observed runs. Seed pairs share fits and the resampling
runs share a reference set, so confidence intervals would require a different design.

## Chronological diagnostics

Each native model applies the October preprocessing and estimator unchanged to
later rows. Its labels already share the October label space. Neither alignment
nor a fresh fit is used for the monthly predictions. Membership in the entire
October snapshot defines the previously observed cohort, including customers
excluded from the October fit and reference samples. All remaining eligible
customers were acquired after the training snapshot's exclusive cutoff. Each month
reports both cohorts and the total, with full-population coverage and cluster
shares. Euclidean silhouette, Davies–Bouldin and Calinski–Harabasz use the
deterministic capped sample within each population, excluding unassigned and noise.
They are blank when the sample has fewer than two assigned clusters or as many
clusters as assigned rows. Empty cohorts have blank coverage and drift.

Segment drift compares the label distribution to the October fitted population's
predictions. It reports shares and share changes by component plus an unassigned
bucket. Centroid drift is the Euclidean displacement between empirical assigned
means in the shared transformed space. It is undefined when a cluster has no
members on either side. Feature drift uses the four pre-imputation, pre-clipping
modeling columns. This preserves shifts in values above the caps and in undefined
AOV. Bins use deduplicated October fit quantiles with open outer tails and a
separate missing bucket. A cut at the observed minimum moves one representable
float higher to distinguish the minimum mass from larger observations. A constant
training feature uses bins for values below, equal to, or above the constant.
A wholly undefined training column uses finite and missing buckets.

PSI is sum((q - p) × ln(q / p)). Jensen–Shannon divergence uses base-2 logarithms
and is the square of the Jensen–Shannon distance. Before normalization both
distributions receive 0.5 pseudo-count per bin by default, including empty and
missing bins. An empty population has undefined divergence before smoothing.
With unequal cohort sizes, the same pseudo-count has a larger effect on the
smaller cohort. Both later cohorts use the same October fit reference because
newly acquired customers have no observations in that reference. Cohort drift
therefore includes the effects of different tenures, acquisition mix and
seasonal activity.

## Feature sensitivity

Every native candidate is replayed on the fixed October split with cumulative
features, each of the four modeling features omitted in turn, 95th percentile
clipping, scaling disabled, and 7- and 60-day minimum exposure floors. These
variants learn their own preprocessing and model. Omitting a feature removes it
from the fitted geometry before filtering. The M3 zero-purchase rules still
determine whether recency is censored and AOV is undefined. Comparisons use ARI,
NMI and aligned Jaccard in addition to the variant's own geometry metrics.

The digital-resolution stress case uses the frozen base model and masks positive
session counts for a seeded approximately 25% subset of October reference rows
with resolved activity. This is a missing-attribution stress test. Session
availability and customer engagement are confounded in the export. The stress
case cannot recover unidentified activity or estimate its real frequency.
Cumulative and exposure-adjusted columns represent the same behavioral variables.
No additional correlated behavior columns, rule-based RFM labels or generator
archetypes enter the matrices or act as ground truth.

## Selection framework

The comparison table reports separation, seed and resampling agreement, temporal
separation and drift, coverage, smallest configured cluster share, elapsed fit
cost and original-unit behavior profiles. Missing expected clusters contribute a
zero size where the population exists. The descriptive profiles show mean orders
and resolved sessions per 30 modeled days, exposure-normalized recency and
customer AOV in INR. Defined AOVs alone contribute to the AOV mean. GMM
posteriors give an additional interpretation aid for overlapping components.

The default review thresholds are 95% coverage in the reference and every
nonempty temporal cohort, 3% minimum cluster share in the reference and every
nonempty temporal cohort, and mean bootstrap and subsample ARI of at least 0.75.
These are configurable screening criteria, chosen to surface thin or unstable
clusters. The thresholds still need business validation. Failed and undefined checks are
listed individually. A cohort with undefined silhouette is counted and excluded
from a complete Pareto result.

The Pareto frontier is computed separately from the screening criteria. Complete,
converged native candidates maximize reference silhouette, both resampling mean
ARIs, worst temporal-cohort silhouette, both coverage measures and both
minimum cluster shares. They minimize worst temporal-cohort segment JS divergence
and measured estimator fit seconds. A candidate is dominated only when another
candidate is at least as good on every axis and strictly better on at least one.
Fit time is a single observed measurement and can affect the frontier on reruns.
Davies–Bouldin, Calinski–Harabasz, seed variability, centroid and feature drift,
and the behavioral profiles are additional review evidence.

## Measured results

Windows, Python 3.13.15, seed 42 and one numerical thread. The 100-customer fixture
took **2.57 s** with a **121.05 MiB** peak process working set. The 20,000-customer
benchmark took **33.93 s** with a **146.92 MiB** peak and produced 657,186 bytes
across the eight artifacts. The evaluator's elapsed time includes checks, analysis,
CSV writing and hashing. Peak working set comes from the Windows process memory
counters. Both Python 3.12.12 and 3.13.15 passed all 41 tests, including the 30
existing tests, with the locked dependencies. The lock and Git whitespace checks
passed locally. Hosted CI remains to be run.

### Native shortlist

All nine models assigned 100% of their reference and temporal populations. The
minimum share shown is the smallest cluster across all nonempty temporal cohorts.
The worst temporal silhouette and maximum segment JS may come from different cohorts.

| Candidate | Reference silhouette | Seed ARI | Bootstrap ARI | Subsample ARI | Worst temporal silhouette | Max segment JS | Minimum share | Fit s | Pareto |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| K-Means k=3 | .344 | .814 | .534 | .534 | .328 | .134 | 2.31% | .059 | Yes |
| K-Means k=4 | .367 | .988 | .967 | .992 | .362 | .145 | 1.92% | .079 | Yes |
| K-Means k=5 | .350 | .994 | .976 | .926 | .359 | .165 | 1.15% | .066 | Yes |
| K-Means k=6 | .361 | .995 | .972 | .985 | .360 | .194 | 0.96% | .121 | Yes |
| K-Means k=7 | .356 | .975 | .948 | .945 | .350 | .197 | 0.77% | .198 | |
| MiniBatch k=3 | .349 | .719 | .739 | .690 | .321 | .113 | 3.85% | .011 | Yes |
| MiniBatch k=5 | .327 | .596 | .595 | .566 | .305 | .217 | 0.38% | .018 | |
| GMM k=3 | .246 | .997 | .990 | .995 | .229 | .184 | 8.27% | .068 | Yes |
| GMM k=5 | .233 | .971 | .968 | .966 | .195 | .261 | 0.00% | .134 | |

K-Means k=4 had the strongest reference silhouette. Its bootstrap ARI ranged
from .929 to .989 at the 5th and 95th percentiles, with mean NMI .951. Its four
October fit profiles included a low-ticket cluster (mean customer AOV INR 1,488),
a higher-order cluster (0.87 orders and 0.30 resolved sessions per 30 days),
a more digitally active cluster (1.80 sessions and 0.28 orders per 30 days),
and a low-order, high-normalized-recency cluster. Profile keys retain the M2
source column names. The modeled AOV scale is INR and the two counts are
30-day exposure-adjusted rates.

K-Means k=5 was stronger on mean bootstrap ARI, and k=6 had the lowest reference
Davies–Bouldin index, 1.023. All K-Means candidates fell below the 3% minimum
share in at least one later cohort. MiniBatch k=3 was the fastest fit and had
the lowest worst-cohort segment JS. Its bootstrap and subsample ARIs fell
below the default .75 threshold. GMM k=3 was the sole candidate satisfying
all default screens. Its October fit contained a component entirely composed
of non-purchasers and two purchaser groups with mean monthly order rates of
0.26 and 0.86. Mean reference posterior uncertainty was .057. Its larger
minimum cohort share and strong resampling ARI came with weaker Euclidean
separation than the K-Means candidates. GMM k=5 had an empty configured component
in at least one later cohort.

On the 750-row descriptive fit subset, Ward assigned all 750 customers at
silhouette .320. DBSCAN assigned 709, flagged 41 as noise and produced one
inlier cluster, leaving silhouette undefined. HDBSCAN assigned 320, flagged
430 as noise and had silhouette .562 on the assigned subset. That score
describes 42.7% of the sample and 1.73% of the October population.

### Chronological behavior and feature sensitivity

The later snapshots included 18,497 previously observed customers throughout and
520, 1,030 and 1,503 newly acquired customers, respectively. Using K-Means k=4
to illustrate the cohort metrics, the November newly acquired cohort had
silhouette .814 and segment JS .145, with a maximum centroid shift of 2.177.
The previously observed cohort had silhouette .370, segment JS .0034 and
maximum centroid shift .198. The strong separation of new customers coexisted
with a substantially different segment mix. By January, segment JS was .0112
for the previously observed cohort and .0256 for the newly acquired cohort.
January order-rate PSI was .704 and 1.629, respectively, with feature JS .054
and .179. January resolved-session PSI was .061 and .888, respectively.

For K-Means k=4, cumulative features gave ARI .476 versus the exposure baseline.
Clipping at the 95th percentile gave .947 and disabling scaling gave .789.
The 7- and 60-day exposure floors gave 1.000 and .983. K-Means k=3 was more
sensitive to both exposure floors, with ARI .534 and .523. Omitting frequency,
sessions, recency and AOV from k=4 gave ARI .743, .470, .529 and .619,
respectively. Omitting sessions raised silhouette from .367 to .474 in the
new feature space, while changing the partition substantially. Masking resolved
sessions for 151 of 1,000 reference customers lowered k=4 assignment agreement
to ARI .863. These results show how exposure definitions and identity resolution
can affect segment membership.

## Limitations

The evaluation covers one synthetic generator seed, one training origin and
three overlapping later months. Cumulative windows and repeat customers share
history. The newly acquired cohort is smaller and has shorter exposure.
Generator seasonality, left-censored histories and identity availability affect
the scores and drift. The sensitivity runs vary one input or assumption at a
time and use the October reference. Interaction effects and performance on a
separate synthetic export or a truly untouched future window remain unmeasured.
The chronological results measure assignment robustness under these conditions.
Evaluation of real-world usefulness would require independent data and business
validation.

## Reproduction

From the repository root in PowerShell, choose fresh output directories. The
recorded benchmark reused the validated M2 monthly bundles reproduced below.

```powershell
$env:UV_CACHE_DIR = 'reports/uv-cache-m4'
$env:UV_PROJECT_ENVIRONMENT = 'reports/m4-env313'
uv sync --locked --python 3.13
uv run --locked --python 3.13 python -m unittest discover -s tests -v
uv run --locked --python 3.13 python -m customer_segmentation generate --small-fixture --output-dir data/synthetic/m11-final-fixture
uv run --locked --python 3.13 python -m customer_segmentation generate --output-dir data/synthetic/m11-final-full
uv run --locked --python 3.13 python -m customer_segmentation snapshot --input-dir data/synthetic/m11-final-fixture --output-dir data/processed/m2-demo-fixture --monthly
uv run --locked --python 3.13 python -m customer_segmentation snapshot --input-dir data/synthetic/m11-final-full --output-dir data/processed/m2-demo-full --monthly
uv run --locked --python 3.13 python -m customer_segmentation evaluate --input-dir data/processed/m2-demo-fixture --output-dir reports/m4-measured-fixture --train-cutoff 2025-10-01T00:00:00Z --small-fixture
uv run --locked --python 3.13 python -m customer_segmentation evaluate --input-dir data/processed/m2-demo-full --output-dir reports/m4-measured-full --train-cutoff 2025-10-01T00:00:00Z
$env:UV_PROJECT_ENVIRONMENT = 'reports/m4-env312'
uv sync --locked --python 3.12
uv run --locked --python 3.12 python -m unittest discover -s tests -v
uv lock --check
git diff --check
```

Use `--settings PATH` with a JSON object, for example
`{"bootstrap_repetitions": 12, "subsample_repetitions": 12, "min_cluster_share": 0.05}`.
All setting names and effective defaults are recorded in the manifest. The fixture
uses three seed fits, three bootstrap and three subsample repetitions, and caps
of 100 training rows, 40 reference rows, 80 silhouette rows and 60 sample-fit rows.
The full defaults use five seed fits, eight bootstrap and eight subsample runs, and
caps of 12,000 training rows, 1,000 reference customers and 750 rows per silhouette
or descriptive fit. The CLI defaults to the earlier middle populated cutoff if
`--train-cutoff` is omitted. Keep generated outputs under ignored directories.

| Output | Contents |
| --- | --- |
| `stability_metrics.csv` | Initialization seed pairs, base-relative cluster Jaccard and summaries |
| `bootstrap_metrics.csv` | Bootstrap and subsampling runs, sample multiplicities summarized by fit and unique row counts, and metric summaries |
| `temporal_metrics.csv` | Frozen-model metrics for each later cutoff and cohort |
| `cluster_alignment.csv` | Maximum-overlap alignment, cluster memberships and residual counts by comparison |
| `drift_metrics.csv` | Segment and feature distributions, training cutpoints, shares and centroid displacement |
| `feature_ablation.csv` | Sensitivity splits, variant scores and agreement versus base |
| `model_comparison.csv` | Native comparison with Pareto flags, thresholds and sample-only benchmark rows |
| `manifest.json` | Split size, input and output checksums, settings, fitted preprocessing, dependency versions and elapsed time |

M4 verifies the M2 feature-table checksum and selected snapshot counts and revenue.
It reads the feature table in cutoff order and fits with a bounded subset. Pairwise
silhouette distances and descriptive clustering stay inside their hard caps of
3,000 rows. Authoritative population counts and cohort predictions use every
eligible row. The manifest and comparison timings vary by run. Deterministic
metrics are expected to reproduce in the same locked numerical environment.
