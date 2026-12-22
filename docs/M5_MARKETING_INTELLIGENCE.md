# M5 marketing intelligence

M5 uses the final M2 snapshot to profile three alternative partitions of the same
synthetic customers. RFM is the rule-based baseline. Exposure-adjusted diagonal GMM
k=3 passed the full benchmark's eligibility gate. Exposure-adjusted K-Means k=4
remains an exploratory benchmark because its smallest cluster held 1.92% of the
November newly acquired cohort, below the 3% screen. Final model selection is open.

## Reproduction

From the repository root in PowerShell. Choose fresh output directories. The recorded
M5 benchmarks reused the seed-42 M2 and M4 bundles produced by these commands.
The fixture uses 100 customers and the full generator defaults to 20,000.

```powershell
$env:UV_CACHE_DIR = 'reports/uv-cache-m5'
$env:UV_PROJECT_ENVIRONMENT = 'reports/m5-env313'
uv sync --locked --python 3.13
foreach ($size in 'fixture', 'full') {
    $fixture = @()
    if ($size -eq 'fixture') { $fixture = @('--small-fixture') }
    uv run --locked python -m customer_segmentation generate @fixture --output-dir "data/synthetic/m5-$size"
    uv run --locked python -m customer_segmentation snapshot --input-dir "data/synthetic/m5-$size" --output-dir "data/processed/m2-demo-$size" --monthly
    uv run --locked python -m customer_segmentation evaluate @fixture --input-dir "data/processed/m2-demo-$size" --output-dir "reports/m4-measured-$size" --train-cutoff 2025-10-01T00:00:00Z
    Measure-Command {
        uv run --locked python -m customer_segmentation marketing --input-dir "data/processed/m2-demo-$size" --m4-dir "reports/m4-measured-$size" --output-dir "reports/m5-validated-$size" | Out-File "reports/m5-validated-$size.stdout.json"
    }
}
uv run --locked python -m unittest discover -s tests -v
uv lock --check
git diff --check
```

All models run by default. Repeat `--model` to select among `rfm`,
`exposure/kmeans/k4` and `exposure/gmm/k3`. RFM-only runs accept a single
populated snapshot and omit `--m4-dir`. The CLI accepts `marketing-intelligence`
as an alias. `--settings PATH` accepts a JSON object. For example

```json
{
  "screen": {"min_coverage_pct": 95, "min_cluster_share": 0.03, "min_resample_ari": 0.75, "min_valid_run_share": 1},
  "rules": {"min_gap": 0.05, "min_audience": 1, "lapsed_days": 90, "activation_tenure_days": 30, "min_posterior": 0.6},
  "experiment": {"baseline": 0.05, "mde": 0.02, "alpha": 0.05, "power": 0.8, "seed": 42},
  "scenarios": {
    "low": {"incremental_response": -0.01, "incentive_cost_paise": 5000},
    "base": {"incremental_response": 0.02, "incentive_cost_paise": 5000},
    "high": {"incremental_response": 0.04, "incentive_cost_paise": 5000}
  }
}
```

Unspecified coverage, cluster share and resampling ARI thresholds inherit M4's
effective settings. All other settings use the defaults described here. Scenario
overrides apply independently by case. Check the generated manifest for effective values.

## Replay and eligibility

M5 checks the M2 feature and RFM tables, key sets, customer counts and journal revenue.
ML requires a matching M4 manifest and checksums for its comparison, stability,
bootstrap and temporal tables. The original training cutoff, feature transform,
holdout permutation, fit and reference caps, model parameters and seed come from
the verified M4 configuration. M5 obtains parameters from the same M4 shortlist and
checks that they match the manifest. The replay verifies the recorded split and fitted
preprocessing metadata, applies native prediction at the final cutoff, and checks the
resulting cluster sizes against M4. The final-cutoff rows supply profiles and predictions
with frozen transformations. The January 2026 cutoff was explored in M3, so the
full run has no untouched confirmation set.

The gate requires a successful recorded and replayed fit, established GMM convergence,
defined reference geometry and adequate reference and final prediction coverage.
Every recorded later cutoff must have all three cohort rows. Each nonempty cohort
requires defined separation metrics, coverage, minimum cluster share, segment PSI,
segment Jensen-Shannon divergence and maximum available centroid shift. Empty cohorts
are exempt from metric checks. The expected cohort counts use M2's cumulative
acquisition population. Valid initialization runs require all prior pairwise ARIs.
Valid bootstrap and subsample runs require base-relative ARI. Each check requires a
successful refit and full reference pairing. By default all expected runs must be
valid, and the mean valid bootstrap and subsample ARI must reach .75. Default
coverage and minimum cluster share are 95% and 3%. Eligibility JSON retains original
M4 screening failures and M5 check-specific values and reasons. Exploratory
benchmark opportunities retain their model status in the planning and scenario
tables. Unassigned customers remain in the reconciliation and are excluded from
opportunity audiences.

## Profiles and observed evidence

A profile represents one populated model and segment at the final cutoff. Population
and revenue shares divide by the entire eligible snapshot, including any unassigned
customers. Recognized revenue uses exact cumulative net paise from orders settled
as of the cutoff. Pending, cancelled and fully refunded orders contribute zero.
Segment AOV divides total recognized revenue by settled orders. Customer-level AOV
distributions give each purchaser equal weight.

Feature distributions present defined and missing counts, missing share, mean,
variance, minimum, maximum and linearly interpolated 25th, 50th, 75th and 90th
percentiles. They include the overall distribution and the segment's difference
from its mean. Observed zero counts stay in the denominator. Undefined recency,
AOV, intervals and similar features stay missing as defined by M2. Category affinity
includes settled-order mix and the share of purchasers with a qualifying order in
each category. Campaign exposure includes counts, channel counts, recency and reach.
The comparison's differentiation measure is descriptive eta squared, between-segment
sum of squares divided by total sum of squares, over assigned customers with a
defined feature. It is undefined at zero variance. Revenue-share HHI sums squared
assigned segment revenue shares against eligible revenue.

Resolved-event counts describe only identity links available at event time. An
unresolved event has no attributable segment. Zero resolved sessions can reflect
missing identity or observed inactivity. The GMM reports the distribution of one
minus the maximum component posterior. Its planning audience uses posterior at
least .60 by default. Posterior ambiguity describes the fitted mixture and has
no empirical calibration to campaign outcomes. RFM and K-Means have no posterior
in this workflow.

Labels come from the largest configured positive behavioral rate gap meeting the
minimum audience count and gap, with lexical tie-breaking. Eligible label evidence
includes the activation, recency, single-order, identity, repeat, discount and
category-concentration measures below. Profiles may share a label or have mixed
observed behavior. The score uses percentage-point differences against the overall
population with the matching denominator. Every reported hypothesis is a proposed
intervention outcome. Purchases in one category or with a discount establish
observed behavior only.

| Opportunity | Supporting rate and denominator | Example KPI |
| --- | --- | --- |
| Activation | Zero qualifying purchases and tenure at least 30 days, among all customers | First settled order incidence |
| Retention | Last qualifying order at least 90 days ago, among purchasers | Settled purchase incidence |
| Repeat purchase | Exactly one qualifying order, among purchasers whose last order was under 90 days ago | Second settled order incidence |
| Digital journey | Zero resolved sessions, among all customers | Resolved-session incidence after assignment to an account-linking flow |
| Cross-sell | One observed category and no qualifying orders in the proposed category, among recent purchasers | First settled order incidence in that category |
| Product personalization | Over half of qualifying orders in the proposed category, among recent purchasers | Settled order incidence in that category |
| Discount optimization | Over half of qualifying orders discounted, among purchasers | Contribution per randomized customer |

Repeat-purchaser share for interpretation uses customers with at least two orders
among purchasers. An opportunity has a segment rate at least five percentage points
above its all-population benchmark by default and at least one qualifying customer
after assignment filters. Within each category opportunity family, the largest
rate gap wins, then larger eligible audience, then lexical order. Purchasers and
non-purchasers are disjoint for activation and repeat purchase. Retention uses
lapsed purchasers while repeat purchase uses recent purchasers. Cross-sell and
personalization require opposing observations for the same category. The retention
test uses a reminder without an incentive. Campaign exposure is descriptive and
does not enter these predicates or estimate responsiveness.

## Experiment plans

Use the customer as the randomization unit, with one assignment per customer in a
selected experiment. Plans use concurrent equal treatment and control arms, a
30-day follow-up, and intention-to-treat analysis. The planner samples without
replacement from sorted unique identifiers using a fixed seed namespaced by model,
segment, opportunity and category. Output preserves the randomized arm sizes and
an allocation digest when the modeled audience suffices. The utility
`randomize_customers` returns the actual separate arms for an input list. An unknown
or empty audience produces `audience_unavailable`. A known undersized audience
produces `insufficient_audience`. Candidate plans are alternatives, with potentially
overlapping customers across models and interventions. Select one or explicitly
block overlaps before simultaneous experiments. M5 executed no campaigns.

For baseline p0, absolute MDE d, p1 = p0 + d and pbar = (p0 + p1) / 2, use the
following equal-arm normal approximation without continuity correction.

```text
per_arm = ceil((
    z(1 - alpha/2) * sqrt(2 * pbar * (1 - pbar))
  + z(power) * sqrt(p0 * (1 - p0) + p1 * (1 - p1))
)^2 / d^2)
total_required = 2 * per_arm
```

The default is 5% baseline response, +2 percentage points MDE, 5% two-sided alpha
and 80% power. This requires 2,213 customers per arm. Baseline and target rates are
assumptions and should be specified for the chosen endpoint. The binary approximation
assumes independent outcomes, no attrition or interference, a fixed sample, and one
test without multiplicity adjustment. The discount plan uses settlement incidence
for the power proxy. Powering the contribution KPI itself requires a contribution
variance estimate and a suitable design. Contact permissions, channel reach and
inventory are unavailable in this export, so sample feasibility is conditional.

## Scenario simulator

Each scenario uses the measured audience size and hypothetical contact cost,
response rates, order value, contribution margin and incremental incentive cost.
Money outputs are in INR paise. With audience N, contact cost C, baseline response
p, absolute assumed change d, order value V, contribution margin m and additional
incentive cost I per **treatment conversion**, the formulas are

```text
incremental_conversions = N * d
incremental_revenue = N * d * V
marketing_cost = N * (C + (p + d) * I)
contribution_after_costs = incremental_revenue * m - marketing_cost
ROI = contribution_after_costs / marketing_cost
break_even_d = (C + p * I) / (V * m - I)
```

The incremental incentive spend includes conversions that could have occurred at
baseline. Break-even reports zero when starting costs are zero and the starting
contribution is already zero. With positive starting costs and a nonpositive net
contribution per added conversion, break-even is undefined. Feasibility checks the
probability ceiling. ROI is undefined at zero marketing cost, and break-even is
undefined for an empty audience. The model assumes one order per incremental
conversion, a constant margin before the added incentive, and a uniform cost per
contact. For a noncommercial KPI such as resolved sessions, d still represents
incremental order response and would require separate evidence. Default low, base,
and high changes are 0, 2 and 4 percentage points. All share 5% baseline response,
INR 4,000 order value, 30% margin, INR 10 contact cost and zero incentive. These
are sensitivity calculations with assumed inputs. They provide no forecast or
demonstrated causal effect.

## Measured results

Windows, Python 3.13.15, locked project dependencies and one M4 numerical thread.
Both runs evaluated the January 1, 2026 UTC cutoff using ML fits from October 1,
2025 UTC. The fixture trained on 74 rows with 19 reference customers. The full
run trained on 12,000 rows with 1,000 reference customers and 5,497 unused training-
snapshot rows. All three partitions reconciled on both benchmarks.

| Benchmark | Customers per model | Recognized revenue per model, paise | Profile rows | Opportunities and plans | Scenario rows |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fixture | 100 | 200,031,065 | 13 | 30 | 90 |
| Full | 20,000 | 40,928,469,975 | 14 | 31 | 93 |

Both ML models were exploratory on the fixture. The November newly acquired cohort
had undefined geometry scores and a missing configured cluster for both models.
Additional small GMM cohorts had missing components. All expected resampling
runs were valid on both benchmarks. The full GMM bootstrap/subsample ARIs were
.990/.995 and the K-Means values were .967/.992. The fixture took 2.30 seconds
and the full run 6.10 seconds, measured for the M5 CLI against existing inputs.
Peak memory was unmeasured. All 49 tests passed, including the 41 existing tests.
The dependency lock and Git whitespace checks passed locally.

| Full run model | Observed segment sizes | Largest revenue share | Revenue HHI | Candidate audience after assignment filter | Opportunities | Sample feasible |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| RFM | 112, 956, 1,732, 2,043, 3,077, 4,618, 7,462 | 51.92% | .412 | 20,000 | 13 | 0 |
| K-Means k=4 | 1,282, 7,547, 5,489, 5,682 in cluster order | 74.98% | .604 | 20,000 | 12 | 0 |
| Diagonal GMM k=3 | 9,348, 4,618, 6,034 in cluster order | 87.34% | .779 | 18,973 | 6 | 0 |

RFM's explicit purchase rules give readily explainable targeting. Recency had eta
squared .906 and resolved sessions .031. K-Means differentiated resolved sessions
(.522) and defined customer AOV (.354). It had the strongest M4 reference silhouette
of this shortlist (.367 vs .246 for GMM), while its thin temporal cohort limits
eligibility under the default screen. GMM isolated the 4,618 non-purchasers and
concentrated 87.34% of revenue in its repeat-purchaser-heavy component. GMM's
posterior floor excluded 1,027 customer assignments from modeled targeting and
its resolved-session eta squared was .007. The partitions reuse the feature
history, so differentiation is descriptive and cannot establish campaign value.

The full GMM activation rule matched 4,303 of 4,618 customers in its non-purchaser
component (93.18%) versus 4,303 of 20,000 overall (21.52%). The resulting audience
was 123 customers short of the default sample size. GMM retention observed 3,559
of 6,034 purchasers with lapsed recency (58.98%) versus 3,775 of 15,382 overall
(24.54%). Its posterior-filtered audience was 3,518. There were no sample-feasible
plans on either benchmark. These results leave the proposed experiments and final
model choice open.

As a power sensitivity check, setting `{"experiment":{"mde":0.03}}` reduced the
requirement to 1,059 per arm. Eight of the 31 alternative full-run plans then had
sufficient synthetic audiences, including GMM activation, retention and digital journey.
This higher target effect is a design assumption.

For the 4,303-customer GMM activation audience, the default assumptions produce
INR 43,030 contact cost and a break-even increase of 0.83 percentage points in
all three cases.

| Assumed case | Incremental conversions | Incremental revenue, INR | Contribution after costs, INR | ROI |
| --- | ---: | ---: | ---: | ---: |
| Low | 0 | 0 | -43,030 | -100% |
| Base | 86.06 | 344,240 | 60,242 | 140% |
| High | 172.12 | 688,480 | 163,514 | 380% |

## Artifacts and limitations

| File | Grain and contents |
| --- | --- |
| `marketing_segment_profiles.csv` | One populated segment per model, with reconciled totals and JSON distributions, evidence and category metrics |
| `model_business_comparison.csv` | One model, with segment sizes, revenue concentration, differentiation, interpretability, uncertainty and targeting feasibility |
| `segment_opportunities.csv` | One model, segment and proposed intervention with observed and benchmark numerators and denominators |
| `experiment_plans.csv` | One opportunity with design, power inputs, audience size and allocation status |
| `opportunity_scenarios.csv` | One opportunity and assumption case with economics |
| `model_eligibility.json` | Model roles, replay status, thresholds, valid runs, failed gates and open selection |
| `manifest.json` | Effective settings, source hashes, replay cutoffs, runtime dependencies and output checksums, sizes and counts |

Outputs are staged before publication and existing output directories are rejected.
The recorded results use one simulation seed, one ML training origin and cumulative
observed histories. Identity coverage, acquisition timing, generator preferences,
left-censored behavior and refunds shape these results. Cross-category counts describe
observed purchases and have no information on inventory, stated preferences or the
effect of recommending an item. Experiment endpoints need a fixed cutoff after the
measurement window to account for settlement and late refunds. The synthetic
audiences support hypothesis design only. Generated data and reports belong in
Git-ignored directories.
