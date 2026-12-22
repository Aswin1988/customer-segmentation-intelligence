# M2 rule-based RFM segmentation

RFM scores use purchase recency, settled order frequency and recognized net paise from the
observed window. Score cutpoints default to the inclusive 20th, 40th, 60th and 80th
percentiles among customers with at least one qualifying order at the earliest requested
cutoff. Every cutoff in the run uses those same thresholds.

## Scoring and threshold reuse

Purchasers get scores from 1 through 5. Frequency and monetary scores increase with the
metric. Recency reverses the ascending score so a more recent purchase scores higher.
The ascending score is one plus the floor of the mean of the numbers of cutpoints strictly
below and at or below the value. Tied values always get the same score. When all fitted
values are equal, the equal value scores 3. A single-purchaser calibration follows the same
rule. Values outside a constant calibration still receive directional scores. A baseline
with zero purchasers produces empty cutpoint lists and neutral purchaser scores (3) until
a different threshold set is supplied. Non-purchasers always score 0 on all dimensions.

Use `snapshot --thresholds PATH` to load the thresholds from a previous M2 manifest or a JSON
object with `recency`, `frequency` and `monetary` arrays. Each array specifies four
nondecreasing nonnegative cutpoints, or is empty for neutral scoring. Recency uses days,
frequency uses order counts and monetary uses INR paise. A fitted configuration includes
`fitted_at_utc` and is rejected if that date is later than any requested snapshot. For a
manual configuration, supply cutpoints defined before the period being compared. The
manifest stores the effective threshold values. See the exact commands in the
[feature engineering report](M2_FEATURE_ENGINEERING.md).

The full monthly run fitted on 2025-02-01 at midnight UTC. Cutpoints rounded for display
were [7.72, 12.31, 17.80, 24.08] days, [1, 1, 1, 2] orders and
[237,650, 423,600, 604,400, 811,100] paise. Cumulative windows grow with each cutoff.
Migration can therefore reflect accumulating opportunity to purchase as well as changes
in behavior and refunds. Early calibration based on sparse data can saturate later scores.

## Segment rules

Apply the first matching rule in this table. Recency is in elapsed days since the latest
qualifying order's creation. Tenure is in elapsed days since acquisition.

| Order | Segment | Condition |
| --- | --- | --- |
| 1 | Non-purchasers | Zero qualifying orders. This includes customers whose only purchases were fully refunded by the cutoff. |
| 2 | Dormant customers | Recency at least 180 days. |
| 3 | At-risk customers | Recency at least 90 days. |
| 4 | New customers | One qualifying order and tenure at most 30 days. |
| 5 | Champions | At least two qualifying orders and all three RFM scores at least 4. |
| 6 | Loyal customers | At least two qualifying orders and frequency score at least 3. |
| 7 | Potential loyalists | All remaining customers. |

The ordered rules assign one label per eligible customer. Labels describe observed purchase
patterns. At-risk and dormant labels use fixed recency cutoffs. Segment sizes depend on
the input data and thresholds.

## Output and observed distributions

`rfm_scores.csv` contains the cutoff, customer ID, three input metrics and three scores.
`rfm_segments.csv` contains the cutoff, customer ID and label. `segment_summary.csv`
includes each populated segment per cutoff, its population, recognized revenue, settled
orders, order-weighted AOV (total revenue divided by settled orders), mean
resolved sessions and events per customer, share of customers with resolved engagement,
and mean tenure. A segment with zero settled orders has blank AOV. Engagement and tenure
means include every customer in the segment.

| Final-cutoff segment | Fixture customers | Full customers | Full recognized paise |
| --- | ---: | ---: | ---: |
| Champions | 8 | 3,077 | 15,174,126,155 |
| Loyal customers | 48 | 7,462 | 21,248,220,015 |
| Potential loyalists | 9 | 956 | 394,243,670 |
| New customers | 0 | 112 | 42,317,515 |
| At-risk customers | 4 | 1,732 | 2,303,745,425 |
| Dormant customers | 10 | 2,043 | 1,765,817,195 |
| Non-purchasers | 21 | 4,618 | 0 |
| Total | 100 | 20,000 | 40,928,469,975 |

### Monthly history, full run

All cutoffs are at 00:00 UTC. Revenue is the feature and segment total, which equals the
signed journal balance at every cutoff. Segment counts reconcile to eligible customers
in each row.

| Cutoff | Eligible | Champions | Loyal | Potential | New | At-risk | Dormant | Non-purchasers | Recognized paise |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2025-02-01 | 14,529 | 573 | 585 | 2,840 | 48 | 0 | 0 | 10,483 | 2,338,423,660 |
| 2025-03-01 | 14,997 | 891 | 1,901 | 3,580 | 61 | 0 | 0 | 8,564 | 4,726,396,635 |
| 2025-04-01 | 15,539 | 1,089 | 3,314 | 3,662 | 60 | 0 | 0 | 7,414 | 7,407,293,160 |
| 2025-05-01 | 16,027 | 1,301 | 4,229 | 2,677 | 56 | 1,104 | 0 | 6,660 | 10,056,536,670 |
| 2025-06-01 | 16,541 | 1,428 | 4,817 | 2,067 | 63 | 1,990 | 0 | 6,176 | 12,846,073,105 |
| 2025-07-01 | 17,042 | 1,520 | 5,248 | 1,635 | 58 | 2,628 | 30 | 5,923 | 15,632,967,295 |
| 2025-08-01 | 17,559 | 1,559 | 5,573 | 1,391 | 63 | 2,640 | 634 | 5,699 | 18,462,646,380 |
| 2025-09-01 | 18,059 | 1,573 | 5,804 | 1,239 | 61 | 2,696 | 1,147 | 5,539 | 21,362,778,885 |
| 2025-10-01 | 18,497 | 1,631 | 6,001 | 1,138 | 46 | 2,701 | 1,572 | 5,408 | 24,212,339,890 |
| 2025-11-01 | 19,017 | 2,929 | 5,864 | 1,107 | 63 | 2,256 | 1,777 | 5,021 | 29,569,774,760 |
| 2025-12-01 | 19,527 | 3,058 | 6,700 | 1,030 | 99 | 1,918 | 1,922 | 4,800 | 35,160,497,325 |
| 2026-01-01 | 20,000 | 3,077 | 7,462 | 956 | 112 | 1,732 | 2,043 | 4,618 | 40,928,469,975 |
