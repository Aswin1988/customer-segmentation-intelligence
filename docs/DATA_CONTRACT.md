# Proposed data contract (M1)

All records are fictional. UTC timestamps; INR amounts in integer paise. Observation window
is half-open: [2025-01-01, 2026-01-01). Primary/foreign key checks are required.
These are proposed fields, not generated datasets yet.

| Table | Grain | Key fields |
| --- | --- | --- |
| customers | one customer | customer_id (PK), acquisition_ts, acquisition_channel |
| transactions | one order | order_id (PK), customer_id (FK), order_ts, category, gross_paise, discount_paise, net_paise, status |
| digital_events | one event | event_id (PK), event_ts, anonymous_id, customer_id (nullable FK), session_id, event_name, device, channel |
| campaigns | one exposure | exposure_id (PK), customer_id (FK), exposure_ts, channel, campaign_id |
| identity_links | one known identity mapping interval | anonymous_id, customer_id (FK), linked_ts, valid_until_ts (nullable) |
| customer_features | one customer per as-of date | customer_id, as_of_date, recency_days, frequency, monetary_paise, sessions, active_days, tenure_days |
| segment_history | one customer per as-of date and model version | customer_id, as_of_date, model_version, segment_id, assignment_confidence (nullable) |

## Key rules

- Include non-purchasers and customers without digital engagement.
- Do not backfill an anonymous identity before its link became available.
- Define session inactivity threshold (initial proposal: 30 minutes).
- Use settled, non-cancelled orders; define refunds and reconcile gross, discounts and net.
- Preserve missing recency for customers with no purchase; distinguish zero vs missing.
- Do not use generator latent archetypes as clustering inputs. Keep optional truth labels
  separately for simulation diagnostics only, not model selection.
- Never generate real names, contact details, credit information or protected attributes.
- Campaign response is a downstream event, joined using an explicitly defined measurement window;
  observed associations do not establish incrementality.
