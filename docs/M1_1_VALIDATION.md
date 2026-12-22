# M1.1 validation report

## Reproduction

From the repository root, use Python 3.12 or 3.13. The local run used Python 3.13.15 on
Windows and set PYTHONPATH=src. An editable install also provides the imports.

```powershell
$env:PYTHONPATH = 'src'
$env:UV_CACHE_DIR = '.venv/uv-cache'
python -m unittest discover -s tests -v
uv lock --check
git diff --check
python -m customer_segmentation generate --small-fixture --output-dir data/synthetic/m11-fixture
python -m customer_segmentation validate --output-dir data/synthetic/m11-fixture
python scripts/audit_m11.py data/synthetic/m11-fixture
python -m customer_segmentation generate --output-dir data/synthetic/m11-full
python -m customer_segmentation validate --output-dir data/synthetic/m11-full
python scripts/audit_m11.py data/synthetic/m11-full
```

Choose fresh destinations when repeating the commands. The generator refuses existing ones.

## Lifecycle and cutoff

Schema 2.0 replaces the final status on transactions.csv with order_status_history.csv.
The exact transaction columns are order_id, customer_id, order_ts, category, gross_paise,
discount_paise, net_paise. History columns are order_id, effective_ts, status. The composite
key is (order_id, effective_ts). The manifest includes row counts and SHA-256 checksums for
all six CSVs. The four non-order CSVs matched their M1 checksums for both generation sizes.

Each observed order begins with created at order_ts. A cancellation follows creation by
5 minutes to 72 hours, or settlement follows creation by 10 minutes to 7 days. On the refund
path a full refund follows settlement by 24 hours to 30 days. These delays use a separate
seeded random stream. The generator writes only transitions inside the observation window.
An order can therefore remain created (pending) at the end, or remain settled with any
later refund beyond the exported history.

The orders_as_of helper projects validated order and status records at a UTC cutoff. A
transition is available when effective_ts is strictly before the cutoff. Midnight on the
first day of the next month captures the preceding month. The helper recognizes discounted
order net paise while the order is settled. Pending and cancelled orders contribute zero.
Full refunds reverse the entire recognized amount from their effective time onward.
The validator rejects missing histories, orphan order IDs, incorrect initial status or time,
duplicate effective timestamps, per-order time reversal, illegal transitions, and
out-of-window records.

## Local execution

| Run | Customers | Orders | Status rows | Total CSV rows | Bundle bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fixture | 100 | 548 | 1,107 | 7,362 | 577,044 |
| Full | 20,000 | 109,159 | 219,744 | 1,393,839 | 108,913,778 |

The final fixture generated in 0.18 s, validated in 0.14 s and audited in 0.18 s. The full
bundle generated in 9.17 s, validated in 8.62 s and audited in 14.49 s. Both reruns matched
their initial schema 2.0 manifests byte for byte. Timings include process startup and file I/O.
Peak memory was not measured. Generation retains history rows before writing them, while
validation and auditing retain keys and session state in memory.

All 19 local unit and integration tests passed, including the existing M0 and M1 tests.
The new tests check malformed histories, missing and orphaned transitions, cutoff boundaries,
future settlements and refunds, cancellation, and signed revenue reconciliation.
Both bundles passed CLI validation and the data audit. Dependency lock verification and
Git whitespace checks passed. No dependencies were added. Hosted CI has not run for these
local changes.

## Cutoff reconciliation

At 2026-01-01T00:00:00Z the full run had 100,282 settled, 2,996 refunded, 4,311 cancelled
and 1,570 pending orders. The projected recognized balance was **40,928,469,975 paise**.
The independent history journal matched it exactly. Settlements added 42,143,554,885 paise
and full refunds reversed 1,215,084,910 paise. The fixture also reconciled at **200,031,065
paise**, with 501 settled, 17 refunded, 24 cancelled and 6 pending orders.

### Monthly activity and recognized value, full run

Net flow is the value settled in that month minus the value refunded in that month. A
refund can reverse a settlement from an earlier month. Cumulative balance is the sum of
monthly net flows through that month's exclusive cutoff. Monetary columns are in INR paise.

| Month | Created | Settlements | Refunds | Net flow | Cumulative balance |
| --- | ---: | ---: | ---: | ---: | ---: |
| Jan | 6,824 | 5,811 | 89 | 2,338,423,660 | 2,338,423,660 |
| Feb | 6,333 | 6,010 | 164 | 2,387,972,975 | 4,726,396,635 |
| Mar | 7,036 | 6,795 | 217 | 2,680,896,525 | 7,407,293,160 |
| Apr | 7,017 | 6,654 | 200 | 2,649,243,510 | 10,056,536,670 |
| May | 7,401 | 7,092 | 220 | 2,789,536,435 | 12,846,073,105 |
| Jun | 7,321 | 7,018 | 202 | 2,786,894,190 | 15,632,967,295 |
| Jul | 7,548 | 7,264 | 245 | 2,829,679,085 | 18,462,646,380 |
| Aug | 7,467 | 7,268 | 251 | 2,900,132,505 | 21,362,778,885 |
| Sep | 7,501 | 7,141 | 224 | 2,849,561,005 | 24,212,339,890 |
| Oct | 14,884 | 13,511 | 301 | 5,357,434,870 | 29,569,774,760 |
| Nov | 14,694 | 14,088 | 438 | 5,590,722,565 | 35,160,497,325 |
| Dec | 15,133 | 14,626 | 445 | 5,767,972,650 | 40,928,469,975 |

### Distribution percentiles, full run

Customer-level rows include all 20,000 customers and any applicable zeros. Settled order
counts exclude orders refunded by cutoff. Tenure is elapsed whole days since acquisition.
Session duration is the elapsed time from first to last event across all 277,981 sessions.
Resolved engagement counts events with a customer ID and sessions with at least one such
event for the customer. Monetary percentiles use linear interpolation and can contain
fractional paise even though ledger amounts are integers.

| Metric | Min | P25 | P50 | P75 | P90 | P95 | P99 | Max |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Orders created per customer | 0 | 1 | 3 | 8 | 14 | 19 | 32 | 80 |
| Settled orders per customer | 0 | 1 | 3 | 7 | 13 | 18 | 29 | 72 |
| Recognized paise per customer | 0 | 135,125 | 1,104,647.50 | 2,818,388.75 | 5,433,402.50 | 7,461,525.75 | 12,018,223.50 | 30,795,220 |
| Tenure days | 1 | 306 | 576 | 834 | 989 | 1,041 | 1,085 | 1,095 |
| Session seconds | 15 | 180 | 303 | 444 | 564 | 629 | 738 | 936 |
| Resolved events per customer | 0 | 0 | 14 | 46 | 87 | 118 | 190 | 456 |
| Resolved sessions per customer | 0 | 0 | 4 | 13 | 25 | 34 | 54 | 127 |
| Discount paise, all orders | 0 | 0 | 0 | 40,620 | 105,543 | 146,580 | 226,890 | 254,940 |
| Discount paise, discounted orders | 1,250 | 25,785 | 53,737.50 | 101,700 | 155,370 | 194,505 | 243,247.50 | 254,940 |

46,376 orders (42.5%) carried a discount. 8,127 customers (40.6%) had zero resolved digital
events, which includes customers whose sessions remained anonymous.

### Missing fields, duplicates and orphans

| Column | Fixture blanks | Full blanks | Meaning |
| --- | ---: | ---: | --- |
| digital_events.customer_id | 2,269 | 362,263 | Identity unavailable at event time |
| identity_links.valid_until_ts | 61 | 11,320 | Open-ended link |
| Every other column in the six CSVs | 0 | 0 | Required value |

Both bundles had zero duplicate records and zero orphaned foreign keys. These findings follow
from successful key uniqueness and FK checks across all CSVs. A blank digital customer ID is
a valid nullable FK. The audit script emits the missing count per column and the complete
distribution and reconciliation data as JSON.

## Limits

The model equates status effective time with availability time. Real systems with late
arrivals or retroactive corrections would need a separate recorded-at time and an availability
policy. The history supports projections through the exported observation end. Outcomes beyond
the end are right-censored. Schema 1.0 bundles require regeneration because their final-status
field provides no evidence of when a transition occurred. Refunds are full, and the recognized
amount here is a simulation measure rather than an accounting policy.
