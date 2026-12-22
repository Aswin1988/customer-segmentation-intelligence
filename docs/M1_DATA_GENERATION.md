# M1 and M1.1 synthetic customer data generation

Schema 2.0 is current. The historical M1 benchmark below used schema 1.0.
See [the M1.1 validation report](M1_1_VALIDATION.md) for current commands and results.

## Reproduce the bundle

Use Python 3.12 or 3.13. From the repository root, these commands now generate schema 2.0:

```console
python -m pip install -e .
python -m unittest discover -s tests -v
uv lock --check
git diff --check
python -m customer_segmentation generate --small-fixture --output-dir data/synthetic/m1-fixture
python -m customer_segmentation validate --output-dir data/synthetic/m1-fixture
python -m customer_segmentation generate --output-dir data/synthetic/m1-full
python -m customer_segmentation validate --output-dir data/synthetic/m1-full
```

The default run uses 20,000 customers, seed 42 and the UTC window
[2025-01-01T00:00:00Z, 2026-01-01T00:00:00Z). Use --customers, --seed, --start
and --end to override the defaults. The small fixture defaults to 100 customers.
Use a fresh destination for each run. The generator stages all files beside the destination
and renames the completed bundle into place. Keep custom destinations under data/synthetic/
to inherit the existing Git ignore rules.

The manifest records the schema version, effective experiment configuration, row counts
excluding headers, and SHA-256 of each CSV. CSVs use UTF-8 and LF. The manifest contains
no path, runtime or wall-clock fields. Reproduce checksums with the same generator revision
and Python version. No runtime dependencies were needed. The regenerated uv.lock was identical.

## Schema 1.0 (historical M1)

The following names and order are the exact CSV headers. Empty strings represent nulls
in the two nullable columns.

| CSV | Columns in order |
| --- | --- |
| customers | customer_id, acquisition_ts, acquisition_channel |
| transactions | order_id, customer_id, order_ts, category, gross_paise, discount_paise, net_paise, status |
| digital_events | event_id, event_ts, anonymous_id, customer_id, session_id, event_name, device, channel |
| campaigns | exposure_id, customer_id, exposure_ts, channel, campaign_id |
| identity_links | anonymous_id, customer_id, linked_ts, valid_until_ts |

- Customer, order, event and exposure IDs are unique within their respective tables.
  Identity intervals are keyed by anonymous ID and link start. Timestamps are UTC with
  second precision. Acquisition can precede the observation window. Attributed activity
  and link starts must be at or after acquisition and fall inside the observation window.
- Order amounts are nonnegative integer INR paise. Gross is positive and
  net equals gross minus discount for every order. Order status is final within this
  simulation. Sum net from settled rows for recognized revenue. Cancelled and fully
  refunded rows retain the original order amounts and contribute zero recognized revenue.
- Each digital session starts with one session_start event and keeps a single anonymous ID,
  device and channel. An inactivity gap of 30 minutes or longer starts a new session.
  Each generated anonymous ID has at most one session per UTC day.
- An event receives a customer ID only when its timestamp falls in the known
  [linked_ts, valid_until_ts) interval. A blank valid_until_ts leaves the interval open.
  Events before resolution and at or after expiration retain a blank customer ID.
  The validator supports consecutive nonoverlapping intervals. The generator emits at
  most one interval per anonymous ID. Anonymous events have no acquisition FK until resolved.
- Campaigns record exposures only. Campaign IDs group exposures by UTC month and channel.
  The generator samples exposure timing separately from orders and sessions. Common
  acquisition timing can still affect comparisons. Any downstream response analysis needs
  a defined measurement window and an experiment to estimate incrementality.

## Simulation assumptions and limits

Five seeded streams cover customer profiles, identity, orders, sessions and exposures.
Four overlapping behavioral archetypes supply baseline order and session rates. Customer-level
lognormal variation overlaps those rates, while separate probabilities create customers
without orders or sessions. About 70% of acquisitions are sampled up to two years before the
window. A sampled dormancy cutoff stops orders and sessions early for some customers.
October through December have about 1.94 times the daily activity weight of other months.
Customer-specific beta draws vary the propensity for an order to carry a discount. This
approximates discount affinity and does not estimate demand elasticity.

Archetypes and latent propensities remain in the simulation. They are absent from exported
fields. Anonymous IDs are independently shuffled, and event output is ordered by anonymous
ID rather than customer ID. Links start 1 to 90 days after the later of acquisition and
window start, when eligible. Some IDs never link and some links expire.

The simulator uses one browser identity per digital customer, simple product categories,
static channels and final order statuses. It omits household sharing, cross-device stitching,
partial refunds, status transition timestamps and changing individual preferences. The final
order status is suitable for window-level totals. A future point-in-time financial snapshot
would require status effective timestamps or an explicit availability assumption. Fresh
regeneration with a changed seed, population size or date window is a different simulation.
Validation detects internal inconsistencies and checksum drift. SHA-256 here is a
reproducibility check rather than a signature. The validator retains event keys and session
state in memory, so larger runs will use more memory than this benchmark.

## Observed local results (historical M1)

Windows, Python 3.13.15, seed 42. Wall-clock time includes CLI startup and file I/O.

| File | Fixture rows | Full rows | Full bytes |
| --- | ---: | ---: | ---: |
| customers.csv | 100 | 20,000 | 799,994 |
| transactions.csv | 548 | 109,159 | 8,398,914 |
| digital_events.csv | 5,216 | 972,330 | 87,302,943 |
| campaigns.csv | 323 | 59,865 | 3,711,371 |
| identity_links.csv | 68 | 12,741 | 563,592 |
| manifest.json | | | 890 |
| Total | 6,255 | 1,174,095 | 100,777,704 |

The fixture used 535,881 bytes, generated in 0.15 s and validated in 0.13 s.
The full bundle generated in 7.59 s and validated in 7.14 s.

| Measured distribution | Fixture | Full |
| --- | ---: | ---: |
| Acquired before the window | 61 | 14,072 (70.4%) |
| Customers with zero settled orders | 21 | 4,567 (22.8%) |
| Customers with zero resolved digital events | 35 | 8,127 (40.6%) |
| Settled / cancelled / refunded orders | 501 / 24 / 23 | 101,548 / 4,333 / 3,278 |
| Orders with discounts, all statuses | 208 | 46,376 (42.5%) |
| Settled orders in Q4 | 221 | 41,593 (41.0% of settled orders) |
| Customers whose last settled order was before Q4 | 14 | 3,561 |
| Events with blank customer ID | 2,269 | 362,263 (37.3%) |
| Links with explicit expiration | 7 | 1,421 |
| Settled net revenue in paise | 200,944,115 | 41,450,627,390 |

Zero resolved digital events includes customers whose sessions stayed anonymous. Last settled
order before Q4 measures observed purchase inactivity rather than the latent dormancy cutoff.
