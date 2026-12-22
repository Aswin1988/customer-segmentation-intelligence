# Data contract

All records are fictional. UTC timestamps; INR amounts in integer paise. Observation window
is half-open: [2025-01-01, 2026-01-01). Primary/foreign key checks are required.
The first six tables are generated in M1.1. The last two are planned downstream outputs.
See [M1 data generation](M1_DATA_GENERATION.md) for exact headers and validation rules.

| Table | Grain | Key fields |
| --- | --- | --- |
| customers | one customer | customer_id (PK), acquisition_ts, acquisition_channel |
| transactions | one order | order_id (PK), customer_id (FK), order_ts, category, gross_paise, discount_paise, net_paise |
| order_status_history | one effective order transition | (order_id, effective_ts) (PK), order_id (FK), status |
| digital_events | one event | event_id (PK), event_ts, anonymous_id, customer_id (nullable FK), session_id, event_name, device, channel |
| campaigns | one exposure | exposure_id (PK), customer_id (FK), exposure_ts, channel, campaign_id |
| identity_links | one known identity mapping interval | (anonymous_id, linked_ts) (PK), customer_id (FK), valid_until_ts (nullable) |
| customer_features | one customer per as-of date | customer_id, as_of_date, recency_days, frequency, monetary_paise, sessions, active_days, tenure_days |
| segment_history | one customer per as-of date and model version | customer_id, as_of_date, model_version, segment_id, assignment_confidence (nullable) |

## Key rules

- Include non-purchasers and customers without digital engagement.
- Do not backfill an anonymous identity before its link became available.
- Split sessions after an inactivity gap of 30 minutes or longer.
- At a UTC cutoff, use only status transitions with effective_ts strictly before the cutoff.
  The created row has effective_ts equal to order_ts. Every subsequent transition is strictly later.
- Recognize order net paise while settled. Created (pending), cancelled and fully refunded orders
  contribute zero. A refund reverses the full discounted order value when it takes effect.
- Preserve missing recency for customers with no purchase; distinguish zero vs missing.
- Do not use generator latent archetypes as clustering inputs. Keep optional truth labels
  separately for simulation diagnostics only, not model selection.
- Never generate real names, contact details, credit information or protected attributes.
- Campaign response is a downstream event, joined using an explicitly defined measurement window;
  observed associations do not establish incrementality.
