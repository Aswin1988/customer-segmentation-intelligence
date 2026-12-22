# Data contract

All records are fictional. UTC timestamps; INR amounts in integer paise. Observation window
is half-open: [2025-01-01, 2026-01-01). Primary/foreign key checks are required.
The first six tables are generated in M1.1. M2 produces feature snapshots and RFM
scores, segments and summaries. Segment history is a planned downstream output.
See [M1 data generation](M1_DATA_GENERATION.md) for exact headers and validation rules.

| Table | Grain | Key fields |
| --- | --- | --- |
| customers | one customer | customer_id (PK), acquisition_ts, acquisition_channel |
| transactions | one order | order_id (PK), customer_id (FK), order_ts, category, gross_paise, discount_paise, net_paise |
| order_status_history | one effective order transition | (order_id, effective_ts) (PK), order_id (FK), status |
| digital_events | one event | event_id (PK), event_ts, anonymous_id, customer_id (nullable FK), session_id, event_name, device, channel |
| campaigns | one exposure | exposure_id (PK), customer_id (FK), exposure_ts, channel, campaign_id |
| identity_links | one known identity mapping interval | (anonymous_id, linked_ts) (PK), customer_id (FK), valid_until_ts (nullable) |
| customer_features | one customer per UTC cutoff | (cutoff_utc, customer_id) (PK), observed_recency_days, observed_frequency, observed_monetary_paise, resolved_sessions, digital_active_days, tenure_days |
| rfm_scores | one customer per UTC cutoff | (cutoff_utc, customer_id) (PK/FK), observed_recency_days, observed_frequency, observed_monetary_paise, r_score, f_score, m_score |
| rfm_segments | one customer per UTC cutoff | (cutoff_utc, customer_id) (PK/FK), segment |
| segment_summary | one populated segment per UTC cutoff | (cutoff_utc, segment) (PK), customers, recognized_revenue_paise, settled_orders, average_order_value_paise |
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
- See [M2 feature definitions](M2_FEATURE_ENGINEERING.md) and [RFM output rules](M2_RFM_SEGMENTATION.md).
- Do not use generator latent archetypes as clustering inputs. Keep optional truth labels
  separately for simulation diagnostics only, not model selection.
- Never generate real names, contact details, credit information or protected attributes.
- Campaign response is a downstream event, joined using an explicitly defined measurement window;
  observed associations do not establish incrementality.
