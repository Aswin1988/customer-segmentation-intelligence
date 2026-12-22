# M2 point-in-time feature engineering

Each row describes one customer at an exclusive UTC cutoff. The key is
`(cutoff_utc, customer_id)`. The eligible population includes every customer acquired
strictly before that cutoff. A customer with no observed activity still has a row.

## Reproduction

From the repository root with Python 3.12 or 3.13, use these commands with fresh output
directories. The local run used seed 42 and Python 3.13.15 on Windows. It reused the
validated M1.1 generator bundles.

```powershell
$env:PYTHONPATH = 'src'
$env:UV_CACHE_DIR = '.venv/uv-cache'
python -m unittest discover -s tests -v
uv lock --check
git diff --check
python -m customer_segmentation generate --small-fixture --output-dir data/synthetic/m11-final-fixture
python -m customer_segmentation generate --output-dir data/synthetic/m11-final-full
python -m customer_segmentation validate --output-dir data/synthetic/m11-final-fixture
python -m customer_segmentation snapshot --input-dir data/synthetic/m11-final-fixture --output-dir data/processed/m2-demo-fixture --monthly
python -m customer_segmentation snapshot --input-dir data/synthetic/m11-final-full --output-dir data/processed/m2-demo-full --monthly
python -m customer_segmentation snapshot --input-dir data/synthetic/m11-final-full --output-dir data/processed/m2-demo-final --thresholds data/processed/m2-demo-full/manifest.json
```

The default snapshot cutoff is the exported observation end. `--cutoff` takes a UTC timestamp
such as `2025-07-15T12:00:00Z` and can be repeated. `--monthly` includes the first UTC midnight
of each subsequent month through observation end and also includes the end for a partial
final month. Explicit cutoffs can be added to that schedule. Cutoffs must fall between
observation start and observation end, inclusive. The pipeline validates schema 2.0 inputs,
including identity, timestamps and checksums, before publishing outputs. It writes CSVs
ordered by cutoff and customer key, with summary rows in documented label order. It stages
the whole bundle and refuses an existing destination. The reproducibility manifest records
the validated input metadata, output schemas and rules by version, cutoffs, row counts,
checksums, byte sizes, revenue, segment counts and actual RFM thresholds. Generated bundles
under `data/synthetic` and `data/processed` are Git-ignored.

## Feature definitions

Observation-based activity is cumulative from the export start up to the cutoff. Time
deltas are elapsed UTC days (seconds divided by 86,400). Count and amount fields use zero for
an observed absence. Undefined quantities are empty CSV fields.

| Columns | Definition |
| --- | --- |
| `tenure_days` | Acquisition to cutoff, including time before the export began. |
| `created_orders` | All visible orders, including all four current statuses. |
| `settled_orders`, `pending_orders`, `cancelled_orders`, `refunded_orders` | Mutually exclusive latest status counts. Pending corresponds to the lifecycle status `created`. |
| `observed_frequency`, `observed_monetary_paise` | Current settled order count and sum of their discounted net paise. A zero-net settled order still counts toward frequency. |
| `observed_recency_days`, `observed_aov_paise` | Time since the most recent qualifying order's creation and recognized net divided by frequency. Both are blank at frequency zero. |
| `mean_purchase_interval_days`, `repeat_purchaser` | Mean gap between successive qualifying order creation timestamps, including zero gaps for simultaneous orders. Blank with fewer than two qualifying orders. Repeat flag is 1 at frequency two or above. |
| `days_to_first_observed_purchase` | Acquisition to the earliest order creation among current qualifying purchases. Blank at frequency zero. |
| `discounted_orders`, `discounted_order_share` | Qualifying orders with positive discount and their share of qualifying orders. Share is blank at frequency zero. A behavioral proxy for discount sensitivity. |
| `home_settled_orders`, `fashion_settled_orders`, `electronics_settled_orders`, `grocery_settled_orders` | Qualifying purchases by category. Their counts sum to frequency. |
| `resolved_events`, `resolved_sessions`, `digital_active_days` | Resolved visible event count, unique session IDs with a resolved event for this customer, and unique UTC dates with resolved events. |
| `engagement_recency_days`, `mean_resolved_session_seconds` | Time since the most recent resolved event and mean elapsed seconds from the first to last visible resolved event per customer and session. A session with one resolved event has duration zero. Both metrics are blank when no resolved activity is available. |
| `has_resolved_engagement`, `purchase_metrics_missing`, `purchase_interval_missing` | 0/1 indicators for any resolved engagement, zero qualifying orders, and fewer than two qualifying orders respectively. |
| `campaign_exposures`, `campaign_recency_days`, `email_exposures`, `push_exposures` | Visible campaign exposure count, time since latest exposure (blank for zero exposures), and channel counts. |

An order starts contributing from cutoffs strictly after settlement. From cutoffs strictly
after a full refund, both its net value and its qualifying frequency contribution are
removed. This also affects recency, AOV, purchase intervals, time to first qualifying
purchase, discount share and category counts. The refund leaves previously generated
cutoffs historically correct. The monetary metric is a cumulative recognized balance.
The independent journal adds net paise at settlement and subtracts the same amount at refund.

Digital attribution uses the event's customer ID as validated against the identity interval
effective at event time. Anonymous events stay unresolved even if that anonymous ID links
later in the same session. Session lengths and engagement recency use only visible resolved
events. A session spanning the cutoff contributes just its visible resolved portion.

The export has left-censored activity for customers acquired before it began. Transaction,
digital and campaign metrics describe the observed window. Tenure is derived from the
acquisition record. The simulation treats effective timestamps as availability timestamps.
Late-arriving records, partial refunds and activity beyond the export are outside the
model. Resolved engagement alone cannot distinguish inactivity from missing identity.

## Local results

All 25 local tests passed, including the 19 existing tests. The lockfile and Git whitespace
checks passed. The separate fixture validation took 0.36 s. Snapshot runtimes include startup, input
validation and CSV I/O. Peak memory was unmeasured. Monthly runs reuse the loaded ledger
and rescan event and campaign CSVs at each cutoff.

| Run | Cutoffs | Customer rows per customer-grain CSV | Summary rows | Seconds |
| --- | ---: | ---: | ---: | ---: |
| Fixture monthly | 12 | 1,004 | 67 | 0.41 |
| Full monthly | 12 | 207,334 | 76 | 43.14 |
| Full final with reused thresholds | 1 | 20,000 | 7 | 14.04 |

| File | Fixture monthly bytes | Full monthly bytes | Full final bytes |
| --- | ---: | ---: | ---: |
| customer_features.csv | 156,583 | 32,768,700 | 3,588,972 |
| rfm_scores.csv | 56,108 | 11,685,557 | 1,194,300 |
| rfm_segments.csv | 47,096 | 9,693,938 | 928,101 |
| segment_summary.csv | 7,655 | 11,046 | 1,200 |
| manifest.json | 5,940 | 6,452 | 2,596 |

Full final-cutoff distributions use inclusive quartiles over defined values. Observed zeros
are included. The fixture ended with 21 customers without qualifying purchases and 35
without resolved engagement. The full run had 4,618 and 8,127 respectively.

| Feature | Blank | P25 | Median | P75 |
| --- | ---: | ---: | ---: | ---: |
| Created orders | 0 | 1 | 3 | 8 |
| Qualifying purchases | 0 | 1 | 3 | 7 |
| Monetary value, paise | 0 | 135,125 | 1,104,647.50 | 2,818,388.75 |
| Customer AOV, paise | 4,618 | 331,550 | 407,305.12 | 483,058.78 |
| Purchase recency, days | 4,618 | 14.09 | 34.99 | 88.24 |
| Mean purchase interval, days | 7,124 | 22.29 | 37.88 | 65.91 |
| Tenure, days | 0 | 306 | 576 | 834 |
| Resolved events | 0 | 0 | 14 | 46 |
| Resolved sessions | 0 | 0 | 4 | 13 |
| Campaign exposures | 0 | 1 | 3 | 5 |

The final full snapshot had 109,159 created orders, split into 100,282 settled, 1,570
pending, 4,311 cancelled and 2,996 refunded. Final fixture revenue was 200,031,065 paise.
Full final revenue was 40,928,469,975 paise. Feature balances matched the signed journal
per customer at every cutoff, and segment sums matched both population and revenue.
The final-cutoff rows in all four full monthly CSVs matched the standalone replay byte
for byte. See [the RFM report](M2_RFM_SEGMENTATION.md) for historical figures.
