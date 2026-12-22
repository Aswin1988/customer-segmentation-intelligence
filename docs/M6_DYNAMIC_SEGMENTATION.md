# M6 dynamic segmentation and migration

The monthly migration pipeline tracks two rolling RFM definitions, two independently
calibrated rolling GMMs, and an optional cumulative GMM replay. The full synthetic
benchmark reconciled all five model histories and every consecutive model-period
bridge to the underlying ledger. The cumulative GMM replay matched M4's final
cluster sizes. Final model selection remains open.

## Reproduction

Run from the repository root in PowerShell using fresh output directories. The
measured runs reused the M1.1, M2 and M4 bundles below. This reproduces those inputs
from seed 42 and then runs M6.

```powershell
$env:UV_CACHE_DIR = 'reports/uv-cache-m6'
$env:UV_PROJECT_ENVIRONMENT = 'reports/m6-env313'
uv sync --locked --python 3.13
foreach ($size in 'fixture', 'full') {
    $fixture = @()
    if ($size -eq 'fixture') { $fixture = @('--small-fixture') }
    uv run --locked python -m customer_segmentation generate @fixture --output-dir "data/synthetic/m11-final-$size"
    uv run --locked python -m customer_segmentation snapshot --input-dir "data/synthetic/m11-final-$size" --output-dir "data/processed/m2-demo-$size" --monthly
    uv run --locked python -m customer_segmentation evaluate @fixture --input-dir "data/processed/m2-demo-$size" --output-dir "reports/m4-measured-$size" --train-cutoff 2025-10-01T00:00:00Z
    Measure-Command {
        uv run --locked python -m customer_segmentation migrate --input-dir "data/synthetic/m11-final-$size" --m2-dir "data/processed/m2-demo-$size" --m4-dir "reports/m4-measured-$size" --output-dir "reports/m6-benchmark-$size" | Out-File "reports/m6-benchmark-$size.stdout.json"
    }
}
uv run --locked python -m unittest discover -s tests -v
$env:UV_PROJECT_ENVIRONMENT = 'reports/m6-env312'
uv sync --locked --python 3.12
uv run --locked python -m unittest discover -s tests -v
uv lock --check
git diff --check
```

Omit both `--m2-dir` and `--m4-dir` for rolling-only runs. An explicit
`--calibration-cutoff 2025-07-01T00:00:00Z` reproduces the default annual reference.
An alternative cutoff must be emitted by the monthly schedule and at least 180
days after the export starts. The default is the first such cutoff. An export
shorter than 180 days produces rolling features and any available descriptive signals
with empty model tables. Use `--seed` for the rolling estimators. The cumulative
replay inherits the seed and numerical thread count in M4. Use the same locked
numerical environment that produced the M4 artifacts.

## Windows and financial definitions

Monthly cutoffs are the first UTC midnight of each month following the start
through observation end, plus the observation end when it is a partial month.
The half-open window for a customer is
`[max(cutoff - window, observation_start, customer_acquisition), cutoff)`.
Acquisition must occur strictly before cutoff. A customer with no orders and no
digital activity still gets a row. Rows indicate both truncation causes independently,
the exact observed exposure, whether the window is complete, and acquisition on or
after the preceding scheduled cutoff. The first snapshot has no prior snapshot
for entry or delta calculations. Acquisition cohorts are UTC acquisition months,
including months before the export.

| Measure | Definition |
| --- | --- |
| Rolling order frequency and value | Orders created inside the lookback with latest status settled strictly before cutoff. Value sums their discounted net paise. |
| Rolling recency and AOV | Elapsed days since the most recent qualifying order creation and rolling value divided by rolling order count. Both are blank without qualifying orders. |
| Discount usage | Qualifying order count with a positive discount and its share of qualifying orders. The share is blank at zero frequency. |
| Digital activity | Distinct session IDs, resolved events and distinct UTC event dates from visible resolved events in the window. |
| Engagement frequency | Resolved sessions per 30 days of exact observed exposure. Exposure-adjusted model counts use a separate 30-day denominator floor. |
| Campaign exposure | Count of recorded exposures inside the lookback. |
| Consecutive changes | Current minus prior for rolling measures at the same customer and lookback. Any missing source observation or undefined value leaves the delta blank. |
| Cumulative recognized balance | Net paise of all currently settled orders created since export start, including orders outside the lookback. |
| Period financial journal | Gross movements in recognized net order value, grouped by settlement or refund effective time in `[prior_cutoff, cutoff)`. The first period starts at export start. |

Since the export already validates effective-dated identity, resolved activity uses
only the customer ID available at event time. An unresolved event remains unresolved
after a later link. A session straddling the boundary counts once if a visible
resolved event falls inside. Timestamps exactly at the lower bound are included.
Orders or status changes, events and exposures exactly at the cutoff take effect
in the following snapshot. A settlement can add cumulative recognized value during
a period while the order's creation is already outside the rolling window. Likewise,
an order can age out of the rolling window without a financial journal movement.
A zero-net settled order still counts as an order. Monetary totals and journal
movements are integer paise. AOV, ratios and time differences can be fractional.

## Frozen model definitions

The default reference is **2025-07-01 UTC** for both rolling lookbacks in the annual
benchmark. Each fits on its own complete exposure rows at that cutoff. The histories
begin at calibration and scoring includes all eligible customers, including partial
windows. Thresholds and estimators stay fixed and no assignments are backfilled into
pre-calibration months.

**Rolling RFM.** Fit inclusive quintile cutpoints for recent qualifying order age,
count, and net order value among the complete-window purchasers. Reuse M2's
tie scoring and neutral thresholds when there are complete observation rows without
purchases. No complete customer rows leaves the model unassigned. Apply these
ordered descriptive labels.

1. `no_window_purchase` for zero qualifying orders.
2. `lapsed_window_purchase` for recency at least half the window length, 45 or 90 days.
3. `recent_acquisition_single_order` for one order and tenure at most 30 days.
4. `high_rfm_repeat` for at least two qualifying orders with all three scores at least 4.
5. `other_repeat` for remaining customers with at least two qualifying orders.
6. `other_single_order` for remaining customers with one qualifying order.

**Rolling exposure GMM.** Fit a separate diagonal k=3 mixture for each window in
the explicitly versioned `rolling-exposure-v1` representation. The four features are
rolling orders and resolved sessions per modeled 30 days, normalized rolling recency,
and defined customer AOV in INR. Modeled exposure is capped by window, export and
tenure. The two rates have a 30-day exposure floor. Recency divides by observed
exposure floored at one day, and is 1 without a qualifying order. Preprocessing uses
training medians, 99th percentile upper caps, log1p, constant and correlated-column
filtering at absolute correlation over .90, and scaling. EM uses two starts,
0.0001 regularization and 200 maximum iterations. Fewer than three complete calibration
rows, inadequate variation or nonconvergence yields explicit unassigned membership.
Coverage and sample geometry for all, complete and partial exposure populations are
reported independently at the calibration and subsequent cutoffs. Silhouette,
Davies-Bouldin and Calinski-Harabasz use a deterministic sample capped at 750 per
scope, with missing fields where geometry is undefined. Confidence is the maximum
component posterior. Different windows have different geometries and training samples.

**Cumulative exposure GMM.** The optional replay verifies M2 and M4 checksums and
uses the original M4 chronological training cutoff, holdout permutation, fit rows,
parameters, preprocessing, and cumulative exposure representation. The fitted
preprocessing and final cluster sizes are checked against M4, and the candidate
must pass the default M5 gate. When the supplied GMM fails that gate its eligible
customers are explicitly unassigned, with reasons in the manifest. When it passes,
every modeled cutoff uses the unchanged estimator and verified cumulative M2 rows.
In the benchmark, the cumulative history begins at its October 1 training cutoff.
Monthly M2 customer IDs and cumulative recognized paise are checked against the raw
rolling projection during replay. Refitting separately by month would change the
meaning of component IDs. Each model version instead uses its frozen label space.

## Transitions, cohorts and revenue

A model-period connects the union of eligible customers in two adjacent modeled
snapshots. `absent` means outside the population at that endpoint. `unassigned`
means inside the population with no available assignment. Population exits are
supported by the transition logic, although the export has cumulative acquisition
and no exits. Count matrices include zero cells across the configured segment
inventory and both special states. Divide cells by their origin total for row
probabilities. A zero origin total leaves probabilities blank. Same-segment
retention is the diagonal probability for an actual segment, with all starting
members in the denominator, including those who later exit. Segment profiles also
show entries from and exits to other membership states and separate additions
from and exits to the absent state. Cohort migration uses observed cells and
normalizes within the acquisition-month and origin segment. Component IDs are
nominal and valid only inside the model version for a given bundle.

Each model's population and cumulative recognized revenue reconcile at every cutoff.
For each customer and aggregated transition cell

```text
period_journal_net = period_settled_paise - period_refunded_paise
closing_recognized = opening_recognized + period_journal_net - exit_balance_removed
```

Entrants start with a zero opening balance. A population exit removes its remaining
balance from the reported population and leaves underlying settlements and refunds
separate. Each cell classifies the customer population as existing, entrant or exit.
Revenue grouped by segment change describes association only. Movement from one
segment to another does not create or reverse journal entries.

## Behavioral signals

Signals describe consecutive snapshot observations independently of model labels.
For historical signals the scope is the export to date. Qualifying settlement
events are historical milestones and remain observed after a later refund.
The latest order date used for dormancy and reactivation is the creation date of
the latest historically settled order, distinct from rolling recency based on
currently settled orders. A customer can trigger several signals in one period.

| Signal | Trigger |
| --- | --- |
| First purchase activation | Observed historical settlements cross from zero to at least one. |
| Repeat purchase | Observed historical settlements cross from fewer than two to at least two. |
| Declining frequency | The customer's windows at both cutoffs are complete for the same lookback, prior qualifying order count is at least two and the current count falls by at least half. |
| Declining engagement | The same complete-window and 50% decline rule on resolved sessions. |
| Dormancy onset | Time since latest historically settled order creation reaches at least 90 days and the preceding snapshot was below the threshold or lacked an observed purchase. |
| Reactivation | Preceding snapshot was dormant, the customer gains a settlement and the latest historically settled order was created on or after the preceding cutoff with current age below 90 days. |

The first snapshot is an opening baseline. The warnings cover subsequent periods.
Activity before the export is unobserved. Changing exposure, rolling expiry,
refunds and incomplete identity can change measured activity without a change
in customer intent. Warning rows are descriptive flags with no validated churn
probability or causal marketing interpretation.

## Measured results

Windows, Python 3.13.15, one thread per fit and the locked project dependencies.
The benchmark timed the M6 CLI against prepared input bundles. Peak process
working set was read with the Windows process memory counters after execution.
All 55 tests, including the 49 existing tests, passed on Python 3.12.12 and
3.13.15. The dependency lock and Git whitespace checks passed.

| Measure | Fixture | Full |
| --- | ---: | ---: |
| Cutoffs | 12 | 12 |
| Final eligible customers | 100 | 20,000 |
| Final cumulative recognized revenue, paise | 200,031,065 | 40,928,469,975 |
| Rolling rows across both lookbacks | 2,008 | 414,668 |
| Customer segment history rows | 2,950 | 595,845 |
| Transition count cells | 1,143 | 1,143 |
| Acquisition cohort cells | 1,807 | 11,333 |
| Revenue bridge cells | 286 | 556 |
| Triggered warning rows | 288 | 60,146 |
| SVG files | 20 | 20 |
| Approximate output size | 1.71 MiB | 166.31 MiB |
| Elapsed time | 3.50 s | 60.68 s |
| Peak working set | 122.89 MiB | 513.55 MiB |

An output audit independently verified all 27 model-period bridges per benchmark,
the population-normalized probabilities for each nonempty origin row, the monthly
balances against M2, each CSV checksum and the SVG document structure.

The July 1 calibration used 74 and 61 complete fixture customers for 90 and 180
days, respectively. The full calibration used 15,565 and 14,118. At the full final
cutoff 18,552 and 17,141 customers had complete exposure. The fixture's cumulative
GMM failed the M5 screen and produced explicit unassigned history. Its rolling
90-day fit had an empty final component. The full rolling fits converged, assigned
every customer and populated all three components. The final all-customer rolling
silhouettes were .345 and .327 for 90 and 180 days. These values describe
different rolling representations.

| Full final model | Final cluster counts in component-ID order | Dec-to-Jan same-cluster retention in component-ID order |
| --- | --- | --- |
| 90-day rolling GMM | 8,516, 8,393, 3,091 | 90.2%, 84.8%, 49.8% |
| 180-day rolling GMM | 4,747, 8,592, 6,661 | 66.9%, 86.2%, 88.1% |
| Cumulative GMM | 9,348, 4,618, 6,034 | 91.1%, 89.3%, 81.4% |

The 90-day RFM label for no qualifying window purchase covered 8,393 customers
with 4,069,562,620 paise in cumulative recognized balances. The corresponding
180-day label covered 6,661 customers with 1,765,817,195 paise. Across the full
series, warnings included 11,358 first observed activations, 11,833 second
settlement crossings, 9,307 dormancy onsets and 5,080 reactivations. These are
flag counts across cutoff pairs, not unique people across the series.

The last full month added 473 customers. In the cumulative replay, 19,527 existing
customers carried the opening balance. The table aggregates cell-level flows across
segments in integer paise.

| Population | Customers | Opening | Settlements | Refunds | Closing |
| --- | ---: | ---: | ---: | ---: | ---: |
| Existing | 19,527 | 35,160,497,325 | 5,873,793,455 | 175,144,710 | 40,859,146,070 |
| Entrants | 473 | 0 | 70,350,405 | 1,026,500 | 69,323,905 |
| Total | 20,000 | 35,160,497,325 | 5,944,143,860 | 176,171,210 | 40,928,469,975 |

## Artifacts and limitations

| Output | Contents |
| --- | --- |
| `rolling_customer_features.csv` | Point-in-time 90- and 180-day feature values, exposure flags, deltas and distinct financial measures |
| `customer_segment_history.csv` | One versioned assignment per eligible customer and modeled cutoff |
| `segment_transition_counts.csv`, `segment_transition_probabilities.csv` | Complete ordered transition grids and origin-normalized probabilities |
| `monthly_segment_profiles.csv` | Population, revenue, rolling summaries, confidence and segment entries, exits and retention |
| `acquisition_cohort_migration.csv` | Observed cells by acquisition month with within-cohort origin denominators |
| `revenue_migration.csv` | Population-classified integer-paise bridge by observed transition cell |
| `behavioral_warning_signals.csv` | Triggered descriptive signals and their evidence |
| `rolling_model_evaluation.csv` | Rolling coverage and geometry by complete or partial exposure |
| `visualizations/` | One set per modeled version with monthly heatmaps, population trend, latest-pair Sankey and monthly stacked cumulative revenue |
| `manifest.json` | Input fingerprints, effective methods, model cutoffs, per-month ledger totals, output checksums, sizes and row counts |

The pipeline stages outputs atomically and rejects existing output directories.
The generated reports and datasets stay in Git-ignored directories. Validation
indexes the source session records, and feature projection retains resolved
event and campaign indexes, the order ledger, and adjacent rolling snapshots.
The full run therefore uses more memory than the cumulative comparison alone.
The monthly series overlaps history across cutoffs. Partial-window assignment
can reflect exposure length even with rate adjustment. There is one synthetic
seed, one rolling calibration date, no attrition in the generated acquisition
population, and no independent evidence for predictive or commercial effects.
